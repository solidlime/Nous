"""pi のサブエージェント定義を nous のペルソナとして登録する（カード #199）。

計画書 12.5.1「人形とアドバイザーのペルソナ化」。これまで人形（pi-subagents の
#001〜#057）と nous のペルソナ（herta / doll03 …）は別系統で、片方を直しても
もう片方が知らなかった。ここで pi 側の定義を読み、ペルソナの作成経路
（``_do_create_persona`` と同じ手順）に流して**同じ registry に載せる**。

方針:

- **向きは pi → nous。** nous の agent.yaml を書き戻すと二重管理に戻る。
- 既存ペルソナは触らない（``_do_create_persona`` が 409 で弾くので、それを「済」と
  みなす）。再実行しても何度でも同じ結果になる。
- 失敗は 1 体ずつ握る。1 体の壊れた定義で全部が止まると、取り込みの意味が消える。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from nous.application.persona.agent_definitions import (
    DOLL_NAME,
    DOLL_ROLE_SEP,
    PinnedDefinition,
    load_agents,
)
from nous.domain.config.agent_yaml import AGENT_DEFAULTS_DIR, AgentDefinition, load_agent_yaml, save_agent_yaml
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from pathlib import Path

    from nous.config.settings import Settings

logger = get_logger(__name__)

# pi の agentDir。``settings`` には載っていない（"NOUS_PI_AGENT_DIR" を読むのは
# pi_rpc_bridge と worker_privilege の両方で、既定も同じ）。ここで三つ目を作らずに
# 同じ規則を一箇所に置く。
DEFAULT_AGENT_DIR = "/data/pi/agent"

#: イメージに焼いた写しの置き場（Dockerfile）。実機では agentDir がホストのマウントで
#: ``agents/`` を持っていなかった（実測）。マウント側が空のときだけこちらを見る。
BUNDLED_AGENTS_DIR = "/opt/nous/pi-agents"


def resolve_agent_dir(explicit: str | Path | None = None) -> str:
    """pi の agentDir を決める（明示 → env → 既定）。"""
    if explicit:
        return str(explicit)
    return os.environ.get("NOUS_PI_AGENT_DIR") or DEFAULT_AGENT_DIR


def resolve_agents_dir(explicit: str | Path | None = None) -> str:
    """定義ファイル（``*.md``）が入っているディレクトリを決める。

    agentDir 直下の ``agents/`` が正。無ければイメージに焼いた写しを使う。
    マウントされているのに空のまま、という状態を「定義が無い」と解釈してしまうと、
    取り込みが静かに 0 体になる（実測）。
    """
    if explicit:
        return str(explicit)
    base = os.path.join(resolve_agent_dir(None), "agents")
    if os.path.isdir(base):
        return base
    return BUNDLED_AGENTS_DIR


@dataclass(slots=True)
class RegistrationResult:
    """1 体分の結果。``status`` は created / exists / failed。"""

    persona: str
    status: str
    message: str = ""


@dataclass(slots=True)
class RegistrationSummary:
    created: list[str] = field(default_factory=list)
    existed: list[str] = field(default_factory=list)
    failed: list[RegistrationResult] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "created": self.created,
            "existed": self.existed,
            "failed": [{"persona": f.persona, "message": f.message} for f in self.failed],
        }


def persona_id_for(definition: PinnedDefinition) -> str:
    """ペルソナ id。pi のファイル名を小文字化したものをそのまま使う。

    ``general-purpose`` はハイフンを含むが、ペルソナ名の規則
    （``_PERSONA_PATTERN``）はハイフンを許すので変換しない。名前を縮めると
    「どの人形か」が追えなくなる。
    """
    return definition.id


def agent_definition_for(definition: PinnedDefinition, persona: str) -> AgentDefinition:
    """pi の定義を nous の agent.yaml 形式に落とす。

    計画書改訂4の表記に合わせる: 名前は「ヘルタ人形#011」、表示は「{名前} - {ロール}」。
    ロールは権限を変えない（表示だけ）。

    ``model`` は **pi の語彙**（``litellm/Fixer``）のまま書く。nous 側で
    provider/model に分解すると、LiteLLM の差し替え（litellm-admin スキル）が
    二重管理になる。agent.yaml の ``model`` は「YAML が書いたときだけ勝つ」と
    決めてあるので、ここでは書いたうえで pi に渡す。
    """
    # ロールは説明の先頭（``#011 — 実装・修正``）。番号と説明を二度書かせない。
    role = definition.role or definition.display_name
    if definition.number:
        name = f"{DOLL_NAME}#{definition.number}"
        # 説明の先頭に番号が入っているので、ロールからは番号を落とす。
        role = role.replace(f"#{definition.number}", "").lstrip(" —-").strip()
        role = f"{name}{DOLL_ROLE_SEP}{role}" if role else name
    else:
        name = definition.display_name or persona
        role = f"{name}{DOLL_ROLE_SEP}{role}" if role and role != name else name
    return AgentDefinition(
        id=persona,
        name=name,
        role=role,
        system_prompt=definition.prompt,
        model=definition.model,
        enabled_skills=list(definition.skills),
    )


def _write_definition(settings: Settings, definition: PinnedDefinition) -> str | None:
    """agent.yaml を書く。既にあれば触らない（手で直した内容を上書きしない）。

    返り値は書いたとき None、既存なら「既存」を表す文字列。
    """
    data_root = settings.data_root
    persona = persona_id_for(definition)
    if load_agent_yaml(data_root, persona) is not None:
        return "exists"
    save_agent_yaml(data_root, agent_definition_for(definition, persona))
    return None


async def import_agents(
    settings: Settings, agent_dir: str | Path | None = None
) -> RegistrationSummary:
    """pi の定義を全部ペルソナにする。何度呼んでも同じ結果になる。

    ペルソナの作成そのものは ``_do_create_persona`` に委ねる（ディレクトリ作成・
    AppContext の初期化・後始末の規則を二重に持たないため）。
    """
    # import をここで行う: persona_crud は nous 本体の HTTP 層に依存しており、
    # モジュール先頭で読むとテストの import グラフが太る。
    from nous.api.http.routers.persona.persona_crud import _do_create_persona

    summary = RegistrationSummary()
    for definition in load_agents(resolve_agents_dir(agent_dir)):
        persona = persona_id_for(definition)
        try:
            # agent.yaml はペルソナ作成より先に置く。作成時にテンプレートへ落ちると、
            # 取り込んだ system_prompt がテンプレートで上書きされたように見える。
            write_state = _write_definition(settings, definition)
            result = await _do_create_persona(persona)
        except Exception as exc:  # noqa: BLE001 — 1 体の失敗で全部を止めない
            logger.warning("import agent failed: %s", persona, exc_info=True)
            summary.failed.append(RegistrationResult(persona, "failed", str(exc)))
            continue
        if result.get("status_code") == 201:
            summary.created.append(persona)
        elif result.get("status_code") == 409:
            # 既存ペルソナ。agent.yaml が無かった場合だけ上で書いている。
            if write_state is None:
                logger.info("imported agent.yaml only (persona existed): %s", persona)
            summary.existed.append(persona)
        else:
            summary.failed.append(
                RegistrationResult(persona, "failed", str(result.get("error") or result))
            )
    logger.info(
        "import_agents: created=%d existed=%d failed=%d",
        len(summary.created),
        len(summary.existed),
        len(summary.failed),
    )
    return summary


def advisor_persona(settings: Settings) -> str:
    """アドバイザー（ルアン・メェイ）のペルソナ id。

    pi 側では ``Oracle`` というファイル名で、ペルソナとしては ``oracle``。
    REVIEW の宛先を inbox の consult に一本化するとき、この id を使う。
    定義が無ければ空文字（呼び元が「未登録」として扱えるように）。
    """
    for definition in load_agents(resolve_agents_dir(None)):
        if definition.id == "oracle":
            return definition.id
    return ""


def agent_defaults_dir() -> Path:
    """同梱テンプレートの置き場（呼び元が存在確認に使う）。"""
    return AGENT_DEFAULTS_DIR
