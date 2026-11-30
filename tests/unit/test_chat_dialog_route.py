"""POST /api/chat/{persona}/dialog — WebUI の回答がブリッジまで届くこと(計画書 8章/19章)。"""

from __future__ import annotations

import json
from typing import Any

import pytest
from starlette.requests import Request

from nous.api.http.routers.chat import chat_stream
from nous.application.chat import pi_rpc_bridge

pytestmark = pytest.mark.unit


def _request(body: dict[str, Any], persona: str = "herta") -> Request:
    payload = json.dumps(body).encode()
    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": payload, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": f"/api/chat/{persona}/dialog",
        "headers": [],
        "query_string": b"",
        "path_params": {"persona": persona},
    }
    return Request(scope, receive)


class _Bridge:
    def __init__(self, resolved: bool = True) -> None:
        self.resolved = resolved
        self.calls: list[tuple[str, str, pi_rpc_bridge.DialogResponse]] = []

    async def submit_dialog(self, persona: str, req_id: str, response: pi_rpc_bridge.DialogResponse) -> bool:
        self.calls.append((persona, req_id, response))
        return self.resolved


@pytest.fixture
def bridge(monkeypatch: pytest.MonkeyPatch) -> _Bridge:
    fake = _Bridge()
    monkeypatch.setattr(pi_rpc_bridge, "get_bridge", lambda: fake)
    monkeypatch.setattr(chat_stream, "_resolve_request", lambda _r: ("herta", object()))
    return fake


async def test_value_answer_reaches_bridge(bridge: _Bridge) -> None:
    resp = await chat_stream.chat_dialog(_request({"id": "req-1", "value": "はい"}))
    assert resp.status_code == 200
    assert json.loads(bytes(resp.body)) == {"resolved": True}
    persona, req_id, answer = bridge.calls[0]
    assert (persona, req_id, answer.value, answer.cancelled) == ("herta", "req-1", "はい", False)


async def test_confirm_false_is_not_cancel(bridge: _Bridge) -> None:
    """`confirm` の「いいえ」は cancelled ではなく confirmed:false で返す(19章)。"""
    await chat_stream.chat_dialog(_request({"id": "req-2", "confirmed": False}))
    _, _, answer = bridge.calls[0]
    assert answer.confirmed is False
    assert answer.cancelled is False


async def test_cancelled_flag(bridge: _Bridge) -> None:
    await chat_stream.chat_dialog(_request({"id": "req-3", "cancelled": True}))
    assert bridge.calls[0][2].cancelled is True


async def test_unknown_id_returns_404(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _Bridge(resolved=False)
    monkeypatch.setattr(pi_rpc_bridge, "get_bridge", lambda: fake)
    monkeypatch.setattr(chat_stream, "_resolve_request", lambda _r: ("herta", object()))
    resp = await chat_stream.chat_dialog(_request({"id": "gone", "value": "x"}))
    assert resp.status_code == 404


async def test_missing_id_returns_400(bridge: _Bridge) -> None:
    resp = await chat_stream.chat_dialog(_request({"value": "x"}))
    assert resp.status_code == 400
    assert bridge.calls == []
