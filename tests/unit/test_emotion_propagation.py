"""Tests for emotion propagation from persona changes to memories."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any, cast

import pytest

from nous.domain.memory.entities import Memory
from nous.domain.persona.service import PersonaService
from nous.domain.shared.errors import RepositoryError
from nous.domain.shared.result import Failure, Result, Success
from nous.domain.shared.time_utils import get_now

if TYPE_CHECKING:
    from collections.abc import Iterable

    from nous.domain.persona.entities import EmotionRecord

PERSONA = "test_persona"

# ---------------------------------------------------------------------------
# Fake MemoryService (records update_memory calls)
# ---------------------------------------------------------------------------


class FakeMemoryService:
    """Minimal MemoryService stub for propagation tests."""

    def __init__(self) -> None:
        self.memories: list[Memory] = []
        self.updated: list[tuple[str, dict[str, Any]]] = []

    def get_recent(self, limit: int = 10, offset: int = 0) -> Result[list[Memory], RepositoryError]:
        return Success(self.memories[:limit])

    def update_memory(self, key: str, **updates: Any) -> Result[Memory, RepositoryError]:
        self.updated.append((key, updates))
        now = get_now()
        return Success(
            Memory(
                key=key,
                content="",
                created_at=now,
                updated_at=now,
            )
        )


# ---------------------------------------------------------------------------
# InMemory PersonaRepository (minimal for update_emotion)
# ---------------------------------------------------------------------------


class InMemoryPersonaRepository:
    """Minimal in-memory repo for PersonaService.update_emotion tests."""

    def __init__(self) -> None:
        self._state: dict[str, dict[str, str]] = {}
        self._emotions: dict[str, list[EmotionRecord]] = {}
        self._revisions: dict[tuple[str, str], int] = {}

    def get_current_state(self, persona: str) -> Result[Any, RepositoryError]:
        return Success(None)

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
        self._state[persona][key] = value
        self._revisions[(persona, key)] = self._revisions.get((persona, key), 0) + 1
        return Success(self._revisions[(persona, key)])

    def get_state_revision(self, persona: str, key: str) -> Result[int | None, RepositoryError]:
        return Success(self._revisions.get((persona, key)))

    def get_state_revisions(self, persona: str, keys: Iterable[str]) -> Result[dict[str, int | None], RepositoryError]:
        """未書き込み key は None（repo の規約に合わせる）。"""
        return Success({k: self._revisions.get((persona, k)) for k in keys})

    # 以下はこのテスト群が使わないが、``PersonaRepository`` プロトコルを満たすため
    # に置く（欠けると pyright が PersonaService への代入ごと落とす）。
    def add_body_state_record(
        self,
        persona: str,
        body_state_dict: dict[str, float | None],
        context: str | None = None,
    ) -> Result[None, RepositoryError]:
        return Success(None)

    def get_body_state_history(self, persona: str, limit: int = 20) -> Result[list[Any], RepositoryError]:
        return Success([])

    def get_body_state_history_by_days(self, persona: str, days: int = 7) -> Result[list[Any], RepositoryError]:
        return Success([])

    def set_user_info(self, persona: str, key: str, value: str) -> Result[None, RepositoryError]:
        return Success(None)

    def set_persona_info(self, persona: str, key: str, value: str) -> Result[None, RepositoryError]:
        return Success(None)

    def add_emotion_record(self, persona: str, record: EmotionRecord) -> Result[None, RepositoryError]:
        if persona not in self._emotions:
            self._emotions[persona] = []
        self._emotions[persona].append(record)
        return Success(None)

    def get_emotion_history(self, persona: str, limit: int = 20) -> Result[list[EmotionRecord], RepositoryError]:
        return Success([])

    def get_state_history(self, persona: str, key: str, limit: int = 20) -> Result[list[Any], RepositoryError]:
        return Success([])


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def repo() -> InMemoryPersonaRepository:
    return InMemoryPersonaRepository()


@pytest.fixture
def mem_service() -> FakeMemoryService:
    return FakeMemoryService()


@pytest.fixture
def service(repo: InMemoryPersonaRepository, mem_service: FakeMemoryService) -> PersonaService:
    # FakeMemoryService は ``MemoryService``（具象クラス）の部分実装。このテストが
    # 使うのは get_recent / update_memory だけなので、完全な適合は狙わない。
    return PersonaService(repo, memory_service=cast("Any", mem_service))


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestEmotionPropagation:
    """audit H5 (v4.0): emotion propagation to recent memories was REMOVED.

    Memories keep the emotion captured at creation time; the persona's
    current emotion lives in PersonaState only.
    """

    def test_does_not_propagate_to_recent_memory(
        self,
        service: PersonaService,
        mem_service: FakeMemoryService,
    ):
        """Emotion change must NOT overwrite memory emotion fields."""
        now = get_now()
        mem_service.memories = [
            Memory(
                key="mem_recent",
                content="I just talked about my day",
                created_at=now - timedelta(minutes=5),
                updated_at=now - timedelta(minutes=5),
            )
        ]

        service.update_emotion(PERSONA, "joy", 0.8)

        assert mem_service.updated == []
        assert mem_service.memories[0].emotion != "joy"

    def test_skips_all_memories(
        self,
        service: PersonaService,
        mem_service: FakeMemoryService,
    ):
        """No memory — old or recent — is ever touched by emotion updates."""
        now = get_now()
        old = Memory(
            key="mem_old",
            content="old memory",
            created_at=now - timedelta(hours=2),
            updated_at=now - timedelta(hours=2),
        )
        recent = Memory(
            key="mem_recent",
            content="recent memory",
            created_at=now - timedelta(minutes=5),
            updated_at=now - timedelta(minutes=5),
        )
        mem_service.memories = [old, recent]

        service.update_emotion(PERSONA, "sadness", 0.6)

        assert mem_service.updated == []

    def test_no_memory_no_error(
        self,
        service: PersonaService,
        mem_service: FakeMemoryService,
    ):
        """No recent memories → no error, propagation skipped."""
        mem_service.memories = []

        result = service.update_emotion(PERSONA, "joy", 0.8)
        assert result.is_ok
        assert len(mem_service.updated) == 0

    def test_no_memory_service_no_error(
        self,
        repo: InMemoryPersonaRepository,
    ):
        """memory_service=None → propagation silently skipped."""
        svc = PersonaService(repo, memory_service=None)
        result = svc.update_emotion(PERSONA, "joy", 0.8)
        assert result.is_ok

    def test_failure_does_not_propagate(
        self,
        service: PersonaService,
        mem_service: FakeMemoryService,
    ):
        """update_memory failure is silently swallowed."""
        now = get_now()
        mem_service.memories = [
            Memory(
                key="mem_bad",
                content="problematic",
                created_at=now - timedelta(minutes=1),
                updated_at=now - timedelta(minutes=1),
            )
        ]

        # Replace update_memory to simulate failure
        def failing_update(key: str, **updates: Any) -> Failure:
            return Failure(RepositoryError("fail"))

        mem_service.update_memory = failing_update  # type: ignore[assignment]

        # Must not raise
        result = service.update_emotion(PERSONA, "anger", 0.9)
        assert result.is_ok
