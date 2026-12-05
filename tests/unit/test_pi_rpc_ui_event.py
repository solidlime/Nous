"""Pi 拡張の UI 要求（setStatus / setWidget / notify）が画面に届くこと。

橋が握り潰していたので、WebUI の `uiEvent()`（モックの受け皿）は一度も呼ばれず、
進捗の状態表示と通知が**無言で消えていた**。ここが壊れると画面は静かなままになる
（エラーも出ない）ので、形を固定する。
"""

from __future__ import annotations

import asyncio
import json

from nous.application.chat.pi_rpc_bridge import PiRpcBridge, PiRpcConfig, _Session


def _sess() -> _Session:
    sess = object.__new__(_Session)
    sess.dialogs = {}
    sess.settled = asyncio.Event()
    sess.exited = False
    return sess


def _decode(sse: str) -> tuple[str, dict]:
    data = json.loads(sse.removeprefix("data: "))
    return str(data.pop("type")), data


def _handle(evt: dict) -> list[str]:
    return asyncio.run(PiRpcBridge(PiRpcConfig())._handle_event("herta", _sess(), evt, None))


def test_fire_and_forget_methods_become_ui_events():
    for method in ("setStatus", "setWidget", "notify"):
        events = _handle({"type": "extension_ui_request", "method": method, "params": {"text": "x"}})

        assert len(events) == 1, f"{method} が落ちている"
        kind, data = _decode(events[0])
        assert kind == "ui_event"
        assert data == {"method": method, "params": {"text": "x"}}


def test_missing_params_become_an_empty_dict():
    events = _handle({"type": "extension_ui_request", "method": "setStatus"})

    assert _decode(events[0])[1] == {"method": "setStatus", "params": {}}


def test_ansi_is_forwarded_as_sent():
    """ANSI は剥がさない。剥がすのは表示側の責務で、ここで削ると色付きの進捗が崩れる。"""
    text = "\u001b[32mturn.completed\u001b[0m"

    events = _handle({"type": "extension_ui_request", "method": "notify", "params": {"message": text}})

    assert _decode(events[0])[1]["params"]["message"] == text


def test_dialog_methods_still_go_through_run_dialog(monkeypatch):
    """ダイアログを UI イベントとして流さない（流すと応答が無くターンが止まる）。"""
    seen: list[str] = []

    async def _spy(self, persona, sess, evt, on_dialog):
        seen.append(str(evt.get("method")))

    monkeypatch.setattr(PiRpcBridge, "_run_dialog", _spy)

    async def main():
        bridge = PiRpcBridge(PiRpcConfig())
        out = await bridge._handle_event(
            "herta", _sess(), {"type": "extension_ui_request", "method": "select", "id": "r1", "params": {}}, None
        )
        await asyncio.sleep(0)  # create_task の走行を待つ
        return out

    assert asyncio.run(main()) == []
    assert seen == ["select"]
