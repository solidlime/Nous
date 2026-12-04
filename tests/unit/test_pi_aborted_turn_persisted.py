"""打ち切ったターンの本文が消えないことを固定する（#203）。

予算超過で Pi を `abort` したとき、それまでに流れた本文を捨ててよい理由は無い。
画面には出ているのに履歴に残らない、という形の欠落は**例外もログも出ない**ので、
テストで縛らないと消えたことに気づけない。

`_pi_turn_events` を偽の橋で走らせ、`text_sink` に積まれた本文が
`session.add("assistant", ...)` まで届くことを見る。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from nous.application.chat import service as service_module
from nous.application.chat.service import ChatService


def _config() -> MagicMock:
    config = MagicMock()
    config.max_stored_messages = 200
    config.session_summarize = False
    config.tool_result_max_chars = 4000
    config.max_tool_calls = 5
    return config


class _AbortingBridge:
    """本文を少し流してから、上限で打ち切る橋。"""

    dialog_timeout = 1.0

    async def stream_turn(
        self,
        persona,
        message,
        on_dialog=None,
        text_sink=None,
        usage_sink=None,
        tool_result_max_chars=4000,
        max_tool_calls=0,
    ):
        if text_sink is not None:
            text_sink.append("途中まで書いた")
        yield 'data: {"type": "text_delta", "content": "途中まで書いた"}\n\n'
        yield (
            'data: {"type": "tool_call", "name": "bash", '
            '"input": {"command": "echo x"}, "id": "c1"}\n\n'
        )
        yield (
            'data: {"type": "error", "message": '
            '"道具の呼び出しが上限（5 回）に達したのでターンを打ち切りました"}\n\n'
        )

    async def shutdown(self):
        return None


class TestAbortedTurnIsPersisted:
    async def test_partial_text_reaches_session(self) -> None:
        """打ち切っても、流れた本文は assistant として保存される。"""
        added: list[tuple] = []

        class _Session:
            evict_callback = None

            def add(self, role, content, now, **kwargs):
                added.append((role, content, kwargs))
                return f"{role}-1"

            def flush(self):
                return None

        ctx = MagicMock()
        ctx.persona = f"abort-{id(self)}"
        ctx.connection.get_memory_db.return_value = None
        ctx.event_bus.publish = AsyncMock()

        with (
            patch.object(
                service_module._session_manager, "get_or_create", return_value=_Session()
            ),
            patch("nous.application.chat.pi_rpc_bridge.get_bridge", return_value=_AbortingBridge()),
        ):
            svc = ChatService()
            chunks = [
                c
                async for c in svc._pi_turn_events(ctx, _config(), "s1", "やって", "t1", [])
            ]

        assert any("上限（5 回）" in c for c in chunks), "打ち切りの SSE が出ていない"
        assistants = [a for a in added if a[0] == "assistant"]
        assert assistants, "打ち切ったターンの assistant メッセージが保存されていない"
        role, content, kwargs = assistants[0]
        assert content == "途中まで書いた", f"本文が欠けた: {content!r}"
        # 道具の呼び出しも履歴に残る（画面に出たものが消えない）。
        segments = kwargs.get("segments") or []
        assert any(s.get("type") == "tool_call" for s in segments), (
            f"道具の呼び出しが履歴に残っていない: {segments}"
        )
