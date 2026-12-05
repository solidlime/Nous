"""Inbox（相互通信）のモデル向けツール（kanban #189 / S6-3、計画書 第6章）。

MCP 面と builtin 面が共用する。**actor は必ず persona（引数で受け取らない）** ——
`sender_id` を引数にすると「他人として送る」抜け道になり、同格 task の禁止も
consults_sent の課金も迂回できてしまう。lease と同じ規則。

同格が送れるのは consult（相談）/ chat（雑談の声かけ）/ reply / report。chat も
相手を起こすので、consult と同じ1日の起床予算（``agent_usage.consults_sent``）を食う
—— 予算は相談の数ではなく**起こす回数**の上限だから。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nous.api.mcp._envelope import ToolErrorCode, tool_error, tool_ok

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext

#: 同格（エージェント同士）が送れる種別。task は人間・親・Orchestrator だけ。
#: chat は雑談の声かけ（相手を起こし、consult と同じ起床予算を食う）。
PEER_KINDS = ("consult", "chat", "reply", "report")

OPS = ("send", "poll", "ack", "thread", "unreplied")


def _service():
    from nous.services.inbox import InboxService
    from nous.services.orchestrator import get_ledger

    return InboxService(get_ledger())


async def _tool_inbox(
    ctx: AppContext,
    persona: str,
    op: str,
    recipient_ids: list[str] | None = None,
    kind: str = "consult",
    body: dict[str, Any] | None = None,
    message_id: str = "",
    in_reply_to: str = "",
    correlation_id: str = "",
    peeking: bool = False,
) -> str:
    """Inbox の送受信。op は send|poll|ack|thread|unreplied。

    宛先は最大3。同格から送れるのは consult / chat / reply / report だけ（task は不可）。
    chat は雑談の声かけで、consult と同じ1日の起床予算を食う（相手が起きて返す）。
    深さは起点0で、3になる consult の書込は拒否される（連鎖は2世代で止まる）。
    同じ本文の連投は直近50件の窓で1件に畳まれる（冪等）。
    返答は待たない —— 相手が寝ていれば期限切れになり、こちらは助言なしで進む。
    """
    from nous.services.inbox import InboxRejected

    service = _service()
    try:
        if op == "send":
            if not recipient_ids:
                return tool_error(ToolErrorCode.VALIDATION_ERROR, "recipient_ids が必要")
            if kind == "task":
                # 同格の task を許すと、相談の体裁で相手の起床予算を使う抜け道になる。
                return tool_error(
                    ToolErrorCode.VALIDATION_ERROR,
                    "task は人間・親・Orchestrator だけが発行できる（同格からは consult を使う）",
                )
            if kind not in PEER_KINDS:
                return tool_error(
                    ToolErrorCode.VALIDATION_ERROR,
                    f"同格から送れるのは {'/'.join(PEER_KINDS)} だけ（{kind} は不可）",
                )
            ids = service.send(
                persona,
                recipient_ids,
                kind,
                body or {},
                correlation_id=correlation_id or None,
                in_reply_to=in_reply_to or None,
            )
            return tool_ok({"message_ids": ids, "correlation_id": correlation_id or None}, op=op)
        if op == "poll":
            rows = service.peek(persona) if peeking else service.poll(persona)
            return tool_ok({"messages": rows, "peek": peeking}, op=op)
        if op == "ack":
            if not message_id:
                return tool_error(ToolErrorCode.VALIDATION_ERROR, "message_id が必要")
            # recipient を渡すので、他人宛の行を ack して配信を消せない（16.3）。
            acked = service.ack(message_id, recipient=persona)
            if not acked:
                return tool_error(
                    ToolErrorCode.NOT_FOUND,
                    f"ack できない（自分宛でない・既に終状態・存在しない）: {message_id}",
                    op=op,
                )
            return tool_ok({"acked": True}, op=op)
        if op == "thread":
            if not correlation_id:
                return tool_error(ToolErrorCode.VALIDATION_ERROR, "correlation_id が必要")
            # actor が見えるのは自分が送った行と自分宛の行だけ（16.3）。全景は管理 UI。
            return tool_ok({"messages": service.thread(correlation_id, viewer=persona)}, op=op)
        if op == "unreplied":
            # 依頼元のレーダーなので自分の送った行だけ。他人の相談は見せない（16.3）。
            return tool_ok({"messages": service.unreplied(sender_id=persona)}, op=op)
        return tool_error(ToolErrorCode.VALIDATION_ERROR, f"op が不正: {op}（{'|'.join(OPS)}）")
    except InboxRejected as exc:
        # 連鎖の上限や宛先超過は「送れないのが正しい」。DUPLICATE で返して
        # モデルが「別の宛先にすれば通る」と判断できるようにする。
        return tool_error(ToolErrorCode.DUPLICATE, str(exc), op=op)


__all__ = ["OPS", "PEER_KINDS", "_tool_inbox"]
