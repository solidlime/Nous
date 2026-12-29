"""宣言的エイリアスの REST 面（#394）。最小限の list / declare / delete。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from starlette.responses import JSONResponse

from nous.api.http.deps import _resolve_persona_from_request, _safe_get_context
from nous.api.http.errors import api_error
from nous.domain.shared.result import Success
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)


def register_alias_routes(mcp) -> None:
    @mcp.custom_route("/api/memory/aliases/{persona}", methods=["GET"])
    async def list_aliases(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if ctx is None:
            return api_error(404, f"Persona '{persona}' not found")
        entity = request.query_params.get("entity") or None
        result = ctx.memory_repo.list_aliases(persona, entity)
        if not isinstance(result, Success):
            return api_error(400, str(result.error))
        return JSONResponse({"persona": persona, "entities": result.value})

    @mcp.custom_route("/api/memory/aliases/{persona}", methods=["POST"])
    async def declare_aliases(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if ctx is None:
            return api_error(404, f"Persona '{persona}' not found")
        try:
            raw = await request.json()
        except (ValueError, TypeError):
            return api_error(400, "Invalid JSON body")
        if not isinstance(raw, dict):
            return api_error(422, "Validation error")
        entity = raw.get("entity") or raw.get("canonical") or ""
        aliases = raw.get("aliases")
        if not entity or not isinstance(aliases, list) or not aliases:
            return api_error(400, "entity and non-empty aliases are required")
        result = ctx.memory_repo.declare_aliases(persona, entity, aliases)
        if not isinstance(result, Success):
            return api_error(400, str(result.error))
        return JSONResponse({"status": "ok", **result.value})

    @mcp.custom_route("/api/memory/aliases/{persona}", methods=["DELETE"])
    async def delete_alias(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if ctx is None:
            return api_error(404, f"Persona '{persona}' not found")
        entity = request.query_params.get("entity") or request.query_params.get("canonical") or ""
        if not entity:
            return api_error(400, "entity is required")
        alias = request.query_params.get("alias") or None
        result = ctx.memory_repo.delete_alias(persona, entity, alias)
        if not isinstance(result, Success):
            return api_error(400, str(result.error))
        return JSONResponse({"status": "ok", "deleted": result.value})
