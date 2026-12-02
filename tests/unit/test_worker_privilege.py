"""G7 の2点（S6-5 / カード #196）を固定する。

1. 期限切れ lease のプロセスグループが **実際に落ちる**（#196 の実測で落ちていなかった）
2. ワーカーの pi が **actor の uid へ降下する**（降下しないと root のまま正本を書ける）
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

import nous.services.worker_privilege as wp
from nous.services import shared_sandbox as ss


@pytest.fixture
def tmp_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NOUS_SHARED_ROOT", str(tmp_path / "shared"))
    # 台帳は NOUS_DATA_ROOT 側に落ちる。設定しないと /data を見に行き、非 root では
    # PermissionError（CI で発覚）、root では**本物の台帳**を壊す（ローカルが危なかった）。
    monkeypatch.setenv("NOUS_DATA_ROOT", str(tmp_path))
    (tmp_path / "shared").mkdir()
    return tmp_path


# ---------------------------------------------------------------- 1. kill は sh -c 経由
def test_kill_group_uses_shell_so_builtin_resolves(monkeypatch: pytest.MonkeyPatch) -> None:
    """``kill`` を argv に直接置かない。

    slim 系イメージには ``/bin/kill`` が無く、docker exec の argv に置くと
    ``executable file not found in $PATH`` で **1件も落ちないまま**成功に見える
    （2026-12-02 の実測: sleep 6本が全部生存）。``sh -c`` を挟んでビルトインに解決させる。
    """
    calls: list[tuple[str, ...]] = []

    def fake_call(*args: str, timeout: float = 60.0) -> tuple[Any, None]:
        calls.append(args)
        return (type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})(), None)

    monkeypatch.setattr(ss.sm, "_call", fake_call)
    monkeypatch.setattr(ss, "KILL_GRACE_SECONDS", 0.0)
    ss._kill_group("sbx", 4321)

    execs = [c for c in calls if c[0] == "exec"]
    assert execs, "exec が呼ばれていない"
    for call in execs:
        # argv に生の kill を置かない（置くと exec 自体が失敗する）
        assert call[4:6] == ("sh", "-c"), call
        assert call[6].startswith("kill -"), call
        assert "-4321" in call[6], call
    # TERM の後に必ず KILL まで進む（TERM を無視するプロセスが残る）
    assert any("kill -TERM" in c[6] for c in execs)
    assert any("kill -KILL" in c[6] for c in execs)


def test_kill_group_ignores_already_dead(monkeypatch: pytest.MonkeyPatch) -> None:
    """既に居ないときは警告を出さない（正常系）。"""
    warnings: list[str] = []
    monkeypatch.setattr(ss.logger, "warning", lambda *a, **k: warnings.append(str(a)))

    def fake_call(*args: str, timeout: float = 60.0) -> tuple[Any, None]:
        return (type("P", (), {"returncode": 1, "stdout": "", "stderr": "kill: No such process"})(), None)

    monkeypatch.setattr(ss.sm, "_call", fake_call)
    monkeypatch.setattr(ss, "KILL_GRACE_SECONDS", 0.0)
    ss._kill_group("sbx", 999)
    assert warnings == []


def test_expire_due_kills_then_marks_expired(tmp_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """sweeper 経由（``_expire_due``）で kill が呼ばれてから expired になる。"""
    killed: list[tuple[str, int]] = []
    monkeypatch.setattr(ss, "_kill_group", lambda name, pgid: killed.append((name, pgid)))
    monkeypatch.setattr(ss, "_container", lambda: "sbx")

    lease = ss._acquire("worktree:t", "herta", 600.0)
    with ss._db() as conn:
        conn.execute("UPDATE resource_leases SET pgid = ? WHERE lease_id = ?", (4242, lease["lease_id"]))

    expired = ss._expire_due(now=1e12)  # 十分先の時刻 = 全部期限切れ
    assert lease["lease_id"] in expired
    assert killed == [("sbx", 4242)]

    with ss._db() as conn:
        row = conn.execute("SELECT status, pgid FROM resource_leases WHERE lease_id = ?", (lease["lease_id"],))
        status, pgid = row.fetchone()
    assert status == "expired"
    # pgid は残す（監査用）。二重 kill は _expire_due が active しか見ないので起きない。
    assert pgid == 4242


# ---------------------------------------------------------------- 2. 降下
def test_wrap_argv_prefixes_setpriv(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOUS_WORKER_DROP_USER", "1")
    monkeypatch.setenv("SANDBOX_SHARED_GID", "2000")
    wrapped = wp.wrap_argv(20000, ("pi", "--mode", "rpc", "--print"))
    assert wrapped[:4] == ("setpriv", "--reuid=20000", "--regid=2000", "--clear-groups")
    # 元の引数は一切変わらない（包み漏れを作らない）
    assert wrapped[4:] == ("pi", "--mode", "rpc", "--print")


def test_wrap_argv_disabled_keeps_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOUS_WORKER_DROP_USER", "0")
    assert wp.wrap_argv(20000, ("pi", "--print")) == ("pi", "--print")


def test_prepare_actor_dir_makes_ownable_home_and_agent(tmp_root: Path) -> None:
    """HOME と agentDir を作り、鍵を複製して 0600 で actor に渡す。

    HOME が root 所有のままだと pi は ``EACCES: mkdir .../sessions`` で即死する（実測）。
    """
    src = tmp_root / "pi" / "agent"
    src.mkdir(parents=True)
    (src / "auth.json").write_text('{"litellm":{"key":"k"}}')
    (src / "models.json").write_text('{"providers":{}}')
    os.environ["NOUS_PI_AGENT_DIR"] = str(src)
    try:
        prepared = wp.prepare_actor_dir("herta", os.getuid())
    finally:
        os.environ.pop("NOUS_PI_AGENT_DIR", None)

    assert prepared is not None
    home, agent = prepared
    assert Path(home, ".pi", "agent").is_dir()
    assert Path(agent, "auth.json").read_text() == '{"litellm":{"key":"k"}}'
    assert oct(Path(agent, "auth.json").stat().st_mode & 0o777) == "0o600"
    # 設定は actor が読めればよい（秘密ではない）
    assert oct(Path(agent, "models.json").stat().st_mode & 0o777) == "0o644"


def test_cleanup_removes_key_copy(tmp_root: Path) -> None:
    """鍵の複製を残さない。残すと降下の意味（毎回作り直す）が消える。"""
    src = tmp_root / "pi" / "agent"
    src.mkdir(parents=True)
    (src / "auth.json").write_text("{}")
    os.environ["NOUS_PI_AGENT_DIR"] = str(src)
    try:
        prepared = wp.prepare_actor_dir("herta", os.getuid())
        assert prepared is not None
        agent = Path(prepared[1])
        assert agent.is_dir()
        wp.cleanup_actor_dir("herta")
        assert not agent.exists()
    finally:
        os.environ.pop("NOUS_PI_AGENT_DIR", None)


def test_run_turn_drops_privilege(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``_run_turn`` が降下を設定に載せる（包まないまま root で走らせない）。"""
    from nous.services import dev_worker

    captured: dict[str, Any] = {}

    def fake_turn_once(config: Any, persona: str, instruction: str) -> dict[str, Any]:
        captured["config"] = config
        return {"text": "", "error": None}

    async def fake_awaitable(config: Any, persona: str, instruction: str) -> dict[str, Any]:
        return fake_turn_once(config, persona, instruction)

    monkeypatch.setenv("NOUS_WORKER_DROP_USER", "1")
    monkeypatch.setattr(wp, "actor_uid", lambda actor: 20000)
    monkeypatch.setattr(wp, "prepare_actor_dir", lambda actor, uid: ("/home/herta", "/agents/herta"))
    monkeypatch.setattr(wp, "cleanup_actor_dir", lambda actor: captured.setdefault("cleaned", actor))
    monkeypatch.setattr(dev_worker, "_turn_once", fake_awaitable)

    state = {"worktree": str(tmp_path), "instruction": "do it", "persona": "herta"}
    dev_worker._run_turn(state, "herta")

    config = captured["config"]
    # HOME/agentDir に加えて、Nous の鍵は空で上書きされ、承認ゲートは切られる
    # （#204: ワーカーは人間と対話しないので、対話の承認は必ず timeout して
    #  全ツールが拒否される。危険は後段の diff 承認が受ける）。
    assert config.env_extra == {
        "NOUS_API_KEY": "",
        "NOUS_PLUGIN__API_KEY": "",
        "NOUS_APPROVAL_GATE": "off",
        "HOME": "/home/herta",
        "PI_CODING_AGENT_DIR": "/agents/herta",
    }
    assert config.wrap_argv is not None
    assert config.wrap_argv(("pi",))[0] == "setpriv"
    assert captured["cleaned"] == "herta"


def test_run_turn_never_hands_nous_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """降下が無効な構成でも、ワーカーには Nous の鍵を渡さない（G7 の迂回封じ）。

    計画書 11 章:「アクセスは Pi 拡張経由に限り、開発ワーカーには Nous への経路も鍵も渡さない」。
    ``_child_env`` は RCM から鍵を拾って無条件に入れるので、ここで空に上書きする。
    """
    from nous.services import dev_worker

    captured: dict[str, Any] = {}

    async def fake_awaitable(config: Any, persona: str, instruction: str) -> dict[str, Any]:
        captured["config"] = config
        return {"text": "", "error": None}

    monkeypatch.setenv("NOUS_WORKER_DROP_USER", "0")
    monkeypatch.setattr(dev_worker, "_turn_once", fake_awaitable)
    dev_worker._run_turn({"worktree": str(tmp_path), "instruction": "x", "persona": "herta"}, "herta")

    env_extra = captured["config"].env_extra
    assert env_extra.get("NOUS_API_KEY") == ""
    assert env_extra.get("NOUS_PLUGIN__API_KEY") == ""
    # 降下の有無に関わらず承認ゲートは切る（#204）。降下ブランチだけ off にすると、
    # 降下無効の構成でワーカーの全ツールが timeout で拒否される。
    assert env_extra.get("NOUS_APPROVAL_GATE") == "off"
    assert captured["config"].wrap_argv is None


def test_run_turn_refuses_when_drop_unprepared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """降下を準備できないなら **root で走らせない**（静かに権限が戻るのが一番悪い）。"""
    from nous.services import dev_worker

    monkeypatch.setenv("NOUS_WORKER_DROP_USER", "1")
    monkeypatch.setattr(wp, "actor_uid", lambda actor: 20000)
    monkeypatch.setattr(wp, "prepare_actor_dir", lambda actor, uid: None)
    monkeypatch.setattr(wp, "cleanup_actor_dir", lambda actor: None)
    monkeypatch.setattr(dev_worker, "_turn_once", lambda *a: pytest.fail("走ってはいけない"))

    result = dev_worker._run_turn({"worktree": str(tmp_path), "instruction": "x", "persona": "herta"}, "herta")
    assert result["error"]
    assert "降下" in result["error"]
