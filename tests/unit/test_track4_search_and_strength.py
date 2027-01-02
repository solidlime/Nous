"""Track 4: query context, memory strength, kind/strength boosts, MMR diversity."""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from nous.application.memory.recall.query_context import (
    expand_query_with_recent_turns,
    is_trivial_utterance,
    needs_turn_context,
)
from nous.domain.memory.entities import Memory
from nous.domain.memory.recall_annotator import RecallAnnotator
from nous.domain.search.engine import SearchEngine, SearchQuery, SearchResult
from nous.domain.search.policy import RankPolicy
from nous.domain.search.scoring import (
    compute_strength_signal,
    infer_query_kind_intent,
    mmr_select,
)
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import format_iso, get_now
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository


def _mem(key: str, kind: str = "semantic", created_at=None, content: str = "") -> Memory:
    now = created_at or get_now()
    return Memory(key=key, content=content or key, created_at=now, updated_at=now, kind=kind)


# ---------------------------------------------------------------------------
# query_context
# ---------------------------------------------------------------------------


class TestQueryContext:
    @pytest.mark.parametrize("q", ["うん", "了解！", "OK", "ありがとう", "なるほど。", "は", "確認して"])
    def test_trivial_utterances(self, q: str) -> None:
        assert is_trivial_utterance(q) is True

    @pytest.mark.parametrize("q", ["CI", "DB", "PR", "Docker の設定を確認して"])
    def test_acronyms_are_not_trivial(self, q: str) -> None:
        assert is_trivial_utterance(q) is False

    @pytest.mark.parametrize("q", ["予定", "設定", "天気", "仕事", "記憶"])
    def test_two_char_japanese_nouns_not_trivial(self, q: str) -> None:
        assert is_trivial_utterance(q) is False

    @pytest.mark.parametrize("q", ["unit test", "limit", "write"])
    def test_english_substrings_not_context_cues(self, q: str) -> None:
        assert needs_turn_context(q) is False

    @pytest.mark.parametrize("q", ["fix it", "continue this"])
    def test_english_word_boundary_cues(self, q: str) -> None:
        assert needs_turn_context(q) is True

    @pytest.mark.parametrize("q", ["うん", "それでどうなった", "続きを進めて", "it works"])
    def test_needs_turn_context(self, q: str) -> None:
        assert needs_turn_context(q) is True

    def test_neutral_long_question_does_not_need_context(self) -> None:
        assert needs_turn_context("Nous の検索エンジンのアーキテクチャについて教えて") is False

    def test_expand_query_with_recent_turns(self) -> None:
        events = [
            SimpleNamespace(
                event_type="chat.message",
                timestamp=get_now() - timedelta(minutes=2),
                detail=json.dumps({"content": "うん"}),
            ),
            SimpleNamespace(
                event_type="chat.message",
                timestamp=get_now() - timedelta(minutes=1),
                detail=json.dumps({"content": "Docker Compose の設定を確認して"}),
            ),
            SimpleNamespace(
                event_type="turn.completed",
                timestamp=get_now(),
                detail=json.dumps({"user_text": "nginx のログも見て", "assistant_text": "了解"}),
            ),
        ]
        expanded = expand_query_with_recent_turns("それでどうなった", events)
        assert expanded.startswith("それでどうなった")
        assert "Docker" in expanded or "docker" in expanded
        assert len(expanded) <= 120
        terms = expanded.split()[1:]
        assert len(terms) <= 4

    def test_expand_query_unchanged_without_salient_terms(self) -> None:
        events = [
            SimpleNamespace(event_type="chat.message", timestamp=get_now(), detail=json.dumps({"content": "うん"}))
        ]
        assert expand_query_with_recent_turns("それで？", events) == "それで？"


# ---------------------------------------------------------------------------
# REST inject behavior
# ---------------------------------------------------------------------------


class TestRESTSearchInjectContext:
    def _run(self, monkeypatch, query_params, events=()):
        import nous.api.http.routers.memory.search as mod

        result = SearchResult(memory=_mem("m1", content="Docker Compose の設定メモ"), score=1.0, source="keyword")
        captured: dict = {}

        class _Engine:
            def set_persona(self, _p: str) -> None:
                pass

            async def search(self, q):
                captured["search_query"] = q
                return Success([result])

        class _EventRepo:
            def get_by_persona(self, _persona, event_type=None, limit=4):
                return [e for e in events if e.event_type == event_type][:limit]

        ctx = MagicMock()
        ctx.search_engine = _Engine()
        ctx.persona_service = None
        ctx._session_event_repo = _EventRepo()
        ctx.memory_repo = MagicMock()
        ctx.memory_service = MagicMock()
        ctx.memory_service.get_recent.return_value = Success([])

        request = MagicMock()
        request.query_params = query_params
        request.state.persona = "herta"

        monkeypatch.setattr(mod, "_resolve_persona_from_request", lambda _r: "herta")
        monkeypatch.setattr(mod, "_safe_get_context", lambda _p: ctx)
        monkeypatch.setattr(
            mod,
            "_load_chat_config",
            lambda persona: __import__("nous.domain.config.chat_config", fromlist=["ChatConfig"]).ChatConfig(
                persona=persona, memory_digest_count=0
            ),
        )
        monkeypatch.setattr(
            "nous.application.memory.recall.context_loader._build_context_section",
            AsyncMock(return_value=("", "")),
        )

        engines: dict = {}

        def fake_route(path, methods=None):  # noqa: ARG001
            def deco(fn):
                engines[path] = fn
                return fn

            return deco

        fake_mcp = MagicMock()
        fake_mcp.custom_route = fake_route
        mod.register_search_routes(fake_mcp)
        handler = engines["/api/search/{persona}"]
        return handler, request, captured, ctx

    @pytest.mark.asyncio
    async def test_inject_skips_recalled_memory_on_pure_ack(self, monkeypatch) -> None:
        handler, request, captured, _ctx = self._run(monkeypatch, {"q": "うん", "limit": "5", "inject": "1"})
        resp = await handler(request)
        assert resp.status_code == 200
        body = json.loads(resp.body)
        assert "<recalled_memory>" not in body["injection"]
        assert "effective_query" not in body
        assert captured["search_query"].text == "うん"

    @pytest.mark.asyncio
    async def test_inject_expands_anaphoric_query(self, monkeypatch) -> None:
        events = [
            SimpleNamespace(
                event_type="chat.message",
                timestamp=get_now() - timedelta(minutes=1),
                detail=json.dumps({"content": "Docker Compose の設定を確認して"}),
            )
        ]
        handler, request, captured, _ctx = self._run(
            monkeypatch, {"q": "それでどうなった", "limit": "5", "inject": "1"}, events=events
        )
        resp = await handler(request)
        assert resp.status_code == 200
        body = json.loads(resp.body)
        assert body["query"] == "それでどうなった"
        assert body["effective_query"] != "それでどうなった"
        assert captured["search_query"].text == body["effective_query"]
        assert "Docker" in body["effective_query"] or "docker" in body["effective_query"]
        assert "<recalled_memory>" in body["injection"]

    @pytest.mark.asyncio
    async def test_manual_search_does_not_expand(self, monkeypatch) -> None:
        events = [
            SimpleNamespace(
                event_type="chat.message",
                timestamp=get_now() - timedelta(minutes=1),
                detail=json.dumps({"content": "Docker Compose の設定を確認して"}),
            )
        ]
        handler, request, captured, _ctx = self._run(
            monkeypatch, {"q": "それでどうなった", "limit": "5"}, events=events
        )
        resp = await handler(request)
        assert resp.status_code == 200
        body = json.loads(resp.body)
        assert "effective_query" not in body
        assert captured["search_query"].text == "それでどうなった"


# ---------------------------------------------------------------------------
# record_recall / get_strengths
# ---------------------------------------------------------------------------


class TestMemoryStrengthRepo:
    def _repo(self, tmp_path):
        conn = SQLiteConnection(str(tmp_path), "test_persona")
        conn.initialize_schema()
        db = conn.get_memory_db()
        now_iso = format_iso(get_now())
        for key in ("a", "b"):
            db.execute(
                "INSERT INTO memories (key, content, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (key, f"content {key}", now_iso, now_iso),
            )
        db.execute(
            "INSERT INTO memory_strength (memory_key, strength, stability, recall_count) VALUES ('a', 0.5, 1.0, 0)"
        )
        db.commit()
        return SQLiteMemoryRepository(conn), db

    def test_record_recall_increments_and_spacing_gate(self, tmp_path) -> None:
        repo, db = self._repo(tmp_path)
        res = repo.record_recall(["a", "b", "missing", "a"])
        assert isinstance(res, Success)
        assert res.value == 2

        rows = {r["memory_key"]: dict(r) for r in db.execute("SELECT * FROM memory_strength").fetchall()}
        assert rows["a"]["recall_count"] == 1
        assert rows["a"]["stability"] == pytest.approx(1.15)
        assert rows["a"]["strength"] == pytest.approx(0.575)
        assert rows["b"]["recall_count"] == 1
        assert "missing" not in rows
        assert db.execute("SELECT access_count FROM memories WHERE key = 'a'").fetchone()["access_count"] == 1

        # within 10 minutes: skipped
        skipped = repo.record_recall(["a"])
        assert isinstance(skipped, Success)
        assert skipped.value == 0

        # after 10 minutes: increments again
        old = format_iso(get_now() - timedelta(minutes=20))
        db.execute("UPDATE memory_strength SET last_recall = ? WHERE memory_key = 'a'", (old,))
        db.commit()
        again = repo.record_recall(["a"])
        assert isinstance(again, Success)
        assert again.value == 1
        row = db.execute(
            "SELECT recall_count, stability, strength FROM memory_strength WHERE memory_key = 'a'"
        ).fetchone()
        assert row["recall_count"] == 2
        assert row["stability"] == pytest.approx(1.3225)
        assert row["strength"] == pytest.approx(0.63875)
        assert db.execute("SELECT access_count FROM memories WHERE key = 'a'").fetchone()["access_count"] == 2

        strengths = repo.get_strengths(["a", "b", "missing", "a"])
        assert isinstance(strengths, Success)
        assert set(strengths.value) == {"a", "b"}
        assert strengths.value["a"]["recall_count"] == 2
        assert strengths.value["a"]["last_recall"] is not None
        empty = repo.get_strengths([])
        assert isinstance(empty, Success)
        assert empty.value == {}

    def test_get_strengths_preserves_zero(self, tmp_path) -> None:
        repo, db = self._repo(tmp_path)
        db.execute(
            "INSERT INTO memory_strength (memory_key, strength, stability, recall_count) VALUES ('b', 0.0, 1.0, 0)"
        )
        db.commit()
        strengths = repo.get_strengths(["b"])
        assert isinstance(strengths, Success)
        assert strengths.value["b"]["strength"] == 0.0
        assert strengths.value["b"]["recall_count"] == 0


# ---------------------------------------------------------------------------
# RankPolicy strength / kind boosts
# ---------------------------------------------------------------------------


class TestRankPolicyStrengthAndKind:
    @pytest.mark.asyncio
    async def test_strength_boost_requires_recall_count(self) -> None:
        fixed = get_now()
        plain = SearchResult(memory=_mem("plain", created_at=fixed), score=0.0, source="semantic", cosine=0.5)
        recalled = SearchResult(memory=_mem("recalled", created_at=fixed), score=0.0, source="semantic", cosine=0.5)
        zero = SearchResult(memory=_mem("zero", created_at=fixed), score=0.0, source="semantic", cosine=0.5)
        repo = MagicMock()
        repo.get_strengths.return_value = Success(
            {
                "recalled": {"recall_count": 5, "stability": 1.0},
                "zero": {"recall_count": 0, "stability": 1.0},
            }
        )
        engine = SearchEngine(keyword_search=MagicMock(), memory_repo=repo)
        ranked = await engine._apply_rank_policy(
            [plain, recalled, zero], SearchQuery(text="q", top_k=5, rank_policy=RankPolicy())
        )
        by_key = {r.memory.key: r.score for r in ranked}
        assert by_key["recalled"] > by_key["plain"]
        assert by_key["zero"] == pytest.approx(by_key["plain"])
        assert by_key["recalled"] - by_key["plain"] == pytest.approx(
            RankPolicy().strength_weight * compute_strength_signal(5, 1.0, 0.0)
        )

    @pytest.mark.asyncio
    async def test_kind_boost_matches_intent_and_neutral_is_noop(self) -> None:
        fixed = get_now()
        proc = SearchResult(
            memory=_mem("proc", kind="procedural", created_at=fixed), score=0.0, source="semantic", cosine=0.5
        )
        sem = SearchResult(
            memory=_mem("sem", kind="semantic", created_at=fixed), score=0.0, source="semantic", cosine=0.5
        )
        engine = SearchEngine(keyword_search=MagicMock())
        policy = RankPolicy(strength_weight=0.0)
        ranked = await engine._apply_rank_policy(
            [sem, proc], SearchQuery(text="設定方法を教えて", top_k=5, rank_policy=policy)
        )
        assert ranked[0].memory.key == "proc"
        assert ranked[0].score - ranked[1].score == pytest.approx(policy.kind_boost_weight)

        neutral = await engine._apply_rank_policy([sem, proc], SearchQuery(text="qqqq", top_k=5, rank_policy=policy))
        assert neutral[0].score == pytest.approx(neutral[1].score)


# ---------------------------------------------------------------------------
# RecallAnnotator strength/stability
# ---------------------------------------------------------------------------


class TestRecallAnnotatorStrength:
    def setup_method(self) -> None:
        self.annotator = RecallAnnotator()

    def test_high_stability_old_memory_keeps_certainty(self) -> None:
        ann = self.annotator.annotate(0.85, 200.0, recall_count=0, stability=3.0)
        assert ann.certainty == "confident"

    def test_recalled_old_memory_keeps_certainty(self) -> None:
        ann = self.annotator.annotate(0.95, 300.0, recall_count=5, stability=1.0)
        assert ann.certainty == "confident"

    def test_unrecalled_very_old_memory_softens(self) -> None:
        ann = self.annotator.annotate(0.95, 300.0, recall_count=0, stability=1.0)
        assert ann.certainty == "tentative"

    def test_default_behavior_preserved_under_270_days(self) -> None:
        assert self.annotator.annotate(0.85, 100.0).certainty == "tentative"
        assert self.annotator.annotate(0.95, 100.0).certainty == "confident"


# ---------------------------------------------------------------------------
# infer_query_kind_intent / mmr_select
# ---------------------------------------------------------------------------


class TestScoringHelpers:
    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("設定方法を教えて", "procedural"),
            ("昨日の話した出来事", "episodic"),
            ("明日の予定を確認", "prospective"),
            ("この仕様の定義は？", "semantic"),
            ("なんとなく雑談", None),
        ],
    )
    def test_infer_query_kind_intent(self, query: str, expected: str | None) -> None:
        assert infer_query_kind_intent(query) == expected

    def test_mmr_select_with_vectors_promotes_diverse(self) -> None:
        r0 = SearchResult(memory=_mem("r0", content="alpha"), score=1.0, source="semantic")
        r1 = SearchResult(memory=_mem("r1", content="beta"), score=0.85, source="semantic")
        r2 = SearchResult(memory=_mem("r2", content="gamma"), score=0.8, source="semantic")
        vectors = {"r0": [1.0, 0.0], "r1": [0.999, 0.001], "r2": [0.0, 1.0]}
        out = mmr_select([r0, r1, r2], vectors, top_k=2, lambda_param=0.75)
        assert [r.memory.key for r in out] == ["r0", "r2", "r1"]

    def test_mmr_select_bigram_fallback(self) -> None:
        r0 = SearchResult(memory=_mem("r0", content="alpha beta gamma"), score=1.0, source="semantic")
        r1 = SearchResult(memory=_mem("r1", content="alpha beta gamma delta"), score=0.82, source="semantic")
        r2 = SearchResult(memory=_mem("r2", content="zeta eta theta"), score=0.8, source="semantic")
        out = mmr_select([r0, r1, r2], {}, top_k=2, lambda_param=0.75)
        assert [r.memory.key for r in out] == ["r0", "r2", "r1"]

    def test_mmr_select_passthrough_cases(self) -> None:
        r0 = SearchResult(memory=_mem("r0", content="alpha"), score=1.0, source="semantic")
        r1 = SearchResult(memory=_mem("r1", content="beta"), score=0.9, source="semantic")
        assert mmr_select([r0], {}, top_k=2) == [r0]
        assert [r.memory.key for r in mmr_select([r0, r1], {}, top_k=1)] == ["r0", "r1"]
        assert [r.memory.key for r in mmr_select([r0, r1], {}, top_k=2, lambda_param=1.0)] == ["r0", "r1"]


# ---------------------------------------------------------------------------
# MMR order survives time_cue finalization
# ---------------------------------------------------------------------------


class TestMMRSearchOrder:
    @pytest.mark.asyncio
    async def test_mmr_order_preserved_by_time_cue(self) -> None:
        from nous.domain.search.engine import invalidate_query_cache

        invalidate_query_cache()
        now = get_now()
        top1 = _mem("top1", created_at=now, content="alpha one")
        dup2 = _mem("dup2", created_at=now, content="alpha two")
        diverse3 = _mem("diverse3", created_at=now, content="alpha three")
        strat = MagicMock()
        strat.search.return_value = Success([(top1, 0.9), (dup2, 0.55), (diverse3, 0.54)])
        vecs = {
            "top1": np.array([1.0, 0.0]),
            "dup2": np.array([1.0, 0.0]),
            "diverse3": np.array([0.0, 1.0]),
        }

        async def _retrieve(keys: list[str]) -> dict[str, np.ndarray]:
            return {k: vecs[k] for k in keys if k in vecs}

        engine = SearchEngine(keyword_search=strat, vector_retriever=_retrieve)
        result = await engine.search(
            SearchQuery(
                text="alpha",
                mode="keyword",
                top_k=2,
                rank_policy=RankPolicy.from_weight_args(0.1, 0.05, 1.0, 1.0),
            )
        )
        assert isinstance(result, Success)
        assert result.value[0].memory.key == "top1"
        assert result.value[1].memory.key == "diverse3"
