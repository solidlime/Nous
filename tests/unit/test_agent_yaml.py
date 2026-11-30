"""agent.yaml（エージェント定義の正本）と config.json の読み分け。"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from nous.domain.config import agent_yaml
from nous.domain.config.agent_yaml import (
    AgentDefinition,
    agent_yaml_path,
    create_agent_yaml,
    load_agent_yaml,
    migrate_system_prompt,
    save_agent_yaml,
)
from nous.domain.config.chat_config import ChatConfig, ChatConfigFileRepository

if TYPE_CHECKING:
    from pathlib import Path


def _write_config_json(data_root: Path, persona: str, data: dict) -> Path:
    path = data_root / "persona" / persona / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_no_yaml_uses_config_json_system_prompt(tmp_path):
    """YAML が無ければ従来通り config.json の system_prompt（後方互換）。"""
    data_root = tmp_path / "data"
    _write_config_json(data_root, "p", {"persona": "p", "system_prompt": "from json"})
    cfg = ChatConfigFileRepository(str(data_root)).get("p")
    assert cfg.system_prompt == "from json"
    assert cfg.role == ""


def test_yaml_overrides_config_json(tmp_path):
    """YAML があれば system_prompt / role は YAML が正本。"""
    data_root = tmp_path / "data"
    _write_config_json(data_root, "p", {"persona": "p", "system_prompt": "old"})
    save_agent_yaml(
        data_root,
        AgentDefinition(id="p", name="P", role="観測者", system_prompt="new", enabled_skills=["wiki"]),
    )
    cfg = ChatConfigFileRepository(str(data_root)).get("p")
    assert cfg.system_prompt == "new"
    assert cfg.role == "観測者"
    assert cfg.enabled_skills == ["wiki"]


def test_yaml_without_a_field_keeps_config_json_value(tmp_path):
    """YAML に書かれていないキーは config.json の値を消さない。"""
    data_root = tmp_path / "data"
    _write_config_json(data_root, "p", {"persona": "p", "enabled_skills": ["legacy"]})
    save_agent_yaml(data_root, AgentDefinition(id="p", name="P", system_prompt="x"))
    cfg = ChatConfigFileRepository(str(data_root)).get("p")
    assert cfg.system_prompt == "x"
    assert cfg.enabled_skills == ["legacy"]


def test_migrate_moves_system_prompt_out_of_config_json(tmp_path):
    """migrate は YAML を作り、config.json から system_prompt を消す。"""
    data_root = tmp_path / "data"
    config_path = _write_config_json(data_root, "p", {"persona": "p", "system_prompt": "migrated", "model": "m1"})

    assert migrate_system_prompt(data_root, "p") is True

    yaml_path = agent_yaml_path(data_root, "p")
    assert yaml_path.exists()
    assert load_agent_yaml(data_root, "p").system_prompt == "migrated"
    remaining = json.loads(config_path.read_text(encoding="utf-8"))
    assert "system_prompt" not in remaining
    assert remaining["model"] == "m1"
    # 2 回目は何もしない
    assert migrate_system_prompt(data_root, "p") is False


def test_migrate_is_noop_without_system_prompt(tmp_path):
    data_root = tmp_path / "data"
    _write_config_json(data_root, "p", {"persona": "p", "system_prompt": ""})
    assert migrate_system_prompt(data_root, "p") is False
    assert not agent_yaml_path(data_root, "p").exists()


def test_get_preserves_config_json_skills_across_migration(tmp_path):
    """migration で YAML を作っても config.json の enabled_skills を失わない。"""
    data_root = tmp_path / "data"
    _write_config_json(
        data_root, "p", {"persona": "p", "system_prompt": "sp", "enabled_skills": ["a"], "disabled_tools": ["b"]}
    )
    cfg = ChatConfigFileRepository(str(data_root)).get("p")
    assert cfg.system_prompt == "sp"
    assert cfg.enabled_skills == ["a"]
    assert cfg.disabled_tools == ["b"]


def test_corrupt_yaml_returns_none_without_raising(tmp_path):
    data_root = tmp_path / "data"
    path = agent_yaml_path(data_root, "p")
    path.parent.mkdir(parents=True)
    path.write_text("id: [unclosed\n  bad: : :", encoding="utf-8")
    assert load_agent_yaml(data_root, "p") is None
    # 壊れていても config.json 側で動く
    _write_config_json(data_root, "p", {"persona": "p", "system_prompt": "ok"})
    assert ChatConfigFileRepository(str(data_root)).get("p").system_prompt == "ok"


def test_non_mapping_yaml_returns_none(tmp_path):
    data_root = tmp_path / "data"
    path = agent_yaml_path(data_root, "p")
    path.parent.mkdir(parents=True)
    path.write_text("- just\n- a list\n", encoding="utf-8")
    assert load_agent_yaml(data_root, "p") is None


def test_save_and_load_roundtrip(tmp_path):
    data_root = tmp_path / "data"
    save_agent_yaml(data_root, AgentDefinition(id="p", name="P", role="r", system_prompt="s"))
    loaded = load_agent_yaml(data_root, "p")
    assert loaded == AgentDefinition(id="p", name="P", role="r", system_prompt="s")
    assert not list(agent_yaml_path(data_root, "p").parent.glob("*.tmp"))


def test_role_is_on_chat_config():
    assert ChatConfig(persona="p", role="観測者").role == "観測者"
    assert ChatConfig(persona="p").role == ""


def test_create_agent_yaml_uses_template_then_never_overwrites(tmp_path, monkeypatch):
    defaults = tmp_path / "defaults"
    (defaults / "tpl").mkdir(parents=True)
    (defaults / "tpl" / "agent.yaml").write_text("id: tpl\nname: TPL\nrole: 観測者\n", encoding="utf-8")
    monkeypatch.setattr(agent_yaml, "AGENT_DEFAULTS_DIR", defaults)
    data_root = tmp_path / "data"

    create_agent_yaml(data_root, "tpl")
    assert load_agent_yaml(data_root, "tpl").role == "観測者"

    save_agent_yaml(data_root, AgentDefinition(id="tpl", name="c", role="edited"))
    create_agent_yaml(data_root, "tpl")
    assert load_agent_yaml(data_root, "tpl").role == "edited"


def test_create_agent_yaml_without_template_writes_minimal(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_yaml, "AGENT_DEFAULTS_DIR", tmp_path / "none")
    data_root = tmp_path / "data"
    create_agent_yaml(data_root, "brand_new")
    loaded = load_agent_yaml(data_root, "brand_new")
    assert loaded is not None
    assert loaded.id == "brand_new"
    assert loaded.system_prompt == ""
