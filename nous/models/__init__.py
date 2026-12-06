"""ペルソナ・セッション・イベント・記憶の型 — 唯一の定義場所（S4 / kanban #206）。

これまで型が `nous/domain/*/entities.py` に散らばり、API 層は dict を組み立てて
同じものを二重に表現していた。定義をここへ寄せ、`nous/domain/*/entities.py` は
再輸出だけにしてある（既存の import 経路はそのまま動く）。
"""

from __future__ import annotations

from nous.models.memory import (
    INTIMATE_TERMS,
    MODALITY_BY_SOURCE_TYPE,
    STATE_MARKER_PREFIXES,
    VALID_KINDS,
    VALID_MODALITIES,
    VALID_SOURCE_TYPES,
    Memory,
    is_intimate,
    is_state_marker,
)
from nous.models.persona import BodyStateRecord, ContextEntry, EmotionRecord, PersonaState
from nous.models.session import SessionEvent

__all__ = [
    "INTIMATE_TERMS",
    "MODALITY_BY_SOURCE_TYPE",
    "STATE_MARKER_PREFIXES",
    "VALID_KINDS",
    "VALID_MODALITIES",
    "VALID_SOURCE_TYPES",
    "BodyStateRecord",
    "ContextEntry",
    "EmotionRecord",
    "Memory",
    "PersonaState",
    "SessionEvent",
    "is_intimate",
    "is_state_marker",
]
