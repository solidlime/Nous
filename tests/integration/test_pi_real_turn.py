"""本物の `pi` サブプロセスで 1 ターン回す結合テスト（#220）。

これが無かったので、Pi 経路の欠落（ツール進捗が出ない・usage が常に None）が
緑のまま見過ごされた。部品ごとのモックテストは、部品が**繋がっているか**を
見ていない。

実行条件:
- `pi` が PATH にある（`shutil.which("pi")`）
- 認証が済んでいる（`~/.pi/agent/auth.json` など）

無ければ skip する。CI に pi も鍵も無いので、そこでは走らないのが正しい。
`NOUS_PI_E2E=1` を明示したときだけ走らせる——意図せず課金しないため。
"""

from __future__ import annotations

import asyncio
import os
import shutil

import pytest

from nous.application.chat.pi_rpc_bridge import PiRpcBridge, PiRpcConfig

pytestmark = pytest.mark.skipif(
    os.environ.get("NOUS_PI_E2E") != "1" or shutil.which("pi") is None,
    reason="本物の pi と認証が要る（NOUS_PI_E2E=1 で有効）",
)


async def _collect(persona: str, message: str, timeout: float) -> tuple[list[str], list[dict], list[str]]:
    """1 ターンを回して (SSE, usage, 本文) を返す。"""
    bridge = PiRpcBridge(PiRpcConfig(turn_timeout=timeout, dialog_default="cancel"))
    sse: list[str] = []
    usage: list[dict] = []
    text: list[str] = []
    try:
        async for chunk in bridge.stream_turn(persona, message, text_sink=text, usage_sink=usage):
            sse.append(chunk)
    finally:
        await bridge.shutdown()
    return sse, usage, text


def test_real_pi_turn_emits_text_and_usage(tmp_path):
    """1 ターン完遂し、本文と usage が出る。"""
    os.environ["NOUS_PI_AGENT_DIR"] = str(tmp_path / "agent")
    (tmp_path / "agent").mkdir()

    sse, usage, text = asyncio.run(_collect("e2e220", "1+1 は？数字だけ答えて", timeout=180.0))

    joined = "".join(sse)
    assert "text_delta" in joined, f"本文が出ていない: {joined[:400]}"
    assert "".join(text).strip(), "text_sink が空"
    assert usage, "usage が一度も来ていない（message_end を拾えていない）"
    # 実額が入っていること。0 や欠落だと予算台帳に載らない。
    assert any(u.get("cost_usd", 0) > 0 for u in usage), f"金額が出ていない: {usage}"
    assert all(u.get("total_tokens", 0) > 0 for u in usage), f"トークン数が無い: {usage}"


def test_real_pi_turn_emits_tool_events(tmp_path):
    """ツールを 1 回使わせ、tool_call と tool_result が出ることを見る。

    ここが通らないと、ツール使用中は画面に何も出ないまま本文だけ流れる。
    """
    os.environ["NOUS_PI_AGENT_DIR"] = str(tmp_path / "agent")
    (tmp_path / "agent").mkdir()

    sse, _usage, _text = asyncio.run(_collect("e2e220", "`echo hello` を1回だけ実行して", timeout=240.0))

    joined = "".join(sse)
    assert '"type": "tool_call"' in joined, f"tool_call が出ていない: {joined[:600]}"
    assert '"type": "tool_result"' in joined, f"tool_result が出ていない: {joined[:600]}"
