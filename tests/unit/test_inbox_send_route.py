"""``POST /api/inbox`` の入口検査。

HTTP の口は ``sender_is_authority=True`` で送る（人間の操作）。そこで ``kind`` を素通し
すると、``follow-up`` を投稿するだけで起床予算（``BUDGET_KINDS``）を通らない起床行を
作れる——MCP 側の「同格は follow-up 不可」を丸ごと迂回する経路になる。
"""

from __future__ import annotations

import pytest

from nous.api.http.routers import inbox as inbox_router
from nous.services.inbox import InboxService
from nous.services.orchestrator import OrchestratorLedger


class _FakeMCP:
    """``custom_route`` の登録だけを覚える差し替え（``test_router_input_guards.py`` と同型）。"""

    def __init__(self) -> None:
        self.handlers: dict[tuple[str, tuple[str, ...]], object] = {}

    def custom_route(self, path: str, methods: list[str]):
        def deco(fn):
            self.handlers[(path, tuple(methods))] = fn
            return fn

        return deco


class _Request:
    def __init__(self, body: dict) -> None:
        self.query_params: dict[str, str] = {}
        self._body = body

    async def json(self):
        return self._body


@pytest.fixture()
def send_handler(tmp_path, monkeypatch):
    ledger = OrchestratorLedger(tmp_path / "orchestrator.sqlite")
    monkeypatch.setattr("nous.services.orchestrator.get_ledger", lambda *args, **kwargs: ledger)
    mcp = _FakeMCP()
    inbox_router.register_inbox_routes(mcp)
    return mcp.handlers[("/api/inbox", ("POST",))], ledger


async def test_follow_up_kind_is_rejected_over_http(send_handler):
    """``follow-up`` は内部種別。HTTP から積めない（積めると予算を通らない起床が作れる）。"""
    handler, ledger = send_handler

    response = await handler(
        _Request(
            {
                "sender_id": "human",
                "recipient_ids": ["herta"],
                "kind": "follow-up",
                "body": {"text": "今すぐ起きろ"},
            }
        )
    )

    assert 400 <= response.status_code < 500, response.body
    rows = [row for thread in InboxService(ledger).recent_threads() for row in thread]
    assert rows == [], f"拒否したのに起床行が積まれた: {rows}"


async def test_consult_kind_still_goes_through(send_handler):
    """allowlist で締めても、正規の種別は今までどおり通る。"""
    handler, ledger = send_handler

    response = await handler(
        _Request(
            {
                "sender_id": "human",
                "recipient_ids": ["herta"],
                "kind": "consult",
                "body": {"text": "助言くれ"},
            }
        )
    )

    assert response.status_code == 201, response.body
    assert len(InboxService(ledger).pending_wakeups()) == 1
