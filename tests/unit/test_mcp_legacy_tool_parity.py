"""#225: 旧ターン経路を消しても残る道具（image_generate / schedule_task）。

旧経路（``pipeline/inference.py``）はモデルに builtin 面の道具を渡していた。
Pi 経路は MCP 面しか見ないので、この2本を MCP へ移した。ここでは
「モデルに見える形で登録されているか」と「戻り値の形」を固定する。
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

    assert "image_generate" in TOOL_DISPATCH
    assert "schedule_task" in TOOL_DISPATCH


def test_registry_declares_mcp_surface_for_both() -> None:
    """registry が MCP 面を宣言しているか（parity はここを正とする）。"""
    for name in ("image_generate", "schedule_task"):
        assert MCP in TOOL_SPECS[name].surfaces, f"{name} に MCP 面が無い"


def test_nous_events_exposes_both_to_pi() -> None:
    """Pi 拡張の MCP_TOOLS に載っているか（載っていないとモデルに見えない）。"""
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "pi" / "extensions" / "nous-events.ts").read_text()
    start = src.index("export const MCP_TOOLS = [")
    block = src[start : src.index("] as const;", start)]
    for name in ("image_generate", "schedule_task"):
        assert f'"{name}"' in block, f"{name} が MCP_TOOLS に無い"


@pytest.mark.asyncio
async def test_image_generate_drops_base64() -> None:
    """base64 を返さない（モデルの文脈に数MBを流さない）。

    画像は 768x768 の PNG で base64 が約 2.3MB、4枚で約 9MB になる。
    パスと URL だけ返し、見るのは Pi の read に任せる。
    """
    from nous.api.mcp import _tools_media as m

    ctx = MagicMock()
    ctx.config = MagicMock()
    fake = {
        "status": "success",
        "message": "1枚できた",
        "provider": "comfyui",
        "images": [
            {"filename": "/data/images/a.png", "url": "/api/images/a.png", "base64": "AAA" * 1000}
        ],
    }
    with patch(
        "nous.application.chat.tools.builtin._handle_image_generate",
        new=AsyncMock(return_value=fake),
    ):
        out = _json(await m._tool_image_generate(ctx, "herta", "猫"))

    assert out["ok"] is True
    img = out["data"]["images"][0]
    assert "base64" not in img, "base64 が残っている"
    assert img["filename"] == "/data/images/a.png"
    assert img["url"] == "/api/images/a.png"


@pytest.mark.asyncio
async def test_image_generate_loads_config_when_ctx_has_none(tmp_path) -> None:
    """作ったばかりのペルソナ（config.json が無い）でも最初の1枚が失敗しない。

    ``AppContext.config`` は config.json が既にあるときしか埋まらない。
    以前は None をそのままエラーにしていたので、新規ペルソナの画像生成が
    必ず失敗していた（実サーバで踏んだ）。
    """
    from nous.api.mcp import _tools_media as m

    ctx = MagicMock()
    ctx.config = None
    ctx.settings.data_root = str(tmp_path)

    loaded = MagicMock()
    loaded.image_gen_enabled = True
    repo = MagicMock()
    repo.get.return_value = loaded

    fake = {"status": "success", "message": "1枚", "images": [], "provider": "comfyui"}
    with (
        patch("nous.domain.config.chat_config.ChatConfigFileRepository", return_value=repo),
        patch(
            "nous.application.chat.tools.builtin._handle_image_generate",
            new=AsyncMock(return_value=fake),
        ) as handler,
    ):
        out = _json(await m._tool_image_generate(ctx, "herta", "猫"))

    repo.get.assert_called_once_with("herta")
    sent = handler.await_args
    assert sent is not None and sent.args[1] is loaded, "読んだ config が実装に渡っていない"
    assert out["ok"] is True


@pytest.mark.asyncio
async def test_image_generate_error_when_provider_fails() -> None:
    from nous.api.mcp import _tools_media as m

    ctx = MagicMock()
    ctx.config = MagicMock()
    with patch(
        "nous.application.chat.tools.builtin._handle_image_generate",
        new=AsyncMock(return_value={"status": "error", "message": "comfyui が落ちている"}),
    ):
        out = _json(await m._tool_image_generate(ctx, "herta", "猫"))

    assert out["ok"] is False
    assert "comfyui" in json.dumps(out, ensure_ascii=False)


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
