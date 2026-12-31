"""型付き関係オントロジー（#402/#403）の REST 面。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from starlette.responses import JSONResponse

from nous.api.http.deps import _resolve_persona_from_request, _safe_get_context
from nous.api.http.errors import api_error
from nous.domain.shared.result import Success
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)


def _opt_str(raw: dict[str, Any], key: str) -> tuple[bool, str | None]:
    value = raw.get(key)
    if value is not None and not isinstance(value, str):
        return False, None
    return True, value


def register_relation_routes(mcp) -> None:
    @mcp.custom_route("/api/memory/relation-types/{persona}", methods=["GET"])
    async def list_relation_types(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if ctx is None:
            return api_error(404, f"Persona '{persona}' not found")
        result = ctx.relation_repo.list_relation_types()
        if not isinstance(result, Success):
            return api_error(400, str(result.error))
        return JSONResponse({"persona": persona, "relation_types": result.value})

    @mcp.custom_route("/api/memory/relation-types/{persona}", methods=["POST"])
    async def declare_relation_type(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if ctx is None:
            return api_error(404, f"Persona '{persona}' not found")
        try:
            raw = await request.json()
        except (ValueError, TypeError):
            return api_error(400, "Invalid JSON body")
        if not isinstance(raw, dict):
            return api_error(400, "Invalid JSON body")
        unknown = sorted(
            set(raw) - {"name", "inverse_of", "transitive", "functional", "symmetric", "domain_type", "range_type"}
        )
        if unknown:
            return api_error(400, f"unknown fields: {', '.join(unknown)}")
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            return api_error(400, "name is required")
        opts: dict[str, Any] = {}
        for key in ("inverse_of", "domain_type", "range_type"):
            ok, value = _opt_str(raw, key)
            if not ok:
                return api_error(400, f"{key} must be a string or null")
            opts[key] = value
        for key in ("transitive", "functional", "symmetric"):
            value = raw.get(key, False)
            if not isinstance(value, bool):
                return api_error(400, f"{key} must be a boolean")
            opts[key] = value
        result = ctx.relation_repo.declare_relation_type(name, **opts)
        if not isinstance(result, Success):
            return api_error(400, str(result.error))
        return JSONResponse({"status": "ok", **result.value})

    @mcp.custom_route("/api/memory/relations/{persona}", methods=["GET"])
    async def query_relations(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if ctx is None:
            return api_error(404, f"Persona '{persona}' not found")
        raw_depth = request.query_params.get("depth")
        try:
            depth = 1 if raw_depth is None else int(raw_depth)
        except (TypeError, ValueError):
            return api_error(400, "depth must be an integer")
        result = ctx.relation_repo.query_relations(
            entity=request.query_params.get("entity") or None,
            predicate=request.query_params.get("predicate") or None,
            as_of=request.query_params.get("as_of") or None,
            recorded_as_of=request.query_params.get("recorded_as_of") or None,
            depth=depth,
        )
        if not isinstance(result, Success):
            return api_error(400, str(result.error))
        return JSONResponse({"persona": persona, **result.value})

    @mcp.custom_route("/api/memory/relations/{persona}", methods=["POST"])
    async def declare_relation(request: Request) -> JSONResponse:
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if ctx is None:
            return api_error(404, f"Persona '{persona}' not found")
        try:
            raw = await request.json()
        except (ValueError, TypeError):
            return api_error(400, "Invalid JSON body")
        if not isinstance(raw, dict):
            return api_error(400, "Invalid JSON body")
        unknown = sorted(set(raw) - {"subject", "predicate", "object", "valid_from", "valid_to"})
        if unknown:
            return api_error(400, f"unknown fields: {', '.join(unknown)}")
        values: dict[str, Any] = {}
        for key in ("subject", "predicate", "object"):
            value = raw.get(key)
            if not isinstance(value, str) or not value.strip():
                return api_error(400, f"{key} is required")
            values[key] = value
        for key in ("valid_from", "valid_to"):
            ok, value = _opt_str(raw, key)
            if not ok:
                return api_error(400, f"{key} must be a string or null")
            values[key] = value
        result = ctx.relation_repo.declare_relation(**values)
        if not isinstance(result, Success):
            return api_error(400, str(result.error))
        return JSONResponse({"status": "ok", **result.value})
