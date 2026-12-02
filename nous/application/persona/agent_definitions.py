"""pi のサブエージェント定義（``~/.pi/agent/agents/*.md``）を読む。

設計の意図（カード #199 / 計画書 12.5.1）: 人形とペルソナを**同じ正本から**作る。
いまは pi-subagents の人形（#001〜#057）がペルソナと別系統にあり、片方を直しても
もう片方が知らない。ここでは pi 側の frontmatter を読み取り、ペルソナを登録する
（向きは pi → nous。nous 側の agent.yaml を書くと pi の定義と二重管理に戻る）。

**読むだけで、書かない。** 逆方向の同期（nous で作ったペルソナを pi へ配る）は
カードの外。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from nous.infrastructure.logging.structured import get_logger

logger = get_logger(__name__)

# frontmatter は先頭の ``---`` で囲まれた YAML。pi のローダーと同じ形。
_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)

# 人形は番号で呼ぶ（AGENTS.md）。pi の説明の**先頭**に ``#011 — 実装・修正。`` の形で入る。
# 文中の ``#042`` を拾ってはいけない——実測: Oracle の説明 "…は #042 librarian に委ねること"
# から 042 を拾い、ルアン・メェイが「ヘルタ人形#042」になった。人形でないものを人形と呼ぶな。
_NUMBER = re.compile(r"\A#(\d{3})")

#: 番号の無い定義は「名前 — 説明」の形（Oracle）。名前はその前半。
_PERSON_SEP = " — "

#: 計画書改訂4の表示は「{名前} - {ロール}」（例「ヘルタ人形#011 - 実装役」）。
DOLL_NAME = "ヘルタ人形"
DOLL_ROLE_SEP = " - "


@dataclass(frozen=True, slots=True)
class PinnedDefinition:
    """pi 側の 1 エージェント定義。"""

    id: str  # pi のファイル名（小文字化）。ペルソナ id になる
    display_name: str  # frontmatter の display_name（無ければ id）
    description: str
    role: str
    model: str
    tools: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    thinking: str = ""
    prompt: str = ""
    number: str = ""  # 説明から拾えた `#NNN`（無ければ空）


def _split_list(value: Any) -> list[str]:
    """``"a, b"`` / ``["a","b"]`` のどちらでも受ける（pi の定義は両方使う）。"""
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return []


def _role_from(description: str) -> str:
    """説明の先頭（``#011 — 実装・修正。`` の部分）を role として拾う。

    専用のキーが pi 側に無いので、説明からしか取れない。取れなければ空。
    番号の無い定義は ``名前 — 説明`` の形（Oracle）なので、名前の側を捨てる。
    """
    head = description.split("。")[0].strip()
    _, sep, tail = head.partition(_PERSON_SEP)
    return tail.strip() if sep else head


def parse_agent_file(path: Path) -> PinnedDefinition | None:
    """1 ファイルを読む。壊れていても例外は投げない（一覧が全滅する方が困る）。"""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        logger.warning("agent definition unreadable: %s", path, exc_info=True)
        return None
    match = _FRONTMATTER.match(text)
    meta: dict[str, Any] = {}
    if match:
        try:
            loaded = yaml.safe_load(match.group(1))
            if isinstance(loaded, dict):
                meta = loaded
        except yaml.YAMLError:
            logger.warning("agent frontmatter broken: %s", path, exc_info=True)
    prompt = text[match.end() :].strip() if match else text.strip()
    description = str(meta.get("description") or "").strip()
    agent_id = path.stem.lower()
    found = _NUMBER.search(description)
    return PinnedDefinition(
        id=agent_id,
        display_name=str(meta.get("display_name") or path.stem).strip(),
        description=description,
        role=_role_from(description),
        model=str(meta.get("model") or "").strip(),
        tools=_split_list(meta.get("tools")),
        skills=_split_list(meta.get("skills")),
        thinking=str(meta.get("thinking") or "").strip(),
        prompt=prompt,
        number=found.group(1) if found else "",
    )


def load_agents(agent_dir: str | Path | None) -> list[PinnedDefinition]:
    """``agents/`` 配下を全部読む。ディレクトリが無ければ空（落とさない）。"""
    if not agent_dir:
        return []
    root = Path(agent_dir)
    if not root.is_dir():
        logger.info("pi agent dir が無い: %s（人形の取り込みは空）", root)
        return []
    out: list[PinnedDefinition] = []
    for path in sorted(root.glob("*.md")):
        if path.name.lower() in {"readme.md", "settings.md"}:
            continue
        parsed = parse_agent_file(path)
        if parsed is not None:
            out.append(parsed)
    return out
