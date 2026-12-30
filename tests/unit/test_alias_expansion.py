"""#394: 宣言的エイリアス（正規化・上限・CRUD・persona分離・FTS拡張）。"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest

from nous.api.mcp._tools_alias import (
    _tool_memory_declare_alias,
    _tool_memory_delete_alias,
    _tool_memory_list_aliases,
)
from nous.application.use_cases import SQLiteKeywordSearch
from nous.domain.memory.entities import Memory
from nous.domain.search.aliases import (
    MAX_ALIASES,
    MAX_ITEMS,
    MAX_TEXT,
    expand_alias_terms,
    normalize_alias_text,
    normalize_declaration,
)
from nous.domain.search.diagnostics import SearchDiagnostics
from nous.domain.search.engine import SearchEngine, SearchQuery
from nous.domain.shared.result import Success
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository


def _mem(key: str, content: str) -> Memory:
    now = datetime.now(UTC)
    return Memory(key=key, content=content, created_at=now, updated_at=now, importance=0.5, emotion="neutral", tags=[])


def test_normalize_alias_text_nfkc_casefold_and_spaces():
    assert normalize_alias_text("  ＡＢＣ　　D  ") == "abc d"
    assert normalize_alias_text("ＡＩ\t　エージェント") == "ai エージェント"


def test_validation_limits_reject_not_truncate():
    with pytest.raises(ValueError):
        normalize_declaration("", ["a"])
    with pytest.raises(ValueError):
        normalize_declaration("x", [])
    with pytest.raises(ValueError):
        normalize_declaration("x", ["a" * (MAX_TEXT + 1)])
    with pytest.raises(ValueError):
        normalize_declaration("x" * (MAX_TEXT + 1), ["a"])
    too_many = [f"a{i}" for i in range(MAX_ITEMS + 1)]
    with pytest.raises(ValueError):
        normalize_declaration("x", too_many)


def test_declare_aliases_crud_and_max_aliases(sqlite_conn):
    repo = SQLiteMemoryRepository(sqlite_conn)
    res = repo.declare_aliases("test", "  ＡＩ エージェント ", ["Herta", "  herta  ", "人形"])
    assert isinstance(res, Success)
    assert res.value["canonical"] == "ai エージェント"
    assert res.value["aliases"] == ["herta", "人形"]
    listed = repo.list_aliases("test")
    assert isinstance(listed, Success)
    assert listed.value == [{"canonical": "ai エージェント", "aliases": ["herta", "人形"]}]
    # duplicate declaration is idempotent
    again = repo.declare_aliases("test", "AI エージェント", ["herta"])
    assert isinstance(again, Success)
    # delete one alias
    deleted = repo.delete_alias("test", "ai エージェント", "herta")
    assert isinstance(deleted, Success) and deleted.value == 1
    listed_after = repo.list_aliases("test")
    assert isinstance(listed_after, Success)
    assert listed_after.value == [{"canonical": "ai エージェント", "aliases": ["人形"]}]
    # delete whole canonical
    deleted_all = repo.delete_alias("test", "AI エージェント")
    assert isinstance(deleted_all, Success) and deleted_all.value == 1
    listed_empty = repo.list_aliases("test")
    assert isinstance(listed_empty, Success)
    assert listed_empty.value == []


def test_declare_aliases_rejects_over_max_aliases_per_canonical(sqlite_conn):
    repo = SQLiteMemoryRepository(sqlite_conn)
    first = [f"a{i}" for i in range(MAX_ALIASES)]
    assert isinstance(repo.declare_aliases("test", "big", first), Success)
    over = repo.declare_aliases("test", "big", ["overflow"])
    assert not isinstance(over, Success)
    assert "max" in str(over.error)


def test_persona_isolation(tmp_path):
    c1 = SQLiteConnection(str(tmp_path), "p1")
    c2 = SQLiteConnection(str(tmp_path), "p2")
    c1.initialize_schema()
    c2.initialize_schema()
    r1 = SQLiteMemoryRepository(c1)
    r2 = SQLiteMemoryRepository(c2)
    assert isinstance(r1.declare_aliases("p1", "alpha", ["a1"]), Success)
    assert isinstance(r2.declare_aliases("p2", "beta", ["b1"]), Success)
    assert r1.expand_query_aliases("a1 query") == (["alpha"], ["alpha"])
    assert r2.expand_query_aliases("a1 query") == ([], [])
    assert r2.expand_query_aliases("b1 query") == (["beta"], ["beta"])


def test_expand_alias_terms_skips_terms_present_in_query_and_caps():
    rows = [("alpha", "a1"), ("alpha", "a2"), ("beta", "b1")]
    extras, matched = expand_alias_terms(rows, "a1 and b1")
    assert matched == ["alpha", "beta"]
    assert "a1" not in extras and "b1" not in extras
    assert "alpha" in extras and "a2" in extras and "beta" in extras
    many = [(f"canon{i}", f"al{i}") for i in range(20)]
    extras2, _ = expand_alias_terms(many, "al0 al1 al2 al3 al4 al5", max_terms=3)
    assert len(extras2) == 3


def test_fts_and_keyword_recall_widens_with_alias_expansion(sqlite_conn):
    repo = SQLiteMemoryRepository(sqlite_conn)
    repo.save(_mem("m_alpha", "alpha deployment notes only"))
    repo.save(_mem("m_other", "unrelated cooking recipe"))
    repo.declare_aliases("test", "alpha", ["a1"])
    extras, matched = repo.expand_query_aliases("a1 deployment")
    assert extras == ["alpha"] and matched == ["alpha"]

    base = repo.search_fts("a1 deployment")
    assert isinstance(base, Success)
    assert base.value == []
    widened = repo.search_fts("a1 deployment", extra_terms=extras)
    assert isinstance(widened, Success)
    keys = [m.key for m, _ in widened.value]
    assert "m_alpha" in keys and "m_other" not in keys
    # original results are never removed when present
    original = repo.search_fts("alpha deployment")
    assert isinstance(original, Success)
    orig_keys = [m.key for m, _ in original.value]
    both = repo.search_fts("alpha deployment", extra_terms=["a1"])
    assert isinstance(both, Success)
    both_keys = [m.key for m, _ in both.value]
    assert set(orig_keys) <= set(both_keys)
    # LIKE keyword path widens too
    kw_base = repo.search_keyword("a1 deployment")
    kw_widened = repo.search_keyword("a1 deployment", extra_terms=extras)
    assert isinstance(kw_base, Success) and kw_base.value == []
    assert isinstance(kw_widened, Success)
    assert "m_alpha" in [m.key for m, _ in kw_widened.value]


def test_fts_syntax_safe_with_special_chars_and_spaces(sqlite_conn):
    repo = SQLiteMemoryRepository(sqlite_conn)
    repo.save(_mem("m1", "hello world"))
    nasty = ['a"b', "OR", "*", "(x OR y)", "two words", "NOT"]
    for query in ["hello", 'a"b', "OR", "*"]:
        res = repo.search_fts(query, extra_terms=nasty)
        assert isinstance(res, Success)
        kw = repo.search_keyword(query, extra_terms=nasty)
        assert isinstance(kw, Success)


def test_engine_alias_expansion_records_trace_and_widens_recall(sqlite_conn):
    repo = SQLiteMemoryRepository(sqlite_conn)
    repo.save(_mem("m_alpha", "alpha deployment notes only"))
    repo.declare_aliases("test", "alpha", ["a1"])
    engine = SearchEngine(keyword_search=SQLiteKeywordSearch(repo), memory_repo=repo)
    diag = SearchDiagnostics(trace_enabled=True)
    result = asyncio.run(engine.search(SearchQuery(text="a1", mode="hybrid", top_k=5, diagnostics=diag)))
    assert isinstance(result, Success)
    assert "m_alpha" in {r.memory.key for r in result.value}
    alias_traces = [t for t in diag.trace if t.get("stage") == "alias_expansion"]
    assert alias_traces
    assert alias_traces[0]["matched_entities"] == ["alpha"]
    assert "alpha" in alias_traces[0]["extra_terms"]
    # query without any alias/canonical match leaves trace empty
    diag2 = SearchDiagnostics(trace_enabled=True)
    await_engine = asyncio.run(engine.search(SearchQuery(text="cooking", mode="hybrid", top_k=5, diagnostics=diag2)))
    assert isinstance(await_engine, Success)
    assert not [t for t in diag2.trace if t.get("stage") == "alias_expansion"]


def test_mcp_alias_tools(sqlite_conn):
    repo = SQLiteMemoryRepository(sqlite_conn)
    ctx = cast("Any", SimpleNamespace(memory_repo=repo, event_bus=AsyncMock(), session_id=None, persona="test"))
    ok = json.loads(asyncio.run(_tool_memory_declare_alias(ctx, "test", entity="AI", aliases=["ai-chan"])))  # type: ignore[arg-type]
    assert ok["ok"] is True and ok["data"]["canonical"] == "ai"
    listed = json.loads(asyncio.run(_tool_memory_list_aliases(ctx, "test")))  # type: ignore[arg-type]
    assert listed["data"]["entities"] == [{"canonical": "ai", "aliases": ["ai-chan"]}]
    bad = json.loads(asyncio.run(_tool_memory_declare_alias(ctx, "test", entity="", aliases=["x"])))  # type: ignore[arg-type]
    assert bad["ok"] is False and bad["error"]["code"] == "VALIDATION_ERROR"
    deleted = json.loads(asyncio.run(_tool_memory_delete_alias(ctx, "test", entity="AI", alias="ai-chan")))  # type: ignore[arg-type]
    assert deleted["ok"] is True and deleted["data"]["deleted"] == 1


def test_rest_alias_routes(sqlite_conn, monkeypatch):
    from nous.api.http.routers.memory import aliases as router

    repo = SQLiteMemoryRepository(sqlite_conn)
    monkeypatch.setattr(router, "_resolve_persona_from_request", lambda request: "test")
    monkeypatch.setattr(router, "_safe_get_context", lambda persona: SimpleNamespace(memory_repo=repo))

    routes = {}

    class FakeMCP:
        def custom_route(self, path, methods):
            def deco(fn):
                for m in methods:
                    routes[(path, m)] = fn
                return fn

            return deco

    class FakeRequest:
        def __init__(self, body=None, query_params=None):
            self._body = body
            self.query_params = query_params or {}

        async def json(self):
            return self._body

    router.register_alias_routes(FakeMCP())
    post = routes[("/api/memory/aliases/{persona}", "POST")]
    resp = asyncio.run(post(FakeRequest(body={"entity": "alpha", "aliases": ["a1"]})))
    assert resp.status_code == 200
    get = routes[("/api/memory/aliases/{persona}", "GET")]
    resp2 = asyncio.run(get(FakeRequest()))
    body = json.loads(resp2.body)
    assert body["entities"] == [{"canonical": "alpha", "aliases": ["a1"]}]
    delete = routes[("/api/memory/aliases/{persona}", "DELETE")]
    resp3 = asyncio.run(delete(FakeRequest(query_params={"entity": "alpha", "alias": "a1"})))
    assert json.loads(resp3.body)["deleted"] == 1
