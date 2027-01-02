"""Emotion <-> body coupling (Track 2): affect shifts physiology and fatigue modulates affect."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nous.domain.value_objects import normalize_emotion

if TYPE_CHECKING:
    from nous.domain.persona.entities import PersonaState

_HIGH_AROUSAL_NEGATIVE = frozenset({"anger", "fear", "anxiety", "frustration", "disgust"})
_HIGH_AROUSAL_POSITIVE = frozenset({"excitement", "joy", "awe", "surprise"})
_LOW_AROUSAL_NEGATIVE = frozenset({"sadness", "grief", "loneliness", "shame", "guilt"})
_WARM_AFFECTIONATE = frozenset({"love", "gratitude", "trust", "relief", "contentment"})

_DAMPENED_POSITIVE = frozenset({"joy", "excitement", "awe", "curiosity"})
_AMPLIFIED_NEGATIVE = frozenset({"frustration", "anxiety", "sadness", "anger"})


def _to_float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _mapping_for(name: str) -> dict[str, float]:
    if name in _HIGH_AROUSAL_NEGATIVE:
        return {"arousal": 0.08, "heart_rate": 0.06, "fatigue": 0.03}
    if name in _HIGH_AROUSAL_POSITIVE:
        return {"arousal": 0.07, "heart_rate": 0.04, "warmth": 0.03}
    if name in _LOW_AROUSAL_NEGATIVE:
        return {"warmth": -0.04, "fatigue": 0.04}
    if name in _WARM_AFFECTIONATE:
        return {"warmth": 0.05, "arousal": -0.04}
    return {}


def compute_emotion_body_coupling(emotion: str, intensity: float, state: PersonaState) -> dict[str, float]:
    """Map a non-neutral emotion to physiological deltas on initialized metrics only."""
    name = normalize_emotion(emotion)
    if name == "neutral" or intensity < 0.45:
        return {}
    deltas = _mapping_for(name)
    if not deltas:
        return {}
    i = max(0.0, min(1.0, intensity))
    updates: dict[str, float] = {}
    for key, delta in deltas.items():
        cur = _to_float(getattr(state, key, None))
        if cur is None:
            continue
        new_val = round(max(0.0, min(1.0, cur + delta * i)), 4)
        if abs(new_val - cur) >= 0.01:
            updates[key] = new_val
    return updates


def apply_body_to_emotion_modulation(emotion: str, intensity: float, state: PersonaState) -> float:
    """Dampen high-arousal positives and amplify irritable/negative emotions under strain."""
    name = normalize_emotion(emotion)
    if name == "neutral":
        return intensity

    fatigue = _to_float(getattr(state, "fatigue", None))
    pain = _to_float(getattr(state, "pain", None))
    fatigue_excess = max(0.0, (fatigue - 0.70) / 0.30) if fatigue is not None and fatigue >= 0.70 else 0.0
    pain_excess = max(0.0, (pain - 0.50) / 0.50) if pain is not None and pain >= 0.50 else 0.0
    strain = max(fatigue_excess, pain_excess)
    if strain <= 0.0:
        return intensity

    if name in _DAMPENED_POSITIVE:
        return round(max(0.0, min(1.0, intensity * (1.0 - 0.25 * strain))), 4)
    if name in _AMPLIFIED_NEGATIVE:
        return round(max(0.0, min(1.0, intensity * (1.0 + 0.15 * strain))), 4)
    return intensity
