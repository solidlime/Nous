"""Focused tests for agent-facing recall / delta / feedback / search extensions."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from nous.application.wiki.questions import OPEN_QUESTION_TAG, source_context_for
from nous.domain.memory.entities import Memory
from nous.domain.memory.graph import Entity, EntityService
from nous.domain.search.engine import SearchEngine, SearchQuery, SearchResult
from nous.domain.shared.errors import RepositoryError
from nous.domain.shared.result import Failure, Success
from nous.infrastructure.sqlite.entity_repo import SQLiteEntityRepository
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository
from nous.infrastructure.sqlite.relation_repo import SQLiteRelationRepository
from nous.infrastructure.wiki.store import WikiStore


def _mem(key: str, content: str, *, tags=None, when=None, source_context=None) -> Memory:
    now = when or datetime.now(UTC)
    return Memory(
        key=key,
        content=content,
        created_at=now,
        updated_at=now,
        importance=0.6,
        emotion="neutral",
        tags=tags or [],
        source_context=source_context,
    )


@pytest.fixture
def real_ctx(tmp_path, sqlite_conn):
    memory_repo = SQLiteMemoryRepository(sqlite_conn)
    entity_repo = SQLiteEntityRepository(sqlite_conn)
    relation_repo = SQLiteRelationRepository(sqlite_conn)
    ctx = SimpleNamespace(
        memory_repo=memory_repo,
        entity_repo=entity_repo,
        entity_service=EntityService(entity_repo),
        relation_repo=relation_repo,
        connection=sqlite_conn,
        settings=SimpleNamespace(data_root=str(tmp_path)),
        event_bus=AsyncMock(),
        session_id=None,
        vector_store=None,
        persona="test",
        record_memory_access=MagicMock(),
    )
    ctx.memory_service = MagicMock()
    ctx.memory_service.log_search.return_value = Success(None)
    ctx.memory_service.count_memories.return_value = Success(1)
    return ctx


def _envelope(text: str) -> dict:
    return json.loads(text)


@pytest.mark.asyncio
async def test_memory_search_snippet_chars_only_marks_truncated(mock_app_context):
    from nous.api.mcp._tools_memory import _tool_memory_search

    short = _mem("m_short", "short\nbody")
    long = _mem("m_long", "x" * 500)
    mock_app_context.search_engine.search.return_value = Success(
        [
            SearchResult(memory=short, score=1.0, source="keyword"),
            SearchResult(memory=long, score=0.8, source="keyword"),
        ]
    )
    mock_app_context.search_engine._semantic = None
    data = _envelope(await _tool_memory_search(mock_app_context, "p", query="q", snippet_chars=50))
    items = data["data"]["memories"]
    assert items[0]["content"] == "short\nbody"
    assert "content_truncated" not in items[0]
    assert len(items[1]["content"]) <= 50
    assert items[1]["content_truncated"] is True


@pytest.mark.asyncio
async def test_memory_read_many_preserves_order_and_missing(real_ctx):
    from nous.api.mcp._tools_memory import _tool_memory_read_many

    for key in ("a", "b"):
        assert isinstance(real_ctx.memory_repo.save(_mem(key, f"content-{key}", tags=["t"])), Success)
    data = _envelope(await _tool_memory_read_many(real_ctx, "test", keys=["b", "missing", "a"]))
    assert [m["key"] for m in data["data"]["memories"]] == ["b", "a"]
    assert data["data"]["missing"] == ["missing"]
    assert data["data"]["memories"][0]["content"] == "content-b"


@pytest.mark.asyncio
async def test_memory_changes_returns_project_changes_tombstone_wiki_and_question(real_ctx):
    from nous.api.mcp._tools_memory import _tool_memory_changes

    old = datetime.now(UTC) - timedelta(days=5)
    recent = datetime.now(UTC) + timedelta(seconds=10)
    real_ctx.memory_repo.save(_mem("m_old", "old", tags=["project:nous"], when=old))
    real_ctx.connection.get_memory_db().execute(
        "UPDATE memories SET updated_at=? WHERE key='m_old'", (old.isoformat(),)
    )
    real_ctx.connection.get_memory_db().commit()
    real_ctx.memory_repo.save(_mem("m_new", "new", tags=["project:nous"], when=recent))
    real_ctx.memory_repo.save(_mem("m_dead", "dead", tags=["project:nous"], when=recent))
    real_ctx.connection.get_memory_db().execute(
        "UPDATE memories SET lifecycle_status='tombstoned', updated_at=? WHERE key='m_dead'",
        (recent.isoformat(),),
    )
    real_ctx.connection.get_memory_db().commit()
    q = _mem(
        "m_q",
        "open question?",
        tags=[OPEN_QUESTION_TAG, "project:nous"],
        when=recent,
        source_context=source_context_for("qkey:q:x"),
    )
    real_ctx.memory_repo.save(q)
    store = WikiStore(real_ctx.settings.data_root, "test")
    store.write_page("project-nous-topic", "Topic", "body [[other]]", project="nous")
    since = (datetime.now(UTC) - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    data = _envelope(await _tool_memory_changes(real_ctx, "test", since=since, project="nous"))
    body = data["data"]
    keys = {m["key"]: m for m in body["memories"]}
    assert "m_old" not in keys
    assert keys["m_new"]["change"] == "created"
    assert keys["m_dead"]["state"] == "tombstoned" and keys["m_dead"]["deleted"] is True
    assert body["wiki_pages"][0]["slug"] == "project-nous-topic"
    assert [x["key"] for x in body["open_questions"]] == ["m_q"]
    assert body["counts"]["memories"] == len(body["memories"])
    assert body["has_more"] is False

    bad = _envelope(await _tool_memory_changes(real_ctx, "test", since="not-a-date"))
    assert bad["ok"] is False


@pytest.mark.asyncio
async def test_memory_feedback_and_zero_hit_logging(real_ctx, mock_app_context):
    from nous.api.mcp._tools_memory import _tool_memory_feedback, _tool_memory_search

    ok = _envelope(await _tool_memory_feedback(real_ctx, "test", key="m_1", kind="useful", note="n" * 1500))
    assert ok["ok"] is True and isinstance(ok["data"]["id"], int)
    row = (
        real_ctx.connection.get_memory_db()
        .execute("SELECT query, key, kind, note FROM memory_feedback WHERE id=?", (ok["data"]["id"],))
        .fetchone()
    )
    assert row["key"] == "m_1" and row["kind"] == "useful" and len(row["note"]) == 1000

    bad_kind = _envelope(await _tool_memory_feedback(real_ctx, "test", query="q", kind="nope"))
    assert bad_kind["ok"] is False
    missing = _envelope(await _tool_memory_feedback(real_ctx, "test"))
    assert missing["ok"] is False

    mock_app_context.memory_repo = MagicMock()
    mock_app_context.search_engine.search.return_value = Success([])
    mock_app_context.search_engine._semantic = None
    mock_app_context.memory_service.count_memories.return_value = Success(0)
    res = _envelope(await _tool_memory_search(mock_app_context, "p", query="nothing"))
    assert res["ok"] is True
    assert mock_app_context.memory_repo.record_memory_feedback.call_args.kwargs["kind"] == "zero_hit"


def test_search_query_graph_filters_and_cache_key(real_ctx):
    engine = SearchEngine(
        MagicMock(),
        memory_repo=real_ctx.memory_repo,
        link_repo=real_ctx.entity_repo,
        entity_service=real_ctx.entity_service,
    )
    # seed entity links: mem_a & mem_b share ent, mem_c unrelated
    ent = Entity(id="alice", entity_type="person")
    real_ctx.entity_repo.save_entity(ent)
    real_ctx.entity_repo.link_memory_entity("mem_a", "alice")
    real_ctx.entity_repo.link_memory_entity("mem_b", "alice")
    real_ctx.connection.get_memory_db().commit()
    results = [
        SearchResult(memory=_mem("mem_a", "a"), score=1.0, source="keyword"),
        SearchResult(memory=_mem("mem_b", "b"), score=0.9, source="keyword"),
        SearchResult(memory=_mem("mem_c", "c"), score=0.8, source="keyword"),
    ]
    q_related = SearchQuery(text="x", related_to_key="mem_a", lifecycle_status=None)
    assert [r.memory.key for r in engine._post_filter(results, q_related)] == ["mem_b"]
    q_entity = SearchQuery(text="x", entity="alice", lifecycle_status=None)
    assert [r.memory.key for r in engine._post_filter(results, q_entity)] == ["mem_a", "mem_b"]
    k1 = engine._query_cache_key(q_related, "hybrid")
    q_related2 = SearchQuery(text="x", related_to_key="mem_z", lifecycle_status=None)
    assert k1 != engine._query_cache_key(q_related2, "hybrid")


@pytest.mark.asyncio
async def test_memory_search_why_includes_graph_path(real_ctx):
    from nous.api.mcp._tools_memory import _tool_memory_search

    ent = Entity(id="alice", entity_type="person")
    real_ctx.entity_repo.save_entity(ent)
    real_ctx.entity_repo.link_memory_entity("base", "alice")
    real_ctx.entity_repo.link_memory_entity("hit", "alice")
    real_ctx.connection.get_memory_db().commit()
    real_ctx.search_engine = MagicMock()
    real_ctx.search_engine._semantic = None
    real_ctx.search_engine.search = AsyncMock(
        return_value=Success([SearchResult(memory=_mem("hit", "hit content"), score=0.9, source="keyword")])
    )
    data = _envelope(await _tool_memory_search(real_ctx, "test", query="q", related_to_key="base", why=True))
    why = data["data"]["memories"][0]["why"]
    assert "keyword" in why["signals"]
    assert "graph" in why["signals"]
    assert "base" in why["graph_path"] and "hit" in why["graph_path"]


@pytest.mark.asyncio
async def test_recall_sources_dedupe_budget_offset_and_degraded(real_ctx):
    from nous.api.mcp._tools_recall import _tool_recall

    recent = datetime.now(UTC) + timedelta(seconds=10)
    question = _mem(
        "q1",
        "alice open question",
        tags=[OPEN_QUESTION_TAG, "project:nous"],
        when=recent,
        source_context=source_context_for("qkey:q:alice"),
    )
    real_ctx.memory_repo.save(question)
    store = WikiStore(real_ctx.settings.data_root, "test")
    store.write_page("project-nous-alice", "Alice wiki", "alice body", project="nous")
    real_ctx.relation_repo.declare_relation_type("works_on")
    real_ctx.relation_repo.declare_relation("alice", "works_on", "nous")

    sentinel = SearchResult(memory=question, score=0.9, source="keyword")

    async def fake_search(q: SearchQuery):
        q.diagnostics.add_advisory("embedding_unavailable", "vector down")
        return Success([sentinel])

    real_ctx.search_engine = MagicMock()
    real_ctx.search_engine._semantic = None
    real_ctx.search_engine.search = fake_search

    full = _envelope(
        await _tool_recall(
            real_ctx,
            "test",
            query="alice",
            project="nous",
            budget_chars=10000,
            sources=["memory", "wiki", "relation", "question"],
            top_k=5,
        )
    )
    data = full["data"]
    assert data["degraded"][0]["code"] == "embedding_unavailable"
    sources = [i["source"] for i in data["items"]]
    assert "memory" in sources and "wiki" in sources and "relation" in sources
    # memory/question deduped by key, marked as open question
    mem_items = [i for i in data["items"] if i.get("key") == "q1"]
    assert len(mem_items) == 1 and mem_items[0]["source"] == "memory"
    assert mem_items[0].get("open_question") is True
    assert all("why" in i for i in data["items"])

    page = _envelope(await _tool_recall(real_ctx, "test", query="alice", project="nous", budget_chars=1))
    assert page["data"]["has_more"] is True
    assert page["data"]["next_offset"] is not None

    offset1 = _envelope(
        await _tool_recall(real_ctx, "test", query="alice", project="nous", offset=1, budget_chars=10000)
    )
    assert len(offset1["data"]["items"]) == len(data["items"]) - 1

    bad = _envelope(await _tool_recall(real_ctx, "test", query="alice", sources=["bogus"]))
    assert bad["ok"] is False


@pytest.mark.asyncio
async def test_recall_budget_page_always_makes_progress(real_ctx):
    from nous.api.mcp._tools_recall import _tool_recall

    hits = [SearchResult(memory=_mem(f"m{i}", "x" * 200), score=1.0 - i * 0.1, source="keyword") for i in range(3)]
    real_ctx.search_engine = MagicMock()
    real_ctx.search_engine._semantic = None
    real_ctx.search_engine.search = AsyncMock(return_value=Success(hits))
    real_ctx.memory_service.count_memories.return_value = Success(3)

    first = _envelope(await _tool_recall(real_ctx, "test", query="x", sources=["memory"], top_k=3, budget_chars=1))[
        "data"
    ]
    assert first["returned"] >= 1
    assert first["has_more"] is True
    assert first["next_offset"] == first["returned"] > 0

    second = _envelope(
        await _tool_recall(
            real_ctx, "test", query="x", sources=["memory"], top_k=3, budget_chars=1, offset=first["next_offset"]
        )
    )["data"]
    assert second["returned"] >= 1
    assert second["next_offset"] > first["next_offset"]


@pytest.mark.asyncio
async def test_memory_changes_cursor_paginates_mixed_kinds_without_gaps_or_duplicates(real_ctx):
    from nous.api.mcp._tools_memory import _tool_memory_changes

    recent = datetime.now(UTC)
    for i in range(5):
        assert isinstance(
            real_ctx.memory_repo.save(_mem(f"m{i}", f"body-{i}", tags=["project:nous"], when=recent)), Success
        )
    db = real_ctx.connection.get_memory_db()
    same_ts = recent.isoformat()
    db.execute(
        "UPDATE memories SET updated_at=?, created_at=? WHERE tags LIKE ?", (same_ts, same_ts, '%"project:nous"%')
    )
    db.commit()
    store = WikiStore(real_ctx.settings.data_root, "test")
    for i in range(3):
        store.write_page(f"project-nous-w{i}", f"Wiki {i}", "body", project="nous")
    since = (recent - timedelta(days=1)).isoformat()

    seen_mem: list[str] = []
    seen_wiki: list[str] = []
    cursor = None
    for _ in range(10):
        body = _envelope(
            await _tool_memory_changes(real_ctx, "test", since=since, project="nous", limit=2, cursor=cursor)
        )["data"]
        seen_mem.extend(m["key"] for m in body["memories"])
        seen_wiki.extend(p["slug"] for p in body["wiki_pages"])
        if not body["has_more"]:
            assert body["next_cursor"] is None
            break
        assert body["next_cursor"]
        cursor = body["next_cursor"]
    else:
        pytest.fail("memory_changes did not terminate")

    assert len(seen_mem) == 5 and len(set(seen_mem)) == 5
    assert set(seen_mem) == {f"m{i}" for i in range(5)}
    assert len(seen_wiki) == 3 and len(set(seen_wiki)) == 3
    assert set(seen_wiki) == {f"project-nous-w{i}" for i in range(3)}


@pytest.mark.asyncio
async def test_tombstoned_content_not_leaked_by_read_many_or_changes(real_ctx):
    from nous.api.mcp._tools_memory import _tool_memory_changes, _tool_memory_read_many

    recent = datetime.now(UTC) + timedelta(seconds=5)
    secret = "TOP-SECRET-TOMBSTONE-CONTENT"
    assert isinstance(real_ctx.memory_repo.save(_mem("live", "visible", when=recent)), Success)
    assert isinstance(real_ctx.memory_repo.save(_mem("dead", secret, when=recent)), Success)
    assert isinstance(real_ctx.memory_repo.tombstone("dead"), Success)

    raw_read = await _tool_memory_read_many(real_ctx, "test", keys=["dead", "live"])
    read = _envelope(raw_read)
    assert [m["key"] for m in read["data"]["memories"]] == ["live"]
    assert read["data"]["missing"] == ["dead"]
    assert secret not in raw_read

    since = (recent - timedelta(days=1)).isoformat()
    raw_changes = await _tool_memory_changes(real_ctx, "test", since=since, kinds=["memory"])
    body = _envelope(raw_changes)["data"]
    dead = next(m for m in body["memories"] if m["key"] == "dead")
    assert dead["state"] == "tombstoned" and dead["deleted"] is True
    assert dead["snippet"] is None and "content" not in dead
    assert secret not in raw_changes


@pytest.mark.asyncio
async def test_recall_relation_uses_extracted_entity_and_surfaces_failure(real_ctx):
    from nous.api.mcp._tools_recall import _tool_recall

    real_ctx.relation_repo.declare_relation_type("works_on")
    real_ctx.relation_repo.declare_relation("alice", "works_on", "nous")
    ok = _envelope(await _tool_recall(real_ctx, "test", query="Alice works_on Nous", sources=["relation"], top_k=5))[
        "data"
    ]
    assert ok["items"], "natural-language query must resolve extracted entity and return facts"
    assert ok["items"][0]["source"] == "relation"
    assert "works_on" in ok["items"][0]["snippet"]

    class FailingRelationRepo:
        def query_relations(self, **kwargs):
            return Failure(RepositoryError("relation backend down"))

    real_ctx.relation_repo = FailingRelationRepo()
    failed = _envelope(await _tool_recall(real_ctx, "test", query="Alice", sources=["relation"], top_k=5))["data"]
    assert failed["items"] == []
    assert any(d["code"] == "relation_query_failed" for d in failed["degraded"])


def test_entity_filter_exact_match_survives_partial_limit_and_unavailable_is_closed(real_ctx):
    engine = SearchEngine(
        MagicMock(),
        memory_repo=real_ctx.memory_repo,
        link_repo=real_ctx.entity_repo,
        entity_service=real_ctx.entity_service,
    )
    real_ctx.entity_repo.save_entity(Entity(id="alice", entity_type="person"))
    real_ctx.entity_repo.link_memory_entity("mem_exact", "alice")
    for i in range(25):
        eid = f"alice_{i:02d}"
        real_ctx.entity_repo.save_entity(Entity(id=eid, entity_type="person"))
    real_ctx.entity_repo.link_memory_entity("mem_partial", "alice_00")
    db = real_ctx.connection.get_memory_db()
    db.execute("UPDATE entities SET mention_count=100 WHERE id LIKE 'alice_%'")
    db.execute("UPDATE entities SET mention_count=999 WHERE id='alice_00'")
    db.commit()

    results = [
        SearchResult(memory=_mem("mem_exact", "exact"), score=1.0, source="keyword"),
        SearchResult(memory=_mem("mem_partial", "partial"), score=0.9, source="keyword"),
        SearchResult(memory=_mem("mem_other", "other"), score=0.8, source="keyword"),
    ]
    q = SearchQuery(text="x", entity="alice", lifecycle_status=None)
    assert [r.memory.key for r in engine._post_filter(results, q)] == ["mem_exact", "mem_partial"]

    closed_engine = SearchEngine(MagicMock(), memory_repo=None, link_repo=None, entity_service=None)
    q_unavailable = SearchQuery(text="x", entity="alice", lifecycle_status=None)
    assert closed_engine._post_filter(results, q_unavailable) == []
    assert any(a.code == "graph_filter_unavailable" for a in q_unavailable.diagnostics.advisories)


@pytest.mark.asyncio
async def test_memory_feedback_caps_query_and_note(real_ctx):
    from nous.api.mcp._tools_memory import _tool_memory_feedback

    data = _envelope(
        await _tool_memory_feedback(real_ctx, "test", query="q" * 2500, key="m1", kind="missing", note="n" * 1500)
    )["data"]
    row = (
        real_ctx.connection.get_memory_db()
        .execute("SELECT query, note FROM memory_feedback WHERE id=?", (data["id"],))
        .fetchone()
    )
    assert len(row["query"]) == 2000
    assert len(row["note"]) == 1000


def test_find_open_questions_sql_filters_project_and_lifecycle(real_ctx):
    recent = datetime.now(UTC) + timedelta(seconds=5)
    real_ctx.memory_repo.save(
        _mem(
            "q_nous",
            "nous q",
            tags=[OPEN_QUESTION_TAG, "project:nous"],
            when=recent,
            source_context=source_context_for("qkey:q:nous"),
        )
    )
    real_ctx.memory_repo.save(
        _mem(
            "q_other",
            "other q",
            tags=[OPEN_QUESTION_TAG, "project:other"],
            when=recent,
            source_context=source_context_for("qkey:q:other"),
        )
    )
    real_ctx.memory_repo.save(
        _mem(
            "q_dead",
            "dead q",
            tags=[OPEN_QUESTION_TAG, "project:nous"],
            when=recent,
            source_context=source_context_for("qkey:q:dead"),
        )
    )
    real_ctx.memory_repo.tombstone("q_dead")
    result = real_ctx.memory_repo.find_open_questions(project="nous")
    assert isinstance(result, Success)
    assert [m.key for m in result.value] == ["q_nous"]
