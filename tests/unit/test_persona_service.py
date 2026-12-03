"""Tests for PersonaService with an InMemory repository."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from nous.domain.persona.entities import (
    BodyStateRecord,
    ContextEntry,
    EmotionRecord,
    PersonaState,
)
from nous.domain.persona.service import PersonaService
from nous.domain.shared.errors import ConflictError
from nous.domain.shared.result import Failure, Result, Success

if TYPE_CHECKING:
    from nous.domain.shared.errors import RepositoryError

# ---------------------------------------------------------------------------
# InMemory PersonaRepository
# ---------------------------------------------------------------------------


class InMemoryPersonaRepository:
    """Protocol-compatible in-memory repo for PersonaService tests."""

    def __init__(self) -> None:
        self._state: dict[str, dict[str, str]] = {}
        self._emotions: dict[str, list[EmotionRecord]] = {}
        self._body_state_history: dict[str, list[BodyStateRecord]] = {}
        self._user_info: dict[str, dict[str, str]] = {}
        self._persona_info: dict[str, dict[str, str]] = {}
        self._revisions: dict[tuple[str, str], int] = {}

    def get_current_state(self, persona: str) -> Result[PersonaState, RepositoryError]:
        state_map = self._state.get(persona, {})
        user_info = self._user_info.get(persona, {})
        persona_info = self._persona_info.get(persona, {})
        return Success(
            PersonaState(
                persona=persona,
                emotion=state_map.get("emotion", "neutral"),
                emotion_intensity=float(state_map.get("emotion_intensity", "0.0")),
                physical_state=state_map.get("physical_state"),
                mental_state=state_map.get("mental_state"),
                environment=state_map.get("environment"),
                relationship_status=state_map.get("relationship_status"),
                user_info=user_info,
                persona_info=persona_info,
                appearance=state_map.get("appearance"),
            )
        )

    def update_state(
        self,
        persona: str,
        key: str,
        value: str,
        source: str | None = None,
        expected_revision: int | None = None,
    ) -> Result[int, RepositoryError]:
        if persona not in self._state:
            self._state[persona] = {}
        current = self._revisions.setdefault((persona, key), 0)
        if expected_revision is not None and expected_revision != current:
            return Failure(ConflictError(f"conflict {persona}/{key}", expected=expected_revision, actual=current))
        new_revision = current + 1
        self._revisions[(persona, key)] = new_revision
        self._state[persona][key] = value
        return Success(new_revision)

    def get_state_revision(self, persona: str, key: str) -> Result[int | None, RepositoryError]:
        return Success(self._revisions.get((persona, key)))

    def get_state_history(self, persona: str, key: str, limit: int = 20) -> Result[list[ContextEntry], RepositoryError]:
        return Success([])

    def add_emotion_record(self, persona: str, record: EmotionRecord) -> Result[None, RepositoryError]:
        if persona not in self._emotions:
            self._emotions[persona] = []
        self._emotions[persona].append(record)
        return Success(None)

    def get_emotion_history(self, persona: str, limit: int = 20) -> Result[list[EmotionRecord], RepositoryError]:
        records = self._emotions.get(persona, [])
        return Success(records[-limit:])

    def set_user_info(self, persona: str, key: str, value: str) -> Result[None, RepositoryError]:
        if persona not in self._user_info:
            self._user_info[persona] = {}
        self._user_info[persona][key] = value
        return Success(None)

    def set_persona_info(self, persona: str, key: str, value: str) -> Result[None, RepositoryError]:
        if persona not in self._persona_info:
            self._persona_info[persona] = {}
        self._persona_info[persona][key] = value
        return Success(None)

    def get_user_info(self, persona: str) -> Result[dict, RepositoryError]:
        return Success(self._user_info.get(persona, {}))

    def get_persona_info(self, persona: str) -> Result[dict, RepositoryError]:
        return Success(self._persona_info.get(persona, {}))

    def sync_goals(self, persona: str, goals: list) -> Result[None, RepositoryError]:
        return Success(None)

    def sync_promises(self, persona: str, promises: list) -> Result[None, RepositoryError]:
        return Success(None)

    def add_body_state_record(
        self,
        persona: str,
        body_state_dict: dict[str, float | None],
        context: str | None = None,
    ) -> Result[None, RepositoryError]:
        if persona not in self._body_state_history:
            self._body_state_history[persona] = []
        from datetime import datetime

        self._body_state_history[persona].append(
            BodyStateRecord(
                persona=persona,
                fatigue=body_state_dict.get("fatigue"),
                warmth=body_state_dict.get("warmth"),
                arousal=body_state_dict.get("arousal"),
                heart_rate=body_state_dict.get("heart_rate"),
                pain=body_state_dict.get("pain"),
                timestamp=datetime.now(),
                context=context,
            )
        )
        return Success(None)

    def get_body_state_history(self, persona: str, limit: int = 20) -> Result[list[BodyStateRecord], RepositoryError]:
        records = self._body_state_history.get(persona, [])
        return Success(records[-limit:])

    def get_body_state_history_by_days(
        self, persona: str, days: int = 7
    ) -> Result[list[BodyStateRecord], RepositoryError]:
        records = self._body_state_history.get(persona, [])
        return Success(records)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

PERSONA = "test_persona"


@pytest.fixture
def repo():
    return InMemoryPersonaRepository()


@pytest.fixture
def service(repo):
    return PersonaService(repo)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestGetContext:
    def test_default_state(self, service: PersonaService):
        result = service.get_context(PERSONA)
        assert isinstance(result, Success)  # is_ok は narrow 不能
        state = result.value
        assert state.persona == PERSONA
        assert state.emotion == "neutral"
        assert state.emotion_intensity == 0.0

    def test_reflects_updates(self, service: PersonaService):
        service.update_emotion(PERSONA, "joy", 0.8)
        result = service.get_context(PERSONA)
        assert isinstance(result, Success)  # is_ok は narrow 不能
        state = result.value
        assert state.emotion == "joy"


class TestUpdateEmotion:
    def test_updates_emotion(self, service: PersonaService, repo: InMemoryPersonaRepository):
        result = service.update_emotion(PERSONA, "joy", 0.8)
        assert result.is_ok
        assert repo._state[PERSONA]["emotion"] == "joy"
        assert repo._state[PERSONA]["emotion_intensity"] == "0.8"

    def test_records_in_history(self, service: PersonaService, repo: InMemoryPersonaRepository):
        service.update_emotion(PERSONA, "sadness", 0.6, context="rain")
        records = repo._emotions[PERSONA]
        assert len(records) == 1
        assert records[0].emotion == "sadness"
        assert records[0].context == "rain"

    def test_clamps_intensity(self, service: PersonaService, repo: InMemoryPersonaRepository):
        service.update_emotion(PERSONA, "anger", 1.5)
        assert repo._state[PERSONA]["emotion_intensity"] == "1.0"

    def test_empty_emotion_normalizes_to_neutral(self, service: PersonaService, repo: InMemoryPersonaRepository):
        result = service.update_emotion(PERSONA, "", 0.5)
        assert result.is_ok
        assert repo._state[PERSONA]["emotion"] == "neutral"

    def test_records_trigger_key(self, service: PersonaService, repo: InMemoryPersonaRepository):
        """trigger_memory_key and context are stored in emotion history."""
        service.update_emotion(PERSONA, "anger", 0.9, trigger_key="mem_abc", context="argument")
        records = repo._emotions[PERSONA]
        assert len(records) == 1
        assert records[0].trigger_memory_key == "mem_abc"
        assert records[0].context == "argument"


class TestUpdatePhysicalState:
    def test_updates_fields(self, service: PersonaService, repo: InMemoryPersonaRepository):
        result = service.update_physical_state(PERSONA, fatigue="0.8", warmth="0.6")
        assert result.is_ok
        assert repo._state[PERSONA]["fatigue"] == "0.8"
        assert repo._state[PERSONA]["warmth"] == "0.6"

    def test_ignores_none_values(self, service: PersonaService, repo: InMemoryPersonaRepository):
        service.update_physical_state(PERSONA, fatigue="0.5")
        result = service.update_physical_state(PERSONA, fatigue=None, warmth="0.6")
        assert result.is_ok
        # fatigue should remain "0.5" (None doesn't overwrite)
        assert repo._state[PERSONA]["fatigue"] == "0.5"
        assert repo._state[PERSONA]["warmth"] == "0.6"

    def test_ignores_unknown_keys(self, service: PersonaService, repo: InMemoryPersonaRepository):
        result = service.update_physical_state(PERSONA, unknown_key="value")
        assert result.is_ok
        assert "unknown_key" not in repo._state.get(PERSONA, {})

    def test_persists_mental_state_as_state_field(self, service: PersonaService, repo: InMemoryPersonaRepository):
        """mental_state/physical_state は clamp されず str(value) で state に永続化される."""
        result = service.update_physical_state(PERSONA, mental_state="リラックス", physical_state="元気")
        assert result.is_ok
        assert repo._state[PERSONA]["mental_state"] == "リラックス"
        assert repo._state[PERSONA]["physical_state"] == "元気"

    def test_mental_state_not_clamped(self, service: PersonaService, repo: InMemoryPersonaRepository):
        """mental_state は数値 clamp 対象外（文字列そのまま）。"""
        service.update_physical_state(PERSONA, mental_state="5.2")
        assert repo._state[PERSONA]["mental_state"] == "5.2"

    def test_clamps_numeric_body_state(self, service: PersonaService, repo: InMemoryPersonaRepository):
        """数値で来た fatigue/warmth/arousal/heart_rate/pain は 0.0-1.0 に clamp."""
        service.update_physical_state(PERSONA, fatigue=5.2, warmth=-0.3, arousal=0.5, heart_rate=2, pain=0.9)
        assert repo._state[PERSONA]["fatigue"] == "1.0"
        assert repo._state[PERSONA]["warmth"] == "0.0"
        assert repo._state[PERSONA]["arousal"] == "0.5"
        assert repo._state[PERSONA]["heart_rate"] == "1.0"
        assert repo._state[PERSONA]["pain"] == "0.9"

    def test_non_numeric_body_state_stored_as_is(self, service: PersonaService, repo: InMemoryPersonaRepository):
        """float 化できない文字列は現状通り str(value) で保存（互換維持）."""
        service.update_physical_state(PERSONA, fatigue="0.8")
        assert repo._state[PERSONA]["fatigue"] == "0.8"
        service.update_physical_state(PERSONA, fatigue="abc")
        assert repo._state[PERSONA]["fatigue"] == "abc"


class TestUpdateRelationship:
    def test_updates_status(self, service: PersonaService, repo: InMemoryPersonaRepository):
        result = service.update_relationship(PERSONA, "恋人")
        assert result.is_ok
        assert repo._state[PERSONA]["relationship_status"] == "恋人"

    def test_empty_status_fails(self, service: PersonaService):
        result = service.update_relationship(PERSONA, "")
        assert not result.is_ok


class TestUpdateUserInfo:
    def test_sets_user_info(self, service: PersonaService, repo: InMemoryPersonaRepository):
        result = service.update_user_info(PERSONA, {"name": "太郎", "age": "25"})
        assert result.is_ok
        assert repo._user_info[PERSONA]["name"] == "太郎"
        assert repo._user_info[PERSONA]["age"] == "25"

    def test_empty_dict_noop(self, service: PersonaService):
        result = service.update_user_info(PERSONA, {})
        assert result.is_ok


class TestUpdatePersonaInfo:
    def test_sets_persona_info(self, service: PersonaService, repo: InMemoryPersonaRepository):
        result = service.update_persona_info(PERSONA, {"nickname": "ヘルタ"})
        assert result.is_ok
        assert repo._persona_info[PERSONA]["nickname"] == "ヘルタ"

    def test_appearance_propagates_to_state(self, service: PersonaService, repo: InMemoryPersonaRepository):
        """appearance key in persona_info should also update PersonaState.appearance."""
        desc = "銀色の長い髪、赤い瞳、白い研究着"
        result = service.update_persona_info(PERSONA, {"appearance": desc})
        assert result.is_ok
        assert repo._persona_info[PERSONA]["appearance"] == desc
        assert repo._state.get(PERSONA, {}).get("appearance") == desc

    def test_appearance_none_does_not_set_state(self, service: PersonaService, repo: InMemoryPersonaRepository):
        """appearance=None should store in persona_info but not touch state."""
        result = service.update_persona_info(PERSONA, {"appearance": None})
        assert result.is_ok
        assert repo._persona_info[PERSONA].get("appearance") == "None"
        assert "appearance" not in repo._state.get(PERSONA, {})

    def test_get_context_reflects_appearance(self, service: PersonaService):
        """Appearance set via persona_info should be readable via get_context."""
        desc = "短い黒髪、青い眼"
        service.update_persona_info(PERSONA, {"appearance": desc})
        result = service.get_context(PERSONA)
        assert isinstance(result, Success)  # is_ok は narrow 不能
        state = result.value
        assert state.appearance == desc

    def test_appearance_defaults_to_none(self, service: PersonaService):
        """Fresh persona should have appearance=None."""
        result = service.get_context(PERSONA)
        assert isinstance(result, Success)  # is_ok は narrow 不能
        state = result.value
        assert state.appearance is None


class TestRecordConversationTime:
    def test_records_time(self, service: PersonaService, repo: InMemoryPersonaRepository):
        result = service.record_conversation_time(PERSONA)
        assert result.is_ok
        assert "last_conversation_time" in repo._state.get(PERSONA, {})


class TestLastStateUpdateTouch:
    """全更新系が last_state_update を進めること（メモリ自動スナップショットの基準）。"""

    def test_update_relationship_touches_last_state_update(
        self, service: PersonaService, repo: InMemoryPersonaRepository
    ):
        from datetime import datetime

        from nous.domain.shared.time_utils import get_now

        before = get_now()
        assert service.update_relationship(PERSONA, "信頼している友人").is_ok
        stamp = datetime.fromisoformat(repo._state[PERSONA]["last_state_update"])
        assert stamp >= before

    def test_update_user_info_touches_last_state_update(self, service: PersonaService, repo: InMemoryPersonaRepository):
        assert service.update_user_info(PERSONA, {"name": "マダム"}).is_ok
        assert "last_state_update" in repo._state[PERSONA]

    def test_update_persona_info_touches_last_state_update(
        self, service: PersonaService, repo: InMemoryPersonaRepository
    ):
        assert service.update_persona_info(PERSONA, {"appearance": "黒髪"}).is_ok
        assert "last_state_update" in repo._state[PERSONA]

    def test_update_state_touches_last_state_update(self, service: PersonaService, repo: InMemoryPersonaRepository):
        assert service.update_state(PERSONA, "mental_state", "落ち着いている").is_ok
        assert repo._state[PERSONA]["last_state_update"]

    def test_update_state_of_last_state_update_itself_does_not_touch(
        self, service: PersonaService, repo: InMemoryPersonaRepository
    ):
        """last_state_update 自身の書き込みで上書きし直さない。"""
        assert service.update_state(PERSONA, "last_state_update", "2020-01-01T00:00:00+09:00").is_ok
        assert repo._state[PERSONA]["last_state_update"] == "2020-01-01T00:00:00+09:00"
