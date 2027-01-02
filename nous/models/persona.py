"""ペルソナの型 — 唯一の定義場所。

`nous.domain.persona.entities` はここから再輸出する（既存の import 経路を保つため）。
新しいコードは `nous.models` から引く。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class PersonaState:
    """Current persona state snapshot."""

    persona: str
    emotion: str = "neutral"
    emotion_intensity: float = 0.0
    secondary_emotion: str | None = None
    secondary_emotion_intensity: float = 0.0
    physical_state: str | None = None
    mental_state: str | None = None
    environment: str | None = None
    relationship_status: str | None = None
    appearance: str | None = None
    fatigue: float | None = None
    warmth: float | None = None
    arousal: float | None = None
    heart_rate: float | None = None
    pain: float | None = None
    user_info: dict = field(default_factory=dict)
    persona_info: dict = field(default_factory=dict)
    last_conversation_time: datetime | None = None
    last_state_update: datetime | None = None
    #: 抽出が状態を見た時刻。``last_state_update``（値が変わった時刻）とは別物で、
    #: 「確認したが変化なし」と「実行していない」を区別するために持つ（計画書 12.5.6）。
    last_checked_at: datetime | None = None
    state_updated_at: dict[str, datetime] = field(default_factory=dict)
    persona_info_updated_at: dict[str, datetime] = field(default_factory=dict)


@dataclass
class ContextEntry:
    """Bi-temporal state entry."""

    persona: str
    key: str
    value: str
    valid_from: datetime
    valid_until: datetime | None = None
    change_source: str | None = None


@dataclass
class EmotionRecord:
    """Emotion history event."""

    id: int | None = None
    emotion: str = "neutral"
    intensity: float = 0.5
    timestamp: datetime = field(default_factory=datetime.now)
    trigger_memory_key: str | None = None
    context: str | None = None


@dataclass
class BodyStateRecord:
    """Body state history event."""

    id: int | None = None
    persona: str | None = None
    fatigue: float | None = None
    warmth: float | None = None
    arousal: float | None = None
    heart_rate: float | None = None
    pain: float | None = None
    timestamp: datetime = field(default_factory=datetime.now)
    context: str | None = None
