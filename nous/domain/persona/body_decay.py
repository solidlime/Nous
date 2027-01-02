"""BodyStateDecay: 時間経過による身体状態の自然な変化ロジック。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from nous.domain.persona.body_state import extract_body_metrics
from nous.domain.persona.decay import compute_exponential_decay
from nous.domain.shared.result import Success

if TYPE_CHECKING:
    from nous.domain.persona.entities import PersonaState
    from nous.domain.persona.service import PersonaService

logger = logging.getLogger(__name__)


# 身体状態の減衰設定: decay_hours で目標値へ半減
# fatigue: 休息で徐々に回復 (0.0 へ)
# warmth: 常温へ (0.5 へ)
# arousal: 安静時へ (0.0 へ)
_BODY_DECAY_CFG = {
    "fatigue": {"target": 0.0, "half_life_hours": 4.0},
    "warmth": {"target": 0.5, "half_life_hours": 2.0},
    "arousal": {"target": 0.0, "half_life_hours": 1.5},
    "heart_rate": {"target": 0.5, "half_life_hours": 1.0},
    "pain": {"target": 0.0, "half_life_hours": 2.0},
}


def compute_body_decay(current_value: float, target: float, half_life_hours: float, elapsed_hours: float) -> float:
    """指数関数的減衰で目標値に近づける。"""
    return compute_exponential_decay(current_value, target, half_life_hours, elapsed_hours, threshold=0.01)


def _split_sleep_awake_hours(start: datetime, end: datetime) -> tuple[float, float]:
    """Split [start, end] into sleep (00:00-07:00) and awake hours, 15-min steps, cap 168h."""
    if start.tzinfo is None and end.tzinfo is not None:
        start = start.replace(tzinfo=end.tzinfo)
    elif end.tzinfo is None and start.tzinfo is not None:
        end = end.replace(tzinfo=start.tzinfo)
    total_hours = (end - start).total_seconds() / 3600.0
    if total_hours <= 0:
        return 0.0, 0.0
    cap = min(total_hours, 168.0)
    sleep_hours = 0.0
    awake_hours = 0.0
    step = timedelta(minutes=15)
    t = start
    elapsed = 0.0
    while elapsed < cap:
        chunk = min(0.25, cap - elapsed)
        if 0 <= t.hour < 7:
            sleep_hours += chunk
        else:
            awake_hours += chunk
        t += step
        elapsed += 0.25
    return sleep_hours, awake_hours


def _awake_fatigue_baseline(hour: int) -> float:
    """Awake-time fatigue baseline for Process S accumulation."""
    if 7 <= hour < 12:
        return 0.10
    if 12 <= hour < 18:
        return 0.18
    if 18 <= hour < 22:
        return 0.28
    if 22 <= hour < 24:
        return 0.42
    return 0.15


def compute_body_state_decay(
    state: PersonaState,
    elapsed_hours: float,
    *,
    now: datetime | None = None,
) -> dict[str, str]:
    """
    経過時間に基づいて body_state の減衰値を計算。
    {key: new_value_str} の形で返す。変化がないキーは含めない。
    now 未指定は従来の一律指数減衰（後方互換）。
    """
    if elapsed_hours <= 0:
        return {}

    updates: dict[str, str] = {}

    if now is None:
        # fatigue, warmth, arousal, heart_rate, pain が減衰対象
        for key in ("fatigue", "warmth", "arousal", "heart_rate", "pain"):
            current_raw = getattr(state, key, None)
            if current_raw is None or isinstance(current_raw, bool):
                continue
            try:
                current = float(current_raw)
            except (ValueError, TypeError):
                continue

            cfg = _BODY_DECAY_CFG[key]
            new_value = compute_body_decay(current, cfg["target"], cfg["half_life_hours"], elapsed_hours)

            if abs(new_value - current) > 0.01:
                updates[key] = str(new_value)
        return updates

    start = now - timedelta(hours=max(0.0, elapsed_hours))
    sleep_hours, awake_hours = _split_sleep_awake_hours(start, now)

    for key in ("fatigue", "warmth", "arousal", "heart_rate", "pain"):
        current_raw = getattr(state, key, None)
        if current_raw is None or isinstance(current_raw, bool):
            continue
        try:
            current = float(current_raw)
        except (ValueError, TypeError):
            continue

        if key == "fatigue":
            val = current
            if sleep_hours > 0:
                val = compute_body_decay(val, 0.0, 2.5, sleep_hours)
            if awake_hours > 0:
                baseline = _awake_fatigue_baseline(now.hour)
                if val > baseline:
                    val = compute_body_decay(val, baseline, 5.0, awake_hours)
                elif val < baseline and awake_hours >= 1.0:
                    val = min(baseline, val + 0.025 * awake_hours)
            new_value = max(0.0, min(1.0, val))
        elif key == "arousal":
            val = current
            if sleep_hours > 0:
                val = compute_body_decay(val, 0.0, 0.75, sleep_hours)
            if awake_hours > 0:
                val = compute_body_decay(val, 0.0, 1.5, awake_hours)
            new_value = max(0.0, min(1.0, val))
        elif key == "heart_rate":
            val = current
            if sleep_hours > 0:
                val = compute_body_decay(val, 0.45, 1.0, sleep_hours)
            if awake_hours > 0:
                val = compute_body_decay(val, 0.5, 1.0, awake_hours)
            new_value = max(0.0, min(1.0, val))
        elif key == "warmth":
            new_value = max(0.0, min(1.0, compute_body_decay(current, 0.5, 2.0, elapsed_hours)))
        else:  # pain
            new_value = max(0.0, min(1.0, compute_body_decay(current, 0.0, 2.0, elapsed_hours)))

        new_value = round(new_value, 4)
        if abs(new_value - current) > 0.01:
            updates[key] = str(new_value)

    return updates


def compute_turn_body_load(
    state: PersonaState,
    *,
    tool_count: int = 0,
    text_chars: int = 0,
) -> dict[str, float]:
    """Per-turn fatigue load from tool calls and text volume."""
    raw = getattr(state, "fatigue", None)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        current = float(raw)
    elif tool_count > 0 or text_chars >= 200:
        current = 0.0
    else:
        return {}

    delta = 0.015 + min(0.03, max(0, tool_count) * 0.005) + (0.01 if text_chars >= 1200 else 0.0)
    new_fatigue = round(min(0.95, current + delta), 4)
    return {"fatigue": new_fatigue} if new_fatigue > current else {}


async def apply_body_decay_if_needed(
    persona_service: PersonaService,
    persona: str,
    state: PersonaState,
) -> bool:
    """
    PersonaState の last_conversation_time から経過時間を計算し、
    必要であれば身体状態を減衰させて SQLite に永続化する。
    変化があった場合は True を返す。
    """
    from nous.domain.shared.time_utils import get_now

    last_conv = state.last_conversation_time
    if last_conv is None:
        return False

    now = get_now()
    elapsed_hours = (now - last_conv).total_seconds() / 3600.0

    # Any: ``**updates`` を ``update_physical_state`` に展開するため。
    # dict[str, str] のままだと mypy が「expected_revisions に str が来る」と読む。
    updates: dict[str, Any] = compute_body_state_decay(state, elapsed_hours, now=now)
    if not updates:
        return False

    # Record body state BEFORE decay
    before_body = extract_body_metrics(state)
    persona_service.record_body_state(persona, before_body, context="before_body_decay")

    try:
        result = persona_service.update_physical_state(persona, **updates)
        if isinstance(result, Success):
            logger.info(
                "BodyDecay: %s (elapsed=%.1fh)",
                ", ".join(f"{k}={v}" for k, v in updates.items()),
                elapsed_hours,
            )
            # Record body state AFTER decay (re-read fresh state)
            after_result = persona_service.get_context(persona)
            if isinstance(after_result, Success):
                after_state = after_result.value
                after_body = extract_body_metrics(after_state)
                persona_service.record_body_state(persona, after_body, context="after_body_decay")
            return True
        logger.warning("BodyDecay: update_physical_state failed: %s", result.error)
    except Exception as e:
        logger.warning("BodyDecay: unexpected error: %s", e)
    return False
