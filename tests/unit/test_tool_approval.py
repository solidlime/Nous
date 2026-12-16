"""承認ポリシー（auto / allowlist / ask）と TurnHub の承認待ち。"""

from __future__ import annotations

import asyncio

from nous.application.chat.turn_hub import TurnHub

# ---------------------------------------------------------------------------
# TurnHub
# ---------------------------------------------------------------------------


class TestTurnHubApproval:
    async def test_allow_resolves_waiter(self):
        hub = TurnHub()
        task = asyncio.create_task(hub.request_approval("p", "a1", {"tool_name": "bash"}))
        await asyncio.sleep(0)
        assert hub.resolve_approval("p", "a1", "allow") is True
        assert await task == "allow"

    async def test_deny_resolves_waiter(self):
        hub = TurnHub()
        task = asyncio.create_task(hub.request_approval("p", "a1", {"tool_name": "bash"}))
        await asyncio.sleep(0)
        hub.resolve_approval("p", "a1", "deny")
        assert await task == "deny"

    async def test_timeout_is_deny(self):
        hub = TurnHub()
        assert await hub.request_approval("p", "a1", {"tool_name": "bash"}, timeout=0.01) == "deny"

    async def test_unknown_approval_id_is_false(self):
        assert TurnHub().resolve_approval("p", "nope", "allow") is False

    async def test_request_publishes_sse_event(self):
        hub = TurnHub()
        task = asyncio.create_task(
            hub.request_approval("p", "a1", {"tool_name": "bash", "detail": "ls -la"}, timeout=0.01)
        )
        await task
        sse = "".join(s for _seq, s in hub.snapshot_after("p", 0))
        # chat-events ストリームは message ハンドラ専用なので、名前付きイベント
        # (event: 行) ではなく data に type を持つ synthetic で流す。
        assert '"type": "approval_requested"' in sse
        assert '"approval_id": "a1"' in sse
        assert "ls -la" in sse
        assert "event:" not in sse  # 名前付きイベント化すると message に届かない

    async def test_waiter_is_cleaned_up(self):
        hub = TurnHub()
        await hub.request_approval("p", "a1", {"tool_name": "bash"}, timeout=0.01)
        assert hub.resolve_approval("p", "a1", "allow") is False


# ---------------------------------------------------------------------------
# inference のゲート
# ---------------------------------------------------------------------------
