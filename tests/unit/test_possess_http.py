"""凭依(possess) HTTP 口（#253）。登録と状態遷移を handler 直呼びで見る。"""

from __future__ import annotations

import json
from collections.abc import Callable  # noqa: TC003  (実行時に型注釈で使う)
from typing import Any

import pytest

import nous.api.http.routers.dev_possess as dev_possess


class _FakeMcp:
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
    def __init__(
        self,
        *,
        persona: str = "herta",
        path_params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> None:
        from starlette.datastructures import QueryParams

        self.path_params = {"persona": persona, **(path_params or {})}
        self.query_params = QueryParams({})
        self.headers: dict[str, str] = {}
        self._body = body or {}

    async def json(self) -> dict[str, Any]:
        return self._body


def _body(response) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(response.body)
    return payload


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> _FakeMcp:
    # 実台帳を持たずに口だけ通す（persona 存在判定と SSE は差し替える）。
    monkeypatch.setattr(dev_possess, "_safe_get_context", lambda persona: object())
    monkeypatch.setattr(dev_possess, "_publish", lambda persona, payload: None)
    import nous.services.possess as possess_module

    monkeypatch.setattr(possess_module, "_registry", possess_module.PossessRegistry())
    monkeypatch.setattr(dev_possess, "get_possess", lambda: possess_module._registry)
    mcp = _FakeMcp()
    dev_possess.register_dev_possess_routes(mcp)
    return mcp


def test_request_then_approve_then_release(app: _FakeMcp) -> None:
    req = app.route("/api/dev/possess/{persona}/request", "POST")
    approve = app.route("/api/dev/possess/{persona}/approve", "POST")
    release = app.route("/api/dev/possess/{persona}/release", "POST")

    assert _body(_call(req))["state"] == "requested"
    assert _body(_call(approve))["state"] == "active"
    assert _body(_call(release))["state"] == "idle"


def test_approve_without_request_is_409(app: _FakeMcp) -> None:
    approve = app.route("/api/dev/possess/{persona}/approve", "POST")
    resp = _call(approve)
    assert resp.status_code == 409


def test_say_requires_active(app: _FakeMcp) -> None:
    say = app.route("/api/dev/possess/{persona}/say", "POST")
    resp = _call(say, body={"text": "これを言わせる"})
    assert resp.status_code == 409


def test_unknown_persona_is_404(app: _FakeMcp, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dev_possess, "_safe_get_context", lambda persona: None)
    state = app.route("/api/dev/possess/{persona}", "GET")
    assert _call(state).status_code == 404


def _call(handler: Callable[..., Any], persona: str = "herta", body: dict[str, Any] | None = None):
    import asyncio

    return asyncio.run(handler(_Request(persona=persona, body=body)))
