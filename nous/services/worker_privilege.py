"""開発ワーカーの権限降下（G7 / S6-5、カード #196）。

## なぜ要るか

S6-4 のワーカーは **nous コンテナの中で root として** `pi` を走らせていた。
`pi` にはコマンドを打つ道具（bash）があるので、これは「ワーカーが正本
`projects` と `.git` へ書けない」を**権限では満たしていない**という意味になる。
実測（2026-12-02、テストスタック nous-s6test-v2）:

- root のまま: `echo x >> /data/shared/workspace/projects/demo/.git/COMMIT_EDITMSG` → **rc=0**
- uid 20000（actor）: 同じ操作が **Permission denied**

共有 sandbox の 2750 / setgid / setgid 済み shared 領域は既に正しく、
**降下させる層だけが無かった**。

## 何をするか

`pi` の起動を `setpriv --reuid=<actor uid> --regid=<agents gid> --clear-groups` で包む。
これだけ。プロセスが actor の uid で走るので、正本への書き込みは chmod が拒否する
（実測: 降下した pi に「正本へ書け」と命じると Permission denied で終わる）。

## 鍵の扱い（降下で一番危ないところ）

`pi` は `HOME/.pi/agent`（または `PI_CODING_AGENT_DIR`）に `auth.json` を要求する。
root の `auth.json` は 0600 なので actor からは読めない。読ませるには actor が読める
場所へ複製する必要があり、**降下した `pi` はモデルに bash を打たせる相手**なので、
鍵はそのプロセスにとって「モデルの出力で読める」位置に置いたことになる。

承知の上でこう置く。理由は、鍵を渡さないと `pi` が1ターンも回らず
（実測: `No API key found for the selected model`）、**降下したままワーカーを動かす道が
無い**ため。「鍵を渡さずにモデルへ届く経路」は未解決で、これは妥協点——降下はするが、
鍵は actor の HOME に閉じる（他 actor からは 0600 + 別 uid で読めない）。

``NOUS_WORKER_DROP_USER=0`` で従来通り root（鍵の複製も作らない）。
"""

from __future__ import annotations

import contextlib
import os
import pwd
import shutil
from pathlib import Path

from nous.infrastructure.logging.structured import get_logger

logger = get_logger(__name__)

#: actor に渡す pi の設定ファイル。auth.json だけが秘密。
_SEEDED_FILES = ("auth.json", "models.json", "settings.json")


def drop_enabled() -> bool:
    """降下するか。既定は有効。``NOUS_WORKER_DROP_USER=0`` で従来通り root。"""
    return (os.environ.get("NOUS_WORKER_DROP_USER") or "1").strip().lower() not in {"0", "false", "no", "off"}


def _shared_root() -> Path:
    return Path(os.environ.get("NOUS_SHARED_ROOT") or "/data/shared")


def _gid() -> int:
    try:
        return int(os.environ.get("SANDBOX_SHARED_GID") or 2000)
    except ValueError:
        return 2000


def _source_agent_dir() -> Path:
    """root の正本 agentDir（鍵の出所）。"""
    return Path(os.environ.get("NOUS_PI_AGENT_DIR") or "/data/pi/agent")


def actor_agent_dir(actor: str) -> Path:
    """actor 用の pi 設定ディレクトリ。HOME と別に置く（HOME はセッション用）。"""
    return _shared_root().parent / "worker-agents" / actor


def prepare_actor_dir(actor: str, uid: int) -> tuple[str, str] | None:
    """actor の HOME と agentDir を用意し ``(home, agent_dir)`` を返す。失敗は None。

    ``pi`` は HOME 配下にセッションを書き、agentDir から鍵と設定を読む。
    両方を actor 所有にしないと起動直後に落ちる（実測: HOME が root 所有だと
    ``EACCES: mkdir .../sessions`` で即死）。
    """
    home = _shared_root().parent / "worker-homes" / actor
    agent = actor_agent_dir(actor)
    try:
        for path in (home / ".pi" / "agent", agent):
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        logger.warning("worker dir create failed actor=%s: %s", actor, exc)
        return None
    for root in (home / ".pi" / "agent", home / ".pi", home, agent):
        with contextlib.suppress(OSError):
            os.chown(root, uid, _gid())
        with contextlib.suppress(OSError):
            os.chmod(root, 0o700)
    if not _seed_settings(agent, uid):
        return None
    return str(home), str(agent)


def _seed_settings(agent_dir: Path, uid: int) -> bool:
    """root の設定を actor の agentDir へ複製する。内容が同じなら触らない。

    毎回上書きすると、鍵のローテーションには追随できるが、走っているターンの
    途中で置き換わる。``os.replace`` で原子的に差し替える（壊れた JSON を読ませない）。
    """
    src = _source_agent_dir()
    for name in _SEEDED_FILES:
        source = src / name
        if not source.is_file():
            continue
        target = agent_dir / name
        try:
            data = source.read_bytes()
        except OSError as exc:
            logger.warning("worker settings read failed name=%s: %s", name, exc)
            return False
        try:
            if target.is_file() and target.read_bytes() == data:
                continue
        except OSError:
            pass
        tmp = target.with_name(f".{name}.tmp")
        try:
            tmp.write_bytes(data)
            # chown は root のときだけ効く。非 root（テスト・開発機）では既に自分所有なので
            # 失敗を許す。ここで諦めると chmod まで巻き添えになり、鍵が 0644 で残る。
            with contextlib.suppress(OSError):
                os.chown(tmp, uid, _gid())
            # auth.json だけ 0600。models/settings は actor が読めればよい。
            os.chmod(tmp, 0o600 if name == "auth.json" else 0o644)
            os.replace(tmp, target)
        except OSError as exc:
            logger.warning("worker settings write failed name=%s: %s", name, exc)
            return False
    return True


def wrap_argv(uid: int, argv: tuple[str, ...]) -> tuple[str, ...]:
    """``pi`` の起動 argv を降下で包む。包まない設定なら元のまま返す。

    ``setpriv`` を先頭に置くだけで、後ろの引数は一切変えない（包み漏れを作らない）。
    """
    if not drop_enabled():
        return argv
    with contextlib.suppress(KeyError):
        # passwd に居ない uid でも setpriv は --reuid を受け付ける。
        pwd.getpwuid(uid)
    return ("setpriv", f"--reuid={uid}", f"--regid={_gid()}", "--clear-groups", *argv)


def actor_uid(actor: str) -> int | None:
    """actor の uid。台帳に無ければ採番する（共有 sandbox と同じ採番を使う）。"""
    try:
        from nous.services import shared_sandbox as ss

        return ss._uid(actor)
    except Exception:
        logger.warning("actor uid unavailable: %s", actor, exc_info=True)
        return None


def cleanup_actor_dir(actor: str) -> None:
    """actor の作業ディレクトリを消す（鍵の複製を残さない）。

    鍵を actor の HOME に置く以上、使い終わったら消すのが筋。ワーカーの実行は
    直列（worker:dev の lease が同時1）なので、消しても次のターンで作り直せる。
    """
    for base in (_shared_root().parent / "worker-homes", _shared_root().parent / "worker-agents"):
        path = base / actor
        if not path.exists():
            continue
        try:
            shutil.rmtree(path)
        except OSError:
            logger.warning("worker dir cleanup failed: %s", path, exc_info=True)
