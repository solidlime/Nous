"""Read-only state preview (virtual decay + circadian drift), zero DB writes."""

from __future__ import annotations

import copy
from dataclasses import dataclass, is_dataclass, replace
from datetime import datetime, tzinfo
from typing import TYPE_CHECKING, Any

from nous.domain.persona.body_decay import compute_body_state_decay
from nous.domain.persona.circadian import decide_drift
from nous.domain.persona.emotion_decay import (
    compute_emotion_decay,
    compute_rumination_multiplier,
    compute_secondary_emotion_decay,
)
from nous.domain.shared.time_utils import ensure_aware, get_now

if TYPE_CHECKING:
    from nous.domain.persona.entities import EmotionRecord, PersonaState

_BODY_DECAY_FIELDS = ("fatigue", "warmth", "arousal", "heart_rate", "pain")

CONTEXT_NOTE_TTL_HOURS = 12.0


def is_persona_info_fresh(state: Any, key: str, now: datetime) -> bool:
    """persona_info の値がまだ現在の文脈に有効か（context_note / context_note:* のみ TTL あり）。"""
    if key != "context_note" and not key.startswith("context_note:"):
        return True
    updated_map = getattr(state, "persona_info_updated_at", None)
    ts = updated_map.get(key) if isinstance(updated_map, dict) else None
    if not isinstance(ts, datetime):
        return True
    age_hours = (ensure_aware(now) - ensure_aware(ts)).total_seconds() / 3600.0
    return age_hours <= CONTEXT_NOTE_TTL_HOURS


@dataclass(frozen=True)
class StatePreview:
    state: PersonaState
    drift_reason: str | None = None
    decay_note: str = ""
    emotion_history: tuple[EmotionRecord, ...] | None = None


def _aware(dt: datetime, tz: tzinfo | None) -> datetime:
    return dt.replace(tzinfo=tz) if dt.tzinfo is None else dt


def preview_state_at(
    state: PersonaState,
    *,
    now: datetime | None = None,
    last_activity: datetime | None = None,
    emotion_history: list[EmotionRecord] | None = None,
) -> StatePreview:
    """Preview decayed/drifted persona state without mutating the input or DB."""
    history = emotion_history or []
    preview = replace(state) if is_dataclass(state) and not isinstance(state, type) else copy.copy(state)

    moment = now or get_now()
    decay_note = ""
    drift_reason: str | None = None

    last_conv = getattr(state, "last_conversation_time", None)
    if isinstance(last_conv, datetime):
        last_conv_aware = _aware(last_conv, moment.tzinfo)
        elapsed_hours = (moment - last_conv_aware).total_seconds() / 3600.0
        if elapsed_hours > 0:
            before_intensity = float(getattr(preview, "emotion_intensity", 0.0) or 0.0)
            if before_intensity > 0.0:
                before_emotion = str(getattr(preview, "emotion", "neutral") or "neutral")
                rumination = compute_rumination_multiplier(before_emotion, history, now=moment)
                after_emotion, after_intensity = compute_emotion_decay(
                    intensity=before_intensity,
                    elapsed_hours=elapsed_hours,
                    emotion=before_emotion,
                    rumination_multiplier=rumination,
                )
                preview.emotion = after_emotion
                preview.emotion_intensity = after_intensity
                if after_emotion != before_emotion:
                    decay_note = f"{before_emotion}の気配が薄れた（{after_emotion}）"
                elif abs(before_intensity - after_intensity) >= 0.15:
                    decay_note = f"{before_emotion}が少し落ち着いた"

            sec_emotion = getattr(preview, "secondary_emotion", None)
            raw_sec_int = getattr(preview, "secondary_emotion_intensity", 0.0)
            try:
                sec_int = float(raw_sec_int or 0.0)
            except (TypeError, ValueError):
                sec_int = 0.0
            new_sec, new_sec_int = compute_secondary_emotion_decay(sec_emotion, sec_int, elapsed_hours)
            preview.secondary_emotion = new_sec
            preview.secondary_emotion_intensity = new_sec_int

            body_updates = compute_body_state_decay(preview, elapsed_hours, now=moment)
            for key in _BODY_DECAY_FIELDS:
                if key in body_updates:
                    try:
                        setattr(preview, key, float(body_updates[key]))
                    except (TypeError, ValueError):
                        continue

    stamps: list[datetime] = []
    if isinstance(last_activity, datetime):
        stamps.append(_aware(last_activity, moment.tzinfo))
    if isinstance(last_conv, datetime):
        stamps.append(_aware(last_conv, moment.tzinfo))
    if stamps:
        activity_ref = max(stamps)
        activity_hours = (moment - activity_ref).total_seconds() / 3600.0
        raw_fatigue = getattr(preview, "fatigue", None)
        fatigue = (
            float(raw_fatigue) if isinstance(raw_fatigue, (int, float)) and not isinstance(raw_fatigue, bool) else None
        )
        decision = decide_drift(
            now=moment,
            hours_since_activity=activity_hours,
            place=getattr(preview, "environment", None),
            fatigue=fatigue,
        )
        if decision is not None:
            preview.environment = decision.place
            drift_reason = decision.reason

    return StatePreview(
        state=preview,
        drift_reason=drift_reason,
        decay_note=decay_note,
        emotion_history=tuple(emotion_history) if emotion_history is not None else None,
    )
