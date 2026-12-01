"""Pi RPC の steer / follow_up(起動中ターンへの割込み)と HTTP 経路のテスト。

実プロセスは起こさない。セッションが無いときに spawn しないことを固定する。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from starlette.requests import Request

from nous.api.http.routers.chat import chat_stream
from nous.application.chat import pi_rpc_bridge
from nous.application.chat.pi_rpc_bridge import PiRpcBridge, SessionNotRunningError, _Session

pytestmark = pytest.mark.unit


class _FakeStdin:
    """stdin に書かれた JSON 行を順に溜めるだけの偽パイプ。"""

    def __init__(self) -> None:
        self.writes: list[dict[str, Any]] = []

    def write(self, data: bytes) -> None:
        self.writes.append(json.loads(data.decode("utf-8")))

    async def drain(self) -> None:
        return None


class _FakeProc:
    def __init__(self) -> None:
        self.stdin = _FakeStdin()


def _writes(sess: _Session) -> list[dict[str, Any]]:
    """偽 stdin に積まれた payload(型を絞るためだけの helper)。"""
    stdin = sess.proc.stdin
    assert isinstance(stdin, _FakeStdin)
    return stdin.writes


def _fake_session(exited: bool = False) -> _Session:
    """proc だけ差し替えた _Session。reader/stderr は使わない。"""
    sess = object.__new__(_Session)
    sess.proc = _FakeProc()  # type: ignore[assignment]
    sess.dialogs = {}
    sess.settled = asyncio.Event()
    sess.exited = exited
    return sess


@pytest.fixture(autouse=True)
def _forbid_spawn(monkeypatch: pytest.MonkeyPatch) -> None:
    """steer がセッションを作りにいかないこと(子プロセスを起こさない)を保証する。"""

    async def _boom(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("steer/follow_up must not spawn a pi process")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _boom)


class TestSteerBridge:
    async def test_steer_without_session_raises(self) -> None:
        bridge = PiRpcBridge()
        with pytest.raises(SessionNotRunningError):
            await bridge.steer("ghost", "止まれ")
        assert bridge._sessions == {}

    async def test_steer_exited_session_raises(self) -> None:
        bridge = PiRpcBridge()
        bridge._sessions["p1"] = _fake_session(exited=True)
        with pytest.raises(SessionNotRunningError):
            await bridge.steer("p1", "止まれ")

    async def test_steer_writes_steer_payload(self) -> None:
        bridge = PiRpcBridge()
        sess = _fake_session()
        bridge._sessions["p1"] = sess
        result = await bridge.steer("p1", "方向を変えろ")
        (payload,) = _writes(sess)
        assert payload["type"] == "steer"
        assert payload["message"] == "方向を変えろ"
        assert payload["id"]
        assert result == {"queued": True}

    async def test_follow_up_writes_follow_up_payload(self) -> None:
        bridge = PiRpcBridge()
        sess = _fake_session()
        bridge._sessions["p1"] = sess
        result = await bridge.follow_up("p1", "続けて")
        (payload,) = _writes(sess)
        assert payload["type"] == "follow_up"
        assert payload["message"] == "続けて"
        assert result == {"queued": True}

    async def test_write_failure_marks_nothing_and_raises(self) -> None:
        """stdin が閉じている等は呼び出し側に伝播させる(握り潰さない)。"""
        bridge = PiRpcBridge()
        sess = _fake_session()
        sess.exited = False
        sess.proc.stdin = None
        bridge._sessions["p1"] = sess
        with pytest.raises(RuntimeError):
            await bridge.steer("p1", "x")


def _request(body: dict[str, Any], path: str, persona: str = "herta") -> Request:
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
        "path": f"/api/chat/{persona}/{path}",
        "headers": [],
        "query_string": b"",
        "path_params": {"persona": persona},
    }
    return Request(scope, receive)


class _FakeBridge:
    def __init__(self, error: bool = False) -> None:
        self.error = error
        self.calls: list[tuple[str, str, str]] = []

    async def steer(self, persona: str, message: str) -> dict[str, Any]:
        self.calls.append(("steer", persona, message))
        if self.error:
            raise SessionNotRunningError(persona)
        return {"queued": True}

    async def follow_up(self, persona: str, message: str) -> dict[str, Any]:
        self.calls.append(("follow_up", persona, message))
        if self.error:
            raise SessionNotRunningError(persona)
        return {"queued": True}


@pytest.fixture
def bridge(monkeypatch: pytest.MonkeyPatch) -> _FakeBridge:
    fake = _FakeBridge()
    monkeypatch.setattr(pi_rpc_bridge, "get_bridge", lambda: fake)
    monkeypatch.setattr(chat_stream, "_resolve_request", lambda _r: ("herta", object()))
    return fake


class TestSteerHttp:
    async def test_steer_returns_202_and_reaches_bridge(self, bridge: _FakeBridge) -> None:
        resp = await chat_stream.chat_steer(_request({"message": "割り込む"}, "steer"))
        assert resp.status_code == 202
        assert json.loads(bytes(resp.body)) == {"queued": True}
        assert bridge.calls == [("steer", "herta", "割り込む")]

    async def test_follow_up_returns_202(self, bridge: _FakeBridge) -> None:
        resp = await chat_stream.chat_follow_up(_request({"message": "続けて"}, "follow_up"))
        assert resp.status_code == 202
        assert bridge.calls == [("follow_up", "herta", "続けて")]

    async def test_no_session_returns_409(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(pi_rpc_bridge, "get_bridge", lambda: _FakeBridge(error=True))
        monkeypatch.setattr(chat_stream, "_resolve_request", lambda _r: ("herta", object()))
        resp = await chat_stream.chat_steer(_request({"message": "x"}, "steer"))
        assert resp.status_code == 409

    async def test_empty_message_returns_400(self, bridge: _FakeBridge) -> None:
        resp = await chat_stream.chat_steer(_request({"message": "  "}, "steer"))
        assert resp.status_code == 400
        assert bridge.calls == []

    async def test_unknown_persona_returns_404(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(pi_rpc_bridge, "get_bridge", lambda: _FakeBridge())
        monkeypatch.setattr(chat_stream, "_resolve_request", lambda _r: ("ghost", None))
        resp = await chat_stream.chat_steer(_request({"message": "x"}, "steer"))
        assert resp.status_code == 404
