"""記憶の型 — 唯一の定義場所。

`nous.domain.memory.entities` はここから再輸出する（既存の import 経路を保つため）。
新しいコードは `nous.models` から引く。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime  # noqa: TC003  # 実行時に get_type_hints が型を評価するため必要

VALID_KINDS = frozenset(["episodic", "semantic", "procedural", "prospective"])

# 瞬間の状態を表す内部マーカー（kanban #215）。これは**記憶ではない**。
# 状態は ``persona_state`` の欄にあり、``context_loader`` が別経路で注入する。
# 同じ記憶表に座ると、短文で内容が似通うためベクトル近傍を埋めて実記憶を押し出す
# （本番 herta 2,329 件で 377 件＝16%。「私のことどう思ってるの」の候補 17 件中
# 16 件がこれだった）。保存側と想起側の両方が同じ判定を使う（片方だけ直すと再発する）。
STATE_MARKER_PREFIXES = ("mental_state:", "physical_state:")


def is_state_marker(content: str) -> bool:
    """瞬間の状態を表す内部マーカーか（記憶として保存・想起してはいけない）。"""
    return str(content or "").lstrip().startswith(STATE_MARKER_PREFIXES)


# 機微な回想（性的な語彙）の判定語（#256）。狭く取る: 「抱」「胸」のような一語は
# ``抱える`` ``胸をなでおろす`` で誤爆するので使わない。
INTIMATE_TERMS = (
    "キス",
    "快感",
    "気持ちよ",
    "挿入",
    "絶頂",
    "射精",
    "性的",
    "興奮",
    "濡れ",
    "舐め",
    "喘ぎ",
    "裸",
    "おっぱい",
    "フェラ",
    "セックス",
    "発情",
    "媚薬",
    "孕んじゃ",
    "孕ませ",
    "妊娠",
    "子を授か",
    "子を持た",
    "種付け",
    "中出し",
    "愛し合",
)


def is_intimate(text: str) -> bool:
    """機微な（性的な）回想か。問いと記憶の両方に同じ判定を使う（#256）。"""
    s = str(text or "")
    return any(term in s for term in INTIMATE_TERMS)


VALID_SOURCE_TYPES = frozenset(
    [
        "user_stated",
        "user_implied",
        "llm_inferred",
        "tool_output",
        # 旧 consolidation worker は 2026-11 に撤去済み。
        # 過去データの読み出し・掃除専用に値だけ残す。
        "consolidated",
        "reflected",
        "system",
    ]
)

# audit C4 — provenance modality. ``source_type`` is the single stored source of
# truth for provenance; modality is *derived* from it so the two can never drift
# apart (a second stored column would duplicate the same dimension).
VALID_MODALITIES = frozenset(["observed", "inferred", "llm_summary", "reflection"])
MODALITY_BY_SOURCE_TYPE: dict[str, str] = {
    "user_stated": "observed",
    "tool_output": "observed",
    "system": "observed",
    "user_implied": "inferred",
    "llm_inferred": "inferred",
    "consolidated": "llm_summary",
    "reflected": "reflection",
}


@dataclass
class Memory:
    """A single memory entry."""

    key: str
    content: str
    created_at: datetime
    updated_at: datetime
    importance: float = 0.5
    emotion: str = "neutral"
    emotion_intensity: float = 0.0
    tags: list[str] = field(default_factory=list)
    privacy_level: str = "internal"
    physical_state: str | None = None
    mental_state: str | None = None
    environment: str | None = None
    relationship_status: str | None = None
    source_context: str | None = None
    related_keys: list[str] = field(default_factory=list)
    summary_ref: str | None = None
    equipped_items: str | None = None
    access_count: int = 0
    last_accessed: datetime | None = None
    body_state: dict[str, float] | None = None
    state_snapped_at: datetime | None = None
    lifecycle_status: str = "active"
    last_consumed_at: datetime | None = None  # ワンショット消費用タイムスタンプ
    # kind-related fields (Chunk 1.1)
    kind: str = "semantic"  # episodic | semantic | procedural | prospective
    episodic_time: str | None = None
    episodic_place: str | None = None
    episodic_people: str | None = None  # JSON array
    # temporal validity fields (bi-temporal memory model)
    valid_from: datetime | None = None  # when this memory became valid
    valid_until: datetime | None = None  # None = currently valid
    superseded_by: str | None = None  # key of the newer memory that closed this window

    # source provenance fields (Chunk 1.4)
    source_type: str = (
        "user_stated"  # user_stated | user_implied | llm_inferred | tool_output | consolidated | reflected
    )
    confidence: float = 1.0
    derived_from: str | None = None  # JSON array of source memory keys

    def __post_init__(self) -> None:
        if self.kind not in VALID_KINDS:
            raise ValueError(f"Invalid kind: {self.kind}. Must be one of {VALID_KINDS}")
        if self.source_type not in VALID_SOURCE_TYPES:
            raise ValueError(f"Invalid source_type: {self.source_type}")

    @property
    def modality(self) -> str:
        """Provenance modality (audit C4): observed / inferred / llm_summary / reflection."""
        return MODALITY_BY_SOURCE_TYPE.get(self.source_type, "inferred")
