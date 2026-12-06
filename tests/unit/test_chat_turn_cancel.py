"""ターン中断（#254）の口。ハブの id と中止要求の受け渡しだけを見る。"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import pytest

from nous.application.chat import pi_rpc_bridge
from nous.application.chat import service as chat_service
from nous.application.chat.turn_hub import TurnHub

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext


class _Ctx:
    persona = "herta"


def _ctx() -> AppContext:
    # cancel_turn は persona しか読まないので、器だけ借りる。
    return cast("AppContext", _Ctx())


class _Bridge:
    def __init__(self) -> None:
        self.called: list[str] = []

    async def abort_turn(self, persona: str) -> bool:
        self.called.append(persona)
        return True


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> TurnHub:
    hub = TurnHub()
    monkeypatch.setattr(chat_service, "_turn_hub", hub)
    chat_service._cancelled_turns.clear()
    return hub


@pytest.fixture
def bridge(monkeypatch: pytest.MonkeyPatch) -> _Bridge:
    bridge = _Bridge()
    monkeypatch.setattr(pi_rpc_bridge, "get_bridge", lambda: bridge)
    return bridge


def test_cancel_current_marks_turn_and_announces(hub: TurnHub, bridge: _Bridge) -> None:
    turn_id = hub.begin_turn("herta")

    assert asyncio.run(chat_service.ChatService().cancel_turn(_ctx(), "current")) == "cancelled"

    assert bridge.called == ["herta"]
    assert turn_id in chat_service._cancelled_turns
    buffered = [sse for _, sse in hub.snapshot_after("herta", 0)]
    assert any('"turn_cancelled"' in sse for sse in buffered)


def test_cancel_without_running_turn_is_refused(hub: TurnHub, bridge: _Bridge) -> None:
    assert asyncio.run(chat_service.ChatService().cancel_turn(_ctx(), "current")) == "not_running"
    assert bridge.called == []


def test_cancel_other_turn_id_is_mismatch(hub: TurnHub, bridge: _Bridge) -> None:
    hub.begin_turn("herta")

    assert asyncio.run(chat_service.ChatService().cancel_turn(_ctx(), "deadbeef")) == "mismatch"
    assert bridge.called == []


def test_turn_id_is_forgotten_when_turn_ends(hub: TurnHub) -> None:
    hub.begin_turn("herta")
    assert hub.turn_id_for("herta") is not None

    hub.end_turn("herta")

    assert hub.turn_id_for("herta") is None
