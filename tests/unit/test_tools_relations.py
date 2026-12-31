"""#402/#403: 関係オントロジーの MCP ツール / REST ルート。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

from nous.api.mcp._tools_relations import (
    _tool_memory_declare_relation,
    _tool_memory_declare_relation_type,
    _tool_memory_list_relation_types,
    _tool_memory_query_relations,
)
from nous.infrastructure.sqlite.relation_repo import SQLiteRelationRepository


def _ctx(repo: SQLiteRelationRepository) -> Any:
    return cast("Any", SimpleNamespace(relation_repo=repo, event_bus=AsyncMock(), session_id=None, persona="test"))


def _call(coro: Any) -> dict:
    return json.loads(asyncio.run(coro))


def test_mcp_relation_tools(sqlite_conn):
    repo = SQLiteRelationRepository(sqlite_conn)
    ctx = _ctx(repo)

    declared = _call(
        _tool_memory_declare_relation_type(
            ctx,
            "test",
            name="worked_at",
            inverse_of=None,
            transitive=False,
            functional=False,
            domain_type="person",
            range_type="org",
        )
    )
    assert declared["ok"] is True
    assert declared["data"]["name"] == "worked_at"

    listed = _call(_tool_memory_list_relation_types(ctx, "test"))
    assert listed["ok"] is True
    assert listed["data"]["persona"] == "test"
    assert [t["name"] for t in listed["data"]["relation_types"]] == ["worked_at"]

    fact = _call(
        _tool_memory_declare_relation(
            ctx, "test", subject="Alice", predicate="worked_at", object="Acme", valid_from="2025-01-01", valid_to=None
        )
    )
    assert fact["ok"] is True
    assert fact["data"]["subject"] == "alice"
    assert fact["data"]["predicate"] == "worked_at"

    queried = _call(_tool_memory_query_relations(ctx, "test", entity="alice", depth=1))
    assert queried["ok"] is True
    assert queried["data"]["persona"] == "test"
    assert queried["data"]["as_of"]
    assert [f["object"] for f in queried["data"]["facts"]] == ["acme"]


def test_mcp_relation_tools_symmetric_and_recorded_as_of(sqlite_conn):
    repo = SQLiteRelationRepository(sqlite_conn)
    ctx = _ctx(repo)

    declared = _call(_tool_memory_declare_relation_type(ctx, "test", name="friend", symmetric=True))
    assert declared["ok"] is True
    assert declared["data"]["symmetric"] is True

    fact = _call(_tool_memory_declare_relation(ctx, "test", subject="alice", predicate="friend", object="bob"))
    fact_id = fact["data"]["id"]

    queried = _call(_tool_memory_query_relations(ctx, "test", entity="alice", depth=1, recorded_as_of="2999-01-01"))
    assert queried["ok"] is True
    facts = queried["data"]["facts"]
    assert len(facts) == 2
    derived = next(f for f in facts if f["derived"])
    assert derived["id"] is None
    assert derived["derived_from"] == [fact_id]
    assert all(f["recorded_at"] for f in facts)

    past = _call(_tool_memory_query_relations(ctx, "test", entity="alice", recorded_as_of="2000-01-01"))
    assert past["ok"] is True
    assert past["data"]["facts"] == []


def test_mcp_relation_tool_validation_errors(sqlite_conn):
    repo = SQLiteRelationRepository(sqlite_conn)
    ctx = _ctx(repo)

    bad_type = _call(_tool_memory_declare_relation_type(ctx, "test", name="Bad Name"))
    assert bad_type["ok"] is False
    assert bad_type["error"]["code"] == "VALIDATION_ERROR"

    undeclared = _call(_tool_memory_declare_relation(ctx, "test", subject="a", predicate="nope", object="b"))
    assert undeclared["ok"] is False
    assert undeclared["error"]["code"] == "VALIDATION_ERROR"

    bad_depth = _call(_tool_memory_query_relations(ctx, "test", entity="alice", depth=99))
    assert bad_depth["ok"] is False
    assert bad_depth["error"]["code"] == "VALIDATION_ERROR"


async def _async_value(value: Any) -> Any:
    return value


def _fake_request(body: Any = None, query_params: dict[str, str] | None = None):
    return SimpleNamespace(_body=body, query_params=query_params or {}, json=lambda: _async_value(body))


def _rest_ctx(monkeypatch, repo):
    from nous.api.http.routers.memory import relations as router

    monkeypatch.setattr(router, "_resolve_persona_from_request", lambda request: "test")
    monkeypatch.setattr(router, "_safe_get_context", lambda persona: SimpleNamespace(relation_repo=repo))

    routes: dict[tuple[str, str], Any] = {}

    class FakeMCP:
        def custom_route(self, path: str, methods: list[str]):
            def deco(fn):
                for m in methods:
                    routes[(path, m)] = fn
                return fn

            return deco

    router.register_relation_routes(FakeMCP())
    return routes


def test_rest_relation_routes_register_and_work(sqlite_conn, monkeypatch):
    repo = SQLiteRelationRepository(sqlite_conn)
    routes = _rest_ctx(monkeypatch, repo)

    assert set(routes) == {
        ("/api/memory/relation-types/{persona}", "GET"),
        ("/api/memory/relation-types/{persona}", "POST"),
        ("/api/memory/relations/{persona}", "GET"),
        ("/api/memory/relations/{persona}", "POST"),
    }

    post_type = routes[("/api/memory/relation-types/{persona}", "POST")]
    resp = asyncio.run(
        post_type(_fake_request({"name": "knows", "inverse_of": None, "transitive": True, "symmetric": True}))
    )
    assert resp.status_code == 200
    assert json.loads(resp.body)["status"] == "ok"
    assert json.loads(resp.body)["name"] == "knows"
    assert json.loads(resp.body)["symmetric"] is True

    get_types = routes[("/api/memory/relation-types/{persona}", "GET")]
    resp = asyncio.run(get_types(_fake_request()))
    assert json.loads(resp.body)["relation_types"][0]["name"] == "knows"

    post_rel = routes[("/api/memory/relations/{persona}", "POST")]
    resp = asyncio.run(post_rel(_fake_request({"subject": "Alice", "predicate": "knows", "object": "Bob"})))
    assert resp.status_code == 200
    assert json.loads(resp.body)["subject"] == "alice"

    get_rel = routes[("/api/memory/relations/{persona}", "GET")]
    resp = asyncio.run(get_rel(_fake_request(query_params={"entity": "alice", "depth": "1"})))
    assert resp.status_code == 200
    body = json.loads(resp.body)
    assert body["persona"] == "test"
    assert [(f["subject"], f["object"], f["derived"]) for f in body["facts"]] == [
        ("alice", "bob", False),
        ("bob", "alice", True),
    ]

    resp = asyncio.run(
        get_rel(_fake_request(query_params={"entity": "alice", "recorded_as_of": "2999-01-01T00:00:00+09:00"}))
    )
    assert resp.status_code == 200
    body = json.loads(resp.body)
    assert {f["object"] for f in body["facts"]} == {"bob", "alice"}
    assert body["facts"][0]["recorded_at"]


def test_rest_relation_routes_errors(sqlite_conn, monkeypatch):
    repo = SQLiteRelationRepository(sqlite_conn)
    routes = _rest_ctx(monkeypatch, repo)

    post_type = routes[("/api/memory/relation-types/{persona}", "POST")]
    resp = asyncio.run(post_type(_fake_request({"transitive": False})))
    assert resp.status_code == 400

    resp = asyncio.run(post_type(_fake_request({"name": "bad name"})))
    assert resp.status_code == 400

    post_rel = routes[("/api/memory/relations/{persona}", "POST")]
    resp = asyncio.run(post_rel(_fake_request({"subject": "a", "predicate": "undeclared", "object": "b"})))
    assert resp.status_code == 400

    get_rel = routes[("/api/memory/relations/{persona}", "GET")]
    resp = asyncio.run(get_rel(_fake_request(query_params={"entity": "alice", "depth": "abc"})))
    assert resp.status_code == 400
    resp = asyncio.run(get_rel(_fake_request(query_params={"recorded_as_of": "not-a-date"})))
    assert resp.status_code == 400

    resp = asyncio.run(post_type(_fake_request({"name": "x", "symmetric": "yes"})))
    assert resp.status_code == 400

    resp = asyncio.run(post_type(_fake_request({"name": "x", "bogus": 1})))
    assert resp.status_code == 400
    assert "bogus" in json.loads(resp.body)["error"]["message"]

    resp = asyncio.run(post_rel(_fake_request({"subject": "a", "predicate": "x", "object": "b", "bogus": 1})))
    assert resp.status_code == 400
    assert "bogus" in json.loads(resp.body)["error"]["message"]
