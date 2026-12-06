from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

from starlette.responses import JSONResponse, StreamingResponse

from nous.api.http.deps import _resolve_persona_from_request, _safe_get_context
from nous.api.http.errors import api_error
from nous.config.settings import get_settings
from nous.domain.config.chat_config import ChatConfigFileRepository
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

    from nous.application.chat.turn_hub import TurnHub

logger = get_logger(__name__)


# ── shared helper ──────────────────────────────────────────────────


def _resolve_request(request: Request):
    """Return (persona, ctx) or (persona, None)."""
    persona = _resolve_persona_from_request(request)
    ctx = _safe_get_context(persona)
    return persona, ctx


# ── extracted inner helpers (were nested inside chat_endpoint) ─────


async def _do_get_chat_session(persona: str, ctx, session_id: str, limit: int | None = None, offset: int = 0) -> dict:
    """Return session messages dict with tail-based pagination.

    limit/offset は末尾（最新）基準。limit=None なら全件。total は常に全件数。
    """
    from nous.application.chat.session_store import SessionManager

    db = ctx.connection.get_memory_db()
    all_messages = SessionManager.get_messages(db, persona, session_id)
    total = len(all_messages)
    if limit is None:
        return {"session_id": session_id, "messages": all_messages, "total": total}
    end = total - offset
    start = max(0, end - limit)
    return {"session_id": session_id, "messages": all_messages[start:end], "total": total}


async def _do_delete_chat_session(persona: str, ctx, session_id: str) -> dict:
    """Delete session and return confirmation."""
    from nous.application.chat.service import _session_manager
    from nous.application.chat.session_store import SessionManager

    db = ctx.connection.get_memory_db()
    SessionManager.delete_session(db, persona, session_id)
    from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

    SessionEventRepository(ctx.connection).delete_by_session(persona, session_id)
    db.commit()
    _session_manager.clear(persona, session_id)
    return {"deleted": True, "session_id": session_id}


# ── HTTP adapter layer ─────────────────────────────────────────────


async def chat_endpoint(request: Request) -> JSONResponse:
    """POST /api/chat/{persona} — register a chat turn (E3 チャット分離)。

    ターンはサーバー内タスクで完遂し、イベントは GET /{persona}/events の SSE ハブから配信。
    202 {"turn_id"} / 実行中 409 / persona 不在 404。
    """
    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")

    try:
        body = await request.json()
    except (json.JSONDecodeError, TypeError):
        logger.exception("chat_endpoint: invalid JSON body")
        return api_error(400, "Invalid JSON")

    user_message = (body.get("message") or "").strip()
    session_id = (body.get("session_id") or "main").strip()
    debug_mode = bool(body.get("debug", False))
    _images_raw = body.get("images") or []
    images: list[dict] = _images_raw if isinstance(_images_raw, list) else []

    if not user_message:
        return api_error(400, "message is required")

    try:
        from nous.api.http.routers.media.tts import kickoff_caption_task

        kickoff_caption_task(persona, ctx, user_message)
    except Exception:
        logger.exception("chat_endpoint: caption kickoff failed")

    from nous.application.chat.service import ChatService, TurnBusyError

    repo = ChatConfigFileRepository(get_settings().data_root)
    config = repo.get(persona)
    if ctx.search_engine is not None:
        ctx.search_engine.set_persona(persona)
    service = ChatService()
    try:
        turn_id = await service.chat_turn(ctx, config, user_message, session_id, debug=debug_mode, images=images)
    except TurnBusyError:
        return api_error(409, "turn already running")
    return JSONResponse({"turn_id": turn_id}, status_code=202)


async def chat_event_stream(request: Request, persona: str, last_seq: int = 0):
    """SSE generator: snapshot_after リプレイ（id: <epoch>:<seq> 付き）→ ライブ push → keepalive 15s。

    id にプロセス単位の epoch を接頭する。サーバー再起動で seq が 1 に巻き戻る
    ため、素の seq を Last-Event-ID として保持するクライアントは再起動後に
    全イベントを「古い」と誤判して凍る。epoch 付き id により基線リセットを
    検出できる（turn.js の _handleHubMessage）。
    """
    from nous.application.chat.service import get_turn_hub

    hub = get_turn_hub()
    queue = hub.subscribe(persona)

    def _replayable(sse: str) -> bool:
        """再生してよいイベントか。

        ``dialog_request`` は保留中のものだけ流す。回答済み・タイムアウト済み
        を再生すると、再読込のたびに解決不能な「応答待ち」が積まれる。
        """
        if '"dialog_request"' not in sse:
            return True
        try:
            payload = json.loads(sse.split("data:", 1)[1])
        except (IndexError, json.JSONDecodeError):
            return True
        from nous.application.chat.pi_rpc_bridge import get_bridge

        return get_bridge().is_dialog_pending(persona, str(payload.get("id") or ""))

    try:
        last = last_seq
        for seq, sse in hub.snapshot_after(persona, last_seq):
            last = seq
            if not _replayable(sse):
                continue
            yield f"id: {hub.epoch}:{seq}\n{sse}"
        while True:
            if await request.is_disconnected():
                break
            try:
                seq, sse = await asyncio.wait_for(queue.get(), timeout=15.0)
            except TimeoutError:
                # Keepalive comment (SSE spec: lines starting with : are comments)
                yield ": keepalive\n\n"
                continue
            if seq <= last:
                continue  # リプレイ済み（subscribe と snapshot の競合分）
            last = seq
            yield f"id: {hub.epoch}:{seq}\n{sse}"
    except asyncio.CancelledError:
        raise  # finally の unsubscribe のみ行い、キャンセルは外へ伝播させる
    except Exception as e:
        logger.debug("chat SSE stream error for persona '%s': %s", persona, e)
    finally:
        hub.unsubscribe(persona, queue)


async def chat_events(request: Request) -> StreamingResponse:
    """GET /api/chat/{persona}/events?last_seq=N — SSE hub stream for chat turns."""
    persona, ctx = _resolve_request(request)
    if not ctx:

        async def not_found():
            yield f"data: {json.dumps({'type': 'error', 'message': 'Persona not found'})}\n\n"

        return StreamingResponse(not_found(), media_type="text/event-stream")

    from nous.application.chat.service import get_turn_hub

    last_seq = _parse_last_seq(request.query_params.get("last_seq"), get_turn_hub())

    return StreamingResponse(
        chat_event_stream(request, persona, last_seq),
        media_type="text/event-stream; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _parse_last_seq(raw: str | None, hub: TurnHub) -> int:
    """last_seq クエリの解析。"<epoch>:<seq>" は現行 epoch 一致時のみ seq を採用。

    不一致（サーバー再起動後の古い基線）や非数値は 0 = 全 ring 再生。
    素の数値（旧形式）は従来通りの seq として扱う。
    """
    raw = str(raw or "0").strip()
    if ":" in raw:
        ep, _, s = raw.partition(":")
        return int(s) if ep == hub.epoch and s.isascii() and s.isdigit() else 0
    return int(raw) if raw.isascii() and raw.isdigit() else 0


async def chat_events_epoch(request: Request) -> JSONResponse:
    """GET /api/chat/{persona}/events/epoch — 現行の hub epoch（再起動検出 probe 用）。

    SSE 再接続後に turn が生きているクライアントは、接続断の間にサーバーが
    再起動していた（= イベントが永遠に届かない）可能性をこの probe で確かめ、
    変わっていれば即座に turn を回復処理へ回す。
    """
    from nous.application.chat.service import get_turn_hub

    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")
    return JSONResponse({"epoch": get_turn_hub().epoch})


async def chat_approval(request: Request) -> JSONResponse:
    """POST /api/chat/{persona}/approval — 承認待ちの決定を受け取る。

    body: ``{"approval_id": str, "decision": "allow" | "deny"}``。
    該当が無ければ 404（タイムアウト後に届いた返答など）。
    """
    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")
    try:
        body = await request.json()
    except (json.JSONDecodeError, TypeError):
        return api_error(400, "Invalid JSON")

    from nous.application.chat.service import get_turn_hub

    approval_id = str(body.get("approval_id") or "")
    decision = str(body.get("decision") or "deny")
    resolved = get_turn_hub().resolve_approval(persona, approval_id, decision)
    if not resolved:
        return api_error(404, "approval not found or already decided", resolved=False)
    return JSONResponse({"resolved": True})


async def chat_dialog(request: Request) -> JSONResponse:
    """POST /api/chat/{persona}/dialog — Pi の応答必須ダイアログへ答える。

    body: ``{"id": str, "value"?: any, "confirmed"?: bool, "cancelled"?: bool}``。
    該当が無ければ 404（timeout 後に届いた返答など）。
    """
    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")
    try:
        body = await request.json()
    except (json.JSONDecodeError, TypeError):
        return api_error(400, "Invalid JSON")

    req_id = str(body.get("id") or "")
    if not req_id:
        return api_error(400, "id is required")

    from nous.application.chat.pi_rpc_bridge import DialogResponse, get_bridge

    if body.get("cancelled"):
        response = DialogResponse(cancelled=True)
    elif "confirmed" in body:
        response = DialogResponse(confirmed=bool(body.get("confirmed")))
    else:
        response = DialogResponse(value=body.get("value"))
    resolved = await get_bridge().submit_dialog(persona, req_id, response)
    if not resolved:
        return api_error(404, "dialog not found or already answered", resolved=False)
    return JSONResponse({"resolved": True})


async def _interrupt(request: Request, command: str) -> JSONResponse:
    """POST /api/chat/{persona}/{steer|follow_up} — 起動中ターンへの割込み。

    body: ``{"message": str}``。202 ``{"queued": true}`` / 空 message 400 /
    persona 不在 404 / セッションが動いていない 409(勝手に spawn しない)。
    """
    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")
    try:
        body = await request.json()
    except (json.JSONDecodeError, TypeError):
        return api_error(400, "Invalid JSON")

    message = str(body.get("message") or "").strip()
    if not message:
        return api_error(400, "message is required")

    from nous.application.chat.pi_rpc_bridge import SessionNotRunningError, get_bridge

    bridge = get_bridge()
    try:
        result = await (bridge.steer(persona, message) if command == "steer" else bridge.follow_up(persona, message))
    except SessionNotRunningError:
        return api_error(409, "no running turn")
    return JSONResponse(result, status_code=202)


async def chat_steer(request: Request) -> JSONResponse:
    """POST /api/chat/{persona}/steer — 起動中ターンへの割込み指示(計画書 251-257)。"""
    return await _interrupt(request, "steer")


async def chat_turn_cancel(request: Request) -> JSONResponse:
    """POST /api/chat/{persona}/turn/{turn_id}/cancel — 走っているターンを止める（#254）。

    ``turn_id`` は送信時に返った id。``current`` を渡すと走っているターンを指す
    （画面は turn_id を持ち回らずに済む）。止めたことは SSE の ``turn_cancelled`` で
    流れ、ターンの部分応答は履歴に残る。
    """
    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")
    turn_id = str(request.path_params.get("turn_id") or "")

    from nous.application.chat.service import ChatService

    outcome = await ChatService().cancel_turn(ctx, turn_id)
    if outcome == "not_running":
        return api_error(409, "turn not running")
    if outcome == "mismatch":
        return api_error(409, "turn id mismatch")
    return JSONResponse({"cancelled": True, "turn_id": turn_id or "current", "persona": persona}, status_code=202)


async def chat_follow_up(request: Request) -> JSONResponse:
    """POST /api/chat/{persona}/follow_up — follow-up 注入の口。

    凭依(possess)の状態機械は未実装(S6-3/S6-4)。ここは注入経路だけ。
    """
    return await _interrupt(request, "follow_up")
