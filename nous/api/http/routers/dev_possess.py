"""凭依(possess)の HTTP 口（S6-3/S6-4、kanban #253）。

開発タブの「憑依」ボタンが叩く。遷移の判定は :mod:`nous.services.possess` が持ち、
ここは口の整形と台帳への追記（``say``）だけをやる。

状態の変化はそのペルソナの SSE に ``{"type": "possess"}`` として流す——画面は
ポーリングしない（他のイベントと同じ経路で受ける）。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from starlette.responses import JSONResponse

from nous.api.http.deps import _resolve_persona_from_request, _safe_get_context
from nous.api.http.errors import api_error
from nous.infrastructure.logging.structured import get_logger
from nous.services.possess import PossessRejected, get_possess

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)

#: 注入の発話の上限。長すぎる本文はターンの履歴を壊すので断る（切らない）。
_MAX_SAY = 8000


async def _payload(request: Request) -> dict[str, Any] | None:
    try:
        body = await request.json()
    except (json.JSONDecodeError, TypeError):
        return None
    return body if isinstance(body, dict) else None


def _publish(persona: str, payload: dict[str, Any]) -> None:
    """SSE に流す。流せなくても遷移は成立させる（イベントは通知であって正本ではない）。"""
    try:
        from nous.application.chat.service import get_turn_hub

        get_turn_hub().publish_synthetic(persona, payload)
    except Exception:  # pragma: no cover - ハブ未起動（単体テスト・起動途中）
        logger.debug("possess: SSE publish skipped", exc_info=True)


def register_dev_possess_routes(mcp) -> None:
    @mcp.custom_route("/api/dev/possess/{persona}", methods=["GET"])
    async def possess_state(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        if not _safe_get_context(persona):
            return api_error(404, "Persona not found")
        return JSONResponse({"persona": persona, **get_possess().get(persona)})

    @mcp.custom_route("/api/dev/possess/{persona}/request", methods=["POST"])
    async def possess_request(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        if not _safe_get_context(persona):
            return api_error(404, "Persona not found")
        payload = await _payload(request) or {}
        note = str(payload.get("note") or "").strip()[:200]
        try:
            state = get_possess().request(persona, note)
        except PossessRejected as exc:
            return api_error(409, str(exc))
        _publish(persona, {"type": "possess", "persona": persona, **state})
        return JSONResponse({"persona": persona, **state}, status_code=202)

    @mcp.custom_route("/api/dev/possess/{persona}/approve", methods=["POST"])
    async def possess_approve(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        if not _safe_get_context(persona):
            return api_error(404, "Persona not found")
        try:
            state = get_possess().approve(persona)
        except PossessRejected as exc:
            return api_error(409, str(exc))
        _publish(persona, {"type": "possess", "persona": persona, **state})
        return JSONResponse({"persona": persona, **state})

    @mcp.custom_route("/api/dev/possess/{persona}/release", methods=["POST"])
    async def possess_release(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        if not _safe_get_context(persona):
            return api_error(404, "Persona not found")
        state = get_possess().release(persona)
        _publish(persona, {"type": "possess", "persona": persona, **state})
        return JSONResponse({"persona": persona, **state})

    @mcp.custom_route("/api/dev/possess/{persona}/say", methods=["POST"])
    async def possess_say(request: Request) -> JSONResponse:
        """凭依中の発話を、そのペルソナの発話として履歴へ差し込む（注入）。"""
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if not ctx:
            return api_error(404, "Persona not found")
        payload = await _payload(request)
        if payload is None:
            return api_error(400, "Invalid JSON body")
        text = str(payload.get("text") or "").strip()
        if not text:
            return api_error(400, "text is required")
        if len(text) > _MAX_SAY:
            return api_error(413, f"長すぎる（上限 {_MAX_SAY} 文字）")
        try:
            get_possess().require_active(persona)
        except PossessRejected as exc:
            return api_error(409, str(exc))

        session_id = str(payload.get("session_id") or "main")
        try:
            from nous.application.chat.service import _session_manager

            window = _session_manager.get_or_create(persona, session_id, db=ctx.connection.get_memory_db())
            window.add("assistant", text)
        except Exception as exc:  # 追記できないなら「注入した」と嘘をつかない
            logger.exception("possess_say failed: %s", exc)
            return api_error(500, "履歴に差し込めなかった")

        _publish(
            persona,
            {"type": "possess_said", "persona": persona, "session_id": session_id, "content": text},
        )
        return JSONResponse({"persona": persona, "session_id": session_id, "injected": True}, status_code=201)
