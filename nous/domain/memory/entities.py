"""互換の再輸出。定義は ``nous.models.memory`` に移した（S4 / kanban #206）。

新しいコードは ``from nous.models import Memory`` を使う。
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

__all__ = [
    "INTIMATE_TERMS",
    "MODALITY_BY_SOURCE_TYPE",
    "STATE_MARKER_PREFIXES",
    "VALID_KINDS",
    "VALID_MODALITIES",
    "VALID_SOURCE_TYPES",
    "Memory",
    "is_intimate",
    "is_state_marker",
]
