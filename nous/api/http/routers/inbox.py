"""Inbox の観測口（kanban #189 / S6-3、計画書 第6章・第8章）。

活動タイムラインを画面に出すための**読み取り専用**の口。送信はモデル向けツール
（``inbox_send``）と管理 UI の両方が使えるように POST を1本だけ置く。

GET は台帳を読むだけで何も起こさない —— 「誰が誰に何を頼んだか」を追うのが目的で、
ここで ack や expire を走らせると、画面を開いただけで相手のキューが動く。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from starlette.responses import JSONResponse

from nous.infrastructure.logging.structured import get_logger

# 例外は except 節で束縛されるので、try の中で import すると import 自体が
# 失敗したときに NameError になる（except が名前を解決できない）。
from nous.services.inbox import InboxRejected

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)

#: タイムラインの1回の返却件数（暴走の歯止め）。画面は correlation 単位で畳む。
_MAX_THREADS = 50


def register_inbox_routes(mcp) -> None:
    @mcp.custom_route("/api/inbox/timeline", methods=["GET"])
    async def inbox_timeline(request: Request) -> JSONResponse:
        """相関単位の活動タイムライン。``?correlation_id=`` で1本に絞れる。"""
        try:
            from nous.services.inbox import InboxService
            from nous.services.orchestrator import get_ledger

            service = InboxService(get_ledger())
            correlation_id = request.query_params.get("correlation_id")
            if correlation_id:
                return JSONResponse({"threads": [service.thread(correlation_id)]})
            return JSONResponse({"threads": service.recent_threads(limit=_MAX_THREADS)})
        except Exception as exc:
            logger.exception("inbox_timeline failed: %s", exc)
            return JSONResponse({"error": "Internal server error"}, status_code=500)

    @mcp.custom_route("/api/inbox", methods=["POST"])
    async def inbox_send(request: Request) -> JSONResponse:
        """人間（管理 UI）からの送信口。``sender_id`` は人間の識別子を明示する。

        エージェント同格の ``task`` をここで通さないため、``sender_is_authority`` は
        **このルートでは常に True**（人間が操作している）。エージェントからの送信は
        MCP ツール側を通り、そちらでは権限を persona から判定する。
        """
        try:
            body = await request.json()
        except (json.JSONDecodeError, TypeError):
            return JSONResponse({"error": "Invalid JSON body"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

        sender = str(body.get("sender_id") or "").strip()
        recipients = body.get("recipient_ids") or []
        kind = str(body.get("kind") or "consult")
        payload = body.get("body") or {}
        if not sender or not isinstance(recipients, list) or not recipients:
            return JSONResponse(
                {"error": "sender_id と recipient_ids（1件以上）が必要"},
                status_code=400,
            )
        if not isinstance(payload, dict):
            return JSONResponse({"error": "body はオブジェクト"}, status_code=400)
        if kind == "task":
            # task の受け皿（開発ワーカーの起動）は S6-4。今は誰も起こさず TTL も無いので、
            # 黙って永久 pending の dead letter を作らずに入口で断る（REVIEW 指摘 #8）。
            return JSONResponse(
                {"error": "task はまだ受け取れない（S6-4 で開発ワーカーが受ける）。consult を使う"},
                status_code=400,
            )

        try:
            from nous.services.inbox import InboxService
            from nous.services.orchestrator import get_ledger

            service = InboxService(get_ledger())
            ids = service.send(
                sender,
                [str(r) for r in recipients],
                kind,
                payload,
                correlation_id=body.get("correlation_id"),
                in_reply_to=body.get("in_reply_to"),
                parent_message_id=body.get("parent_message_id"),
                sender_is_authority=True,
            )
            return JSONResponse({"message_ids": ids}, status_code=201)
        except InboxRejected as exc:
            # 連鎖の上限や宛先超過は「送れないのが正しい」。409 で理由を返す。
            return JSONResponse({"error": str(exc)}, status_code=409)
        except Exception as exc:
            logger.exception("inbox_send failed: %s", exc)
            return JSONResponse({"error": "Internal server error"}, status_code=500)

    @mcp.custom_route("/api/inbox/pending", methods=["GET"])
    async def inbox_pending(request: Request) -> JSONResponse:
        """宛先の未処理（画面の「あなた宛」表示用）。

        ``poll`` ではなく ``peek`` を使う —— ``poll`` は行を lease で握るので、
        画面を開いただけで相手の行が15分配送されなくなる。
        """
        recipient = request.query_params.get("recipient_id")
        if not recipient:
            return JSONResponse({"error": "recipient_id が必要"}, status_code=400)
        try:
            from nous.services.inbox import InboxService
            from nous.services.orchestrator import get_ledger

            return JSONResponse({"messages": InboxService(get_ledger()).peek(recipient)})
        except Exception as exc:
            logger.exception("inbox_pending failed: %s", exc)
            return JSONResponse({"error": "Internal server error"}, status_code=500)
