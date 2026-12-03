from __future__ import annotations

import json
from dataclasses import asdict
from typing import TYPE_CHECKING

from starlette.responses import JSONResponse

from nous.api.http.deps import (
    _resolve_persona_from_request,
    _safe_get_context,
)
from nous.api.http.errors import api_error, error_from_result
from nous.domain.shared.result import Success

# audit C2: appearance recomputation now lives in EquipmentService.recompute_appearance
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)


def _item_to_dict(it) -> dict:
    d = asdict(it)
    for k in ("created_at", "updated_at"):
        if k in d and d[k] is not None:
            d[k] = d[k].isoformat()
    return d


def register_item_routes(mcp) -> None:
    @mcp.custom_route("/api/items/{persona}", methods=["GET"])
    async def list_items(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if ctx is None:
            return api_error(404, f"Persona '{persona}' not found")
        try:
            result = ctx.equipment_service.search_items()
            if not isinstance(result, Success):
                return error_from_result(result)
            return JSONResponse({"persona": persona, "items": [_item_to_dict(it) for it in result.value]})
        # 最終防衛線
        except Exception as exc:
            logger.exception("Unexpected error: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/items/{persona}", methods=["POST"])
    async def add_item(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if ctx is None:
            return api_error(404, f"Persona '{persona}' not found")
        try:
            body = await request.json()
        except (json.JSONDecodeError, TypeError):
            return api_error(400, "Invalid JSON body")
        item_name = body.get("item_name")
        if not isinstance(body, dict):
            return api_error(400, "Body must be a JSON object")
        if not item_name:
            return api_error(400, "Field 'item_name' is required")
        try:
            result = ctx.equipment_service.add_item(
                item_name,
                body.get("category"),
                body.get("description"),
                body.get("visual_desc"),
                int(body.get("quantity", 1) or 1),
                body.get("tags"),
            )
            if not result.is_ok:
                return error_from_result(result)
            return JSONResponse({"status": "ok", "item_name": item_name}, status_code=201)
        # 最終防衛線
        except Exception as exc:
            logger.exception("Unexpected error: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/items/{persona}/equip", methods=["POST"])
    async def equip_items(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if ctx is None:
            return api_error(404, f"Persona '{persona}' not found")
        try:
            body = await request.json()
        except (json.JSONDecodeError, TypeError):
            return api_error(400, "Invalid JSON body")
        if not isinstance(body, dict) or not body:
            return api_error(400, "Body must be a non-empty dict of {slot: item_name}")
        # auto_add stays True here for backward compatibility with existing
        # external HTTP clients (audit M9-b only flips the LLM-facing surfaces
        # — MCP tool + chat built-in tool — to False).
        auto_add = body.pop("auto_add", True)
        if not body:
            return api_error(400, "No equipment slots provided")
        try:
            result = ctx.equipment_service.equip(body, auto_add)
            if not result.is_ok:
                return error_from_result(result)
            # audit:C2 — appearance parity: HTTP equip must update persona state like MCP
            ctx.equipment_service.recompute_appearance(ctx.persona_service, persona)
            return JSONResponse({"status": "ok", "equipped": body})
        # 最終防衛線
        except Exception as exc:
            logger.exception("Unexpected error: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/items/{persona}/unequip", methods=["POST"])
    async def unequip_items(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if ctx is None:
            return api_error(404, f"Persona '{persona}' not found")
        try:
            body = await request.json()
        except (json.JSONDecodeError, TypeError):
            return api_error(400, "Invalid JSON body")
        slots = body.get("slots", [])
        if isinstance(slots, str):
            slots = [slots]
        if not slots:
            return api_error(400, "Field 'slots' is required")
        try:
            result = ctx.equipment_service.unequip(slots)
            if not result.is_ok:
                return error_from_result(result)
            # audit:C2 — unequip must recompute appearance (was equip-only)
            ctx.equipment_service.recompute_appearance(ctx.persona_service, persona)
            return JSONResponse({"status": "ok", "unequipped": slots})
        # 最終防衛線
        except Exception as exc:
            logger.exception("Unexpected error: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/items/{persona}/{item_name}", methods=["PUT"])
    async def update_item(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        item_name = request.path_params.get("item_name", "")
        if not item_name:
            return api_error(400, "Item name is required")
        ctx = _safe_get_context(persona)
        if ctx is None:
            return api_error(404, f"Persona '{persona}' not found")
        try:
            body = await request.json()
        except (json.JSONDecodeError, TypeError):
            return api_error(400, "Invalid JSON body")
        allowed = {"category", "description", "quantity", "tags", "item_name"}
        updates = {k: v for k, v in body.items() if k in allowed}
        if not updates:
            return api_error(400, "No valid fields to update")
        try:
            result = ctx.equipment_service.update_item(item_name, **updates)
            if not result.is_ok:
                return error_from_result(result)
            return JSONResponse({"status": "ok", "item_name": item_name})
        # 最終防衛線
        except Exception as exc:
            logger.exception("Unexpected error: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/items/{persona}/{item_name}", methods=["DELETE"])
    async def delete_item(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        item_name = request.path_params.get("item_name", "")
        if not item_name:
            return api_error(400, "Item name is required")
        ctx = _safe_get_context(persona)
        if ctx is None:
            return api_error(404, f"Persona '{persona}' not found")
        try:
            result = ctx.equipment_service.remove_item(item_name)
            if not result.is_ok:
                return error_from_result(result)
            return JSONResponse({"status": "ok", "deleted": item_name})
        # 最終防衛線
        except Exception as exc:
            logger.exception("Unexpected error: %s", exc)
            return api_error(500, "Internal server error")
