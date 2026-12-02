"""pi の agent 定義の読み取りと、ペルソナとしての取り込み（カード #199）。

取り込みは外向きの副作用（ペルソナが増える）ので、**何度呼んでも同じ**ことを
テストで固定する。壊れた定義1体で全部が止まらないことも見る。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from nous.application.persona import agent_definitions as ad
from nous.application.persona import registration as reg

if TYPE_CHECKING:
    from pathlib import Path

AGENT_MD = """---
description: '#011 — 実装・修正。Fast implementation specialist.'
display_name: Fixer
tools: read, edit, write
skills: code-review-and-quality, test-driven-development
model: litellm/Fixer
thinking: medium
---

あなたは人形#011。
"""

ORACLE_MD = """---
description: ルアン・メェイ — アーキテクチャ判断・コードレビューを担う助言者。
display_name: Oracle
model: litellm/Advisor
---

あなたはルアン・メェイ。
"""


def _write(root: Path, name: str, body: str) -> None:
    (root / f"{name}.md").write_text(body, encoding="utf-8")


@pytest.fixture()
def agent_dir(tmp_path: Path) -> Path:
    root = tmp_path / "agents"
    root.mkdir()
    _write(root, "Fixer", AGENT_MD)
    _write(root, "Oracle", ORACLE_MD)
    return root


# ------------------------------------------------------------------ 読み取り
def test_parses_frontmatter_and_prompt(agent_dir: Path) -> None:
    agents = {a.id: a for a in ad.load_agents(agent_dir)}
    assert set(agents) == {"fixer", "oracle"}
    fixer = agents["fixer"]
    assert fixer.display_name == "Fixer"
    assert fixer.model == "litellm/Fixer"
    assert fixer.tools == ["read", "edit", "write"]
    assert fixer.skills == ["code-review-and-quality", "test-driven-development"]
    assert fixer.number == "011", "説明の #NNN を拾えていない"
    assert "人形#011" in fixer.prompt, "本文を prompt に入れていない"
    # アドバイザーには番号が無い。無いものを「人形」と呼ばない。
    assert agents["oracle"].number == ""


def test_missing_dir_is_empty_not_fatal(tmp_path: Path) -> None:
    assert ad.load_agents(tmp_path / "nope") == []
    assert ad.load_agents(None) == []


def test_broken_file_does_not_kill_the_list(agent_dir: Path) -> None:
    _write(agent_dir, "Broken", "---\ntools: [unclosed\n---\n本文\n")
    ids = {a.id for a in ad.load_agents(agent_dir)}
    assert {"fixer", "oracle", "broken"} <= ids


def test_split_list_accepts_string_and_list() -> None:
    assert ad._split_list("a, b ,c") == ["a", "b", "c"]
    assert ad._split_list(["a", " b "]) == ["a", "b"]
    assert ad._split_list(None) == []


# ------------------------------------------------------------------ 命名規則
def test_doll_name_and_role_follow_the_plan(agent_dir: Path) -> None:
    """計画書改訂4: 名前は「ヘルタ人形#011」、表示は「{名前} - {ロール}」。"""
    fixer = next(a for a in ad.load_agents(agent_dir) if a.id == "fixer")
    definition = reg.agent_definition_for(fixer, "fixer")
    assert definition.name == "ヘルタ人形#011"
    assert definition.role == "ヘルタ人形#011 - 実装・修正", definition.role
    assert "#011" not in definition.role.replace("ヘルタ人形#011", "")


def test_advisor_keeps_its_own_name(agent_dir: Path) -> None:
    oracle = next(a for a in ad.load_agents(agent_dir) if a.id == "oracle")
    definition = reg.agent_definition_for(oracle, "oracle")
    assert "人形" not in definition.name, "人形でないものを人形と呼ばない"
    assert definition.name == "Oracle"
    # 説明に「〜は #042 librarian に委ねること」と書かれていても、番号を拾わない。
    # 実機でルアン・メェイが「ヘルタ人形#042」になった原因がこれ。
    assert oracle.number == ""


def test_number_in_the_middle_of_description_is_ignored(agent_dir: Path) -> None:
    """文中の ``#042`` を人形番号と誤認しない（先頭だけを見る）。"""
    _write(
        agent_dir,
        "Oracle2",
        "---\ndescription: 'ルアン・メェイ — 助言者。公式仕様は #042 librarian に委ねること'\n"
        "display_name: Oracle2\n---\n本文\n",
    )
    agent = next(a for a in ad.load_agents(agent_dir) if a.id == "oracle2")
    assert agent.number == ""
    assert reg.agent_definition_for(agent, "oracle2").name == "Oracle2"


# ------------------------------------------------------------------ 取り込み
@pytest.fixture()
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """ペルソナ作成の副作用を隔離する。

    ``_do_create_persona`` は AppContext（DB 接続）まで作るので、ここでは
    **作成の呼び出しだけ**を差し替え、何が何回頼まれたかを見る。
    """
    root = tmp_path / "data"
    (root / "persona").mkdir(parents=True)
    return root


@pytest.mark.asyncio
async def test_import_is_idempotent(agent_dir: Path, data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """2 回目は 1 体も作らない（既存は触らない）。"""
    calls: list[str] = []

    async def fake_create(persona: str) -> dict:
        calls.append(persona)
        return {"status": "ok", "persona": persona, "status_code": 201}

    monkeypatch.setattr(
        "nous.api.http.routers.persona.persona_crud._do_create_persona", fake_create
    )
    settings = _settings(data_root)
    first = await reg.import_agents(settings, agent_dir)
    assert first.created == ["fixer", "oracle"]
    assert calls == ["fixer", "oracle"]
    assert (data_root / "config" / "agents" / "fixer" / "agent.yaml").exists()

    # 2 回目: ペルソナは既に居る（409）ので作成は呼ばれるが「既存」になる。
    async def fake_exists(persona: str) -> dict:
        calls.append(persona)
        return {"error": "already exists", "status_code": 409}

    monkeypatch.setattr(
        "nous.api.http.routers.persona.persona_crud._do_create_persona", fake_exists
    )
    second = await reg.import_agents(settings, agent_dir)
    assert second.created == []
    assert second.existed == ["fixer", "oracle"]


@pytest.mark.asyncio
async def test_one_failure_does_not_stop_the_rest(
    agent_dir: Path, data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def flaky(persona: str) -> dict:
        if persona == "fixer":
            raise RuntimeError("boom")
        return {"status": "ok", "status_code": 201}

    monkeypatch.setattr(
        "nous.api.http.routers.persona.persona_crud._do_create_persona", flaky
    )
    summary = await reg.import_agents(_settings(data_root), agent_dir)
    assert [f.persona for f in summary.failed] == ["fixer"]
    assert summary.created == ["oracle"], "1 体の失敗で残りを捨てている"


@pytest.mark.asyncio
async def test_existing_agent_yaml_is_never_overwritten(
    agent_dir: Path, data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """手で直した定義を、取り込みが上書きしない。"""
    path = data_root / "config" / "agents" / "fixer" / "agent.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("id: fixer\nname: 手で直した\n", encoding="utf-8")

    async def created(persona: str) -> dict:
        return {"status": "ok", "status_code": 201}

    monkeypatch.setattr(
        "nous.api.http.routers.persona.persona_crud._do_create_persona", created
    )
    await reg.import_agents(_settings(data_root), agent_dir)
    assert "手で直した" in path.read_text(encoding="utf-8")


def _settings(data_root: Path):
    from nous.config.settings import get_settings

    return get_settings().model_copy(update={"data_root": str(data_root)})


# ------------------------------------------------- 取り込み元の解決（実機で踏んだ穴）
def test_agents_dir_falls_back_to_bundled_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """マウントされた agentDir に ``agents/`` が無ければ、焼いた写しを見る。

    実機（/data/pi/agent はホストのマウント）に ``agents/`` が無く、取り込みが
    静かに 0 体になった。空を「定義が無い」と解釈しない。
    """
    mounted = tmp_path / "mounted"
    mounted.mkdir()
    monkeypatch.setenv("NOUS_PI_AGENT_DIR", str(mounted))
    assert reg.resolve_agents_dir() == reg.BUNDLED_AGENTS_DIR

    (mounted / "agents").mkdir()
    assert reg.resolve_agents_dir() == str(mounted / "agents"), "在るならマウント側が正"


def test_agents_dir_explicit_wins(tmp_path: Path) -> None:
    assert reg.resolve_agents_dir(tmp_path) == str(tmp_path)
