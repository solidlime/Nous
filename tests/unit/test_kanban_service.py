"""カンバン サービス層（#251、plans/2026-12-06-nous-kanban.md）。実ファイル（tmp sqlite）で回す。"""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from nous.services.kanban import (
    COLUMNS,
    KanbanBoard,
    get_board,
    normalize_project,
    reset_board_cache,
)


@pytest.fixture
def board(tmp_path: Path) -> KanbanBoard:
    return KanbanBoard(tmp_path / "runtime" / "kanban.sqlite")


class TestNormalizeProject:
    @pytest.mark.parametrize("slug", ["nous", " Nous ", "NOUS", "foo_bar", "a.b-c_1"])
    def test_accepts_slug(self, slug: str) -> None:
        assert normalize_project(slug) == slug.strip().lower()

    @pytest.mark.parametrize("slug", ["", "   ", "foo bar", "foo/bar", "日本語", "a b"])
    def test_rejects_invalid(self, slug: str) -> None:
        with pytest.raises(ValueError):
            normalize_project(slug)

    def test_underscore_and_dash_are_different_boards(self) -> None:
        assert normalize_project("foo_bar") != normalize_project("foo-bar")


class TestBoard:
    def test_list_returns_three_columns_even_when_empty(self, board: KanbanBoard) -> None:
        columns = board.list("nous")
        assert list(columns) == list(COLUMNS)
        assert columns == {col: [] for col in COLUMNS}

    def test_add_and_list_groups_by_column(self, board: KanbanBoard) -> None:
        card = board.add("nous", "最初のカード")
        assert card["id"] > 0
        assert card["col"] == "todo"
        assert card["body"] == "最初のカード"
        assert card["labels"] == ""
        board.add("nous", "作業中", col="doing", priority=2, labels="ui")

        columns = board.list("nous")
        assert [c["body"] for c in columns["todo"]] == ["最初のカード"]
        assert [c["body"] for c in columns["doing"]] == ["作業中"]
        assert columns["done"] == []
        assert columns["doing"][0]["priority"] == 2
        assert columns["doing"][0]["labels"] == "ui"

    def test_list_orders_by_priority_desc_then_id(self, board: KanbanBoard) -> None:
        first = board.add("nous", "低")
        second = board.add("nous", "高", priority=5)
        third = board.add("nous", "中", priority=1)
        assert [c["id"] for c in board.list("nous")["todo"]] == [second["id"], third["id"], first["id"]]

    def test_projects_are_isolated(self, board: KanbanBoard) -> None:
        board.add("nous", "nous のカード")
        board.add("other", "other のカード")
        assert [c["body"] for c in board.list("nous")["todo"]] == ["nous のカード"]
        assert [c["body"] for c in board.list("OTHER")["todo"]] == ["other のカード"]

    def test_update_moves_card(self, board: KanbanBoard) -> None:
        card = board.add("nous", "移す")
        moved = board.update("nous", card["id"], col="doing")
        assert moved["col"] == "doing"
        assert board.list("nous")["doing"][0]["id"] == card["id"]
        assert board.list("nous")["todo"] == []

    def test_update_partial_keeps_other_fields(self, board: KanbanBoard) -> None:
        card = board.add("nous", "元の本文", priority=3, labels="a")
        updated = board.update("nous", card["id"], body="新しい本文")
        assert updated["body"] == "新しい本文"
        assert updated["priority"] == 3
        assert updated["labels"] == "a"
        assert updated["created_at"] == card["created_at"]

    def test_update_missing_card_raises_keyerror(self, board: KanbanBoard) -> None:
        with pytest.raises(KeyError):
            board.update("nous", 999, col="doing")

    def test_update_rejects_unknown_column(self, board: KanbanBoard) -> None:
        card = board.add("nous", "x")
        with pytest.raises(ValueError):
            board.update("nous", card["id"], col="archived")

    def test_update_rejects_empty_body(self, board: KanbanBoard) -> None:
        card = board.add("nous", "x")
        with pytest.raises(ValueError):
            board.update("nous", card["id"], body="   ")

    def test_add_rejects_empty_body_and_unknown_column(self, board: KanbanBoard) -> None:
        with pytest.raises(ValueError):
            board.add("nous", "")
        with pytest.raises(ValueError):
            board.add("nous", "x", col="archived")

    def test_remove_reports_whether_it_removed(self, board: KanbanBoard) -> None:
        card = board.add("nous", "消す")
        assert board.remove("nous", card["id"]) is True
        assert board.remove("nous", card["id"]) is False
        assert board.list("nous")["todo"] == []

    def test_remove_does_not_touch_other_project(self, board: KanbanBoard) -> None:
        card = board.add("nous", "残す")
        assert board.remove("other", card["id"]) is False
        assert len(board.list("nous")["todo"]) == 1

    def test_schema_rejects_unknown_column_at_db_level(self, board: KanbanBoard) -> None:
        card = board.add("nous", "x")
        with sqlite3.connect(board.path) as conn, pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE kanban_cards SET col = 'archived' WHERE id = ?", (card["id"],))


class TestBoardCache:
    def test_get_board_caches_per_path(self, tmp_path: Path) -> None:
        reset_board_cache()
        path = tmp_path / "kanban.sqlite"
        try:
            assert get_board(path) is get_board(str(path))
        finally:
            reset_board_cache()

    def test_reset_board_cache_opens_a_new_instance(self, tmp_path: Path) -> None:
        reset_board_cache()
        path = tmp_path / "kanban.sqlite"
        try:
            first = get_board(path)
            reset_board_cache()
            assert get_board(path) is not first
        finally:
            reset_board_cache()
