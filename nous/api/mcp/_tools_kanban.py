"""カンバン（#251、``plans/2026-12-06-nous-kanban.md``）のモデル向けツール。

MCP 面と builtin 面が共用する。保存は ``nous.services.kanban`` の1ボードだけで、
``project`` 文字列がボードのキー。列は todo / doing / done の3つ固定。
``kanban_move`` は ``kanban_update`` と同じ ``update(col=...)`` を呼ぶ（計画書 決定6）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from nous.api.mcp._envelope import ToolErrorCode, tool_error, tool_ok

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext
    from nous.services.kanban import KanbanBoard


def _service() -> KanbanBoard:
    from nous.services.kanban import get_board

    return get_board()


async def _tool_kanban_list(ctx: AppContext, persona: str, project: str) -> str:
    """ボードの全カードを列ごとに返す（todo / doing / done の3列。空の列もキーとして必ず含む）。
    project: ボードのキー（[a-z0-9._-]+。foo_bar と foo-bar は別ボード）。
    """
    try:
        columns = _service().list(project)
    except ValueError as exc:
        return tool_error(ToolErrorCode.VALIDATION_ERROR, str(exc))
    return tool_ok({"columns": columns})


async def _tool_kanban_add(
    ctx: AppContext,
    persona: str,
    project: str,
    body: str,
    col: str = "todo",
    priority: int = 0,
    labels: str = "",
) -> str:
    """カードを1枚足す。
    project: ボードのキー。body: カード本文（空は拒否）。col: todo / doing / done の3つだけ。
    priority: 大きいほど上に出る（既定 0）。labels: カンマ区切りの自由文字列。
    """
    try:
        card = _service().add(project, body, col=col, priority=priority, labels=labels)
    except ValueError as exc:
        return tool_error(ToolErrorCode.VALIDATION_ERROR, str(exc))
    return tool_ok({"card": card})


async def _tool_kanban_update(
    ctx: AppContext,
    persona: str,
    project: str,
    card_id: int,
    body: str | None = None,
    priority: int | None = None,
    labels: str | None = None,
) -> str:
    """カードを部分更新する（渡した項目だけ変わる）。列の移動は kanban_move を使う。
    project: ボードのキー。card_id: カードの id。body: 新しい本文（空は拒否）。
    priority: 大きいほど上。labels: カンマ区切りの自由文字列。無い id は NOT_FOUND。
    """
    try:
        card = _service().update(project, card_id, body=body, priority=priority, labels=labels)
    except KeyError:
        return tool_error(ToolErrorCode.NOT_FOUND, f"カードが無い: {card_id}")
    except ValueError as exc:
        return tool_error(ToolErrorCode.VALIDATION_ERROR, str(exc))
    return tool_ok({"card": card})


async def _tool_kanban_move(ctx: AppContext, persona: str, project: str, card_id: int, col: str) -> str:
    """カードを別の列へ移す（実体は update(col=...) で、kanban_update と同じ関数）。
    project: ボードのキー。card_id: カードの id。col: todo / doing / done の3つだけ。
    無い id は NOT_FOUND、語彙外の col は VALIDATION_ERROR。
    """
    try:
        card = _service().update(project, card_id, col=col)
    except KeyError:
        return tool_error(ToolErrorCode.NOT_FOUND, f"カードが無い: {card_id}")
    except ValueError as exc:
        return tool_error(ToolErrorCode.VALIDATION_ERROR, str(exc))
    return tool_ok({"card": card})


async def _tool_kanban_remove(ctx: AppContext, persona: str, project: str, card_id: int) -> str:
    """カードを1枚消す（取り消せない）。
    project: ボードのキー。card_id: カードの id。無い id は NOT_FOUND。
    """
    try:
        removed = _service().remove(project, card_id)
    except ValueError as exc:
        return tool_error(ToolErrorCode.VALIDATION_ERROR, str(exc))
    if not removed:
        return tool_error(ToolErrorCode.NOT_FOUND, f"カードが無い: {card_id}")
    return tool_ok({"removed": True})


__all__ = [
    "_tool_kanban_add",
    "_tool_kanban_list",
    "_tool_kanban_move",
    "_tool_kanban_remove",
    "_tool_kanban_update",
]
