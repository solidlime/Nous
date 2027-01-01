"""Consolidated MCP wrappers: action routing and validation errors."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import nous.api.mcp._tools_wiki as wiki_mod
from nous.api.mcp._tools_alias import _tool_memory_alias
from nous.api.mcp._tools_item import _tool_item_manage
from nous.api.mcp._tools_memory import _tool_memory_read_entry
from nous.api.mcp._tools_relations import _tool_memory_relation
from nous.api.mcp._tools_wiki import _tool_wiki_search_dispatch
from nous.domain.shared.result import Success


def _payload(raw: str) -> dict:
    return json.loads(raw)


@pytest.mark.asyncio
async def test_memory_alias_list_and_invalid_action():
    ctx = MagicMock()
    ctx.memory_repo.list_aliases.return_value = Success([])

    ok = _payload(await _tool_memory_alias(ctx, "p", action="list"))
    assert ok["ok"] is True

    bad = _payload(await _tool_memory_alias(ctx, "p", action="nope"))
    assert bad["ok"] is False


@pytest.mark.asyncio
async def test_memory_relation_list_types_and_invalid_action():
    ctx = MagicMock()
    ctx.relation_repo.list_relation_types.return_value = Success([])

    ok = _payload(await _tool_memory_relation(ctx, "p", action="list_types"))
    assert ok["ok"] is True

    missing = _payload(await _tool_memory_relation(ctx, "p", action="declare_type"))
    assert missing["ok"] is False
    bad = _payload(await _tool_memory_relation(ctx, "p", action="nope"))
    assert bad["ok"] is False


@pytest.mark.asyncio
async def test_item_manage_invalid_action_and_missing_arguments():
    ctx = MagicMock()

    bad = _payload(await _tool_item_manage(ctx, "p", action="nope"))
    assert bad["ok"] is False
    missing = _payload(await _tool_item_manage(ctx, "p", action="equip"))
    assert missing["ok"] is False


@pytest.mark.asyncio
async def test_wiki_search_dispatch_validation():
    ctx = MagicMock()

    bad = _payload(await _tool_wiki_search_dispatch(ctx, "p", query="x", mode="nope"))
    assert bad["ok"] is False
    no_query = _payload(await _tool_wiki_search_dispatch(ctx, "p", query="  ", mode="semantic"))
    assert no_query["ok"] is False
    bad_mode = _payload(await _tool_wiki_search_dispatch(ctx, "p", query="x", mode="grep", tag="t"))
    assert bad_mode["ok"] is False
    list_query = _payload(await _tool_wiki_search_dispatch(ctx, "p", query="x", mode="list"))
    assert list_query["ok"] is False


@pytest.mark.asyncio
async def test_memory_alias_declare_and_delete_route():
    ctx = MagicMock()
    ctx.event_bus = MagicMock()
    ctx.event_bus.publish = AsyncMock()
    ctx.memory_repo.declare_aliases.return_value = Success({"entity": "AI", "aliases": ["ai"]})
    ctx.memory_repo.delete_alias.return_value = Success(1)

    declared = _payload(await _tool_memory_alias(ctx, "p", action="declare", entity="AI", aliases=["ai"]))
    assert declared["ok"] is True
    ctx.memory_repo.declare_aliases.assert_called_once()

    deleted = _payload(await _tool_memory_alias(ctx, "p", action="delete", entity="AI", alias="ai"))
    assert deleted["ok"] is True
    ctx.memory_repo.delete_alias.assert_called_once()


@pytest.mark.asyncio
async def test_memory_relation_declare_type_and_declare_route():
    ctx = MagicMock()
    ctx.event_bus = MagicMock()
    ctx.event_bus.publish = AsyncMock()
    ctx.relation_repo.declare_relation_type.return_value = Success({"name": "mentor_of"})
    ctx.relation_repo.declare_relation.return_value = Success({"id": 1})

    declared_type = _payload(await _tool_memory_relation(ctx, "p", action="declare_type", name="mentor_of"))
    assert declared_type["ok"] is True
    ctx.relation_repo.declare_relation_type.assert_called_once()

    declared = _payload(
        await _tool_memory_relation(
            ctx, "p", action="declare", subject="herta", predicate="mentor_of", object="alice"
        )
    )
    assert declared["ok"] is True
    ctx.relation_repo.declare_relation.assert_called_once()


@pytest.mark.asyncio
async def test_item_manage_add_unequip_and_search_route():
    ctx = MagicMock()
    ctx.event_bus = MagicMock()
    ctx.event_bus.publish = AsyncMock()
    ctx.equipment_service.add_item.return_value = Success(None)
    ctx.equipment_service.unequip.return_value = Success(None)
    ctx.equipment_service.search_items.return_value = Success(
        [SimpleNamespace(name="hat", category="clothing", quantity=1)]
    )

    added = await _tool_item_manage(ctx, "p", action="add", item_name="hat", category="clothing")
    assert "Item added: hat" in added
    ctx.equipment_service.add_item.assert_called_once()

    unequipped = await _tool_item_manage(ctx, "p", action="unequip", slots=["top"])
    assert "Unequipped" in unequipped
    ctx.equipment_service.recompute_appearance.assert_called_once()

    found = await _tool_item_manage(ctx, "p", action="search", query="hat")
    assert "- hat" in found
    ctx.equipment_service.search_items.assert_called_once_with("hat", None)


@pytest.mark.asyncio
async def test_wiki_search_dispatch_routes_modes(monkeypatch):
    monkeypatch.setattr(
        wiki_mod, "_tool_wiki_search", AsyncMock(return_value='{"ok": true, "mode": "semantic"}')
    )
    grep_mock = AsyncMock(return_value='{"ok": true, "mode": "grep"}')
    monkeypatch.setattr(wiki_mod, "_tool_wiki_grep", grep_mock)
    monkeypatch.setattr(wiki_mod, "_tool_wiki_ls", AsyncMock(return_value='{"ok": true, "mode": "list"}'))
    ctx = MagicMock()

    assert _payload(await _tool_wiki_search_dispatch(ctx, "p", query="q", mode="semantic"))["mode"] == "semantic"
    assert _payload(await _tool_wiki_search_dispatch(ctx, "p", query="q", mode="auto"))["mode"] == "semantic"
    assert _payload(await _tool_wiki_search_dispatch(ctx, "p", mode="auto"))["mode"] == "list"

    grep_res = _payload(await _tool_wiki_search_dispatch(ctx, "p", query="body", mode="grep", project="nous"))
    assert grep_res["mode"] == "grep"
    grep_mock.assert_awaited_once()
    call = grep_mock.await_args
    assert call is not None
    assert call.kwargs["project"] == "nous"


@pytest.mark.asyncio
async def test_memory_read_mutual_exclusion_and_batch_route():
    ctx = MagicMock()
    ctx.memory_repo.find_by_keys.return_value = Success({})

    conflict = _payload(await _tool_memory_read_entry(ctx, "p", memory_key="k", keys=["k"]))
    assert conflict["ok"] is False
    assert conflict["error"]["code"] == "VALIDATION_ERROR"

    batch = _payload(await _tool_memory_read_entry(ctx, "p", keys=["missing"]))
    assert batch["ok"] is True
    assert batch["data"]["missing"] == ["missing"]
