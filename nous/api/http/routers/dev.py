"""開発ワーカーと承認キューの口（S6-4 / kanban #190）。

契約は ``plans/2026-12-01-s6-4-dev-worker-approval.md``。依存の向きを1つに保つため、
ルーターは **``approvals`` と ``dev_worker`` の2つにだけ**触る:

- 承認の帳簿（request / decide / merge）は ``ApprovalService`` が正本
- git を叩く作業（worktree・patch・検証・着地）は ``dev_worker`` が正本

``dev_worker`` は別担当が同時に書いているので **関数内 import**。モジュール読み込みで
引きずらない限り、未着地でもアプリは起動する（未着地の op は 503 で断る）。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from starlette.responses import JSONResponse

from nous.api.http.deps import _resolve_persona_from_request
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

    from nous.services.approvals import ApprovalService

logger = get_logger(__name__)

#: 横断で承認待ちを見る project の番兵（計画書 8章の決定）。
_ALL = "__all__"


def _service() -> ApprovalService:
    from nous.services.approvals import ApprovalService
    from nous.services.orchestrator import get_ledger

    return ApprovalService(get_ledger())


def _worker() -> Any:
    """``dev_worker`` を遅延で引く。未着地なら ImportError をそのまま上げる（呼び元で 503）。"""
    from nous.services import dev_worker

    return dev_worker


async def _body(request: Request) -> dict[str, Any] | None:
    try:
        payload = await request.json()
    except (json.JSONDecodeError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


async def dev_projects(request: Request) -> JSONResponse:
    """正本のリポジトリを並べ（GET）、1本作る（POST）。

    開発ワーカーは「既に git リポジトリである project」しか受け付けない。それを作る
    口が管理画面にも道具にも無かったので、最初の1歩で人間が詰まっていた。
    """
    body = await _body(request) if request.method == "POST" else None
    name = str((body or {}).get("project") or "").strip()
    try:
        worker = _worker()
    except ImportError:
        return JSONResponse({"detail": "dev worker unavailable"}, status_code=503)
    try:
        if name:
            return JSONResponse(worker.init_project(name), status_code=201)
        return JSONResponse({"projects": worker.list_projects()})
    except worker.GitFailed as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    except ValueError as exc:
        # project 名の検査（_project）は ValueError。GitFailed だけ捕まえると 500 になる。
        return JSONResponse({"detail": str(exc)}, status_code=400)
    except Exception as exc:
        logger.exception("dev_projects failed: %s", exc)
        return JSONResponse({"detail": "Internal server error"}, status_code=500)


def register_dev_routes(mcp) -> None:
    @mcp.custom_route("/api/dev/task", methods=["POST"])
    async def dev_task(request: Request) -> JSONResponse:
        """開発ワーカーに1件依頼する。202 ``{job_id, worktree, lease_resource}``。

        worker は lease で同時1（12.5.3）。握られていれば 409、project 不在や命令が空なら 400。
        """
        body = await _body(request)
        if body is None:
            return JSONResponse({"detail": "Invalid JSON"}, status_code=400)
        persona = str(body.get("persona") or "").strip() or _resolve_persona_from_request(request)
        project = str(body.get("project") or "").strip()
        instruction = str(body.get("instruction") or "").strip()
        if not project:
            return JSONResponse({"detail": "project is required"}, status_code=400)
        if not instruction:
            return JSONResponse({"detail": "instruction is required"}, status_code=400)

        try:
            worker = _worker()
        except ImportError:
            return JSONResponse({"detail": "dev worker unavailable"}, status_code=503)
        try:
            return JSONResponse(worker.start_task(persona, project, instruction), status_code=202)
        except worker.WorkerBusy:
            return JSONResponse({"detail": "worker busy"}, status_code=409)
        except ValueError as exc:
            # project 名の検査（_project）は ValueError。start_task はこれを投げる。
            return JSONResponse({"detail": str(exc)}, status_code=400)
        except worker.GitFailed as exc:
            return JSONResponse({"detail": str(exc)}, status_code=400)
        except Exception as exc:
            logger.exception("dev_task failed: %s", exc)
            return JSONResponse({"detail": "Internal server error"}, status_code=500)

    mcp.custom_route("/api/dev/projects", methods=["GET", "POST"])(dev_projects)

    @mcp.custom_route("/api/dev/approvals", methods=["GET"])
    async def dev_approvals(request: Request) -> JSONResponse:
        """承認待ちの一覧。既定は ``?project=`` の1本、``?project=__all__`` で横断。"""
        project = request.query_params.get("project") or ""
        try:
            rows = _service().pending(project or None, include_all=project == _ALL)
            return JSONResponse({"approvals": rows})
        except Exception as exc:
            logger.exception("dev_approvals failed: %s", exc)
            return JSONResponse({"detail": "Internal server error"}, status_code=500)

    @mcp.custom_route("/api/dev/approvals/{approval_id}/decide", methods=["POST"])
    async def dev_decide(request: Request) -> JSONResponse:
        """200 ``{approval_id, status}`` / 404 未知 / 409 決定済み / 410 期限切れ。"""
        from nous.services.approvals import AlreadyDecided, ApprovalNotFound, Expired

        approval_id = str(request.path_params.get("approval_id") or "")
        body = await _body(request)
        if body is None:
            return JSONResponse({"detail": "Invalid JSON"}, status_code=400)
        decision = str(body.get("decision") or "deny")
        reviewer = str(body.get("reviewer") or "").strip() or _resolve_persona_from_request(request)

        try:
            row = _service().decide(approval_id, decision, reviewer)
        except ApprovalNotFound:
            return JSONResponse({"detail": "approval not found"}, status_code=404)
        except AlreadyDecided:
            return JSONResponse({"detail": "already decided"}, status_code=409)
        except Expired:
            return JSONResponse({"detail": "expired"}, status_code=410)
        except ValueError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=400)
        except Exception as exc:
            logger.exception("dev_decide failed: %s", exc)
            return JSONResponse({"detail": "Internal server error"}, status_code=500)
        return JSONResponse({"approval_id": row["approval_id"], "status": row["status"]})

    @mcp.custom_route("/api/dev/approvals/{approval_id}/merge", methods=["POST"])
    async def dev_merge(request: Request) -> JSONResponse:
        """200 ``{merged: true, commit}``。

        ``diff_hash`` が承認時と違えば 409（完了条件の核心）。検証が落ちれば 422。
        着地の判断と git 操作は ``dev_worker.merge`` にあり、ここは順序だけを持つ。
        """
        from nous.services.approvals import ApprovalNotFound, HashMismatch, NotApproved

        approval_id = str(request.path_params.get("approval_id") or "")
        body = await _body(request)
        if body is None:
            return JSONResponse({"detail": "Invalid JSON"}, status_code=400)
        diff_hash = str(body.get("diff_hash") or "").strip()
        if not diff_hash:
            return JSONResponse({"detail": "diff_hash is required"}, status_code=400)

        service = _service()
        try:
            approval = service.claim_for_merge(approval_id, diff_hash)
        except ApprovalNotFound:
            return JSONResponse({"detail": "approval not found"}, status_code=404)
        except NotApproved:
            return JSONResponse({"detail": "not approved"}, status_code=409)
        except HashMismatch:
            return JSONResponse({"detail": "diff hash mismatch"}, status_code=409)

        try:
            worker = _worker()
        except ImportError:
            return JSONResponse({"detail": "dev worker unavailable"}, status_code=503)
        try:
            result = worker.merge(approval, diff_hash)
        except worker.VerificationFailed as exc:
            # 検証が落ちた行は承認済みのまま残す（人間が直して着地し直せる）。
            return JSONResponse({"detail": "verification failed", "reason": str(exc)[:500]}, status_code=422)
        except worker.GitFailed as exc:
            # D3: base が動いた / tree が承認時と違う。rebase せず人間に返す（409）。
            return JSONResponse({"detail": str(exc)[:500]}, status_code=409)
        except Exception as exc:
            logger.exception("dev_merge failed: %s", exc)
            return JSONResponse({"detail": "Internal server error"}, status_code=500)

        try:
            service.mark_merged(approval_id)
        except Exception as exc:
            # git は進んだが帳簿が付かない。順序を潰すと二重着地よりは記録漏れが軽い。
            logger.exception("dev_merge: mark_merged failed for %s: %s", approval_id, exc)
        return JSONResponse({"merged": True, "commit": result.get("commit")})
