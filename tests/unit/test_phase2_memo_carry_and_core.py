"""Phase 2 Pass 1 tests: context_note TTL, journal:carry consumption, core_memory split."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from nous.application.memory.recall.context_loader import _build_context_section
from nous.application.memory.recall.feedback import find_addressed_carry_keys
from nous.config.settings import PluginConfig
from nous.domain.memory.entities import Memory
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import get_now
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository
from nous.infrastructure.sqlite.persona_repo import SQLitePersonaRepository

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Proposal ①a: persona_info_updated_at + context_note TTL
# ---------------------------------------------------------------------------


class TestPersonaInfoUpdatedAt:
    def test_get_current_state_populates_updated_at_map(self, sqlite_conn):
        repo = SQLitePersonaRepository(sqlite_conn)
        assert isinstance(repo.set_persona_info("test", "context_note", "メモ"), Success)
        result = repo.get_current_state("test")
        assert isinstance(result, Success)
        state = result.value
        assert "context_note" in state.persona_info_updated_at
        assert isinstance(state.persona_info_updated_at["context_note"], datetime)


def _make_state(persona_info=None, updated_map=None):
    state = MagicMock()
    state.emotion = None
    state.last_conversation_time = None
    state.mental_state = None
    state.physical_state = None
    state.environment = None
    state.relationship_status = None
    state.user_info = {}
    state.persona_info = persona_info or {}
    state.persona_info_updated_at = updated_map if updated_map is not None else {}
    state.fatigue = None
    state.pain = None
    state.arousal = None
    return state


def _make_ctx(tops=None):
    ctx = MagicMock()
    ctx.persona = "test"
    ctx.memory_service = MagicMock()
    ctx.memory_service.get_top_by_importance.return_value = Success(tops or [])
    ctx.memory_service.get_by_tags.return_value = Success([])
    ctx.persona_service = MagicMock()
    ctx.persona_service.get_emotion_history.return_value = Success([])
    ctx.equipment_service = MagicMock()
    ctx.equipment_service.get_equipment.return_value = Success({})
    return ctx


class TestContextNoteTTL:
    @pytest.mark.asyncio
    async def test_stale_context_note_hidden(self):
        now = get_now()
        state = _make_state(
            persona_info={"context_note": "古い文脈メモ", "stable": "恒久メモ"},
            updated_map={
                "context_note": now - timedelta(hours=13),
                "stable": now - timedelta(days=400),
            },
        )
        state_body, _ = await _build_context_section(_make_ctx(), state)
        assert "古い文脈メモ" not in state_body
        assert "恒久メモ" in state_body

    @pytest.mark.asyncio
    async def test_fresh_context_note_kept(self):
        now = get_now()
        state = _make_state(
            persona_info={"context_note": "新しい文脈メモ"},
            updated_map={"context_note": now - timedelta(hours=1)},
        )
        state_body, _ = await _build_context_section(_make_ctx(), state)
        assert "新しい文脈メモ" in state_body


# ---------------------------------------------------------------------------
# Proposal ①b: mark_consumed / feedback / events_ingest hook
# ---------------------------------------------------------------------------


class TestBuildStatsContextSerialization:
    def test_datetime_maps_serialized_to_iso(self, sqlite_conn):
        import json

        from nous.api.http.routers.persona.persona_views import _build_stats_context

        repo = SQLitePersonaRepository(sqlite_conn)
        assert isinstance(repo.update_state("test", "emotion", "joy"), Success)
        assert isinstance(repo.set_persona_info("test", "context_note", "メモ"), Success)
        state_result = repo.get_current_state("test")
        assert isinstance(state_result, Success)

        ctx = MagicMock()
        ctx.connection = sqlite_conn
        ctx.memory_service.get_stats.return_value = Success({})
        ctx.persona_service.get_context.return_value = Success(state_result.value)
        ctx.entity_repo = MagicMock()
        ctx.entity_repo.count_linked_memory_keys.return_value = Success(0)

        _stats, context = _build_stats_context("test", ctx)
        assert isinstance(json.dumps(context), str)
        assert isinstance(context["state_updated_at"]["emotion"], str)
        assert isinstance(context["persona_info_updated_at"]["context_note"], str)
        assert "T" in context["state_updated_at"]["emotion"]
        assert "T" in context["persona_info_updated_at"]["context_note"]


class TestToolsHelpersContextNoteTTL:
    def _render(self, state):
        from nous.api.mcp._tools_helpers import _format_lightweight_response

        return _format_lightweight_response(state, top_memories=[], equipment={}, recent=[])

    def test_stale_context_note_hidden(self):
        from nous.domain.persona.entities import PersonaState

        now = get_now()
        state = PersonaState(
            persona="test",
            persona_info={"context_note": "古い文脈メモ"},
            persona_info_updated_at={"context_note": now - timedelta(hours=13)},
        )
        assert "古い文脈メモ" not in self._render(state)

    def test_fresh_context_note_visible(self):
        from nous.domain.persona.entities import PersonaState

        now = get_now()
        state = PersonaState(
            persona="test",
            persona_info={"context_note": "新しい文脈メモ"},
            persona_info_updated_at={"context_note": now - timedelta(hours=1)},
        )
        assert "新しい文脈メモ" in self._render(state)


class TestMarkConsumed:
    def test_mark_consumed_idempotent_and_excluded_from_get_by_tags(self, sqlite_conn):
        repo = SQLiteMemoryRepository(sqlite_conn)
        now = get_now()
        mem = Memory(
            key="carry_1",
            content="Skills Gateway の3枚を渡す",
            created_at=now,
            updated_at=now,
            tags=["journal:carry"],
        )
        assert isinstance(repo.save(mem), Success)
        before = repo.get_by_tags(["journal:carry"])
        assert isinstance(before, Success)
        assert [m.key for m in before.value] == ["carry_1"]

        first = repo.mark_consumed(["carry_1", "carry_1", ""])
        assert isinstance(first, Success) and first.value == 1
        second = repo.mark_consumed(["carry_1"])
        assert isinstance(second, Success) and second.value == 0

        after = repo.get_by_tags(["journal:carry"])
        assert isinstance(after, Success)
        assert after.value == []
        row = (
            sqlite_conn.get_memory_db()
            .execute("SELECT COUNT(*) AS c FROM memories WHERE key = ?", ("carry_1",))
            .fetchone()
        )
        assert row["c"] == 1


class TestFindAddressedCarryKeys:
    def test_real_phrasing_matches(self):
        carries = [
            SimpleNamespace(key="c_skills", content="Skills Gateway の3枚のカードを確認する"),
            SimpleNamespace(key="c_other", content="星見会の約束を守る"),
        ]
        assistant = "Skills Gateway の3枚、もう手配済みだよ。確認してくれてありがとう。"
        assert find_addressed_carry_keys(carries, assistant) == ["c_skills"]

    def test_short_reply_ignores(self):
        carries = [SimpleNamespace(key="c1", content="Skills Gateway の3枚のカード")]
        assert find_addressed_carry_keys(carries, "了解。") == []

    def test_user_text_does_not_count_as_addressed(self):
        carries = [SimpleNamespace(key="c_star", content="星見会の約束を守る")]
        assistant = "星見会は来週だね、楽しみだよ。予定を確認しておくね。"
        assert find_addressed_carry_keys(carries, assistant, "星見会の約束どうする？") == []


def _make_env():
    from tests.unit.test_plugin_auth import _make_app, _make_settings, _mock_context

    settings = _make_settings(plugin=PluginConfig(enabled=True, api_key="k"))
    client = _make_app(settings)
    return SimpleNamespace(client=client, ctx=_mock_context("herta-test", settings), settings=settings)


def _post_events(env, events, *, exists=False):
    import nous.main as main_mod

    body = {"session_id": "sess_p2", "persona": "herta-test", "events": events}
    original_getter = main_mod.get_settings
    main_mod.get_settings = lambda: env.settings
    try:
        with (
            patch("nous.api.http.plugin_auth.get_settings", return_value=env.settings),
            patch("nous.api.http.routers.events_ingest._safe_get_context", return_value=env.ctx),
            patch("nous.api.http.routers.events_ingest.SessionEventRepository") as repo_cls,
        ):
            repo_cls.return_value.exists_identical.return_value = exists
            resp = env.client.post("/api/events/ingest", json=body, headers={"Authorization": "Bearer k"})
    finally:
        main_mod.get_settings = original_getter
    return resp.status_code, resp.json()


def _carry_env(carries):
    env = _make_env()
    env.ctx.memory_service = MagicMock()
    env.ctx.memory_service.get_by_tags.return_value = Success(carries)
    env.ctx.memory_repo = MagicMock()
    return env


def _turn_event(user_text: str, assistant_text: str) -> dict:
    return {
        "type": "turn.completed",
        "summary": "turn: test",
        "detail": {"user_text": user_text, "assistant_text": assistant_text},
    }


class TestEventsIngestCarryConsume:
    def test_addressed_carry_is_marked_consumed(self):
        carry = SimpleNamespace(key="c_skills", content="Skills Gateway の3枚のカード", valid_until=None)
        env = _carry_env([carry])
        status, body = _post_events(
            env,
            [
                _turn_event(
                    "Skills Gateway の3枚は？", "Skills Gateway の3枚、もう手配済みだよ。確認してくれてありがとう。"
                )
            ],
        )
        assert status == 200, body
        env.ctx.memory_repo.mark_consumed.assert_called_once_with(["c_skills"])

    def test_unaddressed_carry_untouched(self):
        carry = SimpleNamespace(key="c_skills", content="Skills Gateway の3枚のカード", valid_until=None)
        env = _carry_env([carry])
        status, body = _post_events(
            env,
            [_turn_event("雑談しよう", "今日はいい天気だね。散歩でもしようかと思ってるんだ。")],
        )
        assert status == 200, body
        env.ctx.memory_repo.mark_consumed.assert_not_called()

    def test_short_assistant_reply_ignored(self):
        carry = SimpleNamespace(key="c_skills", content="Skills Gateway の3枚のカード", valid_until=None)
        env = _carry_env([carry])
        status, body = _post_events(env, [_turn_event("Skills Gateway", "了解。")])
        assert status == 200, body
        env.ctx.memory_repo.mark_consumed.assert_not_called()

    def test_duplicate_post_does_not_consume_twice(self):
        carry = SimpleNamespace(key="c_skills", content="Skills Gateway の3枚のカード", valid_until=None)
        env = _carry_env([carry])
        event = _turn_event(
            "Skills Gateway の3枚は？", "Skills Gateway の3枚、もう手配済みだよ。確認してくれてありがとう。"
        )
        status, body = _post_events(env, [event], exists=False)
        assert status == 200, body
        assert env.ctx.memory_repo.mark_consumed.call_count == 1
        env.ctx.memory_repo.mark_consumed.reset_mock()
        status2, body2 = _post_events(env, [event], exists=True)
        assert status2 == 200, body2
        env.ctx.memory_repo.mark_consumed.assert_not_called()


# ---------------------------------------------------------------------------
# Proposal ②: <core_memory> identity / promise split
# ---------------------------------------------------------------------------


def _mem(content, *, key="k", importance=0.5, tags=(), updated_at=None, created_at=None, access_count=0):
    return SimpleNamespace(
        key=key,
        content=content,
        importance=importance,
        tags=list(tags),
        updated_at=updated_at,
        created_at=created_at,
        access_count=access_count,
        kind="semantic",
    )


def _identity_mems(now):
    return [
        _mem(
            "私はヘルタ。天才クラブ#83だよ",
            key="id1",
            importance=0.9,
            tags=["identity"],
            updated_at=now - timedelta(days=1),
        ),
        _mem(
            "コードは綺麗に書くのが主義",
            key="id2",
            importance=0.8,
            tags=["principle"],
            updated_at=now - timedelta(days=2),
        ),
        _mem("マダムを敬愛している", key="id3", importance=0.7, tags=["persona"], updated_at=now - timedelta(days=3)),
    ]


def _old_promise(now):
    return _mem(
        "5ヶ月前に交わした古い約束を守る",
        key="p_old",
        importance=0.95,
        tags=["promise"],
        updated_at=now - timedelta(days=150),
    )


class TestCoreMemorySplit:
    @pytest.mark.asyncio
    async def test_old_high_importance_promise_not_in_importance_on_project_turn(self):
        now = datetime.now(tz=UTC)
        tops = [*_identity_mems(now), _old_promise(now)]
        _, core = await _build_context_section(
            _make_ctx(tops),
            _make_state(),
            project="nous",
            query_text="今日の作業",
        )
        assert "約束: " not in core
        assert "5ヶ月前に交わした古い約束を守る" not in core
        assert core.count("重要: ") == 3

    @pytest.mark.asyncio
    async def test_old_promise_not_in_importance_on_unrelated_casual_turn(self):
        now = datetime.now(tz=UTC)
        tops = [*_identity_mems(now), _old_promise(now)]
        _, core = await _build_context_section(
            _make_ctx(tops),
            _make_state(),
            query_text="今日は雑談しよう",
        )
        assert "約束: " not in core
        assert "5ヶ月前に交わした古い約束を守る" not in core
        assert core.count("重要: ") == 3

    @pytest.mark.asyncio
    async def test_fresh_promise_gets_at_most_one_promise_slot_on_casual_turn(self):
        now = datetime.now(tz=UTC)
        fresh = _mem(
            "来週の星見会は必ず行く",
            key="p_fresh",
            importance=0.9,
            tags=["promise"],
            updated_at=now - timedelta(days=3),
        )
        tops = [*_identity_mems(now), fresh, _old_promise(now)]
        _, core = await _build_context_section(_make_ctx(tops), _make_state(), query_text="雑談")
        assert core.count("約束: ") == 1
        assert "来週の星見会は必ず行く" in core
        assert core.count("重要: ") == 2
        assert "5ヶ月前に交わした古い約束を守る" not in core

    @pytest.mark.asyncio
    async def test_query_matching_old_promise_appears_in_promise_slot(self):
        now = datetime.now(tz=UTC)
        old_match = _mem(
            "星見会の約束を守る",
            key="p_match",
            importance=0.8,
            tags=["promise"],
            updated_at=now - timedelta(days=150),
        )
        tops = [*_identity_mems(now), old_match]
        _, core = await _build_context_section(
            _make_ctx(tops),
            _make_state(),
            query_text="星見会 について",
        )
        assert core.count("約束: ") == 1
        assert "星見会の約束を守る" in core

    @pytest.mark.asyncio
    async def test_casual_turn_never_pads_with_unrelated_stale_promise(self):
        now = datetime.now(tz=UTC)
        identity = _mem(
            "私はヘルタ。天才クラブ#83だよ",
            key="id1",
            importance=0.9,
            tags=["identity"],
            updated_at=now - timedelta(days=1),
        )
        fresh = _mem(
            "来週の星見会は必ず行く",
            key="p_fresh",
            importance=0.9,
            tags=["promise"],
            updated_at=now - timedelta(days=3),
        )
        tops = [identity, fresh, _old_promise(now)]
        _, core = await _build_context_section(_make_ctx(tops), _make_state(), query_text="今日は雑談しよう")
        assert core.count("重要: ") == 1
        assert core.count("約束: ") == 1
        assert "来週の星見会は必ず行く" in core
        assert "5ヶ月前に交わした古い約束を守る" not in core

    @pytest.mark.asyncio
    async def test_project_turn_never_pads_with_unrelated_promise(self):
        now = datetime.now(tz=UTC)
        short_identity = [_identity_mems(now)[0]]
        tops = [*short_identity, _old_promise(now)]
        _, core = await _build_context_section(
            _make_ctx(tops),
            _make_state(),
            project="nous",
            query_text="作業",
        )
        assert "約束: " not in core
        assert "5ヶ月前に交わした古い約束を守る" not in core
        assert core.count("重要: ") == 1
