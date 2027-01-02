"""Audit fix regressions: MCP memory_update, HTTP/MCP validation, wiki history, MCP client, pi ext."""

from __future__ import annotations

import contextlib
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nous.config.settings import PluginConfig
from nous.domain.memory.entities import Memory
from nous.domain.search.engine import SearchResult
from nous.domain.shared.result import Success
from nous.infrastructure.mcp_client.types import MCPServerConfig
from nous.infrastructure.wiki.store import WikiPage, WikiStore, parse_page, render_page

pytestmark = pytest.mark.unit


def _mem(key: str, tags: list[str], content: str = "c") -> Memory:
    from nous.domain.shared.time_utils import get_now

    now = get_now()
    return Memory(key=key, content=content, created_at=now, updated_at=now, tags=tags)


# ---------------------------------------------------------------------------
# #1 MCP memory_update(query=...) with real SearchResult
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_memory_update_query_uses_search_result_memory_key(mock_app_context):
    from nous.api.mcp import _tools_memory as m

    memory = _mem("mem_real", [])
    mock_app_context.search_engine.search = AsyncMock(
        return_value=Success([SearchResult(memory=memory, score=0.95, source="hybrid")])
    )
    mock_app_context.memory_service.update_memory.return_value = Success(memory)

    raw = await m._tool_memory_update(mock_app_context, "p", query="real", content="updated")
    data = json.loads(raw)
    assert data["ok"] is True, data
    assert data["data"]["key"] == "mem_real"
    mock_app_context.memory_service.update_memory.assert_called_once_with("mem_real", content="updated")


# ---------------------------------------------------------------------------
# #10 events_ingest body/event validation + DDL cache + admin body type
# ---------------------------------------------------------------------------


def _events_env() -> SimpleNamespace:
    from tests.unit.test_plugin_auth import _make_app, _make_settings, _mock_context

    settings = _make_settings(plugin=PluginConfig(enabled=True, api_key="k"))
    client = _make_app(settings)
    ctx = _mock_context("herta-test", settings)
    ctx.connection.data_dir = "tmp-data-dir"
    ctx.connection.persona = "herta-test"
    return SimpleNamespace(client=client, ctx=ctx, settings=settings)


def _post_ingest(env: SimpleNamespace, *, json_body: object | None = None, content: bytes | str | None = None):
    import nous.main as main_mod

    original_getter = main_mod.get_settings
    main_mod.get_settings = lambda: env.settings  # type: ignore[assignment]
    headers = {"Authorization": "Bearer k"}
    try:
        with (
            patch("nous.api.http.plugin_auth.get_settings", return_value=env.settings),
            patch("nous.api.http.routers.events_ingest._safe_get_context", return_value=env.ctx),
            patch("nous.api.http.routers.events_ingest.SessionEventRepository") as repo_cls,
        ):
            repo_cls.return_value.exists_identical.return_value = False
            if content is not None:
                resp = env.client.post(
                    "/api/events/ingest",
                    content=content,
                    headers={**headers, "Content-Type": "application/json"},
                )
            else:
                resp = env.client.post("/api/events/ingest", json=json_body, headers=headers)
    finally:
        main_mod.get_settings = original_getter
    return resp, repo_cls


def test_events_ingest_rejects_array_body() -> None:
    env = _events_env()
    resp, _ = _post_ingest(env, json_body=[{"type": "x", "summary": "y"}])
    assert resp.status_code == 400
    assert "Expected JSON object" in resp.json()["error"]["message"]


def test_events_ingest_rejects_null_body() -> None:
    env = _events_env()
    resp, _ = _post_ingest(env, content="null")
    assert resp.status_code == 400
    assert "Expected JSON object" in resp.json()["error"]["message"]


def test_events_ingest_skips_malformed_event_fields() -> None:
    env = _events_env()
    body = {
        "session_id": "sess_bad",
        "persona": "herta-test",
        "events": [
            {"type": None, "summary": "x"},
            {"type": "tool_call", "summary": 123},
            {"type": "tool_call", "summary": "valid"},
        ],
    }
    resp, repo_cls = _post_ingest(env, json_body=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["count"] == 1
    assert data["skipped"] == 2
    repo_cls.return_value.insert.assert_called_once()


def test_events_ingest_ddl_runs_once_per_db(tmp_path) -> None:
    env = _events_env()
    env.ctx.connection.data_dir = str(tmp_path)
    body = {
        "session_id": "sess_ddl",
        "persona": "herta-test",
        "events": [{"type": "tool_call", "summary": "x"}],
    }
    resp1, _ = _post_ingest(env, json_body=body)
    resp2, _ = _post_ingest(env, json_body=body)
    assert resp1.status_code == 200 and resp2.status_code == 200
    db = env.ctx.connection.get_memory_db.return_value
    create_calls = [c for c in db.execute.call_args_list if "CREATE TABLE" in str(c.args[0])]
    assert len(create_calls) == 1


def test_admin_settings_put_rejects_array_body() -> None:
    from nous.api.http.routers.admin import register_admin_routes

    captured: dict = {}

    class FakeMcp:
        def custom_route(self, path, methods):
            def deco(fn):
                for method in methods:
                    captured[(path, method)] = fn
                return fn

            return deco

    register_admin_routes(FakeMcp())

    class FakeRequest:
        headers: dict = {}
        query_params = ""

        async def json(self):
            return ["not", "an", "object"]

    resp = pytest.importorskip("asyncio").run(captured[("/api/settings", "PUT")](FakeRequest()))
    assert resp.status_code == 400
    assert "Expected JSON object" in json.loads(resp.body)["error"]["message"]


@pytest.mark.asyncio
async def test_list_memories_passes_offset_to_repo(monkeypatch):
    from nous.api.http.routers.memory import memory as memory_router

    captured: dict = {}

    class FakeMcp:
        def custom_route(self, path, methods):
            def deco(fn):
                for method in methods:
                    captured[(path, method)] = fn
                return fn

            return deco

    memory_router.register_memory_routes(FakeMcp())

    class FakeRequest:
        path_params = {"persona": "p"}
        query_params = {"limit": "10", "offset": "5"}
        headers: dict = {}

    ctx = MagicMock()
    ctx.memory_repo.find_with_pagination.return_value = Success(([], 0))
    monkeypatch.setattr(memory_router, "_resolve_persona_from_request", lambda request: "p")
    monkeypatch.setattr(memory_router, "_safe_get_context", lambda persona: ctx)

    resp = await captured[("/api/memories/{persona}", "GET")](FakeRequest())
    assert resp.status_code == 200
    kwargs = ctx.memory_repo.find_with_pagination.call_args.kwargs
    assert kwargs["offset"] == 5
    assert kwargs["page"] == 1
    assert kwargs["per_page"] == 10


# ---------------------------------------------------------------------------
# #12 Wiki frontmatter escaping + concurrent history lock
# ---------------------------------------------------------------------------


def test_wiki_render_page_sanitizes_frontmatter_newlines():
    page = WikiPage(
        slug="s",
        title="T\nproject: evil\n---\ninjected",
        body="body",
        project="real\ntags: fake",
        sources=("k1\nkey: injected",),
    )
    rendered = render_page(page)
    parsed = parse_page("s", rendered)
    assert parsed.title == "T project: evil --- injected"
    assert parsed.project == "real tags: fake"
    assert parsed.body == "body"
    assert not any(line.startswith("key:") for line in rendered.splitlines())
    assert [ln for ln in rendered.splitlines() if ln == "---"] == ["---", "---"]


def test_wiki_push_history_concurrent_unique_sequential_revs(tmp_path):
    store = WikiStore(tmp_path, "p")
    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(lambda i: store._push_history("p-conc", f"raw-{i}", "write"), range(10)))
    entries = store._history_entries("p-conc")
    revs = sorted(e["rev"] for e in entries)
    assert revs == list(range(1, 11))
    assert {e["raw"] for e in entries} == {f"raw-{i}" for i in range(10)}


# ---------------------------------------------------------------------------
# #13 MCP client stdio env + disabled server rejection
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_stdio_client_passes_env_and_headers(monkeypatch):
    import mcp.client.stdio as stdio_mod

    from nous.infrastructure.mcp_client import stdio_client as mod

    monkeypatch.setenv("NOUS_ENV_PROBE", "probe")
    captured: dict = {}

    class FakeParams:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    @contextlib.asynccontextmanager
    async def fake_stdio(params):
        captured["params"] = params
        raise RuntimeError("stop after capturing params")
        yield  # pragma: no cover

    monkeypatch.setattr(stdio_mod, "StdioServerParameters", FakeParams)
    monkeypatch.setattr(stdio_mod, "stdio_client", fake_stdio)
    monkeypatch.setattr(
        mod, "get_settings", lambda: SimpleNamespace(mcp_client=SimpleNamespace(request_timeout_seconds=5))
    )

    with_headers = MCPServerConfig(name="srv", transport="stdio", command="echo", headers={"EXTRA": "v"})
    assert await mod.list_tools(with_headers) == []
    env = captured["params"].env
    assert env["NOUS_ENV_PROBE"] == "probe"
    assert env["EXTRA"] == "v"

    no_headers = MCPServerConfig(name="srv", transport="stdio", command="echo")
    await mod.call_tool(no_headers, "t", {})
    assert captured["params"].env is None


@pytest.mark.asyncio
async def test_pool_call_tool_rejects_disabled_server():
    from nous.infrastructure.mcp_client.pool import MCPClientPool

    cfg = {"name": "off", "transport": "http", "url": "http://localhost:9999", "enabled": False}
    async with MCPClientPool([cfg]) as pool:
        result = await pool.call_tool("off__tool", {})
    assert result == {"error": "MCP server is disabled: off"}


# ---------------------------------------------------------------------------
# #15 project_context resolved persona + no find_all full scan
# ---------------------------------------------------------------------------


def test_project_context_memories_with_uses_pagination_not_find_all():
    from nous.api.http.routers.memory.project_context import _memories_with

    repo = MagicMock()
    kept = _mem("k1", ["project:nous"])
    repo.find_with_pagination.return_value = Success(([kept, _mem("k2", ["project:nous-extra"])], 2))
    ctx = SimpleNamespace(memory_repo=repo)

    found = _memories_with(ctx, "project:nous")
    assert [m.key for m in found] == ["k1"]
    repo.find_with_pagination.assert_called_once_with(page=1, per_page=500, tag="project:nous")
    repo.find_all.assert_not_called()


@pytest.mark.asyncio
async def test_project_context_route_uses_resolved_persona(monkeypatch, tmp_path):
    from nous.api.http.routers.memory import project_context as pc

    captured: dict = {}

    class FakeMcp:
        def custom_route(self, path, methods):
            def deco(fn):
                captured[(path, methods[0])] = fn
                return fn

            return deco

    pc.register_project_context_routes(FakeMcp())

    class FakeRequest:
        path_params = {"persona": "raw_path", "slug": "nous"}
        query_params: dict = {}
        headers: dict = {}

    ctx = MagicMock()
    ctx.memory_repo.find_with_pagination.return_value = Success(([], 0))
    ctx.settings.data_root = str(tmp_path)
    seen: list[str] = []
    monkeypatch.setattr(pc, "_resolve_persona_from_request", lambda request: "resolved_p")
    monkeypatch.setattr(pc, "_safe_get_context", lambda persona: seen.append(persona) or ctx)

    resp = await captured[("/api/project/{persona}/{slug}/context", "GET")](FakeRequest())
    assert resp.status_code == 200
    assert seen == ["resolved_p"]
    assert json.loads(resp.body)["persona"] == "resolved_p"
    assert "find_all" not in str(ctx.memory_repo.method_calls)
