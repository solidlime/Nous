"""カンバン HTTP 口の往復（#251）。既存ルータテストと同じ ``_FakeMcp`` + handler 直呼びの作法。"""

from __future__ import annotations

import json
from collections.abc import Callable  # noqa: TC003  (実行時に型注釈で使う)
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from nous.api.http.routers.kanban import register_kanban_routes
from nous.services.kanban import KanbanBoard


class _FakeMcp:
    """path × method で handler を記録する（同一 path に PUT と DELETE が同居するため）。"""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], Callable[..., Any]] = {}

    def custom_route(self, path: str, methods: list[str] | None = None):
        methods = [m.upper() for m in (methods or ["GET"])]

        def deco(fn):
            for method in methods:
                self.routes[(path, method)] = fn
            return fn

        return deco

    def route(self, path: str, method: str = "GET") -> Callable[..., Any]:
        return self.routes[(path, method)]


class _Request:
    """handler が触るのは path_params と json() だけ。"""

    def __init__(self, path_params: dict[str, str] | None = None, payload: Any = None) -> None:
        self.path_params = path_params or {}
        self._payload = payload

    async def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _FakeMcp:
    board = KanbanBoard(tmp_path / "runtime" / "kanban.sqlite")
    monkeypatch.setattr("nous.api.http.routers.kanban.get_board", lambda: board)
    mcp = _FakeMcp()
    register_kanban_routes(mcp)
    return mcp


def _body(response) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(response.body)
    return payload


async def _add(app: _FakeMcp, project: str = "nous", **payload: Any):
    return await app.route("/api/kanban/{project}/cards", "POST")(
        _Request({"project": project}, {"body": "カード", **payload})
    )


class TestBoardRoutes:
    async def test_get_returns_three_empty_columns(self, app: _FakeMcp) -> None:
        response = await app.route("/api/kanban/{project}", "GET")(_Request({"project": "nous"}))
        assert response.status_code == 200
        assert _body(response) == {"project": "nous", "columns": {"todo": [], "doing": [], "done": []}}

    async def test_get_normalizes_project_in_response(self, app: _FakeMcp) -> None:
        response = await app.route("/api/kanban/{project}", "GET")(_Request({"project": " NOUS "}))
        assert _body(response)["project"] == "nous"

    async def test_get_rejects_invalid_project(self, app: _FakeMcp) -> None:
        response = await app.route("/api/kanban/{project}", "GET")(_Request({"project": "bad slug"}))
        assert response.status_code == 400
        assert _body(response)["error"]["code"] == "VALIDATION_ERROR"

    async def test_post_creates_card_with_201(self, app: _FakeMcp) -> None:
        response = await _add(app, col="doing", priority=3, labels="ui")
        assert response.status_code == 201
        card = _body(response)["card"]
        assert card["body"] == "カード"
        assert card["col"] == "doing"
        assert card["priority"] == 3
        assert card["labels"] == "ui"

    async def test_post_defaults_to_todo(self, app: _FakeMcp) -> None:
        card = _body(await _add(app))["card"]
        assert card["col"] == "todo"
        assert card["priority"] == 0
        assert card["labels"] == ""

    async def test_post_rejects_invalid_json(self, app: _FakeMcp) -> None:
        handler = app.route("/api/kanban/{project}/cards", "POST")
        assert (await handler(_Request({"project": "nous"}, json.JSONDecodeError("x", "x", 0)))).status_code == 400
        assert (await handler(_Request({"project": "nous"}, ["not", "a", "dict"]))).status_code == 400

    async def test_post_rejects_empty_body_and_unknown_column(self, app: _FakeMcp) -> None:
        handler = app.route("/api/kanban/{project}/cards", "POST")
        assert (await handler(_Request({"project": "nous"}, {"body": "  "}))).status_code == 400
        assert (await handler(_Request({"project": "nous"}, {"body": "x", "col": "archived"}))).status_code == 400


class TestCardRoutes:
    async def test_put_moves_card(self, app: _FakeMcp) -> None:
        card = _body(await _add(app))["card"]
        response = await app.route("/api/kanban/{project}/cards/{card_id}", "PUT")(
            _Request({"project": "nous", "card_id": str(card["id"])}, {"col": "done"})
        )
        assert response.status_code == 200
        assert _body(response)["card"]["col"] == "done"

        board = _body(await app.route("/api/kanban/{project}", "GET")(_Request({"project": "nous"})))
        assert board["columns"]["done"][0]["id"] == card["id"]

    async def test_put_unknown_card_returns_404(self, app: _FakeMcp) -> None:
        response = await app.route("/api/kanban/{project}/cards/{card_id}", "PUT")(
            _Request({"project": "nous", "card_id": "999"}, {"col": "doing"})
        )
        assert response.status_code == 404
        assert _body(response)["error"]["code"] == "NOT_FOUND"

    async def test_put_unknown_column_returns_400(self, app: _FakeMcp) -> None:
        card = _body(await _add(app))["card"]
        response = await app.route("/api/kanban/{project}/cards/{card_id}", "PUT")(
            _Request({"project": "nous", "card_id": str(card["id"])}, {"col": "archived"})
        )
        assert response.status_code == 400

    async def test_delete_removes_once(self, app: _FakeMcp) -> None:
        card = _body(await _add(app))["card"]
        handler = app.route("/api/kanban/{project}/cards/{card_id}", "DELETE")
        first = await handler(_Request({"project": "nous", "card_id": str(card["id"])}))
        assert first.status_code == 200
        assert _body(first) == {"removed": True}
        assert (await handler(_Request({"project": "nous", "card_id": str(card["id"])}))).status_code == 404

    async def test_get_projects_lists_distinct_sorted(self, app: _FakeMcp) -> None:
        """開発タブの project select 用。作ったボードだけを重複なく返す。"""
        await _add(app, "zeta")
        await _add(app, "alpha")
        await _add(app, "zeta")

        response = await app.route("/api/kanban", "GET")(_Request({}))

        assert response.status_code == 200
        assert _body(response) == {"projects": ["alpha", "zeta"]}
