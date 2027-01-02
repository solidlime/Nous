"""Phase 2 Pass 2 tests: <curiosity_queue> and unused-injection decay loop."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import pytest

from nous.application.memory.recall.feedback import (
    clear_pending_injections,
    is_memory_referenced,
    peek_pending_injection,
    pop_pending_injection,
    record_injected_turn,
)
from nous.application.memory.recall.injection import (
    build_curiosity_queue,
    build_injection_block,
)
from nous.config.settings import PluginConfig
from nous.domain.config.chat_config import ChatConfig
from nous.domain.memory.entities import Memory
from nous.domain.search.engine import SearchEngine, SearchQuery, SearchResult
from nous.domain.search.policy import RankPolicy
from nous.domain.search.scoring import compute_strength_signal
from nous.domain.shared.result import Failure, Success
from nous.domain.shared.time_utils import format_iso, get_now
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _clear_pending():
    clear_pending_injections()
    yield
    clear_pending_injections()


def _oq(
    key: str,
    content: str,
    *,
    tags=(),
    updated_at=None,
    source_context="",
    valid_until=None,
    created_at=None,
):
    now = get_now()
    return SimpleNamespace(
        key=key,
        content=content,
        tags=list(tags),
        updated_at=updated_at or now,
        created_at=created_at or updated_at or now,
        source_context=source_context,
        valid_until=valid_until,
    )


def _oq_ctx(mems):
    ctx = MagicMock()
    ctx.memory_service.get_by_tags.return_value = Success(list(mems))
    ctx.memory_service.get_recent.return_value = Success([])
    return ctx


# ---------------------------------------------------------------------------
# Proposal ③: <curiosity_queue>
# ---------------------------------------------------------------------------


class TestBuildCuriosityQueue:
    def test_project_mode_only_matching_project_max_2_freshest(self):
        now = get_now()
        mems = [
            _oq("q1", "nous の検索を速くする方法", tags=["open-question", "project:nous"], updated_at=now),
            _oq(
                "q2",
                "nous の記憶減衰の検証",
                tags=["open-question", "project:nous"],
                updated_at=now - timedelta(minutes=5),
            ),
            _oq(
                "q3",
                "nous の古い論点",
                tags=["open-question", "project:nous"],
                updated_at=now - timedelta(hours=3),
            ),
            _oq("q4", "別プロジェクトの論点", tags=["open-question", "project:other"], updated_at=now),
            _oq(
                "q5",
                "nous の source_context 一致",
                tags=["open-question"],
                source_context="project:nous",
                updated_at=now - timedelta(days=1),
            ),
            _oq(
                "q6",
                "nous の期限切れ",
                tags=["open-question", "project:nous"],
                updated_at=now,
                valid_until=now - timedelta(minutes=1),
            ),
        ]
        out = build_curiosity_queue(_oq_ctx(mems), project="nous")
        lines = out.splitlines()
        assert len(lines) == 2
        assert "（q1）" in lines[0] and "（q2）" in lines[1]
        assert "q4" not in out and "q6" not in out

    def test_casual_unrelated_chatter_returns_empty(self):
        mems = [_oq("q1", "星見会の約束をいつ果たすか", tags=["open-question"])]
        assert build_curiosity_queue(_oq_ctx(mems), query_text="今日はいい天気だね") == ""

    def test_casual_topic_overlap_surfaces_matching_question(self):
        mems = [
            _oq("q1", "星見会の約束をいつ果たすか", tags=["open-question"]),
            _oq("q2", "別の未解決論点", tags=["open-question"]),
        ]
        out = build_curiosity_queue(_oq_ctx(mems), query_text="星見会はどうなった？")
        assert "q1" in out and "q2" not in out

    def test_idle_cue_surfaces_top_2_freshest(self):
        now = get_now()
        mems = [
            _oq("old", "古い疑問", tags=["open-question"], updated_at=now - timedelta(days=2)),
            _oq("new", "新しい疑問", tags=["open-question"], updated_at=now),
            _oq("mid", "中間の疑問", tags=["open-question"], updated_at=now - timedelta(hours=1)),
        ]
        out = build_curiosity_queue(_oq_ctx(mems), query_text="何かある？")
        lines = out.splitlines()
        assert len(lines) == 2
        assert "（new）" in lines[0] and "（mid）" in lines[1]
        assert "old" not in out

    def test_empty_query_without_cue_returns_empty(self):
        mems = [_oq("q1", "星見会の約束", tags=["open-question"])]
        assert build_curiosity_queue(_oq_ctx(mems), query_text="") == ""

    def test_project_mode_gates_unrelated_query_and_allows_overlap_or_idle_cue(self):
        now = get_now()
        mems = [
            _oq("q1", "nous の検索較正を更新する", tags=["open-question", "project:nous"], updated_at=now),
            _oq(
                "q2",
                "nous の記憶減衰を検証する",
                tags=["open-question", "project:nous"],
                updated_at=now - timedelta(minutes=10),
            ),
            _oq("q3", "別プロジェクトの論点", tags=["open-question", "project:other"], updated_at=now),
        ]
        assert build_curiosity_queue(_oq_ctx(mems), project="nous", query_text="Config画面のタブ整理をしよう") == ""
        overlap = build_curiosity_queue(_oq_ctx(mems), project="nous", query_text="検索較正どうしよう")
        assert "q1" in overlap and "q2" not in overlap and "q3" not in overlap
        idle = build_curiosity_queue(_oq_ctx(mems), project="nous", query_text="何かある？")
        assert "q1" in idle and "q2" in idle and "q3" not in idle


class TestCuriosityInjectionBlock:
    def test_renders_section_and_dedups_recalled_key(self):
        key = "memory_20261207010212_387846_6ce8eaf1"
        ctx = MagicMock()
        ctx.persona = "herta"
        ctx.memory_service.get_recent.return_value = Success([])
        block = build_injection_block(
            ctx,
            time_context="",
            state_raw={},
            context_section=("", ""),
            memories=f"- 星見会の約束をいつ果たすか（{key}）",
            open_questions=f"- [1時間前] 星見会の約束をいつ果たすか（{key}）",
            config=ChatConfig(persona="herta", memory_digest_count=0),
        )
        assert "<curiosity_queue>" in block
        assert "頭の片隅の疑問" in block
        assert block.count(f"（{key}）") == 1
        assert "- 星見会の約束をいつ果たすか（" not in block.split("<curiosity_queue>", 1)[0]


# ---------------------------------------------------------------------------
# Proposal ④: unused injection decay
# ---------------------------------------------------------------------------


class TestRecordUnusedInjection:
    def _setup(self, sqlite_conn):
        repo = SQLiteMemoryRepository(sqlite_conn)
        now = get_now()
        for key in ("a", "b"):
            assert isinstance(
                repo.save(Memory(key=key, content=f"記憶 {key}", created_at=now, updated_at=now)), Success
            )
        db = sqlite_conn.get_memory_db()
        db.execute(
            "UPDATE memory_strength SET strength = 1.0, stability = 2.0, recall_count = 3 WHERE memory_key = 'a'"
        )
        db.commit()
        return repo, db

    def test_decays_strength_and_preserves_recall_and_stability(self, sqlite_conn):
        repo, db = self._setup(sqlite_conn)
        res = repo.record_unused_injection(["a", "b", "missing", "a"])
        assert isinstance(res, Success) and res.value == 2

        row_a = db.execute(
            "SELECT strength, stability, recall_count, last_utility FROM memory_strength WHERE memory_key = 'a'"
        ).fetchone()
        assert row_a["strength"] == pytest.approx(0.88)
        assert row_a["stability"] == pytest.approx(2.0)
        assert row_a["recall_count"] == 3
        assert row_a["last_utility"] is not None

        row_b = db.execute(
            "SELECT strength, stability, recall_count FROM memory_strength WHERE memory_key = 'b'"
        ).fetchone()
        assert row_b["strength"] == pytest.approx(0.88)
        assert row_b["stability"] == pytest.approx(1.0)
        assert row_b["recall_count"] == 0
        assert db.execute("SELECT 1 FROM memory_strength WHERE memory_key = 'missing'").fetchone() is None

        # 10 分間隔ゲート: 直後の再実行はスキップ。
        again = repo.record_unused_injection(["a", "b"])
        assert isinstance(again, Success) and again.value == 0

    def test_clamps_at_floor(self, sqlite_conn):
        repo, db = self._setup(sqlite_conn)
        old = format_iso(get_now() - timedelta(minutes=20))
        db.execute("UPDATE memory_strength SET strength = 0.1, last_utility = ? WHERE memory_key = 'a'", (old,))
        db.commit()
        res = repo.record_unused_injection(["a"])
        assert isinstance(res, Success) and res.value == 1
        row = db.execute("SELECT strength FROM memory_strength WHERE memory_key = 'a'").fetchone()
        assert row["strength"] == pytest.approx(0.15)

    def test_empty_keys_noop(self, sqlite_conn):
        repo, _ = self._setup(sqlite_conn)
        res = repo.record_unused_injection(["", "  "])
        assert isinstance(res, Success) and res.value == 0


class TestStrengthSignalAndRankPolicy:
    def test_strength_backward_compatible_and_penalized(self):
        assert compute_strength_signal(5, 1.0, 0.0) == compute_strength_signal(5, 1.0, 0.0, strength=1.0)
        base = compute_strength_signal(5, 1.0, 0.0)
        demoted = compute_strength_signal(5, 1.0, 0.0, strength=0.5)
        assert demoted < base
        assert compute_strength_signal(0, 1.0, 0.0) == 0.0

    @pytest.mark.asyncio
    async def test_rank_policy_demotes_unused_and_boosts_useful(self):
        fixed = get_now()

        def _r(key: str):
            mem = Memory(key=key, content=key, created_at=fixed, updated_at=fixed)
            return SearchResult(memory=mem, score=0.0, source="semantic", cosine=0.5)

        plain, used, unused = _r("plain"), _r("used"), _r("unused")
        repo = MagicMock()
        repo.get_strengths.return_value = Success(
            {
                "used": {"recall_count": 5, "stability": 1.0, "strength": 1.0},
                "unused": {"recall_count": 5, "stability": 1.0, "strength": 0.2},
            }
        )
        engine = SearchEngine(keyword_search=MagicMock(), memory_repo=repo)
        ranked = await engine._apply_rank_policy(
            [plain, used, unused], SearchQuery(text="q", top_k=5, rank_policy=RankPolicy())
        )
        by_key = {r.memory.key: r.score for r in ranked}
        assert by_key["used"] > by_key["plain"] > by_key["unused"]
        assert by_key["used"] - by_key["plain"] == pytest.approx(
            RankPolicy().strength_weight * compute_strength_signal(5, 1.0, 0.0, strength=1.0)
        )


# ---------------------------------------------------------------------------
# Closed-loop feedback: injection -> turn.completed -> recall / unused decay
# ---------------------------------------------------------------------------


USED_KEY = "memory_20261207010212_387846_6ce8eaf1"
UNUSED_KEY = "memory_20261207010213_387847_aa11bb22"
PERSONA = "herta-test"


def _ctx():
    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx._session_event_repo = None
    ctx.memory_service.get_recent.return_value = Success([])
    ctx.memory_service.get_by_tags.return_value = Success([])
    return ctx


def _result(key: str, content: str):
    memory = SimpleNamespace(
        key=key,
        content=content,
        confidence=1.0,
        created_at=datetime.now(UTC) - timedelta(hours=1),
        source_type="user_stated",
        kind="semantic",
        tags=[],
    )
    return SimpleNamespace(memory=memory, score=1.0)


def _inject(monkeypatch):
    from nous.api.http.routers.memory import search as search_mod
    from nous.domain.persona.entities import PersonaState

    ctx = _ctx()
    ctx.persona_service.get_context.return_value = Success(PersonaState(persona=PERSONA))
    monkeypatch.setattr(search_mod, "_emit_prompt_inject", lambda p, t, keys: None)

    async def _no_context(*args, **kwargs):
        return ("", "")

    monkeypatch.setattr("nous.application.memory.recall.context_loader._build_context_section", _no_context)
    rows = [
        _result(USED_KEY, "Skills Gateway の3枚のカードを確認する"),
        _result(UNUSED_KEY, "星見会の約束を来週に控えている"),
    ]
    config = ChatConfig(persona=PERSONA, memory_digest_count=0)
    asyncio.run(search_mod._build_injection(ctx, PERSONA, rows, [], config, inject=True, turn_id="t1", query="test"))


def _ingest_env(find_map):
    from tests.unit.test_plugin_auth import _make_app, _make_settings, _mock_context

    settings = _make_settings(plugin=PluginConfig(enabled=True, api_key="k"))
    client = _make_app(settings)
    env = SimpleNamespace(client=client, ctx=_mock_context(PERSONA, settings), settings=settings)
    mem_repo = MagicMock()
    mem_repo.find_by_keys.return_value = Success(find_map)
    env.ctx.memory_repo = mem_repo
    env.ctx.memory_service = MagicMock()
    env.ctx.memory_service.get_by_tags.return_value = Success([])
    return env, mem_repo


def _post_events_fb(env, events, *, exists: bool = False):
    import nous.main as main_mod

    body = {"session_id": "sess_fb", "persona": PERSONA, "events": events}
    original_getter = main_mod.get_settings
    main_mod.get_settings = lambda: env.settings  # type: ignore[assignment]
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


def _turn_evt(assistant_text: str, *, turn_id: str = "") -> dict:
    detail = {"user_text": "注入どう？", "assistant_text": assistant_text}
    if turn_id:
        detail["turn_id"] = turn_id
    return {"type": "turn.completed", "summary": "turn: test", "detail": detail}


def _post_turn(env, assistant_text: str, *, exists: bool = False, turn_id: str = ""):
    return _post_events_fb(env, [_turn_evt(assistant_text, turn_id=turn_id)], exists=exists)


class TestClosedLoopFeedback:
    def test_inject_records_pending_and_turn_splits_recall_unused(self, monkeypatch):
        _inject(monkeypatch)
        assert set(pop_pending_injection(PERSONA) or []) == {USED_KEY, UNUSED_KEY}
        clear_pending_injections()
        record_injected_turn(PERSONA, [USED_KEY, UNUSED_KEY])

        find_map = {
            USED_KEY: SimpleNamespace(key=USED_KEY, content="Skills Gateway の3枚のカードを確認する"),
            UNUSED_KEY: SimpleNamespace(key=UNUSED_KEY, content="星見会の約束を来週に控えている"),
        }
        env, mem_repo = _ingest_env(find_map)
        assistant = "Skills Gateway の3枚、もう手配済みだよ。確認してくれてありがとう。"
        status, body = _post_turn(env, assistant)
        assert status == 200, body
        mem_repo.record_recall.assert_called_once_with([USED_KEY])
        mem_repo.record_unused_injection.assert_called_once_with([UNUSED_KEY])

    def test_short_reply_clears_pending_without_penalty(self, monkeypatch):
        _inject(monkeypatch)
        find_map = {
            USED_KEY: SimpleNamespace(key=USED_KEY, content="Skills Gateway の3枚のカードを確認する"),
            UNUSED_KEY: SimpleNamespace(key=UNUSED_KEY, content="星見会の約束を来週に控えている"),
        }
        env, mem_repo = _ingest_env(find_map)
        status, body = _post_turn(env, "了解。")
        assert status == 200, body
        mem_repo.record_recall.assert_not_called()
        mem_repo.record_unused_injection.assert_not_called()
        assert peek_pending_injection(PERSONA) == []

    def test_empty_inject_clears_previous_pending(self, monkeypatch):
        from nous.api.http.routers.memory import search as search_mod
        from nous.domain.persona.entities import PersonaState

        _inject(monkeypatch)
        assert set(peek_pending_injection(PERSONA)) == {USED_KEY, UNUSED_KEY}
        ctx = _ctx()
        ctx.persona_service.get_context.return_value = Success(PersonaState(persona=PERSONA))
        config = ChatConfig(persona=PERSONA, memory_digest_count=0)
        asyncio.run(search_mod._build_injection(ctx, PERSONA, [], [], config, inject=True, turn_id="t2", query="test"))
        assert peek_pending_injection(PERSONA) == []

    def test_find_by_keys_failure_preserves_pending(self, monkeypatch):
        _inject(monkeypatch)
        env, mem_repo = _ingest_env({})
        mem_repo.find_by_keys.return_value = Failure("boom")
        assistant = "Skills Gateway の3枚、もう手配済みだよ。確認してくれてありがとう。"
        status, body = _post_turn(env, assistant)
        assert status == 200, body
        mem_repo.record_recall.assert_not_called()
        mem_repo.record_unused_injection.assert_not_called()
        assert set(peek_pending_injection(PERSONA)) == {USED_KEY, UNUSED_KEY}

    def test_turn_id_scoped_lookup_and_clearing_isolates_turns(self):
        record_injected_turn(PERSONA, [USED_KEY], turn_id="tA")
        record_injected_turn(PERSONA, [UNUSED_KEY], turn_id="tB")
        find_map = {
            USED_KEY: SimpleNamespace(key=USED_KEY, content="Skills Gateway の3枚のカードを確認する"),
            UNUSED_KEY: SimpleNamespace(key=UNUSED_KEY, content="星見会の約束を来週に控えている"),
        }
        env, mem_repo = _ingest_env(find_map)
        assistant_used = "Skills Gateway の3枚、もう手配済みだよ。確認してくれてありがとう。"
        assistant_unused = "今日はいい天気だね。散歩でもしようかと思ってるんだ。"
        status, body = _post_events_fb(
            env,
            [
                _turn_evt(assistant_used, turn_id="tA"),
                _turn_evt(assistant_unused, turn_id="tB"),
            ],
        )
        assert status == 200, body
        assert mem_repo.record_recall.call_args_list == [call([USED_KEY])]
        assert mem_repo.record_unused_injection.call_args_list == [call([UNUSED_KEY])]
        assert peek_pending_injection(PERSONA, turn_id="tA") == []
        assert peek_pending_injection(PERSONA, turn_id="tB") == []

    def test_duplicate_post_does_not_process_feedback(self, monkeypatch):
        _inject(monkeypatch)
        find_map = {
            USED_KEY: SimpleNamespace(key=USED_KEY, content="Skills Gateway の3枚のカードを確認する"),
            UNUSED_KEY: SimpleNamespace(key=UNUSED_KEY, content="星見会の約束を来週に控えている"),
        }
        env, mem_repo = _ingest_env(find_map)
        assistant = "Skills Gateway の3枚、もう手配済みだよ。確認してくれてありがとう。"
        status, body = _post_turn(env, assistant, exists=True)
        assert status == 200, body
        mem_repo.record_recall.assert_not_called()
        mem_repo.record_unused_injection.assert_not_called()
        assert set(pop_pending_injection(PERSONA) or []) == {USED_KEY, UNUSED_KEY}


def test_is_memory_referenced_smoke():
    assert is_memory_referenced("Skills Gateway の3枚のカード", "Skills Gateway の3枚は手配済みです。")
    assert not is_memory_referenced("星見会の約束", "Skills Gateway の3枚は手配済みです。")
