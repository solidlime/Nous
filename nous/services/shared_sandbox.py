"""共有 sandbox（actor/lease 付き）の管理。S6-1 の契約は plans/2026-12-01-s6-1-shared-sandbox.md。

ペルソナ別 sandbox（sandbox_manager）とは別の 1 コンテナを立て、複数 actor が
同一ワークスペースを lease で直列化して使う。管理操作（useradd / chown / kill）だけ
root で、作業 exec は必ず actor の uid:gid に落とす。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import posixpath
import re
import secrets
import sqlite3
import threading
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

logger = get_logger(__name__)

SHARED_LABEL = "com.nous.shared=1"
DEFAULT_CONTAINER = "nous-shared-sandbox"
UID_BASE = 20000
DEFAULT_GID = 2000
LEASE_TTL_SECONDS = 600.0
#: 共有領域の所有グループ名（actor の主グループ。projects は r-x のみで RO）。
GROUP_NAME = "agents"
LEASE_TTL_MAX_SECONDS = 86400.0
KILL_GRACE_SECONDS = 5.0
LEASE_DIR = "/run/nous-lease"
PGID_WAIT_SECONDS = 2.0
# 共有領域の umask。setgid で group は揃うが、umask 022 だと group 書込・実行の
# ビットが落ちて他の actor が同じ worktree を触れない（0644 / 2755 になる）。
# ディレクトリの mode は _ensure_layout が明示するのでここは中のファイル用。
SHARED_UMASK = 0o002
RESOURCE_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9:_./-]{0,127}$")
_CWD_ROOTS = ("/workspace", "/artifacts")

# (data root からの相対, mode)。setgid はワーカーが作るファイルの group を agents に
# 揃えるため。projects だけ umask 027 相当（ワーカーは RO）。
#
# **worktrees は sticky（1777 相当）。** これが無いと、同じ group の actor が隣の
# actor の worktree を丸ごと消せる（親ディレクトリへの書込権で削除が通るため）。
# G7 / カード #196 で実測: herta が doll03 の worktree に追記し、doll03 が herta の
# それに書くのも、どちらも成功していた。
# ただし sticky が守るのは削除・改名だけ。**中身の書き換えは各 worktree の mode が決める**
# ので、実体は `dev_worker._hand_to_actor` が 0700 に固める（両方要る）。
_LAYOUT: tuple[tuple[str, int], ...] = (
    ("shared/workspace", 0o2775),
    ("shared/workspace/projects", 0o2750),
    ("shared/workspace/worktrees", 0o3775),
    ("shared/artifacts", 0o2775),
    # home は actor ごとに増えるので親を /home に当てる（/home/<actor> が個別 home）。
    # 0711: 他人の home の中身を列挙させない。
    ("sandbox-homes", 0o711),
    ("runtime", 0o700),
)
# 契約のマウントだけ渡す。persona/ ・ config/ ・ runtime/ ・ DB ・ 鍵は見せない。
_MOUNTS: tuple[tuple[str, str], ...] = (
    ("shared/workspace", "/workspace"),
    ("shared/artifacts", "/artifacts"),
    ("sandbox-homes", "/home"),
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS resource_leases (
  lease_id TEXT PRIMARY KEY,
  resource_key TEXT NOT NULL,
  owner_id TEXT NOT NULL,
  generation INTEGER NOT NULL,
  status TEXT NOT NULL,
  expires_at REAL NOT NULL,
  released_at REAL,
  pgid INTEGER,
  created_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS resource_leases_active
  ON resource_leases(resource_key) WHERE status = 'active';
"""

_actors_guard = threading.Lock()


def _auth(x_sandbox_token: str = Header(default="")) -> None:
    """manager の _auth をそのまま使う（トークン判定を二重に持たない）。

    import を関数内に置くのは循環 import を避けるため（本モジュール末尾を参照）。
    """
    from nous.services.sandbox_manager import _auth as manager_auth

    manager_auth(x_sandbox_token)


def _container() -> str:
    return os.environ.get("SANDBOX_SHARED_CONTAINER") or DEFAULT_CONTAINER


def _gid() -> int:
    try:
        return int(os.environ.get("SANDBOX_SHARED_GID") or DEFAULT_GID)
    except ValueError:
        logger.warning("SANDBOX_SHARED_GID が数値でない。%d に落とす", DEFAULT_GID)
        return DEFAULT_GID


def _layout_root() -> Path:
    return sm._data_root()


def _actors_path() -> Path:
    return _layout_root() / "shared" / ".actors.json"


def _db_path() -> Path:
    return _layout_root() / "runtime" / "sandbox_leases.sqlite"


def _ensure_layout() -> str | None:
    """契約表のディレクトリと mode を冪等に揃える。

    ここでは chmod だけ。group の付け替えは sandbox-manager が cap_drop: ALL で
    動いているので chown できず、共有コンテナ側（_prepare）で行う。
    """
    root = _layout_root()
    for rel, mode in _LAYOUT:
        path = root / rel
        try:
            path.mkdir(parents=True, exist_ok=True)
            # 契約の mode を host 側で明示する（container 内 umask に依存させない）。
            os.chmod(path, mode)
        except OSError as exc:
            return f"layout を作れない: {path}: {exc}"
    return None


def _load_actors() -> dict[str, int]:
    try:
        raw = json.loads(_actors_path().read_text(encoding="utf-8"))
        # 形の検査も try の中に置く。JSON として正しいが形が違う台帳（[1,2]・null・
        # {"herta":"x"}）もここで止める。bool は int の派生なので弾く。
        if not isinstance(raw, dict):
            raise TypeError(f"object ではなく {type(raw).__name__}")
        return {str(k): _uid_value(v) for k, v in raw.items()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        # 壊れた台帳を空として扱うと uid を再採番し、旧 uid の持ち主と別 actor が同じ uid を
        # 得て 0700 の他人 home に入れる。空で続行せず、人が直すまで止める。
        raise RuntimeError(f"shared/.actors.json が壊れている（手で直すまで共有 sandbox は使えない）: {exc}") from exc


def _uid_value(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"uid が整数ではない: {value!r}")
    return value


def _save_actors(actors: dict[str, int]) -> None:
    path = _actors_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".actors.json.tmp")
    tmp.write_text(json.dumps(actors, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _uid(actor: str) -> int:
    """actor の uid を返す（無ければ採番して永続化）。名前からは作らない。

    名前のハッシュから作ると衝突した 2 体が同じ home を共有して静かに壊れる。
    """
    actors = _load_actors()
    if actor in actors:
        return actors[actor]
    with _actors_guard:
        actors = _load_actors()
        if actor in actors:
            return actors[actor]
        uid = max(actors.values(), default=UID_BASE - 1) + 1
        actors[actor] = uid
        _save_actors(actors)
    return uid


def _actor(raw: str) -> str:
    if not sm.PERSONA_RE.fullmatch(raw):
        raise HTTPException(status_code=400, detail=f"invalid actor: {raw!r}")
    return raw


def _resource_key(raw: str) -> str:
    if not RESOURCE_KEY_RE.fullmatch(raw):
        raise HTTPException(status_code=400, detail=f"invalid resource_key: {raw!r}")
    return raw


def _cwd(raw: str | None) -> str:
    path = posixpath.normpath(raw) if raw else "/workspace"
    if any(path == root or path.startswith(root + "/") for root in _CWD_ROOTS):
        return path
    raise HTTPException(status_code=400, detail=f"cwd {raw!r} は {' / '.join(_CWD_ROOTS)} の配下だけ")


def _ttl(seconds: float | None) -> float:
    if seconds is None:
        return LEASE_TTL_SECONDS
    return max(1.0, min(LEASE_TTL_MAX_SECONDS, float(seconds)))


@contextlib.contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = not path.exists()
    # isolation_level=None: BEGIN IMMEDIATE を自分で打って acquire を直列化する。
    conn = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    try:
        conn.executescript(SCHEMA)
        if fresh:
            os.chmod(path, 0o600)
        yield conn
    finally:
        conn.close()


def _ensure_shared() -> str | None:
    """コンテナを running にする。失敗理由を返す（成功なら None）。"""
    err = _ensure_layout()
    if err:
        return err
    name = _container()
    fmt = '{{.State.Running}} {{index .Config.Labels "com.nous.shared"}}'
    state, err = sm._call("inspect", "--format", fmt, name, timeout=30.0)
    if state is None:
        return err or "docker inspect failed"
    if state.returncode == 0:
        running, _, label = state.stdout.strip().partition(" ")
        # 名前だけで他人のコンテナへ exec しない。自分が作ったものだけ触る。
        if label.strip() != "1":
            return f"{name} は nous の共有 sandbox ではない（com.nous.shared ラベルが無い）"
        if running != "true":
            started, serr = sm._call("start", name)
            if started is None:
                return serr or "docker start failed"
            if started.returncode != 0:
                return started.stderr.strip() or "docker start failed"
        return _prepare(name)
    detail = state.stderr.strip()
    if not sm._missing(detail):
        return f"docker inspect 失敗: {detail or 'unknown error'}"
    return _create(name)


def _create(name: str) -> str | None:
    root = sm._host_data_root()
    if root is None:
        return "host data root が解決できない（SANDBOX_HOST_DATA_ROOT に絶対パスを設定する）"
    net = sm._env("SANDBOX_NETWORK", "bridge")
    if net in sm._FORBIDDEN_NETWORKS or net.startswith("container:"):
        return f"network {net!r} は使えない（host / container: は拒否）"
    if net not in sm._allowed_networks():
        return f"network {net!r} は許可されていない（SANDBOX_ALLOWED_NETWORKS で追加する）"
    image = sm._env("SANDBOX_SHARED_IMAGE", "") or sm._env("SANDBOX_IMAGE", "ubuntu:24.04")
    if not sm._IMAGE_RE.fullmatch(image):
        return f"image {image!r} が不正"
    local = sm._data_root()
    args = [
        "run",
        "-d",
        "--name",
        name,
        "--label",
        SHARED_LABEL,
        "--label",
        "com.docker.compose.project=nous-sandbox",
        "--label",
        "com.docker.compose.service=sbx-shared",
        "--memory",
        sm._env("SANDBOX_SHARED_MEMORY", "") or sm._env("SANDBOX_MEMORY", "4g"),
        # 旧カーネルでも通る cpu-shares（--cpus は CFS quota 依存）。
        "--cpu-shares",
        "512",
        "--pids-limit",
        "1024",
        # root で走らせるのは管理操作のためだけ。作業 exec は必ず --user で落とす。
        "--user",
        "0:0",
        "--network",
        net,
    ]
    for rel, target in _MOUNTS:
        # mkdir は自分のマウントから見えるパスで行う（host 絶対パスはこの名前空間に無い）。
        try:
            (local / rel).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return f"ホスト側ディレクトリを作れない: {root / rel}: {exc}"
        args += ["-v", f"{root / rel}:{target}"]
    args += [
        "-e",
        f"TZ={sm._tz()}",
        "-e",
        "LANG=C.UTF-8",
        "-e",
        "LC_ALL=C.UTF-8",
        "--workdir",
        "/workspace",
        image,
        "sleep",
        "infinity",
    ]
    ran, err = sm._call(*args, timeout=180.0)
    if ran is None:
        return err or "docker run failed"
    if ran.returncode != 0:
        return ran.stderr.strip() or "docker run failed"
    return _prepare(name)


def _prepare(name: str) -> str | None:
    # 1777: actor は非 root で、root 所有 0755 の /run 直下には書けない。書けないまま
    # 動かすと /shared/run が「成功したのに kill できない」静かな壊れ方になる。
    gid = _gid()
    dirs = " ".join(f"/{rel.removeprefix('shared/')}" for rel, _ in _LAYOUT if rel.startswith("shared/"))
    # manager 側は cap_drop: ALL で chown できず、マウントした dir の group は root のまま。
    # 非 root の actor が 2775 に書けるよう、中（root:0・既定 cap）で group だけ付け替える。
    # 非再帰: 中身の所有者は変えない。
    script = f"mkdir -p {LEASE_DIR} && chmod 1777 {LEASE_DIR}; chgrp {gid} {dirs} 2>/dev/null || true"
    proc, err = sm._call("exec", "-u", "0", name, "bash", "--noprofile", "--norc", "-c", script, timeout=15.0)
    if proc is None:
        return err or "docker exec failed"
    if proc.returncode != 0:
        return proc.stderr.strip()[:300] or "共有 sandbox の準備に失敗"
    return None


def _prepare_actor(name: str, actor: str, uid: int) -> str | None:
    """コンテナ内に actor ユーザーと home を用意する（既存なら触らない）。sudo は入れない。"""
    gid = _gid()
    script = (
        f"getent group {GROUP_NAME} >/dev/null || groupadd -g {gid} {GROUP_NAME}; "
        f"id -u {actor} >/dev/null 2>&1 || useradd -u {uid} -g {GROUP_NAME} -M -d /home/{actor} -s /bin/bash {actor}; "
        f"mkdir -p /home/{actor} && chown {uid}:{gid} /home/{actor} && chmod 700 /home/{actor}"
    )
    proc, err = sm._call("exec", "-u", "0", name, "bash", "--noprofile", "--norc", "-c", script, timeout=60.0)
    if proc is None:
        return err or "docker exec failed"
    if proc.returncode != 0:
        return proc.stderr.strip()[:300] or "actor の用意に失敗"
    return None


def _active_lease(lease_id: str, actor: str) -> tuple[str | None, float]:
    """lease が actor のもの・active・未失効かを確かめる（理由, 期限）。

    期限を返すのは、exec のタイムアウトを lease の残り時間で切るため（失効後に走り続けると
    次の取得者と交錯する）。"""
    with _db() as conn:
        row = conn.execute(
            "SELECT owner_id, status, expires_at FROM resource_leases WHERE lease_id = ?", (lease_id,)
        ).fetchone()
    expires_at = float(row[2]) if row is not None else 0.0
    if row is None:
        return "lease が無い", expires_at
    if row[1] != "active":
        return f"lease は {row[1]}", expires_at
    if row[0] != actor:
        return "lease の所有者が違う", expires_at
    if row[2] < time.time():
        return "lease が期限切れ", expires_at
    return None, expires_at


def _acquire(resource_key: str, actor: str, ttl: float) -> dict[str, Any]:
    now = time.time()
    expires_at = now + ttl
    with _db() as conn:
        # 部分一意インデックスだけに頼らず、判定と挿入を 1 トランザクションで行う。
        conn.execute("BEGIN IMMEDIATE")
        held = conn.execute(
            "SELECT owner_id, expires_at FROM resource_leases WHERE resource_key = ? AND status = 'active'",
            (resource_key,),
        ).fetchone()
        if held is not None:
            conn.execute("ROLLBACK")
            return {"status": "busy", "held_by": held[0], "expires_at": _iso(held[1])}
        generation = conn.execute(
            "SELECT COALESCE(MAX(generation), 0) + 1 FROM resource_leases WHERE resource_key = ?", (resource_key,)
        ).fetchone()[0]
        lease_id = secrets.token_hex(16)
        conn.execute(
            "INSERT INTO resource_leases"
            " (lease_id, resource_key, owner_id, generation, status, expires_at, created_at)"
            " VALUES (?, ?, ?, ?, 'active', ?, ?)",
            (lease_id, resource_key, actor, generation, expires_at, now),
        )
        conn.execute("COMMIT")
    return {"status": "ok", "lease_id": lease_id, "generation": generation, "expires_at": _iso(expires_at)}


def _release(lease_id: str) -> bool:
    # 失効と同じく、返す前にこの lease のプロセスグループを止める。止めずに返すと
    # 次の取得者の作業と交錯する（「直列化」の意味が消える）。
    with _db() as conn:
        row = conn.execute(
            "SELECT pgid FROM resource_leases WHERE lease_id = ? AND status = 'active'", (lease_id,)
        ).fetchone()
    if row is not None and row[0]:
        _kill_group(_container(), int(row[0]))
    with _db() as conn:
        cursor = conn.execute(
            "UPDATE resource_leases SET status = 'released', released_at = ? WHERE lease_id = ? AND status = 'active'",
            (time.time(), lease_id),
        )
    return cursor.rowcount > 0


def _wait_pgid(name: str, path: str) -> int | None:
    """setsid 直後の $$ が書いた pgid を拾う。docker exec -d は即返るので確かめる。"""
    deadline = time.monotonic() + PGID_WAIT_SECONDS
    while time.monotonic() < deadline:
        proc, _ = sm._call("exec", "-u", "0", name, "cat", path, timeout=5.0)
        if proc is not None and proc.returncode == 0 and proc.stdout.strip().isdigit():
            return int(proc.stdout.strip())
        time.sleep(0.1)
    return None


def _kill_group(name: str, pgid: int) -> None:
    """コンテナ内でプロセスグループを落とす。既に居ないのはエラーにしない。

    ``kill`` は **シェルのビルトインでしか存在しない**ことがある（slim 系イメージには
    ``/bin/kill`` が無い）。docker exec の argv に ``kill`` を置くと exec 時点で
    ``executable file not found in $PATH`` になり、**1件も落ちないまま成功扱い**に
    見えていた（実測: pgid を指定しても sleep が 6 本とも生存）。だから ``sh -c`` を
    挟んでビルトインに解決させる。argv で渡すのは pgid だけ（数字）なので引用事故は無い。
    """
    for sig in ("TERM", "KILL"):
        proc, err = sm._call("exec", "-u", "0", name, "sh", "-c", f"kill -{sig} -{int(pgid)}", timeout=15.0)
        if proc is None:
            logger.warning("shared lease kill failed: pgid=%s %s", pgid, err)
            return
        if proc.returncode != 0 and "No such process" not in proc.stderr:
            logger.warning("shared lease kill -%s %s failed: %s", sig, pgid, proc.stderr.strip()[:200])
        if sig == "TERM":
            # TERM を無視するプロセスが残るので、必ず KILL まで進める。
            time.sleep(KILL_GRACE_SECONDS)


def _expire_due(now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    with _db() as conn:
        rows = conn.execute(
            "SELECT lease_id, pgid FROM resource_leases WHERE status = 'active' AND expires_at < ?", (now,)
        ).fetchall()
    name = _container()
    expired: list[str] = []
    for lease_id, pgid in rows:
        if pgid:
            _kill_group(name, int(pgid))
        with _db() as conn:
            conn.execute(
                "UPDATE resource_leases SET status = 'expired', released_at = ?"
                " WHERE lease_id = ? AND status = 'active'",
                (time.time(), lease_id),
            )
        expired.append(lease_id)
    return expired


def _sweep_seconds() -> float:
    try:
        return max(0.5, float(sm._env("SHARED_LEASE_SWEEP_SECONDS", "5")))
    except ValueError:
        return 5.0


async def _sweep_loop() -> None:
    while True:
        await asyncio.sleep(_sweep_seconds())
        try:
            await asyncio.to_thread(_expire_due)
        except Exception:
            # 1 回の失敗で sweeper を止めない（止まると lease が永久に解放されない）。
            logger.warning("shared lease sweep failed", exc_info=True)


_sweep_task: asyncio.Task[None] | None = None


def start_sweeper() -> None:
    global _sweep_task
    if _sweep_task is None or _sweep_task.done():
        _sweep_task = asyncio.create_task(_sweep_loop())


def stop_sweeper() -> None:
    global _sweep_task
    if _sweep_task is not None:
        _sweep_task.cancel()
        _sweep_task = None


router = APIRouter(dependencies=[Depends(_auth)])


class AcquireRequest(BaseModel):
    resource_key: str
    actor: str
    ttl_seconds: float | None = None


class ReleaseRequest(BaseModel):
    lease_id: str


class SharedExecRequest(BaseModel):
    actor: str
    command: str
    lease_id: str
    cwd: str | None = None
    timeout_seconds: float | None = None


class SharedRunRequest(BaseModel):
    actor: str
    command: str
    lease_id: str
    cwd: str | None = None


@router.post("/shared/lease/acquire")
def acquire_lease(req: AcquireRequest) -> JSONResponse:
    body = _acquire(_resource_key(req.resource_key), _actor(req.actor), _ttl(req.ttl_seconds))
    return JSONResponse(body, status_code=409 if body["status"] == "busy" else 200)


@router.post("/shared/lease/release")
def release_lease(req: ReleaseRequest) -> JSONResponse:
    if not _release(req.lease_id):
        return JSONResponse({"status": "error", "message": f"active な lease が無い: {req.lease_id}"}, status_code=404)
    return JSONResponse({"status": "ok"})


@router.get("/shared/leases")
def list_leases() -> dict:
    with _db() as conn:
        rows = conn.execute(
            "SELECT resource_key, lease_id, owner_id, generation, expires_at FROM resource_leases"
            " WHERE status = 'active' ORDER BY resource_key"
        ).fetchall()
    return {
        "leases": [
            {
                "resource_key": key,
                "lease_id": lease_id,
                "owner_id": owner,
                "generation": generation,
                "expires_at": _iso(expires),
            }
            for key, lease_id, owner, generation, expires in rows
        ]
    }


@router.post("/shared/exec")
def shared_exec(req: SharedExecRequest) -> JSONResponse:
    actor = _actor(req.actor)
    if not req.command.strip():
        raise HTTPException(status_code=400, detail="command が空")
    cwd = _cwd(req.cwd)
    denied, expires_at = _active_lease(req.lease_id, actor)
    if denied:
        return JSONResponse({"status": "error", "message": denied}, status_code=403)
    err = _ensure_shared()
    if err:
        return JSONResponse(sm._failure(err))
    try:
        uid = _uid(actor)
    except RuntimeError as exc:
        return JSONResponse(sm._failure(str(exc)), status_code=500)
    name = _container()
    err = _prepare_actor(name, actor, uid)
    if err:
        return JSONResponse(sm._failure(err))
    # 外側の subprocess timeout だけだとコンテナ内のプロセスが残る（/exec と同じ）。
    # さらに lease の残り時間で切る: 失効後に走り続けると次の取得者と交錯する。
    limit = min(sm._exec_timeout(req.timeout_seconds, sm._idle_minutes()), max(1.0, expires_at - time.time()))
    proc, derr = sm._call(
        "exec",
        "--user",
        f"{uid}:{_gid()}",
        "-w",
        cwd,
        name,
        "timeout",
        "-k",
        "5",
        str(max(1, int(limit))),
        "sh",
        "-c",
        f'umask {SHARED_UMASK:03o}; exec bash -lc "$0"',
        req.command,
        timeout=limit + 10.0,
    )
    if proc is None:
        return JSONResponse(sm._failure(derr or "docker exec failed"))
    stdout_tail, out_cut = sm._tail(proc.stdout, sm.TAIL_LINES)
    stderr_tail, err_cut = sm._tail(proc.stderr, sm.TAIL_LINES)
    return JSONResponse(
        {
            "status": "ok" if proc.returncode == 0 else "error",
            "exit_code": proc.returncode,
            "stdout_tail": stdout_tail,
            "stderr_tail": stderr_tail,
            "truncated": out_cut or err_cut,
        }
    )


@router.post("/shared/run")
def shared_run(req: SharedRunRequest) -> JSONResponse:
    actor = _actor(req.actor)
    if not req.command.strip():
        raise HTTPException(status_code=400, detail="command が空")
    cwd = _cwd(req.cwd)
    denied, _expires_at = _active_lease(req.lease_id, actor)
    if denied:
        return JSONResponse({"status": "error", "message": denied}, status_code=403)
    err = _ensure_shared()
    if err:
        return JSONResponse({"status": "error", "message": err})
    try:
        uid = _uid(actor)
    except RuntimeError as exc:
        return JSONResponse({"status": "error", "message": str(exc)})
    name = _container()
    err = _prepare_actor(name, actor, uid)
    if err:
        return JSONResponse({"status": "error", "message": err})
    pgid_path = f"{LEASE_DIR}/{req.lease_id}.pgid"
    # setsid 直後の $$ が pgid。失効時にこのグループごと落とす。command は
    # シェルに埋めず $0 で渡す（引用事故を作らない）。
    script = f'echo $$ > {pgid_path}; umask {SHARED_UMASK:03o}; exec bash -lc "$0"'
    ran, derr = sm._call(
        "exec",
        "-d",
        "--user",
        f"{uid}:{_gid()}",
        "-w",
        cwd,
        name,
        "setsid",
        "sh",
        "-c",
        script,
        req.command,
        timeout=30.0,
    )
    if ran is None:
        return JSONResponse({"status": "error", "message": derr or "docker exec failed"})
    if ran.returncode != 0:
        return JSONResponse({"status": "error", "message": ran.stderr.strip() or "docker exec failed"})
    pgid = _wait_pgid(name, pgid_path)
    if pgid is None:
        return JSONResponse({"status": "error", "message": f"pgid を書けなかった（{pgid_path}）"})
    with _db() as conn:
        # _wait_pgid の間に失効している可能性がある。expired 行に pgid を載せると
        # _expire_due は pgid IS NOT NULL の active 行しか殺さないので、二度と落ちない。
        updated = conn.execute(
            "UPDATE resource_leases SET pgid = ? WHERE lease_id = ? AND status = 'active'", (pgid, req.lease_id)
        )
    if updated.rowcount == 0:
        _kill_group(name, pgid)
        return JSONResponse({"status": "error", "message": "起動前に lease が失効した（プロセスグループは停止した）"})
    return JSONResponse({"status": "ok", "pgid": pgid})


@router.get("/shared/status")
def shared_status() -> Any:
    name = _container()
    fmt = '{{.State.Running}} {{index .Config.Labels "com.nous.shared"}}'
    state, err = sm._call("inspect", "--format", fmt, name, timeout=15.0)
    running = False
    detail: str | None = None
    if state is None:
        detail = err
    elif state.returncode == 0:
        head, _, label = state.stdout.strip().partition(" ")
        running = head == "true" and label.strip() == "1"
        if label.strip() != "1":
            detail = f"{name} は nous の共有 sandbox ではない（com.nous.shared ラベルが無い）"
    elif not sm._missing(state.stderr):
        detail = state.stderr.strip()
    root = _layout_root()
    try:
        actors = _load_actors()
    except RuntimeError as exc:
        return JSONResponse(sm._failure(str(exc)), status_code=500)
    body: dict[str, Any] = {
        "container": name,
        "running": running,
        "gid": _gid(),
        "group": GROUP_NAME,
        "actors": actors,
        "layout": {rel: (root / rel).is_dir() for rel, _mode in _LAYOUT},
    }
    if detail:
        body["message"] = detail
    return body


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat()


def register_routes(app: FastAPI) -> None:
    app.include_router(router)


# 本モジュールは manager の helpers（_call / _docker / _data_root ...）を使い、manager は
# 本モジュールを末尾で import してルートを登録する。循環はこの末尾 import で断つ。
from nous.services import sandbox_manager as sm  # noqa: E402
