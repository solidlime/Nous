"""宣言的エイリアス（#394）の MCP ツール実装。既存 memory_search は触らない。"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from nous.api.mcp._envelope import ToolErrorCode, tool_error, tool_ok
from nous.api.mcp._tools_helpers import tool_called_audited
from nous.domain.shared.result import Success

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext

logger = logging.getLogger(__name__)


def _err(msg: str) -> str:
    return tool_error(ToolErrorCode.VALIDATION_ERROR, msg)


@tool_called_audited("memory_declare_alias")
async def _tool_memory_declare_alias(
    ctx: AppContext,
    persona: str,
    entity: str = "",
    aliases: list[str] | None = None,
) -> str:
    """クライアント宣言の別名を登録する（サーバーは抽出も推論もしない）。"""
    if not entity:
        return _err("entity is required")
    if not isinstance(aliases, list) or not aliases:
        return _err("aliases must be a non-empty list")
    result = ctx.memory_repo.declare_aliases(persona, entity, aliases)
    if isinstance(result, Success):
        await ctx.event_bus.publish(
            "tool.called",
            {
                "persona": persona,
                "session_id": getattr(ctx, "session_id", None),
                "tool_name": "memory_declare_alias",
                "params_summary": f"entity={entity[:40]}, aliases={len(aliases)}",
                "result_summary": f"Declared {result.value.get('declared', 0)} aliases",
                "success": True,
            },
        )
        return tool_ok(result.value)
    return _err(str(result.error))


async def _tool_memory_alias(
    ctx: AppContext,
    persona: str,
    action: str,
    entity: str | None = None,
    aliases: list[str] | None = None,
    alias: str | None = None,
) -> str:
    """Unified alias tool: action=declare|list|delete."""
    act = (action or "").strip().lower()
    if act == "declare":
        return await _tool_memory_declare_alias(ctx, persona, entity=entity or "", aliases=aliases)
    if act == "list":
        return await _tool_memory_list_aliases(ctx, persona, entity=entity)
    if act == "delete":
        return await _tool_memory_delete_alias(ctx, persona, entity=entity or "", alias=alias)
    return _err("action must be one of: declare, list, delete")


async def _tool_memory_list_aliases(
    ctx: AppContext,
    persona: str,
    entity: str | None = None,
) -> str:
    """宣言済みのエイリアスを一覧する。"""
    result = ctx.memory_repo.list_aliases(persona, entity)
    if isinstance(result, Success):
        return tool_ok({"persona": persona, "entities": result.value})
    return _err(str(result.error))


@tool_called_audited("memory_delete_alias")
async def _tool_memory_delete_alias(
    ctx: AppContext,
    persona: str,
    entity: str = "",
    alias: str | None = None,
) -> str:
    """宣言済みのエイリアスを削除する（alias 省略時は canonical の全件）。"""
    if not entity:
        return _err("entity is required")
    result = ctx.memory_repo.delete_alias(persona, entity, alias)
    if isinstance(result, Success):
        return tool_ok({"persona": persona, "deleted": result.value})
    return _err(str(result.error))
