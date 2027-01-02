"""Track ②: physiology, emotion-body coupling, afterglow and rumination."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest

from nous.domain.persona.body_decay import (
    _split_sleep_awake_hours,
    compute_body_state_decay,
    compute_turn_body_load,
)
from nous.domain.persona.coupling import (
    apply_body_to_emotion_modulation,
    compute_emotion_body_coupling,
)
from nous.domain.persona.emotion_decay import (
    apply_emotion_decay_if_needed,
    compute_emotion_decay,
    compute_rumination_multiplier,
    compute_secondary_emotion_decay,
)
from nous.domain.persona.entities import EmotionRecord, PersonaState
from nous.domain.persona.service import PersonaService
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import get_now
from nous.infrastructure.sqlite.persona_repo import SQLitePersonaRepository

pytestmark = pytest.mark.unit

TZ = get_now().tzinfo


class TestTwoProcessBodyDecay:
    def test_split_sleep_awake_hours_night_window(self) -> None:
        start = datetime(2026, 1, 1, 0, 0, tzinfo=TZ)
        end = datetime(2026, 1, 1, 7, 0, tzinfo=TZ)
        sleep_h, awake_h = _split_sleep_awake_hours(start, end)
        assert sleep_h == pytest.approx(7.0)
        assert awake_h == pytest.approx(0.0)

    def test_sleep_window_recovers_faster_than_awake(self) -> None:
        state = PersonaState(persona="p", fatigue=0.8)
        asleep = compute_body_state_decay(state, 7.0, now=datetime(2026, 1, 2, 7, 0, tzinfo=TZ))
        awake = compute_body_state_decay(state, 7.0, now=datetime(2026, 1, 2, 14, 0, tzinfo=TZ))
        assert float(asleep["fatigue"]) < float(awake["fatigue"])
        assert float(asleep["fatigue"]) < 0.2

    def test_awake_window_accumulates_toward_baseline(self) -> None:
        state = PersonaState(persona="p", fatigue=0.0)
        updates = compute_body_state_decay(state, 5.0, now=datetime(2026, 1, 1, 12, 0, tzinfo=TZ))
        assert "fatigue" in updates
        assert float(updates["fatigue"]) > 0.05

    def test_backward_compatible_without_now(self) -> None:
        state = PersonaState(persona="p", fatigue=0.8)
        updates = compute_body_state_decay(state, 4.0)
        # old uniform half-life 4h -> 0.4
        assert float(updates["fatigue"]) == pytest.approx(0.4, abs=0.01)

    def test_bool_and_non_numeric_values_are_ignored(self) -> None:
        state = cast(
            "PersonaState",
            SimpleNamespace(persona="p", fatigue=True, warmth="bad", arousal=None, heart_rate=False, pain="0.5"),
        )
        updates = compute_body_state_decay(state, 4.0, now=datetime(2026, 1, 1, 12, 0, tzinfo=TZ))
        assert "fatigue" not in updates
        assert "warmth" not in updates
        assert "heart_rate" not in updates
        assert "pain" in updates


class TestTurnBodyLoad:
    def test_no_content_and_no_fatigue_returns_empty(self) -> None:
        state = PersonaState(persona="p")
        assert compute_turn_body_load(state) == {}

    def test_scales_with_tool_count_and_text_length(self) -> None:
        state = PersonaState(persona="p", fatigue=0.1)
        base = compute_turn_body_load(state)["fatigue"]
        more_tools = compute_turn_body_load(state, tool_count=4)["fatigue"]
        long_text = compute_turn_body_load(state, text_chars=1300)["fatigue"]
        assert more_tools > base
        assert long_text > base

    def test_caps_at_095(self) -> None:
        state = PersonaState(persona="p", fatigue=0.94)
        load = compute_turn_body_load(state, tool_count=10, text_chars=2000)
        assert load["fatigue"] == 0.95

    def test_initializes_fatigue_from_none_when_active(self) -> None:
        state = PersonaState(persona="p")
        load = compute_turn_body_load(state, tool_count=1)
        assert load["fatigue"] == pytest.approx(0.02, abs=1e-4)


class TestEmotionBodyCoupling:
    def test_only_initialized_metrics_adjusted(self) -> None:
        state = PersonaState(persona="p", fatigue=0.5, arousal=0.5, heart_rate=0.5, warmth=None)
        coupled = compute_emotion_body_coupling("anger", 0.8, state)
        assert coupled["arousal"] == pytest.approx(0.564, abs=1e-3)
        assert coupled["heart_rate"] == pytest.approx(0.548, abs=1e-3)
        assert coupled["fatigue"] == pytest.approx(0.524, abs=1e-3)
        assert "warmth" not in coupled

    def test_bare_state_returns_empty(self) -> None:
        assert compute_emotion_body_coupling("joy", 0.8, PersonaState(persona="p")) == {}

    def test_low_intensity_and_neutral_inactive(self) -> None:
        state = PersonaState(persona="p", arousal=0.5)
        assert compute_emotion_body_coupling("anger", 0.44, state) == {}
        assert compute_emotion_body_coupling("neutral", 0.9, state) == {}

    @pytest.mark.parametrize(
        ("emotion", "expected"),
        [
            (
                "joy",
                {"arousal": pytest.approx(0.542), "heart_rate": pytest.approx(0.524), "warmth": pytest.approx(0.518)},
            ),
            ("sadness", {"warmth": pytest.approx(0.476), "fatigue": pytest.approx(0.524)}),
            ("love", {"warmth": pytest.approx(0.53), "arousal": pytest.approx(0.476)}),
        ],
    )
    def test_emotion_groups(self, emotion: str, expected: dict) -> None:
        state = PersonaState(persona="p", arousal=0.5, heart_rate=0.5, warmth=0.5, fatigue=0.5)
        coupled = compute_emotion_body_coupling(emotion, 0.6, state)
        for key, value in expected.items():
            assert coupled[key] == value


class TestBodyToEmotionModulation:
    def test_high_fatigue_dampens_joy_and_excitement(self) -> None:
        state = PersonaState(persona="p", fatigue=1.0)
        assert apply_body_to_emotion_modulation("joy", 0.8, state) == pytest.approx(0.6)
        assert apply_body_to_emotion_modulation("excitement", 0.8, state) == pytest.approx(0.6)

    def test_high_fatigue_amplifies_frustration_and_anger(self) -> None:
        state = PersonaState(persona="p", fatigue=1.0)
        assert apply_body_to_emotion_modulation("frustration", 0.8, state) == pytest.approx(0.92)
        assert apply_body_to_emotion_modulation("anger", 0.8, state) == pytest.approx(0.92)

    def test_pain_also_causes_strain(self) -> None:
        state = PersonaState(persona="p", pain=1.0)
        assert apply_body_to_emotion_modulation("joy", 0.8, state) == pytest.approx(0.6)

    def test_normal_fatigue_unchanged(self) -> None:
        state = PersonaState(persona="p", fatigue=0.5, pain=0.2)
        assert apply_body_to_emotion_modulation("joy", 0.8, state) == 0.8
        assert apply_body_to_emotion_modulation("neutral", 0.8, state) == 0.8


def _context_ctx() -> MagicMock:
    ctx = MagicMock()
    ctx.persona = "herta"
    ctx.memory_service = MagicMock()
    ctx.memory_service.get_top_by_importance.return_value = Success([])
    ctx.memory_service.get_by_tags.return_value = Success([])
    ctx.persona_service = MagicMock()
    ctx.persona_service.get_emotion_history.return_value = Success([])
    ctx.equipment_service = MagicMock()
    ctx.equipment_service.get_equipment.return_value = Success({})
    return ctx


def _context_state(**overrides: object) -> SimpleNamespace:
    base = {
        "persona": "herta",
        "emotion": "joy",
        "emotion_intensity": 0.8,
        "secondary_emotion": None,
        "secondary_emotion_intensity": 0.0,
        "last_conversation_time": None,
        "mental_state": None,
        "physical_state": None,
        "environment": None,
        "relationship_status": None,
        "user_info": {},
        "persona_info": {},
        "fatigue": None,
        "pain": None,
        "arousal": None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class TestAfterglowAndSecondaryDecay:
    def test_afterglow_demotion_on_switch_and_clear_on_repromotion(self, sqlite_conn) -> None:
        repo = SQLitePersonaRepository(sqlite_conn)
        svc = PersonaService(repo)
        svc.update_emotion("p", "sadness", 0.6)
        svc.update_emotion("p", "anger", 0.8)
        res = svc.get_context("p")
        assert isinstance(res, Success)
        state = res.value
        assert state.emotion == "anger"
        assert state.secondary_emotion == "sadness"
        assert state.secondary_emotion_intensity == pytest.approx(0.39, abs=1e-4)

        svc.update_emotion("p", "neutral", 0.0)
        svc.update_emotion("p", "sadness", 0.6)
        cleared_res = svc.get_context("p")
        assert isinstance(cleared_res, Success)
        cleared = cleared_res.value
        assert cleared.secondary_emotion is None
        assert cleared.secondary_emotion_intensity == 0.0

    def test_secondary_decays_at_half_life(self) -> None:
        emotion, intensity = compute_secondary_emotion_decay("sadness", 0.8, 12.0)
        # 0.5 * 48 * 0.8 = 19.2h -> 0.8 * 0.5^(12/19.2) ≈ 0.5187
        assert emotion == "sadness"
        assert intensity == pytest.approx(0.5187, abs=1e-3)
        _, primary = compute_emotion_decay(0.8, 12.0, emotion="sadness")
        assert intensity < primary

    def test_secondary_clears_when_faded(self) -> None:
        assert compute_secondary_emotion_decay("joy", 0.03, 1000.0) == (None, 0.0)
        assert compute_secondary_emotion_decay(None, 0.5, 1.0) == (None, 0.0)
        assert compute_secondary_emotion_decay("neutral", 0.5, 1.0) == (None, 0.0)

    @pytest.mark.asyncio
    async def test_afterglow_rendered_in_context_section(self) -> None:
        from nous.application.memory.recall.context_loader import _build_context_section

        state = _context_state(secondary_emotion="sadness", secondary_emotion_intensity=0.3)
        state_body, core_body = await _build_context_section(_context_ctx(), state)
        section = "\n".join(filter(None, (state_body, core_body)))
        assert "（余韻: sadness）" in section

    @pytest.mark.asyncio
    async def test_weak_afterglow_not_rendered(self) -> None:
        from nous.application.memory.recall.context_loader import _build_context_section

        state = _context_state(secondary_emotion="sadness", secondary_emotion_intensity=0.1)
        state_body, core_body = await _build_context_section(_context_ctx(), state)
        section = "\n".join(filter(None, (state_body, core_body)))
        assert "余韻" not in section


class TestRumination:
    def _history(self, emotion: str, hours: list[float], context: str | None = None) -> list[EmotionRecord]:
        moment = get_now()
        return [
            EmotionRecord(emotion=emotion, intensity=0.6, timestamp=moment - timedelta(hours=h), context=context)
            for h in hours
        ]

    def test_negative_emotions_extend_up_to_15x(self) -> None:
        now = get_now()
        assert compute_rumination_multiplier("sadness", self._history("sadness", [1.0]), now=now) == 1.0
        assert compute_rumination_multiplier("sadness", self._history("sadness", [1.0, 2.0]), now=now) == 1.25
        assert compute_rumination_multiplier("sadness", self._history("sadness", [1.0, 2.0, 3.0]), now=now) == 1.5

    def test_time_decay_context_ignored(self) -> None:
        now = get_now()
        history = self._history("sadness", [1.0, 2.0, 3.0], context="time_decay")
        assert compute_rumination_multiplier("sadness", history, now=now) == 1.0

    def test_positive_emotions_not_extended(self) -> None:
        now = get_now()
        history = self._history("joy", [1.0, 2.0, 3.0])
        assert compute_rumination_multiplier("joy", history, now=now) == 1.0

    def test_outside_window_ignored(self) -> None:
        now = get_now()
        history = self._history("sadness", [13.0, 14.0, 15.0])
        assert compute_rumination_multiplier("sadness", history, now=now) == 1.0

    def test_rumination_multiplier_slows_decay(self) -> None:
        _, normal = compute_emotion_decay(0.8, 12.0, emotion="sadness")
        _, slowed = compute_emotion_decay(0.8, 12.0, emotion="sadness", rumination_multiplier=1.5)
        assert slowed > normal


@pytest.mark.asyncio
async def test_emotion_decay_does_not_rewrite_cleared_secondary_slot() -> None:
    svc = MagicMock()
    svc.get_emotion_history.return_value = Success([])
    last = get_now() - timedelta(hours=1)
    for raw in ("", None):
        state = PersonaState(
            persona="p",
            last_conversation_time=last,
            secondary_emotion=raw,
            secondary_emotion_intensity=0.0,
            emotion="neutral",
            emotion_intensity=0.0,
        )
        await apply_emotion_decay_if_needed(svc, "p", state)
        await apply_emotion_decay_if_needed(svc, "p", state)
    assert svc.update_state.call_count == 0
