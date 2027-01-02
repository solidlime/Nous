"""Regression tests for audit storage/search fixes (Lane 1A)."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from nous.domain.memory.entities import Memory
from nous.domain.search.engine import SearchEngine, SearchQuery, SearchResult
from nous.domain.search.time_cue import TimeCue
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import format_iso, get_now, parse_date_range
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository
from nous.migration.importers.jsonl_importer import JSONLImporter
from nous.migration.importers.legacy_importer import LegacyImporter

JST = ZoneInfo("Asia/Tokyo")


def _mem(key: str, content: str, **kwargs) -> Memory:
    now = get_now()
    kwargs.setdefault("created_at", now)
    kwargs.setdefault("updated_at", now)
    return Memory(key=key, content=content, **kwargs)


@pytest.fixture
def repo(sqlite_conn) -> SQLiteMemoryRepository:
    return SQLiteMemoryRepository(sqlite_conn)


# ---------------------------------------------------------------------------
# #2 SQLite save FK / action_tag / last_consumed_at / FTS
# ---------------------------------------------------------------------------


class TestSqliteSaveUpsert:
    def test_double_save_fk_action_tag_last_consumed_and_fts(self, repo, sqlite_conn):
        assert isinstance(repo.save(_mem("m1", "first")), Success)
        assert repo.update("m1", action_tag="db-tag").is_ok
        consumed = get_now()
        res = repo.save(_mem("m1", "second", last_consumed_at=consumed))
        assert isinstance(res, Success)

        db = sqlite_conn.get_memory_db()
        row = db.execute("SELECT content, action_tag, last_consumed_at FROM memories WHERE key = 'm1'").fetchone()
        assert row["content"] == "second"
        assert row["action_tag"] == "db-tag"
        assert row["last_consumed_at"] is not None
        fts_count = db.execute("SELECT COUNT(*) AS c FROM memories_fts WHERE memories_key = 'm1'").fetchone()["c"]
        assert fts_count == 1

        found = repo.find_by_key("m1").value
        assert found is not None
        assert found.last_consumed_at is not None
        assert found.last_consumed_at.tzinfo is not None

    def test_legacy_reimport_preserves_lifecycle_and_last_consumed(self, repo, sqlite_conn, tmp_path):
        assert isinstance(repo.save(_mem("k1", "before")), Success)
        consumed = format_iso(get_now())
        db = sqlite_conn.get_memory_db()
        db.execute(
            "UPDATE memories SET lifecycle_status = 'archived', last_consumed_at = ?, action_tag = 'keep' WHERE key = 'k1'",
            (consumed,),
        )

        src_dir = tmp_path / "src"
        src_dir.mkdir()
        src = sqlite3.connect(str(src_dir / "memory.sqlite"))
        src.execute(
            """CREATE TABLE memories (
                key TEXT PRIMARY KEY, content TEXT, created_at TEXT, updated_at TEXT,
                tags TEXT, importance REAL, emotion TEXT, emotion_intensity REAL,
                physical_state TEXT, mental_state TEXT, environment TEXT,
                relationship_status TEXT, action_tag TEXT, related_keys TEXT,
                summary_ref TEXT, equipped_items TEXT, access_count INTEGER,
                last_accessed TEXT, privacy_level TEXT)"""
        )
        src.execute(
            "INSERT INTO memories VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "k1",
                "after",
                format_iso(get_now()),
                format_iso(get_now()),
                "[]",
                0.5,
                "neutral",
                0.0,
                None,
                None,
                None,
                None,
                "src-tag",
                "[]",
                None,
                None,
                0,
                None,
                "internal",
            ),
        )
        src.commit()
        src.close()

        res = LegacyImporter(sqlite_conn, "test").import_from_directory(str(src_dir))
        assert res.is_ok
        row = db.execute(
            "SELECT content, lifecycle_status, last_consumed_at, action_tag FROM memories WHERE key = 'k1'"
        ).fetchone()
        assert row["content"] == "after"
        assert row["lifecycle_status"] == "archived"
        assert row["last_consumed_at"] == consumed
        assert row["action_tag"] == "src-tag"
        assert db.execute("SELECT COUNT(*) AS c FROM memories_fts WHERE memories_key = 'k1'").fetchone()["c"] == 1

    def test_jsonl_reimport_preserves_lifecycle_and_last_consumed(self, repo, sqlite_conn, tmp_path):
        assert isinstance(repo.save(_mem("k1", "before")), Success)
        consumed = format_iso(get_now())
        db = sqlite_conn.get_memory_db()
        db.execute(
            "UPDATE memories SET lifecycle_status = 'archived', last_consumed_at = ? WHERE key = 'k1'",
            (consumed,),
        )
        path = tmp_path / "import.jsonl"
        path.write_text(json.dumps({"type": "memory", "key": "k1", "content": "after"}), encoding="utf-8")

        res = JSONLImporter().import_file(str(path), sqlite_conn, "test")
        assert res.is_ok
        row = db.execute("SELECT content, lifecycle_status, last_consumed_at FROM memories WHERE key = 'k1'").fetchone()
        assert row["content"] == "after"
        assert row["lifecycle_status"] == "archived"
        assert row["last_consumed_at"] == consumed

    def test_jsonl_import_is_atomic_on_failure(self, sqlite_conn, tmp_path):
        path = tmp_path / "bad.jsonl"
        lines = [
            json.dumps({"type": "memory", "key": "k_atomic", "content": "ok"}),
            json.dumps({"type": "memory", "key": "k_bad", "content": None}),
        ]
        path.write_text("\n".join(lines), encoding="utf-8")

        res = JSONLImporter().import_file(str(path), sqlite_conn, "test")
        assert not res.is_ok
        db = sqlite_conn.get_memory_db()
        assert db.execute("SELECT COUNT(*) AS c FROM memories WHERE key = 'k_atomic'").fetchone()["c"] == 0


# ---------------------------------------------------------------------------
# #4 pre-truncation fetch pool
# ---------------------------------------------------------------------------


class _FakeKeyword:
    def __init__(self, pairs):
        self.pairs = pairs
        self.last_limit = None

    def search(self, query, limit=10, date_from=None, date_to=None, tags=None, **kwargs):
        self.last_limit = limit
        return Success(self.pairs[:limit])


class TestFetchPool:
    @pytest.mark.asyncio
    async def test_archived_fill_top_k_still_returns_active(self):
        archived1 = _mem("a1", "x", lifecycle_status="archived")
        archived2 = _mem("a2", "x", lifecycle_status="archived")
        active1 = _mem("b1", "x", lifecycle_status="active")
        active2 = _mem("b2", "x", lifecycle_status="active")
        kw = _FakeKeyword([(archived1, 0.9), (archived2, 0.8), (active1, 0.7), (active2, 0.6)])
        engine = SearchEngine(keyword_search=kw)
        res = await engine.search(SearchQuery(text="x", mode="keyword", top_k=2))
        assert isinstance(res, Success)
        assert [r.memory.key for r in res.value] == ["b1", "b2"]
        assert kw.last_limit == 15


# ---------------------------------------------------------------------------
# #5 timezone unification (naive = JST)
# ---------------------------------------------------------------------------


class TestTimezone:
    def test_absolute_date_range_end_day_is_jst_complete(self):
        start, end = parse_date_range("2025-01-01~2025-01-31")
        assert start is not None and end is not None
        assert start.tzinfo is not None and end.tzinfo is not None
        assert start.utcoffset() == timedelta(hours=9)
        assert end.hour == 23 and end.minute == 59 and end.microsecond == 999999

    def test_filter_by_valid_at_mixes_naive_and_aware(self):
        mem = Memory(
            key="v1",
            content="c",
            created_at=get_now(),
            updated_at=get_now(),
            valid_from=datetime(2025, 1, 1, 0, 0),
            valid_until=datetime(2025, 2, 1, 0, 0),
        )
        result = SearchResult(memory=mem, score=1.0, source="keyword")
        inside = datetime(2025, 1, 15, 0, 0, tzinfo=UTC)
        before = datetime(2024, 12, 31, 0, 0, tzinfo=UTC)
        assert [r.memory.key for r in SearchEngine._filter_by_valid_at([result], inside)] == ["v1"]
        assert SearchEngine._filter_by_valid_at([result], before) == []

    def test_time_in_window_treats_naive_as_jst(self):
        mem = _mem("t1", "c", created_at=datetime(2025, 1, 10, 9, 0))
        cue = TimeCue(
            start=datetime(2025, 1, 10, 0, 0, tzinfo=JST),
            end=datetime(2025, 1, 11, 0, 0, tzinfo=JST),
            matched="昨日",
            kind="yesterday",
            confidence="high",
        )
        assert SearchEngine._time_in_window(mem, cue) is True

    def test_get_memory_index_cutoff_excludes_old(self, repo):
        old = get_now() - timedelta(days=400)
        recent = get_now()
        repo.save(Memory(key="old", content="o", created_at=old, updated_at=old))
        repo.save(Memory(key="new", content="n", created_at=recent, updated_at=recent))
        res = repo.get_memory_index()
        assert res.is_ok
        timeline = dict(res.value["timeline"])
        current_month = recent.strftime("%Y-%m")
        assert timeline == {current_month: 1}

    def test_search_keyword_normalizes_naive_date(self, repo):
        now = get_now()
        repo.save(Memory(key="kw1", content="alpha beta", created_at=now, updated_at=now))
        naive_day = datetime(now.year, now.month, now.day, 0, 0)
        res = repo.search_keyword("alpha", date_from=naive_day, date_to=naive_day + timedelta(days=1))
        assert res.is_ok
        assert [m.key for m, _ in res.value] == ["kw1"]


# ---------------------------------------------------------------------------
# #10 offset pagination
# ---------------------------------------------------------------------------


class TestOffsetPagination:
    def test_offset_overrides_page(self, repo):
        base = get_now()
        for i in range(15):
            ts = base + timedelta(seconds=i)
            assert repo.save(Memory(key=f"k{i}", content="c", created_at=ts, updated_at=ts)).is_ok
        res = repo.find_with_pagination(page=1, per_page=10, offset=5)
        assert res.is_ok
        memories, total = res.value
        assert total == 15
        assert len(memories) == 10
        assert memories[0].key == "k9"


# ---------------------------------------------------------------------------
# #15 search_keyword SQL LIMIT
# ---------------------------------------------------------------------------


class TestKeywordLimit:
    def test_search_keyword_caps_scored_rows(self, repo, monkeypatch):
        now = get_now()
        for i in range(60):
            repo.save(Memory(key=f"kw{i}", content="alpha", created_at=now, updated_at=now))
        calls = {"n": 0}

        def fake_score(content, query):
            calls["n"] += 1
            return 1.0

        monkeypatch.setattr(repo, "_simple_relevance_score", fake_score)
        res = repo.search_keyword("alpha", limit=2)
        assert res.is_ok
        assert len(res.value) == 2
        assert calls["n"] == 40


# ---------------------------------------------------------------------------
# #14 SQLiteConnection thread-safe close
# ---------------------------------------------------------------------------


class TestConnectionClose:
    def test_close_from_other_thread_never_closes_foreign_connection(self, tmp_path):
        mgr = SQLiteConnection(str(tmp_path), "p1")
        main_conn = mgr.get_memory_db()
        errors: list[BaseException] = []

        def worker():
            try:
                w = mgr.get_memory_db()
                assert w is not main_conn
                mgr.close()
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        assert errors == []
        # foreign thread's close did not touch main's connection
        assert main_conn.execute("SELECT 1").fetchone() is not None
        # generation bump retires old connections lazily on their owner thread
        reopened = mgr.get_memory_db()
        assert reopened is not main_conn
        with pytest.raises(sqlite3.ProgrammingError):
            main_conn.execute("SELECT 1")
        mgr.close()


class TestRRFRankerRecencyGuard:
    def test_future_created_at_clamps_age_days_without_zero_division(self):
        from datetime import UTC, datetime, timedelta

        from nous.domain.search.engine import SearchQuery, SearchResult
        from nous.domain.search.ranker import RRFRanker

        ranker = RRFRanker()
        now = datetime.now(UTC)
        future_mem = Memory(key="f1", content="future", created_at=now + timedelta(days=1), updated_at=now)
        now_mem = Memory(key="n1", content="now", created_at=now, updated_at=now)
        results = ranker.rank(
            [
                SearchResult(memory=future_mem, score=1.0, source="keyword"),
                SearchResult(memory=now_mem, score=1.0, source="keyword"),
            ],
            SearchQuery(text="future", mode="hybrid", recency_weight=0.5),
        )
        assert len(results) == 2
        by_key = {r.memory.key: r.score for r in results}
        base_rrf = 1.0 / (ranker.k + 1)
        # Future memory is clamped to age_days=0.0 (recency_bonus=1.0), never > 1.0.
        assert by_key["f1"] <= base_rrf * (1.0 + 0.5) + 1e-9

    def test_non_datetime_created_at_is_ignored(self):
        from unittest.mock import MagicMock

        from nous.domain.search.engine import SearchQuery, SearchResult
        from nous.domain.search.ranker import RRFRanker

        mem = MagicMock(key="mk1", importance=0.5, created_at=MagicMock(), content="mock", tags=[])
        results = RRFRanker().rank(
            [SearchResult(memory=mem, score=1.0, source="keyword")],
            SearchQuery(text="mock", mode="hybrid", recency_weight=0.5),
        )
        assert len(results) == 1
