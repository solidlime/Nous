"""承認ポリシー（auto / allowlist / ask）と TurnHub の承認待ち。"""

from __future__ import annotations

import asyncio

from nous.application.chat.tools.approval import approval_payload, approval_required
from nous.application.chat.turn_hub import TurnHub
from nous.domain.config.chat_config import ChatConfig

# ---------------------------------------------------------------------------
# ポリシー
# ---------------------------------------------------------------------------


class TestPolicy:
    def test_ask_requires_for_write_tools(self):
        config = ChatConfig(shell_approval_mode="ask")
        for tool in ("bash", "write_file", "edit_file"):
            assert approval_required(config, tool, {"command": "ls"}) is True

    def test_read_file_never_requires(self):
        config = ChatConfig(shell_approval_mode="ask")
        assert approval_required(config, "read_file", {"path": "a.txt"}) is False

    def test_non_workspace_tool_never_requires(self):
        config = ChatConfig(shell_approval_mode="ask")
        assert approval_required(config, "memory_search", {"query": "x"}) is False

    def test_auto_allows_everything(self):
        config = ChatConfig(shell_approval_mode="auto")
        assert approval_required(config, "bash", {"command": "rm -rf /"}) is False

    def test_allowlist_allows_listed_head_only(self):
        config = ChatConfig(shell_approval_mode="allowlist", shell_allowed_commands=["ls", "pwd"])
        assert approval_required(config, "bash", {"command": "ls -la"}) is False
        assert approval_required(config, "bash", {"command": "rm -rf /"}) is True

    def test_allowlist_always_requires_file_writes(self):
        config = ChatConfig(shell_approval_mode="allowlist", shell_allowed_commands=["ls"])
        assert approval_required(config, "write_file", {"path": "a.txt"}) is True

    def test_unknown_mode_falls_back_to_ask(self):
        config = ChatConfig(shell_approval_mode="bogus")
        assert approval_required(config, "bash", {"command": "ls"}) is True

    def test_payload_truncates_command(self):
        payload = approval_payload("bash", {"command": "x" * 1000})
        assert len(payload["detail"]) == 300

    def test_payload_for_file_tools_uses_path(self):
        assert approval_payload("edit_file", {"path": "a/b.txt"})["detail"] == "a/b.txt"
        assert approval_payload("edit_file", None)["detail"] == ""

    def test_payload_for_delegate_uses_prompt(self):
        payload = approval_payload("delegate", {"prompt": "修正して", "agent": "fixer"})
        assert payload["detail"] == "修正して"

    def test_payload_for_delegate_truncates(self):
        assert len(approval_payload("delegate", {"prompt": "x" * 500})["detail"]) == 300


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
