"""nous.services.shared_sandbox の unit テスト（docker は実行しない）。

``sm._call`` を差し替え、引数の組み立て・mode の付与・lease の排他・失効処理だけを見る。
"""

from __future__ import annotations

import os
import stat
import subprocess
import time
from typing import TYPE_CHECKING

import pytest

from nous.services import sandbox_manager as sm
from nous.services import shared_sandbox as ss

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit

TOKEN = "test-token"


class FakeCall:
    """``sm._call`` の代役。calls を見て、必要なら個別の応答を返す。"""

    def __init__(self, **by_prefix: object) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.by_prefix = by_prefix

    def __call__(self, *args: str, timeout: float = 60.0) -> tuple[subprocess.CompletedProcess[str] | None, str | None]:
        del timeout
        self.calls.append(args)
        key = " ".join(args[:3])
        for prefix, value in self.by_prefix.items():
            if key.startswith(prefix):
                return value, None  # type: ignore[return-value]
        return subprocess.CompletedProcess(list(args), 0, "", ""), None

    def ran(self) -> list[str]:
        return [" ".join(c) for c in self.calls]


@pytest.fixture()
def fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeCall:
    monkeypatch.setenv("NOUS_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("SANDBOX_SHARED_GID", "2000")
    monkeypatch.setattr(sm, "_data_root", lambda: tmp_path)
    monkeypatch.setattr(sm, "_host_data_root", lambda: tmp_path)
    stub = FakeCall()
    monkeypatch.setattr(sm, "_call", stub)
    return stub


def test_layout_modes_are_setgid(fake: FakeCall, tmp_path: Path) -> None:
    assert ss._ensure_layout() is None
    shared = tmp_path / "shared" / "workspace"
    projects = shared / "projects"
    assert stat.S_IMODE(shared.stat().st_mode) & stat.S_ISGID, oct(shared.stat().st_mode)
    # projects はワーカー RO: setgid かつ group 書き込みが無い。
    mode = stat.S_IMODE(projects.stat().st_mode)
    assert mode & stat.S_ISGID and not mode & stat.S_IWGRP, oct(mode)


def test_uid_is_persisted_and_not_derived_from_name(fake: FakeCall, tmp_path: Path) -> None:
    first = ss._uid("herta")
    assert first >= ss.UID_BASE
    # 名前が変わっても採番は続き、既存 actor は同じ uid を保つ。
    assert ss._uid("herta") == first
    assert ss._uid("persona") == first + 1
    assert ss._uid("herta") == first
    assert stat.S_IMODE((tmp_path / "shared" / ".actors.json").stat().st_mode) == 0o600


def test_acquire_is_exclusive_and_generation_increases(fake: FakeCall) -> None:
    ok = ss._acquire("worktree:t1", "herta", 60.0)
    assert ok["status"] == "ok"
    busy = ss._acquire("worktree:t1", "persona", 60.0)
    assert busy == {"status": "busy", "held_by": "herta", "expires_at": busy["expires_at"]}
    assert ss._release(ok["lease_id"]) is True
    again = ss._acquire("worktree:t1", "persona", 60.0)
    assert again["status"] == "ok" and again["generation"] > ok["generation"]


def test_exec_requires_own_active_lease(fake: FakeCall) -> None:
    assert ss._active_lease("missing", "herta")[0] == "lease が無い"
    lease = ss._acquire("worktree:t2", "herta", 60.0)
    assert ss._active_lease(lease["lease_id"], "herta")[0] is None
    assert ss._active_lease(lease["lease_id"], "persona")[0] == "lease の所有者が違う"
    ss._release(lease["lease_id"])
    assert ss._active_lease(lease["lease_id"], "herta")[0] == "lease は released"
    expired = ss._acquire("worktree:t3", "herta", 1.0)
    with ss._db() as conn:
        conn.execute(
            "UPDATE resource_leases SET expires_at = ? WHERE lease_id = ?", (time.time() - 1, expired["lease_id"])
        )
    assert ss._active_lease(expired["lease_id"], "herta")[0] == "lease が期限切れ"
    # 期限は常に返す（exec のタイムアウトを lease 残りで切るのに使う）。
    assert ss._active_lease(lease["lease_id"], "herta")[1] > 0


def test_cwd_is_confined(fake: FakeCall) -> None:
    assert ss._cwd("/workspace/x") == "/workspace/x"
    assert ss._cwd(None) == "/workspace"
    for bad in ("/data", "/workspace/../etc", "/artifacts/../../etc", "/root"):
        with pytest.raises(Exception, match="配下"):
            ss._cwd(bad)


def test_expire_kills_process_group_then_marks_expired(fake: FakeCall, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ss, "KILL_GRACE_SECONDS", 0.01)
    lease = ss._acquire("worktree:t4", "herta", 1.0)
    with ss._db() as conn:
        conn.execute(
            "UPDATE resource_leases SET expires_at = ?, pgid = ? WHERE lease_id = ?",
            (time.time() - 1, 4242, lease["lease_id"]),
        )
    expired = ss._expire_due()
    assert lease["lease_id"] in expired
    joined = " | ".join(fake.ran())
    assert "kill -TERM -4242" in joined and "kill -KILL -4242" in joined, joined
    with ss._db() as conn:
        row = conn.execute(
            "SELECT status, released_at FROM resource_leases WHERE lease_id = ?", (lease["lease_id"],)
        ).fetchone()
    assert row[0] == "expired" and row[1] is not None
    # 既に expired の行を二度処理しない（二重 kill を避ける）。
    assert ss._expire_due() == []


def test_exec_drops_to_actor_uid(fake: FakeCall, monkeypatch: pytest.MonkeyPatch) -> None:
    # コンテナは既にある前提にする（inspect が running + ラベルを返す）。
    monkeypatch.setattr(
        fake, "by_prefix", {"inspect --format": subprocess.CompletedProcess([], 0, "true 1", "")}, raising=False
    )
    uid = ss._uid("herta")
    lease = ss._acquire("worktree:t5", "herta", 60.0)
    from fastapi.testclient import TestClient

    client = TestClient(sm.app)
    res = client.post(
        "/shared/exec",
        json={"actor": "herta", "command": "id", "lease_id": lease["lease_id"], "cwd": "/workspace"},
        headers={"X-Sandbox-Token": TOKEN},
    )
    assert res.status_code == 200 and res.json()["status"] == "ok", res.text
    joined = " | ".join(fake.ran())
    assert f"exec --user {uid}:2000" in joined, joined
    # lease 無しは 403（同じ経路で弾かれる）。
    denied = client.post(
        "/shared/exec",
        json={"actor": "herta", "command": "id", "lease_id": "", "cwd": "/workspace"},
        headers={"X-Sandbox-Token": TOKEN},
    )
    assert denied.status_code == 403


def test_exec_and_run_force_shared_umask(fake: FakeCall, monkeypatch: pytest.MonkeyPatch) -> None:
    """setgid は group を揃えるが、umask 022 だと group 書込ビットが落ちて
    別 actor が同じ worktree を触れない（0644 になる）。"""
    monkeypatch.setattr(
        fake, "by_prefix", {"inspect --format": subprocess.CompletedProcess([], 0, "true 1", "")}, raising=False
    )
    monkeypatch.setattr(ss, "_wait_pgid", lambda name, path: 778)
    lease = ss._acquire("worktree:t11", "herta", 60.0)
    from fastapi.testclient import TestClient

    client = TestClient(sm.app)
    headers = {"X-Sandbox-Token": TOKEN}
    for route, command in (("/shared/exec", "true"), ("/shared/run", "sleep 60")):
        res = client.post(
            route,
            json={"actor": "herta", "command": command, "lease_id": lease["lease_id"], "cwd": "/workspace"},
            headers=headers,
        )
        assert res.status_code == 200 and res.json()["status"] == "ok", (route, res.text)
    joined = " | ".join(fake.ran())
    assert joined.count("umask 002") == 2, joined


def test_run_waits_for_pgid_and_records_it(fake: FakeCall, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        fake, "by_prefix", {"inspect --format": subprocess.CompletedProcess([], 0, "true 1", "")}, raising=False
    )
    lease = ss._acquire("worktree:t6", "herta", 60.0)
    monkeypatch.setattr(ss, "_wait_pgid", lambda name, path: 777)
    from fastapi.testclient import TestClient

    client = TestClient(sm.app)
    res = client.post(
        "/shared/run",
        json={"actor": "herta", "command": "sleep 60", "lease_id": lease["lease_id"], "cwd": "/workspace"},
        headers={"X-Sandbox-Token": TOKEN},
    )
    assert res.status_code == 200 and res.json()["pgid"] == 777, res.text
    with ss._db() as conn:
        assert (
            conn.execute("SELECT pgid FROM resource_leases WHERE lease_id = ?", (lease["lease_id"],)).fetchone()[0]
            == 777
        )
    joined = " | ".join(fake.ran())
    # setsid で独立プロセスグループにする（親の exec と一緒に殺されないため）。
    assert any("setsid" in call for call in fake.ran()), joined


def test_refuses_container_without_label(fake: FakeCall, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sm, "_call", lambda *a, **k: (subprocess.CompletedProcess(list(a), 0, "true 0", ""), None))
    err = ss._ensure_shared()
    assert err is not None and "ラベル" in err, err


def test_broken_actor_ledger_refuses_instead_of_renumbering(fake: FakeCall, tmp_path: Path) -> None:
    """壊れた台帳を空扱いにすると uid を再採番し、他人の home に入れてしまう。"""
    ss._uid("herta")  # 台帳を作る
    (tmp_path / "shared" / ".actors.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(RuntimeError, match="壊れている"):
        ss._uid("persona")
    from fastapi.testclient import TestClient

    client = TestClient(sm.app)
    res = client.get("/shared/status", headers={"X-Sandbox-Token": TOKEN})
    assert res.status_code == 500 and "壊れている" in res.text
    # JSON として正しいが形が違う台帳も同じく止まる（comprehension を try の外に置くと 500 素通しになる）。
    for malformed in ("[1, 2]", "null", '{"herta": "abc"}', '{"herta": true}'):
        (tmp_path / "shared" / ".actors.json").write_text(malformed, encoding="utf-8")
        with pytest.raises(RuntimeError, match="壊れている"):
            ss._uid("herta")


def test_pgid_is_not_recorded_for_expired_lease(fake: FakeCall, monkeypatch: pytest.MonkeyPatch) -> None:
    """_wait_pgid 中に失効した場合、pgid を expired 行に載せると二度と kill されない。"""
    monkeypatch.setattr(ss, "KILL_GRACE_SECONDS", 0.01)
    lease = ss._acquire("worktree:t8", "herta", 60.0)
    monkeypatch.setattr(
        fake, "by_prefix", {"inspect --format": subprocess.CompletedProcess([], 0, "true 1", "")}, raising=False
    )

    # _wait_pgid の中で sweeper が走って失効する、という競合を再現する。
    def expire_during_wait(name: str, path: str) -> int:
        with ss._db() as conn:
            conn.execute(
                "UPDATE resource_leases SET status = 'expired', expires_at = ? WHERE lease_id = ?",
                (time.time() - 1, lease["lease_id"]),
            )
        return 4242

    monkeypatch.setattr(ss, "_wait_pgid", expire_during_wait)
    from fastapi.testclient import TestClient

    client = TestClient(sm.app)
    res = client.post(
        "/shared/run",
        json={"actor": "herta", "command": "sleep 60", "lease_id": lease["lease_id"], "cwd": "/workspace"},
        headers={"X-Sandbox-Token": TOKEN},
    )
    assert res.status_code == 200 and res.json()["status"] == "error", res.text
    with ss._db() as conn:
        assert (
            conn.execute("SELECT pgid FROM resource_leases WHERE lease_id = ?", (lease["lease_id"],)).fetchone()[0]
            is None
        )
    assert any("kill -TERM -4242" in call for call in fake.ran()), " | ".join(fake.ran())


def test_release_kills_its_process_group(fake: FakeCall, monkeypatch: pytest.MonkeyPatch) -> None:
    """返却後にプロセスが残ると、次の取得者と交錯する（直列化の意味が消える）。"""
    monkeypatch.setattr(ss, "KILL_GRACE_SECONDS", 0.01)
    monkeypatch.setattr(
        fake, "by_prefix", {"inspect --format": subprocess.CompletedProcess([], 0, "true 1", "")}, raising=False
    )
    lease = ss._acquire("worktree:t9", "herta", 60.0)
    with ss._db() as conn:
        conn.execute("UPDATE resource_leases SET pgid = 5151 WHERE lease_id = ?", (lease["lease_id"],))
    assert ss._release(lease["lease_id"]) is True
    assert any("kill -TERM -5151" in call for call in fake.ran()), " | ".join(fake.ran())


def test_exec_timeout_is_capped_by_lease_remaining(fake: FakeCall, monkeypatch: pytest.MonkeyPatch) -> None:
    """失効後に exec が走り続けると、次の取得者の書き込みと交錯する。"""
    monkeypatch.setattr(
        fake, "by_prefix", {"inspect --format": subprocess.CompletedProcess([], 0, "true 1", "")}, raising=False
    )
    monkeypatch.setattr(sm, "_exec_timeout", lambda *a, **k: 600.0)
    lease = ss._acquire("worktree:t10", "herta", 7.0)
    seen: list[tuple[str, ...]] = []

    def spy(*args: str, **kwargs: object) -> tuple[object, None]:
        seen.append(args)
        out = "true 1" if args[:1] == ("inspect",) else ""
        return subprocess.CompletedProcess(list(args), 0, out, ""), None

    monkeypatch.setattr(sm, "_call", spy)
    from fastapi.testclient import TestClient

    client = TestClient(sm.app)
    client.post(
        "/shared/exec",
        json={"actor": "herta", "command": "true", "lease_id": lease["lease_id"], "cwd": "/workspace"},
        headers={"X-Sandbox-Token": TOKEN},
    )
    # timeout -k 5 <limit> bash -lc ... の <limit> を読む（最後の呼び出しが作業 exec）。
    args = next((c for c in reversed(seen) if "timeout" in c), None)
    assert args is not None, seen
    # exec の引数: exec --user <uid:gid> -w <cwd> <name> timeout -k 5 <limit> bash -lc <cmd>
    # 'timeout' の直後は -k 5 なので、limit は +3。
    limit = int(args[args.index("timeout") + 3])
    assert 1 <= limit <= 7, limit


def test_acquire_router_409_and_status(fake: FakeCall) -> None:
    from fastapi.testclient import TestClient

    client = TestClient(sm.app)
    headers = {"X-Sandbox-Token": TOKEN}
    first = client.post(
        "/shared/lease/acquire", json={"resource_key": "worktree:t7", "actor": "herta"}, headers=headers
    )
    assert first.status_code == 200, first.text
    second = client.post(
        "/shared/lease/acquire", json={"resource_key": "worktree:t7", "actor": "persona"}, headers=headers
    )
    assert second.status_code == 409 and second.json()["held_by"] == "herta"
    listed = client.get("/shared/leases", headers=headers)
    assert [x["resource_key"] for x in listed.json()["leases"]].count("worktree:t7") == 1
    assert (
        client.post(
            "/shared/lease/acquire", json={"resource_key": "bad key", "actor": "herta"}, headers=headers
        ).status_code
        == 400
    )


@pytest.fixture(autouse=True)
def _token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOUS_SANDBOX_MANAGER_TOKEN", TOKEN)
    os.environ.setdefault("SANDBOX_SHARED_GID", "2000")
