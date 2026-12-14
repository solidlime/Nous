"""MCPサーバー共有カタログ + ペルソナ別わりあてAPI。

正本は domain/config/mcp_catalog.py。秘匿ヘッダーは常にマスクして返し、
PUT は省略/null＝保持・文字列＝交換・{"$set":...}＝明示交換（mcp_masking）。
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from starlette.responses import JSONResponse

from nous.api.http.errors import api_error
from nous.config.settings import get_settings
from nous.domain.config import mcp_catalog
from nous.domain.config.chat_config import ChatConfigFileRepository
from nous.domain.config.mcp_masking import MaskedHeaderError, _merge_headers, find_masked_header_value
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)

_PERSONA_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


def _audit(kind: str, target: str, result: str, persona: str = "") -> None:
    logger.info("mcp_catalog_audit kind=%s target=%s persona=%s result=%s", kind, target, persona, result)


def _clear_pool_cache() -> None:
    try:
        from nous.infrastructure.mcp_client.pool import clear_tools_cache

        clear_tools_cache()
    except Exception:
        logger.debug("clear_tools_cache failed", exc_info=True)


def _validate_entry(entry: dict[str, Any]) -> str | None:
    transport = str(entry.get("transport") or "http")
    if transport not in ("http", "stdio"):
        return "transport は http か stdio"
    if transport == "http" and not str(entry.get("url") or "").strip():
        return "http では url が必須"
    if transport == "stdio" and not str(entry.get("command") or "").strip():
        return "stdio では command が必須"
    return None


def register_mcp_server_routes(mcp) -> None:
    @mcp.custom_route("/api/mcp/servers", methods=["GET"])
    async def list_servers(request: Request) -> JSONResponse:
        data_root = get_settings().data_root
        catalog = mcp_catalog.load_catalog(data_root)
        return JSONResponse(
            {
                "servers": [mcp_catalog.mask_server(s) for s in catalog.get("servers", [])],
                "assignments": mcp_catalog.all_assignments(data_root),
                "migrated_at": catalog.get("migrated_at"),
            }
        )

    @mcp.custom_route("/api/mcp/servers", methods=["POST"])
    async def create_server(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return api_error(400, "JSONボディが必要です")
        if not isinstance(body, dict) or not str(body.get("name") or "").strip():
            return api_error(400, "name が必須です")
        err = _validate_entry(body)
        if err:
            return api_error(400, err)
        data_root = get_settings().data_root
        catalog = mcp_catalog.load_catalog(data_root)
        sid = mcp_catalog.slugify_id(str(body["name"]))
        if any(s.get("id") == sid for s in catalog.get("servers", [])):
            return api_error(409, f"MCPサーバー {sid!r} は既に存在します")
        masked_key = find_masked_header_value(body.get("headers"))
        if masked_key:
            return api_error(400, f"ヘッダー {masked_key!r} がマスク済みの値。新規登録では実値を入れてちょうだい")
        entry = mcp_catalog._normalize(body, sid)
        catalog.setdefault("servers", []).append(entry)
        mcp_catalog.save_catalog(data_root, catalog)
        _clear_pool_cache()
        _audit("create", sid, "ok")
        return JSONResponse(mcp_catalog.mask_server(entry), status_code=201)

    @mcp.custom_route("/api/mcp/servers/{sid}", methods=["PUT"])
    async def update_server(request: Request) -> JSONResponse:
        sid = request.path_params["sid"]
        try:
            body = await request.json()
        except Exception:
            return api_error(400, "JSONボディが必要です")
        if not isinstance(body, dict):
            return api_error(400, "JSONボディが必要です")
        data_root = get_settings().data_root
        catalog = mcp_catalog.load_catalog(data_root)
        servers = catalog.get("servers", [])
        target = next((s for s in servers if s.get("id") == sid), None)
        if target is None:
            return api_error(404, f"MCPサーバー {sid!r} が見つかりません")
        merged = dict(target)
        for key in ("name", "transport", "url", "command", "args", "enabled"):
            if key in body:
                merged[key] = body[key]
        err = _validate_entry(merged)
        if err:
            return api_error(400, err)
        if "headers" in body:
            if not isinstance(body["headers"], dict):
                return api_error(400, "headers はオブジェクトで指定してください")
            try:
                merged["headers"] = _merge_headers(str(sid), body["headers"], dict(target.get("headers") or {}))
            except MaskedHeaderError as exc:
                return api_error(400, str(exc))
        normalized = mcp_catalog._normalize(merged, sid)
        servers[servers.index(target)] = normalized
        mcp_catalog.save_catalog(data_root, catalog)
        _clear_pool_cache()
        _audit("update", sid, "ok")
        return JSONResponse(mcp_catalog.mask_server(normalized))

    @mcp.custom_route("/api/mcp/servers/{sid}", methods=["DELETE"])
    async def delete_server(request: Request) -> JSONResponse:
        sid = request.path_params["sid"]
        data_root = get_settings().data_root
        catalog = mcp_catalog.load_catalog(data_root)
        servers = catalog.get("servers", [])
        if not any(s.get("id") == sid for s in servers):
            return api_error(404, f"MCPサーバー {sid!r} が見つかりません")
        if request.query_params.get("confirm") != "1":
            assigned = [p for p, ids in mcp_catalog.all_assignments(data_root).items() if sid in ids]
            return api_error(409, "削除には confirm=1 が必要です", assigned=assigned)
        catalog["servers"] = [s for s in servers if s.get("id") != sid]
        mcp_catalog.save_catalog(data_root, catalog)
        repo = ChatConfigFileRepository(data_root)
        detached: list[str] = []
        for persona in mcp_catalog.list_personas(data_root):
            try:
                config = repo.get(persona)
                if sid in (config.mcp_enabled or []):
                    config.mcp_enabled = [i for i in config.mcp_enabled if i != sid]
                    repo.save(config)
                    detached.append(persona)
            except Exception:
                logger.warning("mcp delete detach failed persona=%s", persona, exc_info=True)
        _clear_pool_cache()
        _audit("delete", sid, "ok")
        return JSONResponse({"deleted": sid, "detached": detached})

    @mcp.custom_route("/api/mcp/assignments/{persona}", methods=["PUT"])
    async def put_assignment(request: Request) -> JSONResponse:
        persona = request.path_params["persona"]
        if not _PERSONA_RE.fullmatch(persona):
            return api_error(400, "persona 名が不正です")
        try:
            body = await request.json()
        except Exception:
            return api_error(400, "JSONボディが必要です")
        ids = body.get("servers") if isinstance(body, dict) else None
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            return api_error(400, "servers はidの配列で指定してください")
        data_root = get_settings().data_root
        catalog = mcp_catalog.load_catalog(data_root)
        known = {s.get("id") for s in catalog.get("servers", [])}
        unknown = [i for i in ids if i not in known]
        if unknown:
            return api_error(400, f"未知のMCPサーバーidです: {unknown}")
        repo = ChatConfigFileRepository(data_root)
        config = repo.get(persona)
        config.mcp_enabled = list(dict.fromkeys(ids))
        repo.save(config)
        _clear_pool_cache()
        _audit("assign", ",".join(ids), "ok", persona=persona)
        return JSONResponse({"persona": persona, "servers": config.mcp_enabled})
