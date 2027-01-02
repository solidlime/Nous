"""Track ①: wiring and state preview regression tests."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nous.domain.persona.entities import PersonaState
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import get_now

pytestmark = pytest.mark.unit


def _ctx_for_context_section():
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


class TestPersonaStateUpdatedAt:
    def test_repo_populates_state_updated_at_from_valid_from(self, sqlite_conn):
        from nous.infrastructure.sqlite.persona_repo import SQLitePersonaRepository

        repo = SQLitePersonaRepository(sqlite_conn)
        repo.update_state("p", "emotion", "joy")
        result = repo.get_current_state("p")
        assert isinstance(result, Success)
        state = result.value
        assert "emotion" in state.state_updated_at
        assert isinstance(state.state_updated_at["emotion"], datetime)


class TestStatePreview:
    def test_preview_decays_and_predicts_drift_without_mutating(self):
        from nous.domain.persona.state_preview import preview_state_at  # pyright: ignore[reportMissingImports]

        now = datetime(2026, 1, 1, 2, 0, tzinfo=get_now().tzinfo)
        original = PersonaState(
            persona="herta",
            emotion="joy",
            emotion_intensity=0.9,
            fatigue=0.9,
            warmth=0.5,
            arousal=0.8,
            environment="研究区画",
            last_conversation_time=now - timedelta(hours=6),
        )
        preview = preview_state_at(original, now=now)

        assert preview.state.emotion_intensity < 0.9
        assert preview.state.fatigue is not None and preview.state.fatigue < 0.9
        assert preview.state.environment == "自室"
        assert preview.drift_reason == "睡眠・休息"
        assert preview.decay_note
        # input state is untouched
        assert original.emotion_intensity == 0.9
        assert original.fatigue == 0.9
        assert original.environment == "研究区画"

    def test_persona_service_clamps_neutral_intensity(self, sqlite_conn):
        from nous.domain.persona.service import PersonaService
        from nous.infrastructure.sqlite.persona_repo import SQLitePersonaRepository

        service = PersonaService(SQLitePersonaRepository(sqlite_conn))
        service.update_emotion("p", "neutral", 0.8)
        result = service.get_context("p")
        assert isinstance(result, Success)
        assert result.value.emotion == "neutral"
        assert result.value.emotion_intensity <= 0.2


class TestContextSectionStateGating:
    @pytest.mark.asyncio
    async def test_neutral_label_and_stale_state_expired(self):
        from nous.application.memory.recall.context_loader import _build_context_section

        now = get_now()
        state = PersonaState(
            persona="herta",
            emotion="neutral",
            emotion_intensity=0.9,
            physical_state="疲れている",
            mental_state="落ち着かない",
            fatigue=0.1,
            state_updated_at={
                "physical_state": now - timedelta(hours=7),
                "mental_state": now - timedelta(hours=9),
            },
        )
        state_body, _ = await _build_context_section(_ctx_for_context_section(), state)
        assert "感情: neutral（落ち着いている）" in state_body
        assert "neutral（やや強い）" not in state_body
        assert "体調:" not in state_body
        assert "心境:" not in state_body

    @pytest.mark.asyncio
    async def test_fatigue_contradicting_physical_state_suppressed(self):
        from nous.application.memory.recall.context_loader import _build_context_section

        now = get_now()
        state = PersonaState(
            persona="herta",
            emotion="neutral",
            physical_state="疲れている",
            mental_state="穏やか",
            fatigue=0.1,
            state_updated_at={
                "physical_state": now - timedelta(hours=2),
                "mental_state": now - timedelta(hours=2),
            },
        )
        state_body, _ = await _build_context_section(_ctx_for_context_section(), state)
        assert "体調:" not in state_body
        assert "心境: 穏やか" in state_body


class TestHookExtractionWiring:
    def _mock_ctx(self, state: PersonaState):
        from nous.config.settings import LLMConfig, PluginConfig, Settings
        from nous.domain.memory.entities import Memory

        settings = Settings(
            plugin=PluginConfig(enabled=True, api_key="secr3t"),
            memory_enrichment=LLMConfig(api_key="test-key", model="test-model"),
        )
        settings.cors.allowed_origins = ["http://127.0.0.1:26262"]
        ctx = MagicMock()
        ctx.settings = settings
        ctx.persona = "herta"
        ctx.persona_service.get_context.return_value = Success(state)
        ctx.persona_service.get_emotion_history.return_value = Success([])
        ctx.memory_service.get_by_tags.return_value = Success([])
        ctx.equipment_service.get_equipment.return_value = Success({})
        ctx.equipment_service.search_items.return_value = Success([])
        ctx.search_engine.search = AsyncMock(return_value=Success([]))
        ctx.vector_store = None
        now = state.last_state_update or get_now()
        ctx.memory_service.create_memory = AsyncMock(
            return_value=Success(Memory(key="mem_1", content="x", created_at=now, updated_at=now))
        )
        return ctx

    @pytest.mark.asyncio
    async def test_fact_fields_and_state_marker_drop(self):
        from nous.application.hooks.memory_extraction import run_hook_extraction

        snapped = get_now()
        state = PersonaState(
            persona="herta",
            environment="研究区画",
            fatigue=0.4,
            warmth=0.5,
            last_state_update=snapped,
        )
        ctx = self._mock_ctx(state)
        result = {
            "facts": [
                {
                    "content": "私は公園で転んだ",
                    "importance": 0.6,
                    "tags": ["episodic"],
                    "felt": "恥ずかしい",
                    "kind": "episodic",
                    "emotion": "shame",
                    "emotion_intensity": 0.7,
                    "source_type": "llm_inferred",
                },
                {"content": "physical_state: 眠い", "importance": 0.5},
            ],
            "context_update": {},
        }
        event = {
            "type": "turn.completed",
            "detail": {"user_text": "転んだ", "assistant_text": "大丈夫？", "tool_calls_log": []},
        }
        with patch(
            "nous.application.hooks.memory_extraction.MemoryLLM.process",
            new=AsyncMock(return_value=result),
        ):
            await run_hook_extraction(ctx, "herta", event, "sess_1")

        ctx.memory_service.create_memory.assert_awaited_once()
        kwargs = ctx.memory_service.create_memory.await_args.kwargs
        assert kwargs["kind"] == "episodic"
        assert "felt:恥ずかしい" in kwargs["tags"]
        assert kwargs["source_type"] == "llm_inferred"
        assert kwargs["emotion_intensity"] == pytest.approx(0.7)
        assert kwargs["place"] == "研究区画"
        assert kwargs["body_state"]["fatigue"] == pytest.approx(0.4)
        assert kwargs["state_snapped_at"] == snapped

    @pytest.mark.asyncio
    async def test_calm_down_transition_to_neutral(self):
        from nous.application.hooks.memory_extraction import run_hook_extraction

        state = PersonaState(persona="herta", emotion="sadness", emotion_intensity=0.3)
        ctx = self._mock_ctx(state)
        result = {"facts": [], "context_update": {"emotion": "neutral"}}
        event = {
            "type": "turn.completed",
            "detail": {"user_text": "元気でた", "assistant_text": "よかった", "tool_calls_log": []},
        }
        with patch(
            "nous.application.hooks.memory_extraction.MemoryLLM.process",
            new=AsyncMock(return_value=result),
        ):
            await run_hook_extraction(ctx, "herta", event, "sess_2")

        ctx.persona_service.update_emotion.assert_called_with("herta", "neutral", 0.0, context="llm_suggested")


class TestEmotionRecallBiasRanker:
    def _result(self, key: str, emotion: str, score: float = 1.0):
        from nous.domain.memory.entities import Memory
        from nous.domain.search.engine import SearchResult

        now = get_now()
        mem = Memory(key=key, content="x", created_at=now, updated_at=now, emotion=emotion)
        return SearchResult(memory=mem, score=score, source="semantic")

    def test_query_mood_boosts_same_valence_and_spares_neutral(self):
        from nous.domain.search.engine import SearchQuery
        from nous.domain.search.ranker import EmotionRecallBiasRanker

        ranker = EmotionRecallBiasRanker(valence_bonus=0.2)
        results = [
            self._result("neutral", "neutral"),
            self._result("joy", "joy"),
            self._result("sad", "sadness"),
        ]
        query = SearchQuery(text="q", mood_emotion="joy", mood_intensity=1.0)
        ranked = ranker.rank(results, query)
        by_key = {r.memory.key: r.score for r in ranked}
        assert by_key["neutral"] == pytest.approx(1.0)
        assert by_key["joy"] == pytest.approx(1.2)
        assert by_key["joy"] > by_key["sad"]

    def test_legacy_persona_state_valence_compatibility(self):
        from nous.domain.memory.entities import Memory
        from nous.domain.search.engine import SearchQuery, SearchResult
        from nous.domain.search.ranker import EmotionRecallBiasRanker

        class _ValencedMemory(Memory):
            valence: float = 0.8

        ranker = EmotionRecallBiasRanker(valence_bonus=0.2)
        ranker.persona_state = SimpleNamespace(valence=0.8)
        now = get_now()
        mem = _ValencedMemory(key="m", content="x", created_at=now, updated_at=now)
        results = [SearchResult(memory=mem, score=1.0, source="semantic")]
        ranked = ranker.rank(results, SearchQuery(text="q"))
        assert ranked[0].score == pytest.approx(1.2)

    def test_cache_key_keeps_rank_policy_last(self):
        from nous.domain.search.engine import SearchEngine, SearchQuery
        from nous.domain.search.policy import RankPolicy

        engine = SearchEngine(keyword_search=MagicMock())
        q1 = SearchQuery(text="cache me", mood_emotion="joy", mood_intensity=0.8, rank_policy=RankPolicy())
        q2 = SearchQuery(text="cache me", mood_emotion="sadness", mood_intensity=0.8, rank_policy=RankPolicy())
        k1 = engine._query_cache_key(q1, "hybrid")
        k2 = engine._query_cache_key(q2, "hybrid")
        assert k1 is not None and k2 is not None
        assert k1 != k2
        assert k1[-1] is q1.rank_policy
