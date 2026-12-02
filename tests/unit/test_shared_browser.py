"""共有ブラウザの lease（S6-6 / G2）。plans/2026-12-02-s6-6-shared-browser.md。

**ここで守る不変条件**（壊れると誰も借りられなくなるか、他人のものを盗める）:

- 1 資源 1 actor。2 人目は busy で弾く
- 持っていない actor は操作できない（release もできない）
- **期限切れ**と**クラッシュ**の両方で解放される
- pgid は台帳に載っているものだけを落とす（HTTP 応答にも載る値なので撃たせない）
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi import HTTPException

from nous.services import shared_browser as sb


@pytest.fixture
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """台帳も profile も tmp に隔離する。

    ``_db_path`` は ``sim._data_root()``（=/data）を経由するので、これも差し替える。
    差し替えないとテストが**本物の台帳**を共有し、テスト同士が lease を取り合う
    （最初の実行で実際に踏んだ）。
    """
    monkeypatch.setenv("NOUS_BROWSER_PROFILE_ROOT", str(tmp_path / "profiles"))
    monkeypatch.setattr(sb, "_db_path", lambda: tmp_path / "runtime" / "browser_leases.sqlite")
    return tmp_path


def _acquire(actor: str = "herta", key: str = "default", ttl: float = 60.0) -> dict:
    return sb._acquire(sb._resource_key(key), actor, ttl)


# ------------------------------------------------------------------ 資源の名前
def test_resource_key_is_namespaced_by_profile() -> None:
    """profile が認証状態の単位。素の名前も ``browser:`` 配下に正規化する。"""
    assert sb._resource_key("x") == "browser:x"
    assert sb._resource_key("browser:y") == "browser:y"
    assert sb._resource_key("") == "browser:default"
    assert sb._profile("browser:work") == "work"


def test_resource_key_rejects_bad_profile() -> None:
    """**跨げる名前を弾く**: ``../`` や大文字で profile ディレクトリの外に出させない。"""
    for bad in ("../etc", "a/b", "UPPER", "x" * 41, "a b"):
        with pytest.raises(HTTPException):
            sb._resource_key(bad)


# ------------------------------------------------------------------ 排他
def test_second_actor_gets_busy(data_root: Path) -> None:
    first = _acquire("herta")
    assert first["status"] == "ok"
    second = _acquire("doll03")
    assert second["status"] == "busy"
    assert second["held_by"] == "herta"


def test_different_profiles_do_not_collide(data_root: Path) -> None:
    """profile は用途の単位。別 profile なら同時に持てる（cookie は混ざらない）。"""
    assert _acquire("herta", "work")["status"] == "ok"
    assert _acquire("doll03", "social")["status"] == "ok"


def test_release_frees_for_next_actor(data_root: Path) -> None:
    first = _acquire("herta")
    assert sb._release(first["lease_id"]) is True
    second = _acquire("doll03")
    assert second["status"] == "ok"
    assert second["generation"] > first["generation"]


# ------------------------------------------------------------------ 他人のものは触れない
def test_check_rejects_other_owner(data_root: Path) -> None:
    lease = _acquire("herta")
    denied, _ = sb._check(lease["lease_id"], "doll03")
    assert denied == "lease の所有者が違う"


def test_check_rejects_released(data_root: Path) -> None:
    lease = _acquire("herta")
    sb._release(lease["lease_id"])
    denied, _ = sb._check(lease["lease_id"], "herta")
    assert denied == "lease は released"


def test_check_rejects_missing(data_root: Path) -> None:
    denied, _ = sb._check("nope", "herta")
    assert denied == "lease が無い"


# ------------------------------------------------------------------ 解放の2経路
def test_expired_lease_is_recovered(data_root: Path) -> None:
    """timeout 解放。**プロセスグループが生きていても**期限で回収する。"""
    lease = _acquire("herta", ttl=0.01)
    time.sleep(0.02)
    recovered = sb._expire_due()
    assert lease["lease_id"] in recovered
    assert _acquire("doll03")["status"] == "ok"


def test_crashed_lease_is_recovered(data_root: Path) -> None:
    """クラッシュ解放。ブラウザだけ死んだら（期限前でも）lease を返す。

    これが無いと、死んだブラウザの lease が期限まで残り、誰も借りられない。

    **acquire 直後は pgid が NULL**（ブラウザはまだ起動していない）。その状態は
    「起動中」であってクラッシュではないので、死んだ pgid を入れてから測る。
    ``test_sweeper_does_not_reclaim_lease_being_started`` が裏面。
    """
    lease = _acquire("herta", ttl=3600.0)
    with sb._db() as conn:
        conn.execute(
            "UPDATE browser_leases SET pgid = ? WHERE lease_id = ?",
            (999_999, lease["lease_id"]),  # 存在しない pgid
        )
    recovered = sb._expire_due()
    assert lease["lease_id"] in recovered
    assert _acquire("doll03")["status"] == "ok"


def test_lease_never_started_is_reclaimed_after_grace(data_root: Path) -> None:
    """取得したまま /start に来ない客は猶予の後に回収する。

    ``pgid=NULL`` を無期限に見逃すと、取得と起動の間で死んだ客（HTTP 呼び出しが
    落ちた等）が TTL まで資源を握る。実機で、前回の失敗が残した lease が
    次の測定を busy で弾いた。
    """
    lease = _acquire("herta", ttl=3600.0)
    # 猶予の内側では見逃す
    assert sb._expire_due(now=time.time()) == []
    # 猶予を過ぎたら回収する
    later = time.time() + sb.START_GRACE_SECONDS + 1
    assert lease["lease_id"] in sb._expire_due(now=later)


def test_healthy_lease_survives_sweep(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """生きているブラウザの lease を sweep が横取りしない（誤爆の防止）。"""
    lease = _acquire("herta", ttl=3600.0)
    monkeypatch.setattr(sb, "_alive", lambda pgid: True)
    assert sb._expire_due() == []
    denied, _ = sb._check(lease["lease_id"], "herta")
    assert denied is None


# ------------------------------------------------------------------ pgid の撃ち合い
def test_kill_refuses_unknown_pgid(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """台帳に無い pgid は落とさない（応答に載る値なので、撃たせると事故になる）。"""
    called: list[int] = []
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: called.append(pgid))
    sb._kill_group(1)  # init
    sb._kill_group(999999)  # 台帳に無い
    assert called == []


def test_alive_distinguishes_dead_group() -> None:
    """死んだグループを「生きている」と誤認しない（誤認すると解放されない）。"""
    assert sb._alive(None) is False
    # 確実に居ない pgid。プロセスが居ないので ProcessLookupError。
    assert sb._alive(2**22 + 12345) is False


@pytest.mark.skipif(not Path("/proc").is_dir(), reason="Linux の /proc が要る")
def test_alive_treats_zombie_group_as_dead() -> None:
    """ゾンビだけのグループは「死んでいる」。

    ``killpg(pgid, 0)`` は**ゾンビにも成功する**ので、それだけでは足りない。Chromium の
    子らは親が死ぬと init の子になり、回収されないままゾンビで残る（このコンテナの
    PID 1 は python で、SIGCHLD を回収しない）。これを生きていると誤認すると、
    クラッシュした lease が期限まで解放されない（#197 の実機で踏んだ）。
    """
    # fork した子を **reap しない**。回収しない限りゾンビで残るので、外部の都合
    # （init が reap するかどうか）に左右されない。子は setsid で自分のグループを作る。
    pid = os.fork()
    if pid == 0:  # pragma: no cover — 子プロセス
        os.setsid()
        os._exit(0)
    try:
        deadline = time.monotonic() + 5
        state = ""
        while time.monotonic() < deadline:
            try:
                state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[-1].split()[0]
            except OSError:
                state = ""
            if state in {"Z", "X"}:
                break
            time.sleep(0.02)
        assert state == "Z", f"子がゾンビにならない: state={state!r}"
        # 前提確認: シグナルは届く（素朴な killpg(0) だけなら「生きている」になる）
        os.killpg(pid, 0)
        assert sb._alive(pid) is False, "ゾンビを生きたグループと誤認した"
    finally:
        with contextlib.suppress(OSError):
            os.killpg(pid, 9)
        with contextlib.suppress(ChildProcessError):
            os.waitpid(pid, 0)


def test_free_port_skips_listening_port() -> None:
    """使用中のポートを返さない。

    固定ポートだと profile が違う2本目が起動に失敗し、しかも待受の確認が**1本目の
    ブラウザ**に当たって成功と誤認する（借りた相手のブラウザを操作する）。実機で踏んだ。
    """
    import socket

    held = socket.socket()
    held.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    held.bind(("127.0.0.1", sb.CDP_PORT))
    held.listen(1)
    try:
        assert sb._free_port() != sb.CDP_PORT, "使用中のポートを返した"
    finally:
        held.close()


def test_start_serialises_port_choice(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """起動が直列化されている（2本が同じ空きポートを見てから bind する競合を閉じる）。"""
    import threading

    active: list[int] = []

    def fake_start_locked(lease_id: str, profile: str) -> dict[str, object]:
        active.append(1)
        if len(active) > 1:
            raise AssertionError("起動が並行に走った（ポート選定が競合する）")
        time.sleep(0.05)
        active.pop()
        return {"status": "ok", "cdp_url": "http://127.0.0.1:9222"}

    monkeypatch.setattr(sb, "_start_locked", fake_start_locked)
    errors: list[BaseException] = []

    def run(tag: str) -> None:
        try:
            sb._start(f"lease-{tag}", tag)
        except BaseException as exc:  # noqa: BLE001 — スレッドの例外を集める
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(f"p{i}",)) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, f"並行に走った: {errors}"


def test_start_clears_stale_singletons(tmp_path: Path) -> None:
    """SIGKILL されたブラウザの残骸を消してから起こす。

    Chromium は ``SingletonLock`` を残したまま殺されると、同じプロファイルでの次の
    起動が即死する。lease は1プロファイルに1本しか active になれないので、起動時に
    見つかるこれらは必ず前の世代の残骸。実機の G2 でクラッシュ解放の直後から
    「CDP が待受にならない」で永久に失敗した。
    """
    profile = tmp_path / "herta"
    profile.mkdir()
    for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        (profile / name).write_bytes(b"")
    (profile / "Preferences").write_text("{}")  # 消してはいけないもの

    sb._clear_stale_singletons(str(profile))

    assert not list(profile.glob("Singleton*")), "残骸が残っている"
    assert (profile / "Preferences").exists(), "プロファイル本体まで消した"


def test_sweeper_does_not_reclaim_lease_being_started(data_root: Path) -> None:
    """起動中の lease（pgid が NULL）を sweeper が回収しない。

    取得と起動の間には数秒の隙がある。その間 pgid は NULL で、``_alive(None)`` は
    False を返す。これをクラッシュとみなすと 5 秒毎の sweeper が lease を回収し、
    起動し終えたブラウザが即座に殺される（実機の G2 で踏んだ）。
    """
    lease = sb._acquire("browser:herta", "herta", 3600.0)
    assert sb._expire_due() == [], "起動中の lease を回収した"
    with sb._db() as conn:
        row = conn.execute(
            "SELECT status, pgid FROM browser_leases WHERE lease_id = ?", (lease["lease_id"],)
        ).fetchone()
    assert row["status"] == "active", "起動中の lease が active でない"
    assert row["pgid"] is None, "前提が崩れた（起動前は pgid が NULL）"


# ------------------------------------------------------------------ 起動失敗
def test_acquire_without_executable_returns_lease(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ブラウザを起こせない構成では lease を残さない（残すと期限まで誰も借りられない）。"""
    monkeypatch.delenv("NOUS_BROWSER_EXECUTABLE", raising=False)
    body = _acquire("herta")
    started = sb._start(body["lease_id"], body["profile"])
    assert started["status"] == "error"
    sb._release(body["lease_id"])
    assert _acquire("doll03")["status"] == "ok"


# ------------------------------------------------------------------ 解放時の待ち
def test_release_waits_before_killing(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``Browser.close`` を送ったら**終わるのを待つ**。直後に SIGKILL すると cookie が消える。

    実測（#197）: 送った直後に ``_alive`` を見ると、まだ後片付け中なので「生きている」
    と判定され SIGKILL へ進む。cookie の書き戻しがそこで消え、同じ profile を借り直した
    別 actor から cookie が見えなくなる。待ちを飛ばす実装に戻したらここで落ちる。
    """
    monkeypatch.setenv("NOUS_BROWSER_EXECUTABLE", "/usr/bin/true")
    lease = sb._acquire("browser:herta", "herta", 3600.0)
    with sb._db() as conn:
        conn.execute(
            "UPDATE browser_leases SET pgid = ? WHERE lease_id = ?",
            (os.getpid(), lease["lease_id"]),  # 生きているグループ（自分自身）を騙る
        )

    calls: list[str] = []
    monkeypatch.setattr(sb, "_close_browser", lambda url: calls.append("close") or True)
    # 1回目は生きている（=まだ後片付け中）、2回目で終わった、という経過を作る。
    states = iter([True, True, False])
    monkeypatch.setattr(sb, "_alive", lambda pgid: next(states, False))
    monkeypatch.setattr(sb, "_kill_group", lambda pgid: calls.append("kill"))

    assert sb._release(lease["lease_id"]) is True
    assert calls == ["close"], "待たずに殺した（または殺さなかった）"


# --------------------------------------------------- 名前空間を跨いだ台帳の誤認
def test_expire_skips_rows_from_another_pid_namespace(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """別の名前空間で起こした行は「クラッシュ」と判定しない。

    台帳は sandbox-manager と nous で共有している（同じ /data）が、**pgid は
    名前空間の中でしか意味を持たない**。実測（#197）: nous 側で起こしたブラウザを
    sandbox-manager の sweeper が即座に「クラッシュ」で回収し、cookie が消えた。
    生きているプロセスを別の番号で判定すると、無関係のプロセスを殺し得る。
    """
    lease = sb._acquire("browser:herta", "herta", 1.0)  # 期限切れにして回収対象にする
    with sb._db() as conn:
        conn.execute(
            "UPDATE browser_leases SET pgid = ?, pid_ns = 'other-namespace' WHERE lease_id = ?",
            (os.getpid(), lease["lease_id"]),
        )

    calls: list[str] = []
    monkeypatch.setattr(sb, "_close_browser", lambda url: calls.append("close") or True)
    monkeypatch.setattr(sb, "_kill_group", lambda pgid: calls.append("kill"))
    monkeypatch.setattr(sb, "_alive", lambda pgid: calls.append("alive") or True)

    recovered = sb._expire_due(now=time.time() + 10)
    assert recovered == [lease["lease_id"]], "期限切れの回収そのものは行う"
    assert "alive" not in calls, "別の名前空間の pgid を生死判定した"
    assert "kill" not in calls, "別の名前空間の pgid を殺した"


def test_migrate_adds_pid_ns_to_an_existing_ledger(data_root: Path) -> None:
    """#197 以前に作られた台帳にも `pid_ns` が後付けされる。

    `CREATE TABLE IF NOT EXISTS` は既存の表に列を足さない。後付けが無いと
    acquire の INSERT が `no such column: pid_ns` で落ちる（旧台帳を持つ本番で
    いきなり 500 になる）。
    """
    path = sb._db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE browser_leases (lease_id TEXT PRIMARY KEY, resource_key TEXT NOT NULL,"
        " profile TEXT NOT NULL, owner_id TEXT NOT NULL, generation INTEGER NOT NULL,"
        " status TEXT NOT NULL, expires_at REAL NOT NULL, released_at REAL, pgid INTEGER,"
        " cdp_url TEXT, created_at REAL NOT NULL)"
    )
    old.execute(
        "INSERT INTO browser_leases VALUES ('old','browser:default','default','herta',1,'released',0,0,NULL,NULL,0)"
    )
    old.commit()
    old.close()

    lease = sb._acquire("browser:default", "herta", 60.0)  # 後付けが無ければ落ちる
    assert lease["status"] == "ok"
    with sb._db() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(browser_leases)")}
        ns = conn.execute("SELECT pid_ns FROM browser_leases WHERE lease_id = ?", (lease["lease_id"],)).fetchone()
    assert "pid_ns" in cols
    assert ns["pid_ns"], "新規の行には名前空間が入る"
