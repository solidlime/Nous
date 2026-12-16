"""ペルソナ専用サンドボックスコンテナの管理サービス。

docker sock を持つのはこのプロセスのみ。nous 本体は HTTP でここに exec を依頼する。
コンテナ名は必ず ``<persona>-sandbox``（素の persona はホストの他コンテナと衝突する）。
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import secrets
import threading
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI, Header, HTTPException

from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

logger = get_logger(__name__)

TAIL_LINES = 120
IDLE_CHECK_SECONDS = 30.0
EXEC_TIMEOUT_SECONDS = 60.0
EXEC_TIMEOUT_MAX = 600.0
# manager 再起動後、既存コンテナを idle 判定に載せるまでの猶予。
# now で初期化すると再起動のたびに idle が丸ごと延びる。
RESTART_GRACE_SECONDS = 300.0
PERSONA_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")

# persona -> 最終利用 epoch 秒。idle 判定と /list の材料。
# shortcut: プロセス内メモリなので manager を複数レプリカにすると idle 判定が割れる。
#           1 レプリカ前提（compose も 1 サービス）。増やすなら外部ストアに置くこと。
_last_used: dict[str, float] = {}
# exec 実行中の persona と本数。idle 掃除が実行中のコンテナを止めないようにする。
_in_flight: dict[str, int] = {}
# persona -> idle 分（nous がペルソナ設定で上書きしたときだけ入る）
_idle_override: dict[str, float] = {}


TOKEN_HEADER = "X-Sandbox-Token"
# host / container: に繋ぐと nous の loopback や他コンテナへ抜けられる。
# 既定は none / bridge だけ。それ以外は SANDBOX_ALLOWED_NETWORKS に列挙する
# （カンマ区切り）。sandbox 間通信が要る環境だけ足す。
_FORBIDDEN_NETWORKS = frozenset({"host"})
_DEFAULT_NETWORKS = frozenset({"none", "bridge"})
_IMAGE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:@-]*")
# IANA ゾーン名（Asia/Tokyo, UTC, Etc/GMT-9 など）。bash スクリプトに埋め込む前に通す。
_TZ_RE = re.compile(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*")


def _env(name: str, default: str) -> str:
    return os.environ.get(name) or default


def _tz() -> str:
    """sandbox に渡す TZ。個別上書き（SANDBOX_TZ）→ Nous 設定の timezone。

    Nous 設定（``NOUS_TIMEZONE`` env / ``.env``、既定 Asia/Tokyo）がそのまま
    sandbox に引き継がれる。settings の import は _tz() 内 — 循環回避と、
    TZ が不要な経路（status / stop / exec）での起動コストのため。
    SANDBOX_TZ は bash スクリプトに埋め込む前ここで形状検証する（settings 側は
    available_timezones() 検証済み・SANDBOX_IMAGE は _IMAGE_RE 検証済みと対称に）。
    値は bash スクリプトに埋め込むので、生成元に関係なく**出口で**も同じ検証を通す
    — settings は RCM の setattr で field_validator を通らずに書き換わり得るため
    （manager プロセスに現状 RCM は無いが、_tz() は汎用なので defense in depth）。
    """
    zone = _env("SANDBOX_TZ", "")
    if zone and not _TZ_RE.fullmatch(zone):
        # 不正値を渡すと /etc/timezone 未書き込み＋glibc が TZ を捨てて UTC に
        # 落ちる — まさに潰したい「静かに壊れる」なので、警告して設定側に落とす。
        logger.warning("SANDBOX_TZ %r はゾーン名の形ではない。Nous 設定側を使う", zone)
        zone = ""
    if not zone:
        try:
            from nous.config.settings import get_settings

            zone = get_settings().timezone or "UTC"
        except Exception:  # 設定不備で /exec を 500 にしない — 文字列エラー契約を守る
            logger.warning("settings の読み込みに失敗。sandbox の TZ は UTC に落ちる", exc_info=True)
            zone = "UTC"
    if not isinstance(zone, str) or not _TZ_RE.fullmatch(zone):
        logger.warning("sandbox TZ %r は不正な形。UTC に落とす", zone)
        return "UTC"
    return zone


def _allowed_networks() -> frozenset[str]:
    extra = {n.strip() for n in _env("SANDBOX_ALLOWED_NETWORKS", "").split(",") if n.strip()}
    return _DEFAULT_NETWORKS | extra


def _auth(x_sandbox_token: str = Header(default="")) -> None:
    """共有トークンを照合する。未設定なら 503（無認証で動かさない）。"""
    expected = _env("NOUS_SANDBOX_MANAGER_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="NOUS_SANDBOX_MANAGER_TOKEN is not set")
    if not secrets.compare_digest(x_sandbox_token, expected):
        raise HTTPException(status_code=401, detail="sandbox token mismatch")


_in_flight_guard = threading.Lock()


def _enter(persona: str) -> None:
    # _enter_exclusive の排他判定と同じ dict を触るので、guard 内で加算する。
    with _in_flight_guard:
        _in_flight[persona] = _in_flight.get(persona, 0) + 1


def _leave(persona: str) -> None:
    with _in_flight_guard:
        left = _in_flight.get(persona, 0) - 1
        if left > 0:
            _in_flight[persona] = left
        else:
            _in_flight.pop(persona, None)


def _enter_exclusive(persona: str) -> bool:
    """in_flight が空でなければ False。空なら自分が 1 として入って True。"""
    with _in_flight_guard:
        if _in_flight.get(persona, 0) > 0:
            return False
        _in_flight[persona] = 1
        return True


def _data_root() -> Path:
    """manager コンテナ内から見た /data。ログと rmtree に使う。"""
    return Path(_env("NOUS_DATA_ROOT", "/data"))


_host_root: Path | None = None


def _host_data_root() -> Path | None:
    """bind mount の source をホスト絶対パスで返す。解決できなければ None。

    ``docker run -v`` の source はデーモン（ホスト）側で解決されるので、
    コンテナ内の ``/data`` をそのまま渡すとホストの ``/data`` を指してしまう。
    自分の ``/data`` の実際のマウント元を docker に聞いて使う。

    解決できないまま ``-v /data/...`` を渡すと、デーモンがホスト直下に
    ``/data/persona/<p>/workspace`` を作り、sandbox は空の workspace を見る。
    警告1行では気づけないので fail closed にし、呼び出し側がエラーを返す。
    """
    global _host_root
    if _host_root is not None:
        return _host_root
    from_env = None
    env = _env("SANDBOX_HOST_DATA_ROOT", "").strip()
    # 相対パスを -v に渡すと docker は名前付きボリュームとして扱うので、絶対だけ採用する。
    if env and os.path.isabs(env):
        from_env = Path(env)
    from_inspect = _inspect_data_mount()
    # named volume の Source は絶対パスでなくボリューム名。そのまま -v に渡すと
    # デーモンが別の named volume として扱い、空の workspace を作ってしまう。
    if from_inspect is not None and not from_inspect.is_absolute():
        from_inspect = None
    if from_env and from_inspect and from_env.resolve() != from_inspect.resolve():
        logger.error(
            "SANDBOX_HOST_DATA_ROOT (%s) と /data のマウント元 (%s) が違う。mount を作らない",
            from_env,
            from_inspect,
        )
        return None
    chosen = from_env or from_inspect
    if chosen is None:
        logger.error(
            "host data root が解決できない。bind mount を作らない"
            "（SANDBOX_HOST_DATA_ROOT に絶対パスを設定するか、/data をマウントしたコンテナで動かす）",
        )
        return None
    _host_root = chosen
    return chosen


def _inspect_data_mount() -> Path | None:
    """自分のコンテナの /data のマウント元を docker に聞く。"""
    name = os.environ.get("HOSTNAME", "")
    if not name:
        return None
    proc, _ = _call(
        "inspect",
        "--format",
        '{{.Id}} {{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}',
        name,
        timeout=15.0,
    )
    if proc is None or proc.returncode != 0:
        return None
    cid, _, source = proc.stdout.strip().partition(" ")
    # HOSTNAME が自分を指していない（ホスト直起動で同名コンテナがある等）なら採用しない。
    if not source or not cid.startswith(name):
        return None
    return Path(source)


# 旧 uid 運用（1026:100）のコンテナは root 前提の操作で書けない場所がある。
# 毎 exec ではなく、コンテナごとに 1 回だけ警告する。
_user_warned: set[str] = set()


def _persona(raw: str) -> str:
    if not PERSONA_RE.fullmatch(raw):
        raise HTTPException(status_code=400, detail=f"invalid persona: {raw!r}")
    return raw


def _failure(message: str) -> dict:
    return {
        "status": "error",
        "exit_code": None,
        "stdout_tail": "",
        "stderr_tail": message,
        "truncated": False,
        "log_path": None,
    }


def _container_id(name: str) -> tuple[str | None, str | None]:
    """既存コンテナの ID とラベルを inspect で確かめる。(ID, エラー)。両方 None は不在。"""
    fmt = '{{.Id}} {{index .Config.Labels "com.nous.sandbox"}}'
    state, err = _call("inspect", "--format", fmt, name, timeout=30.0)
    if state is None:
        return None, err or "docker inspect failed"
    if state.returncode != 0:
        if _missing(state.stderr):
            return None, None
        # sock の権限エラーなど。「無い」と決めつけると原因が隠れる。
        return None, f"docker inspect 失敗: {state.stderr.strip() or 'unknown error'}"
    cid, _, label = state.stdout.strip().partition(" ")
    if not cid:
        return None, f"{name} の ID が取れない"
    # 名前だけ一致する他人のコンテナを掴まない。
    if label.strip() != "1":
        return None, f"{name} は nous の sandbox ではない（com.nous.sandbox ラベルが無い）"
    return cid, None


def _image_repo(image: str) -> str:
    """tag と digest を剥がして repository 部だけ残す（port 付き registry 対応）。"""
    repo = image.split("@", 1)[0]
    head, sep, tail = repo.rpartition("/")
    # host:5000/foo の ``:`` を剥がすと repository でなくなるので、``/`` 以降だけ見る。
    return head + sep + tail.rsplit(":", 1)[0]


_ensure_locks: dict[str, threading.Lock] = {}
_ensure_locks_guard = threading.Lock()


def _ensure_lock(persona: str) -> threading.Lock:
    with _ensure_locks_guard:
        return _ensure_locks.setdefault(persona, threading.Lock())


def _ensure(
    persona: str,
    image: str | None = None,
    network: str | None = None,
    memory: str | None = None,
) -> str | None:
    """同じ persona の同時 ensure を直列化する（初回 run の名前衝突を防ぐ）。"""
    with _ensure_lock(persona):
        return _ensure_inner(persona, image=image, network=network, memory=memory)


def _ensure_inner(
    persona: str,
    image: str | None = None,
    network: str | None = None,
    memory: str | None = None,
) -> str | None:
    """コンテナを running にする。失敗理由を返す（成功なら None）。"""
    net = network or _env("SANDBOX_NETWORK", "bridge")
    if net in _FORBIDDEN_NETWORKS or net.startswith("container:"):
        return f"network {net!r} は使えない（host / container: は拒否）"
    if net not in _allowed_networks():
        return f"network {net!r} は許可されていない（SANDBOX_ALLOWED_NETWORKS で追加する）"
    img = image or _env("SANDBOX_IMAGE", "ubuntu:24.04")
    if not _IMAGE_RE.fullmatch(img):
        return f"image {img!r} が不正"
    name = _container(persona)
    inspected, err = _call(
        "inspect",
        "--format",
        '{{.State.Running}} {{index .Config.Labels "com.nous.sandbox"}} {{.Config.User}}',
        name,
        timeout=30.0,
    )
    if inspected is None:
        return err or "docker inspect failed"
    if inspected.returncode == 0:
        running, _, rest = inspected.stdout.strip().partition(" ")
        label, _, user = rest.partition(" ")
        # 名前だけで他人のコンテナを exec しない。自分が作ったものだけ触る。
        if label.strip() != "1":
            return f"{name} は nous の sandbox ではない（com.nous.sandbox ラベルが無い）"
        _warn_non_root(name, user)
        if running == "true":
            # start を挟まなくても symlink は壊れ得る（手で消す・移行前の
            # writable layer 残り）。冪等なので running でも張り直す。
            # 再確認は symlink のみ — DNS は exec に応答した時点で net も
            # 生きていることが分かるので略す（docs/sandbox.md）。
            return _link_home_dirs(name)
        started, err = _call("start", name)
        if started is None:
            return err or "docker start failed"
        if started.returncode != 0:
            return started.stderr.strip() or "docker start failed"
        link_err = _link_home_dirs(name)
        if link_err:
            return link_err
        return _post_start_check(name)

    detail = inspected.stderr.strip()
    if not _missing(detail):
        # sock の権限エラーなど。「無い」と決めつけて run すると原因が隠れる。
        return f"docker inspect 失敗: {detail or 'unknown error'}"

    home = "/root"
    root = _host_data_root()
    if root is None:
        return "host data root が解決できない（SANDBOX_HOST_DATA_ROOT に絶対パスを設定する）"
    mounts = _mount_specs(root, persona)
    args = [
        "run",
        "-d",
        "--name",
        name,
        "--label",
        "com.docker.compose.project=nous-sandbox",
        "--label",
        f"com.docker.compose.service=sbx-{persona}",
        "--label",
        "com.nous.sandbox=1",
        "--memory",
        memory or _env("SANDBOX_MEMORY", "4g"),
        # Synology の 4.4 カーネルには CFS quota が無く、--cpus で run が失敗する。
        # cpu-shares は重み付け（制限ではない）で旧カーネルでも通る。
        "--cpu-shares",
        "512",
        "--pids-limit",
        "1024",
        # root で走らせる（ペルソナ専用マシン）。apt / mount 不可の制限は docs/sandbox.md 参照。
        "--user",
        "0:0",
        "--network",
        net,
    ]
    local = _data_root()
    for host, target, read_only in mounts:
        # mkdir は自分のマウントから見えるパスで行う。host 側の絶対パスは
        # ホストの名前空間のもので、このコンテナからは触れない。
        try:
            target_dir = local / host.relative_to(root)
            target_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return f"ホスト側ディレクトリを作れない: {host}: {e}"
        args += ["-v", f"{host}:{target}" + (":ro" if read_only else "")]
    args += [
        "-e",
        f"HOME={home}",
        "-e",
        "USER=root",
        "-e",
        f"TZ={_tz()}",
        # persona 側は UTF-8 前提。POSIX に落ちると Python が ASCII になる。
        "-e",
        "LANG=C.UTF-8",
        "-e",
        "LC_ALL=C.UTF-8",
    ]
    # git identity の上書き（SANDBOX_GIT_USER_NAME / _EMAIL）。素 ubuntu には git 自体
    # 無い — ペルソナが自分で入れた git が commit 時にこの GIT_AUTHOR_*/COMMITTER_* を拾う。
    # commit の author と committer を両方 env で上書きしないと片方だけ残る。
    for env_name, git_key in (("SANDBOX_GIT_USER_NAME", "NAME"), ("SANDBOX_GIT_USER_EMAIL", "EMAIL")):
        value = os.environ.get(env_name, "").strip()
        if value:
            args += [
                "-e",
                f"GIT_AUTHOR_{git_key}={value}",
                "-e",
                f"GIT_COMMITTER_{git_key}={value}",
            ]
    args += [
        "--workdir",
        home,
        img,
        "sleep",
        "infinity",
    ]

    ran, err = _call(*args, timeout=180.0)
    if ran is None:
        return err or "docker run failed"
    if ran.returncode != 0:
        return ran.stderr.strip() or "docker run failed"
    post_err = _post_run(name)
    if post_err:
        # run 直後の失敗は壊れた新規コンテナを残さない（次の exec が
        # running 短絡で symlink 無しのマシンを使い始めるのを防ぐ）。
        # /restore と同じ「ID で消す」（名前は再利用される）。掃除の
        # 失敗は run の失敗を隠さないよう warning に落とす。
        proc_rm, _ = _call("rm", "-f", ran.stdout.strip() or name, timeout=60.0)
        if proc_rm is None or proc_rm.returncode != 0:
            logger.warning("sandbox %s の掃除に失敗（run 直後エラー: %s）", name, post_err)
        return post_err
    return None


CONTAINER_WORKSPACE = "/root/workspace"
LOG_DIR = ".nous/logs"


def _write_log(persona: str, command: str, stdout: str, stderr: str) -> str | None:
    """全文ログをワークスペース内に落とし、コンテナから読めるパスを返す。

    マウント外（旧 ``{DATA_ROOT}/sandbox/<persona>/logs``）に置くと ``read_file``
    の境界（``resolve_in_workspace``）の外なので、``log_path`` が空約束になる。
    """
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
    path = _data_root() / "persona" / persona / "workspace" / LOG_DIR / f"{stamp}.log"
    body = f"$ {command}\n\n[stdout]\n{stdout}\n\n[stderr]\n{stderr}\n"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # sandbox は root なので 0644 のまま読める。world-writable を残す理由が無い。
        path.write_text(body, encoding="utf-8")
    except OSError:
        logger.warning("sandbox log write failed: %s", path, exc_info=True)
        return None
    return f"{CONTAINER_WORKSPACE}/{LOG_DIR}/{stamp}.log"


def _iso(ts: float | None) -> str | None:
    from nous.services.lease_ledger import iso_ts

    return None if ts is None else iso_ts(ts)


def _idle_minutes() -> float:
    try:
        return max(1.0, float(_env("SANDBOX_IDLE_MINUTES", "30")))
    except ValueError:
        return 30.0


def _exec_timeout(seconds: float | None, idle_minutes: float) -> float:
    # idle 掃除が exec の途中で SIGTERM を打たないよう、idle より短く抑える。
    limit = min(EXEC_TIMEOUT_MAX, max(1.0, idle_minutes * 60.0 - 1.0))
    if seconds is None:
        return min(EXEC_TIMEOUT_SECONDS, limit)
    return max(1.0, min(limit, seconds))


def _forget_stopped(persona: str, last: float, restart: bool = True) -> bool:
    """stop 後の compare-and-pop。記録を消したら True を返す。

    stop の実行中（最大 10 秒）に exec が ``_last_used`` を上げていたら、その記録は
    消さない。消すと誰も idle 判定を持たない running コンテナが残る。ensure 失敗の
    exec は記録を消さず 0.0（期限切れセンチネル）を書くので、ここは stop 自身の
    pop とだけ compare する。``last`` への setdefault は、この窓で記録が消えて
    しまっていた場合の防御。使い始めた exec は ensure を通過済みで拾い直せない
    ので、``restart=True`` のときは ``start`` で戻す。幽霊（missing）経路は
    コンテナが無いので ``restart=False``。
    """
    with _in_flight_guard:
        if _in_flight.get(persona, 0) > 0 or _last_used.get(persona) != last:
            # 記録が消えていたら ``last`` で復元する（無いと idle 判定から永久に外れる）。
            _last_used.setdefault(persona, last)
        else:
            _last_used.pop(persona, None)
            return True
    if not restart:
        return False
    # 戻しに失敗しても warning だけ。exec の次回 ensure が start する。
    proc, err = _call("start", _container(persona))
    if proc is None:
        logger.warning("sandbox restart after stop failed: %s %s", persona, err)
    elif proc.returncode != 0:
        logger.warning("sandbox restart after stop failed: %s %s", persona, proc.stderr.strip())
    return False


def _stop_idle(now: float | None = None) -> list[str]:
    """アイドル超過のコンテナを stop する（rm しない）。停止した persona を返す。"""
    now = time.time() if now is None else now
    stopped: list[str] = []
    for persona in list(_last_used):
        # 判定と _in_flight / _last_used の読みを同じ guard で行う。ループ入口の
        # last を使い回すと、exec が _last_used を上げた直後に stop を着地させてしまう。
        with _in_flight_guard:
            if _in_flight.get(persona, 0) > 0:
                continue
            last = _last_used.get(persona)
            if last is None or last >= now - _idle_override.get(persona, _idle_minutes()) * 60.0:
                continue
        # shortcut: stop 自体は guard の外（最大 10 秒）。その隙間に始まった exec は
        #           下の compare-and-pop で検出して start で戻す。取りこぼすのは
        #           この判定〜pop の間に始まり、かつ stop が成功しなかった場合だけ
        #           （exec 側の次回 ensure が拾う）。
        proc, err = _call("stop", _container(persona))
        if proc is None:
            logger.warning("sandbox stop failed: %s %s", persona, err)
            continue
        if proc.returncode != 0:
            if _missing(proc.stderr):
                # 運用者が手で消した等。幽霊を毎回 stop しに行かない（コンテナが無いので
                # start 戻しはしない）。
                _forget_stopped(persona, last, restart=False)
                continue
            logger.warning("sandbox stop failed: %s %s", persona, proc.stderr.strip())
            continue
        # compare-and-pop。stop 中に誰かが使い始めていたら記録は消さず start で戻す。
        if _forget_stopped(persona, last):
            stopped.append(persona)
    return stopped


def _load_existing() -> None:
    """起動時に既存の running コンテナを拾って last_used を now で初期化する。"""
    proc, err = _call("ps", "--filter", "label=com.nous.sandbox=1", "--format", "{{.Names}}")
    if proc is None:
        logger.warning("sandbox initial scan skipped: %s", err)
        return
    if proc.returncode != 0:
        logger.warning("sandbox initial scan skipped: %s", proc.stderr.strip())
        return
    now = time.time()
    # 再起動のたびに idle を持ち越さないよう、「grace 秒後に idle 判定へ入る」時刻を入れる。
    grace = min(RESTART_GRACE_SECONDS, _idle_minutes() * 30.0)
    for name in proc.stdout.split():
        if name.endswith("-sandbox"):
            _last_used[name[: -len("-sandbox")]] = now - _idle_minutes() * 60.0 + grace


async def _idle_loop() -> None:
    while True:
        await asyncio.sleep(IDLE_CHECK_SECONDS)
        try:
            await asyncio.to_thread(_stop_idle)
        except Exception:
            logger.warning("sandbox idle sweep failed", exc_info=True)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await asyncio.to_thread(_load_existing)
    task = asyncio.create_task(_idle_loop())
    # 共有 sandbox の lease sweeper。失効させないと、死んだ actor のプロセスグループが残る。
    shared_sandbox.start_sweeper()
    # 共有ブラウザの lease sweeper。**timeout とクラッシュの両方**を回収する
    # （クラッシュ側が無いと、ブラウザが死んでも期限まで誰も借りられない）。
    shared_browser.start_sweeper()
    try:
        yield
    finally:
        shared_sandbox.stop_sweeper()
        shared_browser.stop_sweeper()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="nous-sandbox-manager", lifespan=lifespan)

# 共有 sandbox のルートは本モジュールの helpers に依存する（循環 import になる）ので
# 末尾で読む。lifespan 内の参照は呼出時に解決されるため、ここでの束縛で足りる。
from nous.services import (  # noqa: E402
    shared_browser,
    shared_sandbox,
)

shared_sandbox.register_routes(app)
shared_browser.register_routes(app)

# 以下は #206 S4 の分割で別モジュールへ移した名前の再輸出。
# 既存の import 経路（from nous.services.sandbox_manager import X）を保つためのシム。
from nous.services.sandbox_api import (  # noqa: E402
    SNAPSHOT_TIMEOUT_SECONDS,
    ExecRequest,
    PersonaRequest,
    RestoreRequest,
    exec_in_sandbox,
    health,
    list_sandboxes,
    register_routes,
    restore_sandbox,
    snapshot_sandbox,
    touch_sandbox,
)
from nous.services.sandbox_docker import (  # noqa: E402
    DNS_CHECK_TIMEOUT_SECONDS,
    _call,
    _check_dns,
    _container,
    _docker,
    _missing,
    _tail,
)
from nous.services.sandbox_provision import (  # noqa: E402
    _PACKAGE_RE,
    _SANDBOX_LINKS,
    APT_EXTRA_TIMEOUT_SECONDS,
    _apply_timezone,
    _apt_extra,
    _install_missing,
    _link_home_dirs,
    _mount_specs,
    _post_run,
    _post_start_check,
    _warn_non_root,
)

register_routes(app)

# 分割前のモジュール面をそのまま公開する（import 経路の互換）。
__all__ = [
    "APT_EXTRA_TIMEOUT_SECONDS",
    "CONTAINER_WORKSPACE",
    "DNS_CHECK_TIMEOUT_SECONDS",
    "EXEC_TIMEOUT_MAX",
    "EXEC_TIMEOUT_SECONDS",
    "ExecRequest",
    "IDLE_CHECK_SECONDS",
    "LOG_DIR",
    "PERSONA_RE",
    "PersonaRequest",
    "RESTART_GRACE_SECONDS",
    "RestoreRequest",
    "SNAPSHOT_TIMEOUT_SECONDS",
    "TAIL_LINES",
    "TOKEN_HEADER",
    "_DEFAULT_NETWORKS",
    "_FORBIDDEN_NETWORKS",
    "_IMAGE_RE",
    "_PACKAGE_RE",
    "_SANDBOX_LINKS",
    "_TZ_RE",
    "_allowed_networks",
    "_apply_timezone",
    "_apt_extra",
    "_auth",
    "_call",
    "_check_dns",
    "_container",
    "_container_id",
    "_data_root",
    "_docker",
    "_ensure",
    "_ensure_inner",
    "_ensure_lock",
    "_ensure_locks",
    "_ensure_locks_guard",
    "_enter",
    "_enter_exclusive",
    "_env",
    "_exec_timeout",
    "_failure",
    "_forget_stopped",
    "_host_data_root",
    "_host_root",
    "_idle_minutes",
    "_idle_override",
    "_image_repo",
    "_in_flight",
    "_in_flight_guard",
    "_inspect_data_mount",
    "_install_missing",
    "_iso",
    "_last_used",
    "_leave",
    "_link_home_dirs",
    "_load_existing",
    "_missing",
    "_mount_specs",
    "_persona",
    "_post_run",
    "_post_start_check",
    "_stop_idle",
    "_tail",
    "_tz",
    "_user_warned",
    "_warn_non_root",
    "_write_log",
    "app",
    "exec_in_sandbox",
    "health",
    "list_sandboxes",
    "logger",
    "restore_sandbox",
    "snapshot_sandbox",
    "touch_sandbox",
]


if __name__ == "__main__":
    import uvicorn

    # compose ネットワーク内にだけ出す（host 公開はしない）。ホストで直接動かすなら
    # SANDBOX_MANAGER_HOST=127.0.0.1 を渡す。
    uvicorn.run(
        app,
        host=os.environ.get("SANDBOX_MANAGER_HOST", "0.0.0.0"),  # nosec B104 - コンテナ内待ち受け。ホスト公開はしない。
        port=8080,
    )
