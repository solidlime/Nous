"""自発ターンがユーザーターンと重ならないこと（kanban #67）。"""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import MagicMock, patch

import pytest

from nous.application.chat.tools.schedule import run_self_turn
from nous.application.chat.turn_hub import TurnHub

PERSONA = "herta"


def test_background_turn_excluded_by_user_turn():
    hub = TurnHub()
    assert hub.begin_turn(PERSONA) is not None
    assert hub.begin_background_turn(PERSONA) is False
    hub.end_turn(PERSONA)
    assert hub.begin_background_turn(PERSONA) is True


def test_background_turns_exclude_each_other():
    hub = TurnHub()
    assert hub.begin_background_turn(PERSONA) is True
    assert hub.begin_background_turn(PERSONA) is False
    hub.end_background_turn(PERSONA)
    assert hub.begin_background_turn(PERSONA) is True


def test_is_running_sees_background_turn():
    hub = TurnHub()
    hub.begin_background_turn(PERSONA)
    assert hub.is_running(PERSONA) is True


def test_run_self_turn_skips_while_user_turn_runs(caplog):
    """ユーザーターン中は1手も推論せず、実行ループを回さない。"""
    hub = TurnHub()
    hub.begin_turn(PERSONA)
    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx.config = MagicMock()

    with (
        patch("nous.application.chat.service.get_turn_hub", return_value=hub),
        patch("nous.application.chat.service.ChatService") as chat_cls,
        caplog.at_level(logging.INFO),
    ):
        assert asyncio.run(run_self_turn(ctx, "なにか")) is None
        chat_cls.return_value.turn_events.assert_not_called()

    assert "skip" in caplog.text


def test_run_self_turn_returns_spoken_text():
    """自走ターンの本文が返る（実測の退行を防ぐ）。

    以前は ``isinstance(ev, TextDeltaSSE)`` で拾っていたが、``turn_events()`` は
    ``to_sse()`` の**文字列**を yield するので一つも一致せず、常に空文字を返して
    いた。空文字は呼び出し側で「走ったが何も言わなかった」としてタスクを消費する
    ので、予定を立てても一度も話しかけない静かな故障になっていた。
    """
    hub = TurnHub()
    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx.config = MagicMock()

    class _Stream:
        async def __aiter__(self):
            # コメント行（data: でない）は無視される
            yield ": heartbeat\n\n"
            yield 'data: {"type": "text_delta", "content": "こんばんは"}\n\n'
            yield 'data: {"type": "text_delta", "content": "、ヘルタだよ"}\n\n'
            yield 'data: {"type": "done"}\n\n'

    with (
        patch("nous.application.chat.service.get_turn_hub", return_value=hub),
        patch("nous.application.chat.service.ChatService") as chat_cls,
    ):
        chat_cls.return_value.turn_events.return_value = _Stream()
        assert asyncio.run(run_self_turn(ctx, "なにか")) == "こんばんは、ヘルタだよ"

    assert hub.begin_background_turn(PERSONA) is True


def test_run_self_turn_goes_through_backend_selection():
    """``chat()`` を直に呼ばない（``NOUS_CHAT_BACKEND=pi`` でも旧経路が走る）。"""
    hub = TurnHub()
    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx.config = MagicMock()

    class _Empty:
        async def __aiter__(self):
            yield 'data: {"type": "done"}\n\n'

    with (
        patch("nous.application.chat.service.get_turn_hub", return_value=hub),
        patch("nous.application.chat.service.ChatService") as chat_cls,
    ):
        chat_cls.return_value.turn_events.return_value = _Empty()
        asyncio.run(run_self_turn(ctx, "なにか"))
        chat_cls.return_value.turn_events.assert_called_once()
        chat_cls.return_value.chat.assert_not_called()


def test_run_self_turn_error_event_yields_empty():
    """失敗ターンは空文字（自発発言として何も残さない）。"""
    hub = TurnHub()
    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx.config = MagicMock()

    class _Err:
        async def __aiter__(self):
            yield 'data: {"type": "error", "message": "x"}\n\n'
            yield 'data: {"type": "text_delta", "content": "出てはいけない"}\n\n'

    with (
        patch("nous.application.chat.service.get_turn_hub", return_value=hub),
        patch("nous.application.chat.service.ChatService") as chat_cls,
    ):
        chat_cls.return_value.turn_events.return_value = _Err()
        assert asyncio.run(run_self_turn(ctx, "なにか")) == ""


def test_run_self_turn_releases_background_slot():
    """ターン中に例外が出ても自発スロットは解放される（次 tick が詰まらない）。"""
    hub = TurnHub()
    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx.config = MagicMock()

    class _Boom:
        async def __aiter__(self):
            raise RuntimeError("boom")
            yield  # pragma: no cover

    with (
        patch("nous.application.chat.service.get_turn_hub", return_value=hub),
        patch("nous.application.chat.service.ChatService") as chat_cls,
    ):
        chat_cls.return_value.turn_events.return_value = _Boom()
        with pytest.raises(RuntimeError):
            asyncio.run(run_self_turn(ctx, "なにか"))

    assert hub.begin_background_turn(PERSONA) is True
