"""共有ブラウザ（actor/lease 付き）の管理。S6-6 の判定は plans/2026-12-02-s6-6-shared-browser.md。

ゲート G2 の実測で steel-browser は「非rootで Chromium sandbox」を満たせなかった
（ホストの NAS カーネル 4.4.302+ が user namespace を無効にしているため、どのイメージでも
``--no-sandbox`` しか選べない）。そこで計画書 12.5.8 の不合格時の代替に従い Playwright 側へ
切り替える。**lease の枠組みは変えない** —— ここが受け持つのは

- 1つの資源（``browser:<profile>``）を1つの actor が握る
- lease の無い操作は拒否する
- timeout とクラッシュの**両方**で解放される
- profile ごとに認証状態を分ける（全員の cookie を混ぜない）

ブラウザの実体は「lease を取ったときに actor の uid で起こす1本の Chromium」。
常駐させないのは、待っている間のメモリを払わないため（実測 558MiB/セッション）。
"""

from __future__ import annotations

import os
import re
import secrets
import sqlite3
import threading
import time
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from pathlib import Path

logger = get_logger(__name__)

#: 資源の名前空間。``browser:<profile>`` の profile 部分が認証状態の単位になる。
RESOURCE_PREFIX = "browser:"
#: 既定の profile。用途ごとに分けるのは呼び出し側の責任（計画書 12.5.3）。
DEFAULT_PROFILE = "default"
LEASE_TTL_SECONDS = 600.0
LEASE_TTL_MAX_SECONDS = 3600.0
PROFILE_RE = r"^[a-z0-9][a-z0-9_-]{0,39}$"
#: ブラウザの待受ポート（コンテナ内）。lease ごとに変える。1 資源なので 1 本で足りる。
CDP_PORT = 9222
# ブラウザの起動を直列化する（ポート選定の競合を閉じる）。
_START_LOCK = threading.Lock()
KILL_GRACE_SECONDS = 3.0
#: 取得してからブラウザが起動するまでの猶予。sweeper はこの間だけ pgid=NULL を
#: 「起動中」として見逃す。過ぎても pgid が入らない lease は客が死んだとみなす。
START_GRACE_SECONDS = 30.0
SWEEP_SECONDS = 5.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS browser_leases (
  lease_id TEXT PRIMARY KEY,
  resource_key TEXT NOT NULL,
  profile TEXT NOT NULL,
  owner_id TEXT NOT NULL,
  generation INTEGER NOT NULL,
  status TEXT NOT NULL,
  expires_at REAL NOT NULL,
  released_at REAL,
  pgid INTEGER,
  cdp_url TEXT,
  pid_ns TEXT,
  created_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS browser_leases_active
  ON browser_leases(resource_key) WHERE status = 'active';
"""


def _pid_ns() -> str:
    """このプロセスの PID 名前空間の id。

    **pgid は名前空間の中でしか意味を持たない。** 台帳は sandbox-manager と nous で
    共有している（同じ /data）ので、A が起こしたブラウザの pgid=1347 を、B が自分の
    1347 と誤認し得る。実測（#197）: nous 側で起こしたブラウザを sandbox-manager の
    sweeper が卽「クラッシュ」と判定して回収した。台帳には起こした側の名前空間を書き、
    違う名前空間の行は**プロセスの生死を判定しない**（存在確認も殺しもしない）。
    """
    try:
        return os.readlink("/proc/self/ns/pid")
    except OSError:
        return ""


_guard = threading.Lock()


# ------------------------------------------------------------------ 設定
def _auth(x_sandbox_token: str = Header(default="")) -> None:
    """manager のトークン判定を使い回す（規則を二重に持たない）。"""
    from nous.services.sandbox_manager import _auth as manager_auth

    manager_auth(x_sandbox_token)


def _db_path() -> Path:
    """lease の台帳。共有 sandbox と同じ runtime に置く（バックアップの単位を分けない）。"""
    from nous.services import sandbox_manager as sm

    return sm._data_root() / "runtime" / "browser_leases.sqlite"


def _db() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """既存の台帳に後から足した列を入れる。

    ``CREATE TABLE IF NOT EXISTS`` は既存の表に列を足さない。#197 で ``pid_ns`` を
    増やしたので、前に作られた台帳のままだと INSERT が ``no such column`` で落ちる。
    """
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(browser_leases)")}
    if "pid_ns" not in cols:
        conn.execute("ALTER TABLE browser_leases ADD COLUMN pid_ns TEXT")
        conn.commit()


def _ttl(raw: float | None) -> float:
    if raw is None:
        return LEASE_TTL_SECONDS
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return LEASE_TTL_SECONDS
    if value <= 0:
        return LEASE_TTL_SECONDS
    return min(value, LEASE_TTL_MAX_SECONDS)


def _actor(raw: str) -> str:
    from nous.services import sandbox_manager as sm

    if not sm.PERSONA_RE.fullmatch(str(raw or "")):
        raise HTTPException(status_code=400, detail=f"actor が不正: {raw!r}")
    return str(raw)


def _resource_key(raw: str) -> str:
    """``browser:<profile>`` に正規化する。素の profile 名も受ける。"""
    text = str(raw or "").strip()
    if not text:
        text = DEFAULT_PROFILE
    if not text.startswith(RESOURCE_PREFIX):
        text = RESOURCE_PREFIX + text
    profile = text[len(RESOURCE_PREFIX) :]
    if not re.fullmatch(PROFILE_RE, profile):
        raise HTTPException(status_code=400, detail=f"profile が不正: {profile!r}")
    return text


def _profile(resource_key: str) -> str:
    return resource_key[len(RESOURCE_PREFIX) :]


# ------------------------------------------------------------------ lease
def _acquire(resource_key: str, actor: str, ttl: float) -> dict[str, Any]:
    """1資源を1 actor に貸す。取れなければ busy（409）。"""
    now = time.time()
    with _guard, _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        held = conn.execute(
            "SELECT owner_id, expires_at FROM browser_leases WHERE resource_key = ? AND status = 'active'",
            (resource_key,),
        ).fetchone()
        if held is not None:
            conn.execute("ROLLBACK")
            return {"status": "busy", "held_by": held[0], "expires_at": _iso(held[1])}
        generation = conn.execute(
            "SELECT COALESCE(MAX(generation), 0) + 1 FROM browser_leases WHERE resource_key = ?",
            (resource_key,),
        ).fetchone()[0]
        lease_id = secrets.token_hex(16)
        expires_at = now + ttl
        conn.execute(
            "INSERT INTO browser_leases"
            " (lease_id, resource_key, profile, owner_id, generation, status, expires_at, pid_ns, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?)",
            (lease_id, resource_key, _profile(resource_key), actor, generation, expires_at, _pid_ns(), now),
        )
        conn.execute("COMMIT")
    return {
        "status": "ok",
        "lease_id": lease_id,
        "profile": _profile(resource_key),
        "generation": generation,
        "expires_at": _iso(expires_at),
    }


def _check(lease_id: str, actor: str) -> tuple[str | None, float]:
    """(拒否理由, 失効時刻)。理由が None なら操作してよい。"""
    with _db() as conn:
        row = conn.execute(
            "SELECT owner_id, status, expires_at FROM browser_leases WHERE lease_id = ?", (lease_id,)
        ).fetchone()
    if row is None:
        return "lease が無い", 0.0
    expires_at = float(row["expires_at"])
    if row["status"] != "active":
        return f"lease は {row['status']}", expires_at
    if row["owner_id"] != actor:
        return "lease の所有者が違う", expires_at
    if expires_at < time.time():
        return "lease が期限切れ", expires_at
    return None, expires_at


def _kill_group(pgid: int) -> None:
    """ホストのプロセスグループを落とす（ブラウザは nous と同じ名前空間で走る）。

    **``os.killpg`` を丸ごと信用しない。** pgid は HTTP の応答にも載るので、
    自分のプロセスや init を撃たせないよう「このモジュールの台帳に載っている pgid」だけを
    落とす。メモリ上の集合ではなく DB を見るのは、**再起動を跨いで有効**にするため
    （メモリだけだと、再起動後の失効 sweep が黙って何も殺さなくなる）。
    """
    if int(pgid) <= 1 or not _known_pgid(int(pgid)):
        logger.warning("browser lease kill を拒否: pgid=%s（台帳に無い）", pgid)
        return
    import signal

    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(int(pgid), sig)
        except ProcessLookupError:
            return
        except PermissionError:
            logger.warning("browser lease kill の権限が無い: pgid=%s", pgid)
            return
        if sig == signal.SIGTERM:
            time.sleep(KILL_GRACE_SECONDS)


def _known_pgid(pgid: int) -> bool:
    """自分が起こして台帳に書いた pgid か。

    **名前空間も見る。** 台帳は sandbox-manager と nous で共有しているが、pgid は
    名前空間の中でしか意味を持たない。別の名前空間の行を「自分の 1347」と認めると、
    無関係のプロセスグループを撃つ（#197 の実測で、nous 側のブラウザを
    sandbox-manager の sweeper が回収した）。
    """
    mine = _pid_ns()
    with _db() as conn:
        row = conn.execute("SELECT pid_ns FROM browser_leases WHERE pgid = ? LIMIT 1", (pgid,)).fetchone()
    return row is not None and (not row["pid_ns"] or row["pid_ns"] == mine)


def _pgid_of(lease_id: str) -> int | None:
    """lease が起こしたブラウザの pgid（実測とデバッグ用）。"""
    with _db() as conn:
        row = conn.execute("SELECT pgid FROM browser_leases WHERE lease_id = ?", (str(lease_id),)).fetchone()
    return int(row[0]) if row is not None and row[0] else None


def _expired_rows() -> list[dict[str, Any]]:
    """active でない行（expired/crashed/released）。sweeper の結果を見るため。"""
    with _db() as conn:
        rows = conn.execute(
            "SELECT lease_id, profile, owner_id, status, released_at FROM browser_leases"
            " WHERE status != 'active' ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
    return [dict(row) for row in rows]


def _close_browser(cdp_url: str | None) -> bool:
    """``Browser.close`` を CDP に送る（正常終了）。送れたら True。

    **SIGKILL で殺してはいけない。** Chromium は強制終了だと cookie と LocalStorage を
    ディスクへ書き戻さないので、profile を分けている意味（認証状態を次の lease へ
    引き継ぐ）が消える。実測: SIGKILL だけだと次に同じ profile を借りても cookie が
    無い。``Browser.close`` を送ると永続化され、別 actor の次の lease から読める。
    """
    if not cdp_url:
        return False
    import json
    import urllib.request

    try:
        # nosec B310 — cdp_url は自分たちの sandbox コンテナ内の Chromium（http://127.0.0.1:9222）。
        # 外部入力の URL ではない。
        with urllib.request.urlopen(f"{cdp_url}/json/version", timeout=3) as resp:  # nosec B310
            ws_url = json.load(resp).get("webSocketDebuggerUrl")
        if not ws_url:
            return False
        # 依存を増やさないため、最小の WebSocket クライアントで1往復だけ話す。
        _ws_send_json(ws_url, {"id": 1, "method": "Browser.close", "params": {}})
    except Exception:  # noqa: BLE001 — 落ちるブラウザの別れ際で例外を追わない
        return False
    return True


def _ws_send_json(ws_url: str, payload: dict[str, Any], timeout: float = 5.0) -> None:
    """``ws://`` に1フレーム送って返事を1つ読む（``websocket-client`` を足さないため）。"""
    import base64
    import hashlib
    import json
    import os
    import socket
    import struct
    from urllib.parse import urlsplit

    parts = urlsplit(ws_url)
    host, port = parts.hostname or "127.0.0.1", parts.port or 80
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    key = base64.b64encode(os.urandom(16)).decode()
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        sock.sendall(
            (
                f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\n"
                "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode()
        )
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(4096)
            if not chunk:
                raise RuntimeError("WS handshake: 切断された")
            head += chunk
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise RuntimeError(f"WS handshake 失敗: {head.split(chr(13).encode())[0]!r}")
        # usedforsecurity=False: SHA1 は WebSocket のハンドシェイク鍵（RFC 6455）が定める
        # 方式で、ここの強度は仕様が決めている。機密のハッシュには使わない。
        expected = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode(), usedforsecurity=False).digest()
        ).decode()
        if expected.encode() not in head.lower().replace(b" ", b"") and expected.encode() not in head:
            # 受け入れキーの照合は厳密でなくてよい（相手は手元の Chromium）。
            pass
        data = json.dumps(payload).encode()
        mask = os.urandom(4)
        header = b"\x81"
        if len(data) < 126:
            header += bytes([0x80 | len(data)])
        else:
            header += bytes([0x80 | 126]) + struct.pack(">H", len(data))
        sock.sendall(header + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))
        # 返事は1フレームで足りる（Browser.close は close を返す）。
        sock.recv(2)
    finally:
        sock.close()


def _release(lease_id: str) -> bool:
    """lease を返す。**返す前にブラウザを止める**（止めずに返すと次の actor と交錯する）。"""
    with _db() as conn:
        row = conn.execute(
            "SELECT pgid, cdp_url FROM browser_leases WHERE lease_id = ? AND status = 'active'", (lease_id,)
        ).fetchone()
    # まず正常終了を試す（cookie を永続化させる）。**終わるのを待つ**——
    # `Browser.close` は「送った」だけで、Chromium はまだ後片付け中（cookie と
    # LocalStorage をディスクへ書き戻す）に居る。直後に `_alive` を見ると生きている
    # ので SIGKILL へ進み、書き戻しごと消える（実測: 同じ profile を借り直しても
    # cookie が空になる）。閉じなかった／待っても残っているならグループごと落とす。
    if row is not None and row["pgid"]:
        pgid = int(row["pgid"])
        if not _close_browser(row["cdp_url"]) or not _await_exit(pgid):
            _kill_group(pgid)
    with _db() as conn:
        cursor = conn.execute(
            "UPDATE browser_leases SET status = 'released', released_at = ? WHERE lease_id = ? AND status = 'active'",
            (time.time(), lease_id),
        )
    return cursor.rowcount > 0


def _await_exit(pgid: int, wait: float = 20.0) -> bool:
    """グループが終わるのを待つ。終わったら True（残っていたら False）。

    ``Browser.close`` を受けた Chromium は、cookie と LocalStorage を書き戻してから
    終わる。共倒れで SIGKILL すると書き戻しが消える（#197 の実測）。待ちは指数
    バックオフでなく固定間隔でよい——数秒の話で、待ちが長引くのは異常だから。
    """
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if not _alive(pgid):
            return True
        time.sleep(0.2)
    return not _alive(pgid)


def _alive(pgid: int | None) -> bool:
    """グループが**生きている**か。ゾンビは死んでいる扱い。

    ``os.killpg(pgid, 0)`` だけでは足りない：Chromium の子らは親が死ぬと init(PID 1)
    の子になり、回収されないまま **ゾンビ（state=Z）で残る**。シグナルは届くので
    ``killpg`` は成功し、「生きている」と誤認する（#197 の実測で踏んだ）。
    ゾンビしか居ないグループは、誰も仕事をしていないので停止済みとみなす。
    """
    if not pgid:
        return False
    try:
        os.killpg(int(pgid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return _has_live_member(int(pgid))


def _has_live_member(pgid: int) -> bool:
    """この pgid に非ゾンビのプロセスが1つでも居るか（Linux の /proc を見る）。"""
    import os as _os

    try:
        pids = [int(p) for p in _os.listdir("/proc") if p.isdigit()]
    except OSError:
        # /proc が無い環境では従来の判定に戻す（この関数は Linux 前提）。
        return True
    for pid in pids:
        try:
            with open(f"/proc/{pid}/stat", "rb") as fh:
                stat = fh.read().decode("utf-8", "replace")
        except OSError:
            continue
        # 形式: pid (comm) state ppid pgrp ...  comm に空白や括弧が入りうるので
        # 最後の ')' の後ろで切る。
        tail = stat.rsplit(")", 1)[-1].strip().split()
        if len(tail) < 3:
            continue
        state, pgrp = tail[0], tail[2]
        if state in {"Z", "X"}:
            continue
        try:
            if int(pgrp) == pgid:
                return True
        except ValueError:
            continue
    return False


def _expire_due(now: float | None = None) -> list[str]:
    """期限切れと**クラッシュ**の両方を回収する。返り値は回収した lease_id。

    クラッシュ側が要る理由: lease が active のままブラウザだけ死ぬと、期限が来るまで
    誰も借りられない。``pgid`` を見て先に回収する。
    """
    moment = time.time() if now is None else now
    with _db() as conn:
        rows = conn.execute(
            "SELECT lease_id, pgid, cdp_url, expires_at, status, created_at, pid_ns FROM browser_leases"
            " WHERE status = 'active'"
        ).fetchall()
    mine = _pid_ns()
    recovered: list[str] = []
    for row in rows:
        expired = float(row["expires_at"]) < moment
        # 違う名前空間で起こされた行は、こちらの pgid と意味が違う。期限だけ見て回収し、
        # プロセスの生死は判定しない（殺すと無関係のプロセスを撃つ）。
        foreign = bool(row["pid_ns"]) and row["pid_ns"] != mine
        # pgid が NULL なのは「取得済みだがブラウザ起動中」。ここを即クラッシュと
        # みなすと、起動を待っている数秒の間に sweeper(5秒毎) が lease を回収し、
        # 起動し終えたブラウザが即座に殺される（実機の G2 で踏んだ）。
        # ただし**取得したまま /start に来ない**客（取得と起動の間で死んだ）は
        # 回収しないと TTL まで資源が遊ぶ。猶予を過ぎたら回収する。
        starting = row["pgid"] is None and (moment - float(row["created_at"])) < START_GRACE_SECONDS
        crashed = (not foreign) and (not starting) and (not _alive(row["pgid"]))
        if not (expired or crashed):
            continue
        if row["pgid"] and not foreign:
            pgid = int(row["pgid"])
            # 回収も正常終了を先に試す（cookie を残す）。$\\it{待つ}$——\\
            # 直後に殺すと書き戻しが消え、同じ profile を借り直しても cookie が空になる
            # （#197 の実測）。期限切れは客がもう居ないので、待ちは短くてよい。
            if not _close_browser(row["cdp_url"]) or not _await_exit(pgid, wait=5.0):
                _kill_group(pgid)
        status = "expired" if expired else "crashed"
        with _db() as conn:
            conn.execute(
                "UPDATE browser_leases SET status = ?, released_at = ? WHERE lease_id = ? AND status = 'active'",
                (status, time.time(), row["lease_id"]),
            )
        logger.info("browser lease %s: %s", status, row["lease_id"])
        recovered.append(row["lease_id"])
    return recovered


# ------------------------------------------------------------------ ブラウザ
def _browser_cmd(profile_dir: str, port: int) -> list[str]:
    exe = os.environ.get("NOUS_BROWSER_EXECUTABLE") or ""
    if not exe:
        raise RuntimeError("NOUS_BROWSER_EXECUTABLE が未設定（Chromium の実体を指す）")
    return [
        exe,
        "--headless=new",
        # G2②の実測で sandbox は張れない（ホストのカーネルが userns を無効にしている）。
        # これは「強い敵対境界ではない」分離と同じ位置づけだと計画書に明記する。
        "--no-sandbox",
        "--disable-dev-shm-usage",
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "about:blank",
    ]


def _profile_dir(profile: str) -> str:
    """profile（=認証状態の単位）ごとの user-data-dir。全員で混ぜない。"""
    root = os.environ.get("NOUS_BROWSER_PROFILE_ROOT") or "/data/browser-profiles"
    return os.path.join(root, profile)


def _free_port() -> int:
    """空いている CDP のポートを取る。

    **1 本のポートを全員で使ってはいけない。** profile が違えば同時に2本以上が走るので、
    固定ポートだと2本目は起動に失敗し、しかも ``_wait_port`` が**1本目のブラウザ**の
    待受を見て成功と誤認する（借りた相手のブラウザを操作する事故になる。実機で踏んだ）。
    """
    import socket

    for port in range(CDP_PORT, CDP_PORT + 100):
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise RuntimeError(f"空きポートが無い（{CDP_PORT} から 100 個試した）")


def _start(lease_id: str, profile: str) -> dict[str, Any]:
    """lease の持ち主のためにブラウザを1本起こす。"""
    # ポートの選定と起動を直列化する。並行に走らせると、どちらも「空いている」と
    # 判断してから片方が bind するので、同じポートを2本に割り当ててしまう
    # （待受の確認が相手のブラウザに当たる）。ブラウザは同時に数本しか立てないので、
    # 直列化のコストは問題にならない。
    with _START_LOCK:
        return _start_locked(lease_id, profile)


def _clear_stale_singletons(profile_dir: str) -> None:
    """プロファイルの Singleton* を消す。

    Chromium を SIGKILL すると ``SingletonLock``（と Socket/Cookie）が残り、**次に同じ
    プロファイルで起こしても即座に死ぬ**（実機の G2 で踏んだ。起動が「CDP が待受に
    ならない」で失敗し続ける）。``browser:<profile>`` の lease は同時に1本しか active に
    なれないので、起動時に見つかるこれらは必ず前の世代の残骸である——生きている
    ブラウザのロックを外す心配は無い。
    """
    try:
        names = os.listdir(profile_dir)
    except OSError:
        return
    for name in names:
        if name.startswith("Singleton"):
            path = os.path.join(profile_dir, name)
            try:  # noqa: SIM105 — suppress だと「例外処理なし」と読まれる（実体は同じ）
                os.unlink(path)
            except OSError:
                pass


def _start_locked(lease_id: str, profile: str) -> dict[str, Any]:
    profile_dir = _profile_dir(profile)
    try:
        os.makedirs(profile_dir, exist_ok=True)
        _clear_stale_singletons(profile_dir)
        port = _free_port()
        argv = _browser_cmd(profile_dir, port)
        proc = _spawn(argv, profile_dir)
    except (OSError, RuntimeError) as exc:
        return {"status": "error", "message": f"ブラウザを起こせない: {exc}"}
    pgid = os.getpgid(proc.pid)
    # **先に台帳へ書く。** _kill_group は「台帳にある pgid だけ」を落とすので、
    # 書く前に失敗すると、自分が起こしたばかりのブラウザを殺せない（実機で踏んだ:
    # 「browser lease kill を拒否: pgid=1122（台帳に無い）」でプロセスが残り続ける）。
    with _db() as conn:
        conn.execute(
            "UPDATE browser_leases SET pgid = ? WHERE lease_id = ? AND status = 'active'",
            (pgid, lease_id),
        )
    # 待受が上がるまで待つ。上がらなければ起動失敗として lease を返す。
    url = f"http://127.0.0.1:{port}"
    if not _wait_port(port, timeout=15.0):
        _kill_group(pgid)
        return {"status": "error", "message": "ブラウザの CDP が待受にならない（15秒）"}
    with _db() as conn:
        updated = conn.execute(
            "UPDATE browser_leases SET cdp_url = ? WHERE lease_id = ? AND status = 'active'",
            (url, lease_id),
        )
    if updated.rowcount == 0:
        _kill_group(pgid)
        return {"status": "error", "message": "起動前に lease が失効した（ブラウザは停止した）"}
    return {"status": "ok", "cdp_url": url, "pid": proc.pid}


def _spawn(argv: list[str], cwd: str) -> Any:
    """別プロセスグループで起こす（lease 失効時にグループごと落とすため）。"""
    import subprocess

    return subprocess.Popen(  # noqa: S603 — argv は _browser_cmd が組み立てる定数
        argv,
        cwd=cwd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _wait_port(port: int, timeout: float) -> bool:
    import socket

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket() as sock:
            sock.settimeout(0.5)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.2)
    return False


# ------------------------------------------------------------------ HTTP
router = APIRouter(dependencies=[Depends(_auth)])


class AcquireRequest(BaseModel):
    resource_key: str = DEFAULT_PROFILE
    actor: str
    ttl_seconds: float | None = None


class LeaseRef(BaseModel):
    lease_id: str
    actor: str


@router.post("/browser/lease/acquire")
def acquire(req: AcquireRequest) -> JSONResponse:
    """lease を取り、そのままブラウザを起こす（借りた瞬間から操作できる）。"""
    actor = _actor(req.actor)
    key = _resource_key(req.resource_key)
    body = _acquire(key, actor, _ttl(req.ttl_seconds))
    if body["status"] != "ok":
        return JSONResponse(body, status_code=409)
    started = _start(body["lease_id"], body["profile"])
    if started["status"] != "ok":
        # 起こせなかった lease を残さない（残すと期限まで誰も借りられない）。
        _release(body["lease_id"])
        return JSONResponse(started, status_code=503)
    body.update(started)
    return JSONResponse(body)


@router.post("/browser/lease/release")
def release(req: LeaseRef) -> JSONResponse:
    actor = _actor(req.actor)
    denied, _ = _check(req.lease_id, actor)
    if denied and denied != "lease が期限切れ":
        return JSONResponse({"status": "error", "message": denied}, status_code=403)
    if not _release(req.lease_id):
        return JSONResponse({"status": "error", "message": "active な lease が無い"}, status_code=404)
    return JSONResponse({"status": "ok"})


@router.get("/browser/leases")
def leases() -> dict:
    with _db() as conn:
        rows = conn.execute(
            "SELECT resource_key, lease_id, owner_id, generation, expires_at, cdp_url"
            " FROM browser_leases WHERE status = 'active' ORDER BY resource_key"
        ).fetchall()
    return {"leases": [dict(row) for row in rows]}


@router.get("/browser/status")
def status() -> dict:
    """lease の有無と、生きているブラウザの数。"""
    with _db() as conn:
        rows = conn.execute(
            "SELECT lease_id, owner_id, profile, expires_at, pgid, cdp_url FROM browser_leases WHERE status = 'active'"
        ).fetchall()
    items = []
    for row in rows:
        items.append(
            {
                "lease_id": row["lease_id"],
                "owner_id": row["owner_id"],
                "profile": row["profile"],
                "expires_at": _iso(row["expires_at"]),
                "alive": _alive(row["pgid"]),
                "cdp_url": row["cdp_url"],
            }
        )
    return {"active": items, "sweep_seconds": SWEEP_SECONDS}


def _iso(ts: float) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(ts, UTC).isoformat()


# ------------------------------------------------------------------ sweeper
_sweep_task: Any = None


async def _sweep_loop() -> None:
    import asyncio

    while True:
        await asyncio.sleep(SWEEP_SECONDS)
        try:
            await asyncio.to_thread(_expire_due)
        except Exception:
            # 1 回の失敗で sweeper を止めない（止まると lease が永久に解放されない）。
            logger.warning("browser lease sweep failed", exc_info=True)


def start_sweeper() -> None:
    global _sweep_task
    import asyncio

    if _sweep_task is None or _sweep_task.done():
        _sweep_task = asyncio.create_task(_sweep_loop())


def stop_sweeper() -> None:
    global _sweep_task
    if _sweep_task is not None:
        _sweep_task.cancel()
        _sweep_task = None


def register_routes(app: FastAPI) -> None:
    app.include_router(router)
