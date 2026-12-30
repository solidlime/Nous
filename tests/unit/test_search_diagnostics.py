"""#399 degraded advisory + #389 recall trace."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nous.domain.memory.entities import Memory
from nous.domain.search.diagnostics import (
    EMBEDDING_ERROR,
    EMBEDDING_UNAVAILABLE,
    QDRANT_UNAVAILABLE,
    RERANKER_FAILED,
    SEMANTIC_FALLBACK,
    TOKENIZER_UNAVAILABLE,
    SearchDiagnostics,
)
from nous.domain.search.engine import SearchEngine, SearchQuery, SearchResult, invalidate_query_cache
from nous.domain.search.ranker import RRFRanker
from nous.domain.shared.errors import SearchError
from nous.domain.shared.result import Failure, Success
from nous.infrastructure import runtime_status


@pytest.fixture(autouse=True)
def _clean_runtime_status():
    runtime_status.clear()
    yield
    runtime_status.clear()


def _mem(key: str, content: str = "content") -> Memory:
    now = datetime.now(UTC)
    return Memory(key=key, content=content, created_at=now, updated_at=now)


def _kw(pairs: list[tuple[Memory, float]] | None = None):
    strat = MagicMock()
    strat.search.return_value = Success(pairs or [])
    return strat


def _sem(pairs: list[tuple[Memory, float]] | None = None, *, ok: bool = True, embedding_loaded: bool | None = None):
    strat = AsyncMock()
    if ok:
        strat.search.return_value = Success(pairs or [])
    else:
        strat.search.return_value = Failure(SearchError("semantic error"))
    if embedding_loaded is not None:
        strat.vector_store = SimpleNamespace(embedding=SimpleNamespace(is_loaded=embedding_loaded))
    else:
        strat.vector_store = None
    return strat


def _codes(query: SearchQuery) -> set[str]:
    return {a.code for a in query.diagnostics.advisories}


@pytest.mark.asyncio
async def test_embedding_unloaded_sets_advisory():
    mem = _mem("k1")
    sem = _sem([], embedding_loaded=False)
    engine = SearchEngine(keyword_search=_kw([(mem, 0.5)]), semantic_search=sem)
    query = SearchQuery(text="hello", mode="hybrid")
    result = await engine.search(query)
    assert result.is_ok
    assert EMBEDDING_UNAVAILABLE in _codes(query)


@pytest.mark.asyncio
async def test_embedding_error_sets_advisory():
    runtime_status.report("embedding", loaded=False, error="encode failed: boom")
    sem = _sem(ok=False)
    engine = SearchEngine(keyword_search=_kw([(_mem("k1"), 0.5)]), semantic_search=sem)
    query = SearchQuery(text="hello", mode="hybrid")
    await engine.search(query)
    assert {SEMANTIC_FALLBACK, EMBEDDING_ERROR} <= _codes(query)


@pytest.mark.asyncio
async def test_qdrant_failure_sets_fallback_and_unavailable():
    runtime_status.report("embedding", loaded=True, error="")
    runtime_status.report("qdrant", ok=False, error="connection refused")
    sem = _sem(ok=False)
    engine = SearchEngine(keyword_search=_kw([(_mem("k1"), 0.5)]), semantic_search=sem)
    query = SearchQuery(text="hello", mode="hybrid")
    await engine.search(query)
    assert {SEMANTIC_FALLBACK, QDRANT_UNAVAILABLE} <= _codes(query)


@pytest.mark.asyncio
async def test_reranker_failure_sets_advisory():
    mem = _mem("k1")
    reranker = MagicMock()
    reranker.enabled = True
    reranker.is_loaded = True
    reranker.rerank.side_effect = RuntimeError("onnx boom")
    engine = SearchEngine(
        keyword_search=_kw([(mem, 0.5)]),
        semantic_search=_sem([], embedding_loaded=True),
        reranker=reranker,
        rerank_enabled=True,
    )
    query = SearchQuery(text="hello", mode="hybrid")
    await engine.search(query)
    assert RERANKER_FAILED in _codes(query)


@pytest.mark.asyncio
async def test_tokenizer_unavailable_sets_advisory():
    runtime_status.report("tokenizer", loaded=False, error="dictionary not found")
    engine = SearchEngine(keyword_search=_kw([(_mem("k1"), 0.5)]), semantic_search=_sem([], embedding_loaded=True))
    query = SearchQuery(text="hello", mode="hybrid")
    await engine.search(query)
    assert TOKENIZER_UNAVAILABLE in _codes(query)


@pytest.mark.asyncio
async def test_normal_search_has_no_advisories():
    mem = _mem("k1")
    runtime_status.report("embedding", loaded=True, error="")
    runtime_status.report("tokenizer", loaded=True, error="")
    engine = SearchEngine(
        keyword_search=_kw([(mem, 0.5)]),
        semantic_search=_sem([(mem, 0.8)], embedding_loaded=True),
        ranker=RRFRanker(),
    )
    query = SearchQuery(text="hello-normal", mode="hybrid")
    result = await engine.search(query)
    assert isinstance(result, Success) and result.value
    assert query.diagnostics.advisories == []


@pytest.mark.asyncio
async def test_trace_records_all_stages_and_caps_lists():
    pairs = [(_mem(f"k{i:02d}"), 0.9 - i * 0.01) for i in range(25)]
    runtime_status.report("embedding", loaded=True, error="")
    runtime_status.report("tokenizer", loaded=True, error="")
    engine = SearchEngine(
        keyword_search=_kw(pairs),
        semantic_search=_sem([(pairs[0][0], 0.99)], embedding_loaded=True),
        ranker=RRFRanker(),
    )
    query = SearchQuery(text="trace-query", mode="hybrid", top_k=5, diagnostics=SearchDiagnostics(trace_enabled=True))
    result = await engine.search(query)
    assert isinstance(result, Success)
    trace = query.diagnostics.trace
    stages = [e["stage"] for e in trace]
    assert {"filters", "keyword", "semantic", "fusion", "graph", "rerank", "gate", "final"} <= set(stages)
    keyword_stage = next(e for e in trace if e["stage"] == "keyword")
    assert len(keyword_stage["top"]) <= 20
    final_stage = next(e for e in trace if e["stage"] == "final")
    assert final_stage["count"] == len(result.value)
    assert [r["key"] for r in final_stage["results"]] == [r.memory.key for r in result.value]


@pytest.mark.asyncio
async def test_trace_disabled_records_nothing_and_cache_key_ignores_diagnostics():
    runtime_status.report("embedding", loaded=True, error="")
    runtime_status.report("tokenizer", loaded=True, error="")
    engine = SearchEngine(
        keyword_search=_kw([(_mem("k1"), 0.5)]),
        semantic_search=_sem([(_mem("k1"), 0.8)], embedding_loaded=True),
        ranker=RRFRanker(),
    )
    off = SearchQuery(text="trace-off-query", mode="hybrid")
    on = SearchQuery(text="trace-off-query", mode="hybrid", diagnostics=SearchDiagnostics(trace_enabled=True))
    assert engine._query_cache_key(off, "hybrid") == engine._query_cache_key(on, "hybrid")
    res_off = await engine.search(off)
    assert off.diagnostics.trace == []
    res_on = await engine.search(on)
    assert len(on.diagnostics.trace) > 0
    assert isinstance(res_off, Success) and isinstance(res_on, Success)
    assert [r.memory.key for r in res_off.value] == [r.memory.key for r in res_on.value]
    assert [round(r.score, 8) for r in res_off.value] == [round(r.score, 8) for r in res_on.value]


@pytest.mark.asyncio
async def test_trace_result_same_when_cache_already_warm():
    invalidate_query_cache()
    runtime_status.report("embedding", loaded=True, error="")
    runtime_status.report("tokenizer", loaded=True, error="")
    engine = SearchEngine(
        keyword_search=_kw([(_mem("k1"), 0.5)]),
        semantic_search=_sem([(_mem("k1"), 0.8)], embedding_loaded=True),
        ranker=RRFRanker(),
    )
    plain = SearchQuery(text="warm-cache-query", mode="hybrid")
    first = await engine.search(plain)  # populates cache
    traced = SearchQuery(text="warm-cache-query", mode="hybrid", diagnostics=SearchDiagnostics(trace_enabled=True))
    second = await engine.search(traced)
    assert isinstance(first, Success) and isinstance(second, Success)
    assert [r.memory.key for r in first.value] == [r.memory.key for r in second.value]
    assert traced.diagnostics.trace  # bypassed cache so stages are present


# ---------------------------------------------------------------------------
# MCP memory_search response shape
# ---------------------------------------------------------------------------


@pytest.fixture
def mcp_tools():
    tools: dict[str, object] = {}

    def mock_tool_decorator():
        def decorator(func):
            tools[func.__name__] = func
            return func

        return decorator

    mock_ctx = MagicMock()
    mock_ctx.memory_service = MagicMock()
    mock_ctx.memory_service.count_memories.return_value = Success(1)
    mock_ctx.event_bus = AsyncMock()
    mock_ctx.record_memory_access = MagicMock()
    mock_ctx.search_engine = AsyncMock()
    mock_ctx.search_engine.set_persona = MagicMock(return_value=None)
    mock_ctx.search_engine._semantic = None
    mock_ctx.memory_repo = None

    mock_mcp = MagicMock()
    mock_mcp.tool = mock_tool_decorator
    with (
        patch("nous.api.mcp.tools.AppContextRegistry") as mock_registry_cls,
        patch("nous.api.mcp.tools.get_current_persona", return_value="test_persona"),
    ):
        mock_registry_cls.get.return_value = mock_ctx
        from nous.api.mcp.tools import register_tools

        register_tools(mock_mcp)
        yield tools, mock_ctx


@pytest.mark.asyncio
async def test_mcp_search_trace_and_degraded_shape(mcp_tools):
    tools, ctx = mcp_tools
    sr = SearchResult(memory=_mem("m1", "content"), score=0.9, source="keyword")

    async def _fake_search(q):
        if q.diagnostics.trace_enabled:
            q.diagnostics.record("filters", query=q.text)
        q.diagnostics.add_advisory(EMBEDDING_UNAVAILABLE, "not loaded")
        return Success([sr])

    ctx.search_engine.search = AsyncMock(side_effect=_fake_search)
    memory_search = tools["memory_search"]

    res = json.loads(await memory_search(query="hello", trace=True))
    data = res["data"]
    assert data["degraded"] == [{"code": EMBEDDING_UNAVAILABLE, "message": "not loaded"}]
    assert data["trace"][0]["stage"] == "filters"

    res2 = json.loads(await memory_search(query="hello"))
    data2 = res2["data"]
    assert "degraded" in data2
    assert "trace" not in data2


@pytest.mark.asyncio
async def test_mcp_search_empty_result_still_reports_degraded(mcp_tools):
    tools, ctx = mcp_tools

    async def _fake_search(q):
        q.diagnostics.add_advisory(QDRANT_UNAVAILABLE, "down")
        return Success([])

    ctx.search_engine.search = AsyncMock(side_effect=_fake_search)
    res = json.loads(await tools["memory_search"](query="nothing"))
    assert res["data"]["degraded"] == [{"code": QDRANT_UNAVAILABLE, "message": "down"}]


@pytest.mark.asyncio
async def test_mcp_search_normal_has_no_diag_keys(mcp_tools):
    tools, ctx = mcp_tools
    ctx.search_engine.search = AsyncMock(
        return_value=Success([SearchResult(memory=_mem("m1"), score=0.5, source="keyword")])
    )
    res = json.loads(await tools["memory_search"](query="hello"))
    assert "degraded" not in res["data"]
    assert "trace" not in res["data"]


# ---------------------------------------------------------------------------
# /health components
# ---------------------------------------------------------------------------


class _FakeQdrantClient:
    def __init__(self, *args, **kwargs):
        pass

    def get_collections(self):
        return SimpleNamespace(collections=[])

    def close(self):
        pass


@pytest.mark.asyncio
async def test_health_components_default_and_reported(monkeypatch):
    from nous.api.http.routers.persona.persona_health import _do_health

    monkeypatch.setattr("qdrant_client.QdrantClient", _FakeQdrantClient)
    # 他モジュールのバックグラウンドロードが runtime_status に書き込むレースを避け、
    # 既定値の検証は空スナップショットで固定する。
    with patch.object(runtime_status, "snapshot", return_value={}):
        body = await _do_health()
    assert body["qdrant"] == "connected"
    comps = body["components"]
    assert comps["embedding"]["loaded"] is False
    assert comps["reranker"]["loaded"] is False
    assert comps["tokenizer"]["loaded"] is False
    assert comps["qdrant"]["ok"] is True

    runtime_status.report("embedding", loaded=True, model="m", dimensions=8, error="")
    body2 = await _do_health()
    assert body2["components"]["embedding"]["loaded"] is True
    assert body2["components"]["embedding"]["dimensions"] == 8


# ---------------------------------------------------------------------------
# Infrastructure reports
# ---------------------------------------------------------------------------


def test_embedding_load_failure_reports(monkeypatch):
    from nous.infrastructure.embedding import model as model_mod

    monkeypatch.setattr(model_mod, "snapshot_download", MagicMock(side_effect=RuntimeError("dl failed")))
    emb = model_mod.EmbeddingModel()
    with pytest.raises(RuntimeError):
        emb._load_model()
    st = runtime_status.get("embedding")
    assert st["loaded"] is False
    assert "dl failed" in st["error"]


def test_reranker_load_failure_reports(monkeypatch):
    from nous.infrastructure.embedding import reranker as rr_mod

    monkeypatch.setattr(rr_mod, "snapshot_download", MagicMock(side_effect=RuntimeError("dl failed")))
    rr = rr_mod.RerankerModel(enabled=True)
    with pytest.raises(RuntimeError):
        rr._load_model()
    st = runtime_status.get("reranker")
    assert st["loaded"] is False
    assert st["enabled"] is True
    assert "dl failed" in st["error"]


@pytest.mark.asyncio
async def test_qdrant_adapter_unloaded_reports_embedding_unavailable():
    from nous.infrastructure.qdrant.adapter import QdrantVectorStore

    emb = MagicMock()
    emb.is_loaded = False
    emb.ensure_loaded_background = MagicMock()
    store = QdrantVectorStore(MagicMock(), emb)
    result = await store.search("persona", "q")
    assert isinstance(result, Success) and result.value == []
    assert runtime_status.get("embedding")["loaded"] is False
    emb.ensure_loaded_background.assert_called_once()


# ---------------------------------------------------------------------------
# REST /api/search response shape
# ---------------------------------------------------------------------------


@pytest.fixture()
async def api_client(tmp_path, monkeypatch):
    import os

    import httpx

    import nous.config.settings as _settings_mod
    from nous.application import use_cases as _uc
    from nous.application.use_cases import AppContextRegistry
    from nous.config.runtime_config import RuntimeConfigManager

    AppContextRegistry.close_all()
    AppContextRegistry._settings = None
    RuntimeConfigManager.reset()
    _settings_mod.get_settings.cache_clear()
    monkeypatch.setattr(_uc.AppContext, "_preload_background", lambda self: None)

    env_overrides = {
        "NOUS_DATA_ROOT": str(tmp_path),
        "NOUS_SERVER__HOST": "127.0.0.1",
        "NOUS_SERVER__PORT": "19996",
        "NOUS_QDRANT__URL": "http://localhost:1",
        "NOUS_LOG_LEVEL": "WARNING",
        "NOUS_IMPORT_DIR": "",
    }
    with patch.dict(os.environ, env_overrides, clear=False):
        from nous.main import create_app

        app_mcp = create_app()
        (tmp_path / "personas" / "search_api_test").mkdir(parents=True, exist_ok=True)
        if _uc.AppContextRegistry._settings is not None:
            from pathlib import Path

            Path(_uc.AppContextRegistry._settings.persona_dir).joinpath("search_api_test").mkdir(
                parents=True, exist_ok=True
            )
        starlette_app = app_mcp.streamable_http_app()
        transport = httpx.ASGITransport(app=starlette_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac
    AppContextRegistry.close_all()
    AppContextRegistry._settings = None
    RuntimeConfigManager.reset()
    _settings_mod.get_settings.cache_clear()


@pytest.mark.asyncio
async def test_rest_search_trace_and_degraded_shape(api_client, monkeypatch):
    captured: dict = {}

    async def _fake_search(self, query):
        captured["trace_enabled"] = query.diagnostics.trace_enabled
        if query.diagnostics.trace_enabled:
            query.diagnostics.record("filters", query=query.text)
        query.diagnostics.add_advisory(EMBEDDING_UNAVAILABLE, "not loaded")
        return Success([])

    monkeypatch.setattr(SearchEngine, "search", _fake_search)
    r1 = await api_client.get("/api/search/search_api_test?q=hi&trace=1")
    assert r1.status_code == 200
    body1 = r1.json()
    assert captured["trace_enabled"] is True
    assert body1["degraded"] == [{"code": EMBEDDING_UNAVAILABLE, "message": "not loaded"}]
    assert body1["trace"][0]["stage"] == "filters"

    r2 = await api_client.get("/api/search/search_api_test?q=hi")
    assert r2.status_code == 200
    body2 = r2.json()
    assert captured["trace_enabled"] is False
    assert body2["degraded"] == [{"code": EMBEDDING_UNAVAILABLE, "message": "not loaded"}]
    assert "trace" not in body2


@pytest.mark.asyncio
async def test_rest_search_normal_has_no_diag_keys(api_client, monkeypatch):
    async def _fake_search(self, query):
        return Success([])

    monkeypatch.setattr(SearchEngine, "search", _fake_search)
    r = await api_client.get("/api/search/search_api_test?q=hi")
    assert r.status_code == 200
    body = r.json()
    assert "degraded" not in body
    assert "trace" not in body


# ---------------------------------------------------------------------------
# Chat MemoryRetriever advisory + debug trace
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_chat_retriever_logs_degraded_and_includes_trace_when_debug(caplog):
    import logging

    from nous.application.chat.pipeline.memory_retriever import _search_memories
    from nous.domain.config.chat_config import ChatConfig

    ctx = MagicMock()
    hits = [SearchResult(memory=_mem("m1", "content-m1"), score=1.0, source="keyword")]
    ctx.memory_service.log_search = MagicMock(return_value=Success(None))

    async def _fake_search(query):
        query.diagnostics.add_advisory(EMBEDDING_UNAVAILABLE, "not loaded")
        if query.diagnostics.trace_enabled:
            query.diagnostics.record("filters", query=query.text)
        return Success(hits)

    ctx.search_engine.search = AsyncMock(side_effect=_fake_search)

    with caplog.at_level(logging.WARNING):
        _text, debug_off, _mems = await _search_memories(ctx, "q", None, ChatConfig(), top_k=5)
    assert "trace" not in debug_off
    assert EMBEDDING_UNAVAILABLE in caplog.text

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        _text, debug_on, _mems = await _search_memories(ctx, "q", None, ChatConfig(), top_k=5, debug=True)
    assert debug_on["trace"]
    assert debug_on["trace"][0]["stage"] == "filters"
    assert EMBEDDING_UNAVAILABLE in caplog.text
