"""カンバン HTTP 口（#251、``plans/2026-12-06-nous-kanban.md``）。

開発タブのカンバン枠が読む口。ボードは全ペルソナ共通の1ファイル（サービス層の決定1）。
認証は ``PersonaMiddleware`` が ``/api/*`` を横断して見るのでここでは何もしない。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from starlette.responses import JSONResponse

from nous.api.http.errors import api_error
from nous.infrastructure.logging.structured import get_logger
from nous.services.kanban import get_board, normalize_project

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)


async def _payload(request: Request) -> dict[str, Any] | None:
    """JSON オブジェクト以外は None（呼び元が 400 にする）。"""
    try:
        body = await request.json()
    except (json.JSONDecodeError, TypeError):
        return None
    return body if isinstance(body, dict) else None


def _project(request: Request) -> str:
    return normalize_project(str(request.path_params["project"]))


def _card_id(request: Request) -> int:
    return int(request.path_params["card_id"])


def register_kanban_routes(mcp) -> None:
    @mcp.custom_route("/api/kanban", methods=["GET"])
    async def kanban_projects(request: Request) -> JSONResponse:
        """ボードのキー一覧。開発タブの project select が読む（ボード自体は ``{project}`` 側）。"""
        try:
            return JSONResponse({"projects": get_board().projects()})
        except Exception as exc:
            logger.exception("kanban_projects failed: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/kanban/{project}", methods=["GET"])
    async def kanban_board(request: Request) -> JSONResponse:
        """3列ぶんのボード。空の列もキーとして返す。"""
        try:
            project = _project(request)
            return JSONResponse({"project": project, "columns": get_board().list(project)})
        except ValueError as exc:
            return api_error(400, str(exc))
        except Exception as exc:
            logger.exception("kanban_board failed: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/kanban/{project}/cards", methods=["POST"])
    async def kanban_add(request: Request) -> JSONResponse:
        try:
            project = _project(request)
        except ValueError as exc:
            return api_error(400, str(exc))
        payload = await _payload(request)
        if payload is None:
            return api_error(400, "Invalid JSON body")
        try:
            card = get_board().add(
                project,
                str(payload.get("body") or ""),
                col=str(payload.get("col") or "todo"),
                priority=int(payload.get("priority") or 0),
                labels=str(payload.get("labels") or ""),
            )
            return JSONResponse({"card": card}, status_code=201)
        except ValueError as exc:
            return api_error(400, str(exc))
        except Exception as exc:
            logger.exception("kanban_add failed: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/kanban/{project}/cards/{card_id}", methods=["PUT"])
    async def kanban_update(request: Request) -> JSONResponse:
        """部分更新。``col`` を渡せば移動（サービス層では同じ関数）。"""
        try:
            project = _project(request)
            card_id = _card_id(request)
        except (ValueError, KeyError) as exc:
            return api_error(400, f"card_id が不正: {exc}")
        payload = await _payload(request)
        if payload is None:
            return api_error(400, "Invalid JSON body")
        fields: dict[str, Any] = {}
        try:
            if "body" in payload:
                fields["body"] = str(payload["body"])
            if "col" in payload:
                fields["col"] = str(payload["col"])
            if "priority" in payload:
                fields["priority"] = int(payload["priority"])
            if "labels" in payload:
                fields["labels"] = str(payload["labels"])
            return JSONResponse({"card": get_board().update(project, card_id, **fields)})
        except KeyError as exc:
            return api_error(404, f"card not found: {exc}")
        except ValueError as exc:
            return api_error(400, str(exc))
        except Exception as exc:
            logger.exception("kanban_update failed: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/kanban/{project}/cards/{card_id}", methods=["DELETE"])
    async def kanban_remove(request: Request) -> JSONResponse:
        try:
            project = _project(request)
            card_id = _card_id(request)
        except (ValueError, KeyError) as exc:
            return api_error(400, f"card_id が不正: {exc}")
        try:
            if not get_board().remove(project, card_id):
                return api_error(404, f"card not found: {card_id}")
            return JSONResponse({"removed": True})
        except ValueError as exc:
            return api_error(400, str(exc))
        except Exception as exc:
            logger.exception("kanban_remove failed: %s", exc)
            return api_error(500, "Internal server error")
