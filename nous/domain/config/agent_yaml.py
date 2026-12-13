"""agent.yaml — エージェント定義の正本。

ペルソナの system_prompt / role / スキル・ツール設定は
<code>{data_root}/config/agents/{persona}/agent.yaml</code> を正本とし、
config.json 側の同名列は旧形式（migration で畳む）として扱う。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError

logger = logging.getLogger(__name__)

# config/agent-defaults/<id>/ : 初回作成時だけ使うテンプレート置き場（リポジトリ同梱）。
AGENT_DEFAULTS_DIR = Path(__file__).resolve().parents[3] / "config" / "agent-defaults"


class AgentDefinition(BaseModel):
    """agent.yaml 1 ファイル分のエージェント定義。"""

    id: str
    name: str = ""
    role: str = ""
    # キャラチップ（顔）。assets/char-<face>.webp のステム。空＝画面側の自動割り当て。
    face: str = ""
    system_prompt: str = ""
    # 計画書8章の `GET /api/agents` 契約(id/name/role/status/model/tools/skills)が要求する列。
    # 値は Pi のモデル ID(`provider/id` 形式。例 `litellm/Fixer`)。Pi に渡すので
    # チャット設定の provider/model と別の語彙であり、**YAML が書いたときだけ勝つ**。
    model: str = ""
    enabled_skills: list[str] = Field(default_factory=list)
    disabled_tools: list[str] = Field(default_factory=list)


def agent_yaml_path(data_root: str | Path, persona: str) -> Path:
    return Path(data_root) / "config" / "agents" / persona / "agent.yaml"


def load_agent_yaml(data_root: str | Path, persona: str) -> AgentDefinition | None:
    """YAML を読む。不在・破損は None（例外は投げない）。"""
    path = agent_yaml_path(data_root, persona)
    if not path.exists():
        return None
    try:
        data: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            msg = f"root must be a mapping, got {type(data).__name__}"
            raise ValueError(msg)
        data.setdefault("id", persona)
        return AgentDefinition(**data)
    except (OSError, ValueError, yaml.YAMLError, ValidationError) as e:
        logger.warning("Corrupted agent.yaml for '%s': %s", persona, e)
        return None


def save_agent_yaml(data_root: str | Path, definition: AgentDefinition) -> None:
    """アトミック書き込み (tmp → os.replace)。未設定キーは書かない（config.json の値を消さない）。"""
    path = agent_yaml_path(data_root, definition.id)
    path.parent.mkdir(parents=True, exist_ok=True)  # pi-lens-ignore: ast-grep:unchecked-throwing-call-python
    tmp_path = path.with_name(path.name + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:  # pi-lens-ignore: ast-grep:unchecked-throwing-call-python
        yaml.safe_dump(definition.model_dump(exclude_unset=True), f, allow_unicode=True, sort_keys=False)
    os.replace(tmp_path, path)


def migrate_system_prompt(data_root: str | Path, persona: str) -> bool:
    """config.json の system_prompt を agent.yaml へ移し、config.json から鍵を消す。

    agent.yaml が既にある / system_prompt が空 / config.json が無い場合は何もしない。
    何か移したら True。
    """
    if agent_yaml_path(data_root, persona).exists():
        return False
    config_path = Path(data_root) / "persona" / persona / "config.json"
    try:
        data: Any = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict):
        return False
    prompt = data.get("system_prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return False

    save_agent_yaml(data_root, AgentDefinition(id=persona, name=persona, system_prompt=prompt))
    del data["system_prompt"]
    tmp_path = config_path.with_name(config_path.name + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:  # pi-lens-ignore: ast-grep:unchecked-throwing-call-python
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, config_path)
    logger.info("Migrated system_prompt of '%s' from config.json to agent.yaml", persona)
    return True


def create_agent_yaml(data_root: str | Path, persona: str) -> None:
    """初回作成時のみ agent.yaml を置く。既存なら触らない（利用者の変更を上書きしない）。"""
    path = agent_yaml_path(data_root, persona)
    if path.exists():
        return
    template = AGENT_DEFAULTS_DIR / persona / "agent.yaml"
    if template.exists():
        path.parent.mkdir(parents=True, exist_ok=True)  # pi-lens-ignore: ast-grep:unchecked-throwing-call-python
        shutil.copyfile(template, path)
        return
    save_agent_yaml(data_root, AgentDefinition(id=persona, name=persona))
