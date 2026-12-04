"""本物の `pi` サブプロセスで 1 ターン回す結合テスト（#220）。

これが無かったので、Pi 経路の欠落（ツール進捗が出ない・usage が常に None）が
緑のまま見過ごされた。部品ごとのモックテストは、部品が**繋がっているか**を
見ていない。

実行条件:
- `pi` が PATH にある（`shutil.which("pi")`）
- 認証が済んでいる（`~/.pi/agent/auth.json` など）

無ければ skip する。CI に pi も鍵も無いので、そこでは走らないのが正しい。
`NOUS_PI_E2E=1` を明示したときだけ走らせる——意図せず課金しないため。

**agentDir は本番と同じ経路を通す**。`PiRpcConfig` を直に作ると `agent_dir=None`
のままで、`NOUS_PI_AGENT_DIR` が無視される（テストが HOME の認証に黙って
フォールバックし、本番と違う経路を緑にしてしまう）。だから `from_env()` を使い、
認証は一時 agentDir へ複製する。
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

HOME_AGENT_DIR = os.path.expanduser("~/.pi/agent")


def _seed_agent_dir(tmp_path, monkeypatch) -> str:
    """認証と設定だけを持つ一時 agentDir を作り、本番と同じ経路で使わせる。

    `_persona_agent_dir()` が共有ファイルを symlink するので、ここに置いた
    auth.json は `<base>/<persona>/auth.json` から見える。
    """
    base = tmp_path / "agent"
    base.mkdir()
    for name in ("auth.json", "settings.json", "models.json"):
        src = os.path.join(HOME_AGENT_DIR, name)
        if os.path.exists(src):
            shutil.copy(src, base / name)
    if not (base / "auth.json").exists():
        pytest.skip("~/.pi/agent/auth.json が無いので 1 ターン回せない")
    monkeypatch.setenv("NOUS_PI_AGENT_DIR", str(base))
    return str(base)


async def _collect(persona: str, message: str, timeout: float, agent_dir: str) -> tuple[list[str], list[dict], list[str]]:
    """1 ターンを回して (SSE, usage, 本文) を返す。"""
    cfg = PiRpcConfig(turn_timeout=timeout, dialog_default="cancel", agent_dir=agent_dir)
    bridge = PiRpcBridge(cfg)
    sse: list[str] = []
    usage: list[dict] = []
    text: list[str] = []
    try:
        async for chunk in bridge.stream_turn(persona, message, text_sink=text, usage_sink=usage):
            sse.append(chunk)
    finally:
        await bridge.shutdown()
    return sse, usage, text


def test_real_pi_turn_emits_text_and_usage(tmp_path, monkeypatch):
    """1 ターン完遂し、本文と usage が出る。"""
    agent_dir = _seed_agent_dir(tmp_path, monkeypatch)

    sse, usage, text = asyncio.run(
        _collect("e2e220", "1+1 は？数字だけ答えて", 180.0, agent_dir)
    )

    joined = "".join(sse)
    assert "text_delta" in joined, f"本文が出ていない: {joined[:400]}"
    assert "".join(text).strip(), "text_sink が空"
    assert usage, "usage が一度も来ていない（message_end を拾えていない）"
    # 実額が入っていること。0 や欠落だと予算台帳に載らない。
    assert any(u.get("cost_usd", 0) > 0 for u in usage), f"金額が出ていない: {usage}"
    assert all(u.get("total_tokens", 0) > 0 for u in usage), f"トークン数が無い: {usage}"
    # 本番と同じ経路を通ったこと。ここが崩れると HOME の認証で緑になる。
    assert os.path.isdir(os.path.join(agent_dir, "e2e220")), "persona ディレクトリが作られていない"
    assert os.path.islink(os.path.join(agent_dir, "e2e220", "auth.json")), (
        "auth.json が symlink されていない（persona 経路を通っていない）"
    )


def test_real_pi_turn_emits_tool_events(tmp_path, monkeypatch):
    """ツールを 1 回使わせ、tool_call と tool_result が出ることを見る。

    ここが通らないと、ツール使用中は画面に何も出ないまま本文だけ流れる。
    """
    agent_dir = _seed_agent_dir(tmp_path, monkeypatch)

    sse, _usage, _text = asyncio.run(
        _collect("e2e220", "`echo hello` を1回だけ実行して", 240.0, agent_dir)
    )

    joined = "".join(sse)
    assert '"type": "tool_call"' in joined, f"tool_call が出ていない: {joined[:600]}"
    assert '"type": "tool_result"' in joined, f"tool_result が出ていない: {joined[:600]}"
