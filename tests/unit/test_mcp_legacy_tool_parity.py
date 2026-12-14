"""#225: 旧ターン経路を消しても残る道具（schedule_task）と、MCP 面に出さない image_generate。

旧経路（``pipeline/inference.py``）はモデルに builtin 面の道具を渡していた。
Pi 経路は MCP 面しか見ないので schedule_task を MCP へ移した。image_generate は
ダッシュボードのチャット（BUILTIN）専用に戻した（#277）。ここでは
「モデルに見える形で登録されているか」と「MCP 面に出ていないこと」を固定する。
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nous.domain.tools.registry import MCP, TOOL_SPECS


def _json(result: str) -> dict[str, Any]:
    assert isinstance(result, str), f"expected str, got {type(result)}"
    parsed: dict[str, Any] = json.loads(result)
    return parsed


def test_new_tools_are_in_the_dispatch_table() -> None:
    """表に載っていないと、Pi から名前が見えても呼べない。

    import は函数内で行う。``nous.api.mcp.tools`` を最初の nous import にすると
    builtin → tools の循環で部分初期化を掴む（既存テストも同じ理由でこの形）。
    """
    from nous.api.mcp.tools import TOOL_DISPATCH
    from nous.application.chat.tools.builtin import _BUILTIN_DISPATCH  # noqa: F401

    assert "image_generate" not in TOOL_DISPATCH, "image_generate は MCP 面から外した（BUILTIN 専用）"
    assert "schedule_task" in TOOL_DISPATCH


def test_registry_surfaces() -> None:
    """registry が MCP 面を宣言しているか（parity はここを正とする）。"""
    assert MCP not in TOOL_SPECS["schedule_task"].surfaces, "#307: schedule_task を MCP 面から外した"
    assert MCP not in TOOL_SPECS["image_generate"].surfaces, "image_generate に MCP 面が残っている"


def test_nous_events_does_not_expose_schedule_task_to_pi() -> None:
    """#307: 外部 MCP 面から外したので、Pi 拡張の MCP_TOOLS にも載せない。"""
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "pi" / "extensions" / "nous-events.ts").read_text()
    start = src.index("export const MCP_TOOLS = [")
    block = src[start : src.index("] as const;", start)]
    assert '"schedule_task"' not in block, "外部非公開のはずの schedule_task が MCP_TOOLS に残っている"


@pytest.mark.asyncio
async def test_schedule_task_passes_through_to_the_shared_impl() -> None:
    """builtin と同じ ``schedule_task`` を呼ぶ（二重実装を作らない）。"""
    from nous.api.mcp import _tools_persona as m

    ctx = MagicMock()
    impl = AsyncMock(return_value={"status": "ok", "memory_key": "m1"})
    with patch("nous.application.chat.tools.schedule.schedule_task", new=impl):
        out = await m._tool_schedule_task(ctx, "herta", "明日の9時", "挨拶する", "毎日")

    assert out["ok"] is True
    impl.assert_awaited_once()
    sent = impl.await_args
    assert sent is not None and sent.args[1:] == ("明日の9時", "挨拶する", "毎日")


@pytest.mark.asyncio
async def test_schedule_task_reports_error() -> None:
    from nous.api.mcp import _tools_persona as m

    ctx = MagicMock()
    with patch(
        "nous.application.chat.tools.schedule.schedule_task",
        new=AsyncMock(return_value={"status": "error", "message": "時刻が読めない"}),
    ):
        out = await m._tool_schedule_task(ctx, "herta", "いつか", "x", None)

    assert out["ok"] is False
