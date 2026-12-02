"""互換の再輸出。定義は ``nous.models.persona`` に移した（S4 / kanban #206）。

新しいコードは ``from nous.models import PersonaState`` を使う。
"""

from __future__ import annotations

from nous.models.persona import BodyStateRecord, ContextEntry, EmotionRecord, PersonaState

__all__ = ["BodyStateRecord", "ContextEntry", "EmotionRecord", "PersonaState"]
