"""MCP の kanban ツール（#251 / plans/2026-12-06-nous-kanban.md の MCP 節）。

サービス（nous.services.kanban）は実物を一時ファイルで動かす —— ツールは薄いラッパ
なので、契約（envelope とエラーコード）だけを見る。
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from nous.api.mcp import _tools_kanban
from nous.services.kanban import KanbanBoard

#: ツールは ctx を使わない（ペルソナは引数で受ける）。
_CTX: Any = None


@pytest.fixture()
def board(tmp_path, monkeypatch) -> KanbanBoard:
    b = KanbanBoard(tmp_path / "kanban.sqlite")
    monkeypatch.setattr(_tools_kanban, "_service", lambda: b)
    return b


def _envelope(raw: str) -> dict:
    payload: dict = json.loads(raw)
    assert payload["ok"] is (payload["error"] is None)
    return payload


async def test_list_returns_three_columns(board):
    payload = _envelope(await _tools_kanban._tool_kanban_list(_CTX, "heruta", project="nous"))

    assert payload["ok"] is True
    assert payload["data"]["columns"] == {"todo": [], "doing": [], "done": []}


async def test_add_defaults_to_todo(board):
    payload = _envelope(await _tools_kanban._tool_kanban_add(_CTX, "heruta", project="nous", body="S6 の MCP を実装"))

    card = payload["data"]["card"]
    assert (card["body"], card["col"], card["priority"], card["labels"]) == ("S6 の MCP を実装", "todo", 0, "")


async def test_update_changes_only_given_fields(board):
    card = board.add("nous", "本文", priority=1)

    payload = _envelope(
        await _tools_kanban._tool_kanban_update(_CTX, "heruta", project="nous", card_id=card["id"], priority=9)
    )

    assert payload["data"]["card"]["priority"] == 9
    assert payload["data"]["card"]["body"] == "本文"


async def test_move_uses_update(board):
    card = board.add("nous", "移動する")

    payload = _envelope(
        await _tools_kanban._tool_kanban_move(_CTX, "heruta", project="nous", card_id=card["id"], col="doing")
    )

    assert payload["ok"] is True
    assert payload["data"]["card"]["col"] == "doing"
    assert [c["id"] for c in board.list("nous")["doing"]] == [card["id"]]


async def test_remove_deletes_card(board):
    card = board.add("nous", "消す")

    payload = _envelope(await _tools_kanban._tool_kanban_remove(_CTX, "heruta", project="nous", card_id=card["id"]))

    assert payload["data"]["removed"] is True
    assert board.list("nous")["todo"] == []


async def test_invalid_project_is_validation_error(board):
    payload = _envelope(await _tools_kanban._tool_kanban_list(_CTX, "heruta", project="!bad project!"))

    assert payload["ok"] is False
    assert payload["error"]["code"] == "VALIDATION_ERROR"


async def test_unknown_card_is_not_found(board):
    add = _envelope(await _tools_kanban._tool_kanban_add(_CTX, "heruta", project="nous", body="ある"))
    missing = add["data"]["card"]["id"] + 999

    updated = _envelope(
        await _tools_kanban._tool_kanban_update(_CTX, "heruta", project="nous", card_id=missing, body="x")
    )
    moved = _envelope(
        await _tools_kanban._tool_kanban_move(_CTX, "heruta", project="nous", card_id=missing, col="done")
    )
    removed = _envelope(await _tools_kanban._tool_kanban_remove(_CTX, "heruta", project="nous", card_id=missing))

    assert [p["error"]["code"] for p in (updated, moved, removed)] == ["NOT_FOUND"] * 3


async def test_unknown_column_is_validation_error(board):
    added = _envelope(await _tools_kanban._tool_kanban_add(_CTX, "heruta", project="nous", body="列", col="later"))
    card = board.add("nous", "ある")
    moved = _envelope(
        await _tools_kanban._tool_kanban_move(_CTX, "heruta", project="nous", card_id=card["id"], col="later")
    )

    assert added["error"]["code"] == "VALIDATION_ERROR"
    assert moved["error"]["code"] == "VALIDATION_ERROR"
    assert "todo" in added["error"]["message"]
