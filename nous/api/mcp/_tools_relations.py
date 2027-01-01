"""型付き関係オントロジー（#402/#403）の MCP ツール実装。"""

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


@tool_called_audited("memory_declare_relation_type")
async def _tool_memory_declare_relation_type(
    ctx: AppContext,
    persona: str,
    name: str,
    inverse_of: str | None = None,
    transitive: bool = False,
    functional: bool = False,
    symmetric: bool = False,
    domain_type: str | None = None,
    range_type: str | None = None,
) -> str:
    """クライアント宣言の関係型を登録する。"""
    result = ctx.relation_repo.declare_relation_type(
        name,
        inverse_of=inverse_of,
        transitive=transitive,
        functional=functional,
        symmetric=symmetric,
        domain_type=domain_type,
        range_type=range_type,
    )
    if isinstance(result, Success):
        return tool_ok(result.value)
    return _err(str(result.error))


async def _tool_memory_list_relation_types(ctx: AppContext, persona: str) -> str:
    """宣言済みの関係型を一覧する。"""
    result = ctx.relation_repo.list_relation_types()
    if isinstance(result, Success):
        return tool_ok({"persona": persona, "relation_types": result.value})
    return _err(str(result.error))


@tool_called_audited("memory_declare_relation")
async def _tool_memory_declare_relation(
    ctx: AppContext,
    persona: str,
    subject: str,
    predicate: str,
    object: str,  # noqa: A002
    valid_from: str | None = None,
    valid_to: str | None = None,
) -> str:
    """関係事実を宣言する。"""
    result = ctx.relation_repo.declare_relation(subject, predicate, object, valid_from=valid_from, valid_to=valid_to)
    if isinstance(result, Success):
        return tool_ok(result.value)
    return _err(str(result.error))


async def _tool_memory_relation(
    ctx: AppContext,
    persona: str,
    action: str,
    name: str | None = None,
    inverse_of: str | None = None,
    transitive: bool = False,
    functional: bool = False,
    symmetric: bool = False,
    domain_type: str | None = None,
    range_type: str | None = None,
    subject: str | None = None,
    predicate: str | None = None,
    object: str | None = None,  # noqa: A002
    valid_from: str | None = None,
    valid_to: str | None = None,
) -> str:
    """Unified relation management tool: action=declare_type|list_types|declare."""
    act = (action or "").strip().lower()
    if act == "declare_type":
        if not name:
            return _err("name is required for declare_type")
        return await _tool_memory_declare_relation_type(
            ctx,
            persona,
            name=name,
            inverse_of=inverse_of,
            transitive=transitive,
            functional=functional,
            symmetric=symmetric,
            domain_type=domain_type,
            range_type=range_type,
        )
    if act == "list_types":
        return await _tool_memory_list_relation_types(ctx, persona)
    if act == "declare":
        if not subject or not predicate or not object:
            return _err("subject, predicate and object are required for declare")
        return await _tool_memory_declare_relation(
            ctx,
            persona,
            subject=subject,
            predicate=predicate,
            object=object,
            valid_from=valid_from,
            valid_to=valid_to,
        )
    return _err("action must be one of: declare_type, list_types, declare")


async def _tool_memory_query_relations(
    ctx: AppContext,
    persona: str,
    entity: str | None = None,
    predicate: str | None = None,
    as_of: str | None = None,
    recorded_as_of: str | None = None,
    depth: int = 1,
) -> str:
    """時点指定つきで関係を検索する。"""
    result = ctx.relation_repo.query_relations(
        entity=entity, predicate=predicate, as_of=as_of, recorded_as_of=recorded_as_of, depth=depth
    )
    if isinstance(result, Success):
        return tool_ok({"persona": persona, **result.value})
    return _err(str(result.error))
