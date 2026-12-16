from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from nous.api.http.deps import _resolve_persona_from_request, _safe_get_context, _valid_persona_name
from nous.api.http.errors import api_error, api_result
from nous.application.chat.service import get_turn_hub
from nous.application.use_cases import AppContextRegistry
from nous.config.settings import get_settings
from nous.domain.config.agent_yaml import create_agent_yaml
from nous.domain.shared.errors import PersonaBusyError
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.responses import JSONResponse

logger = get_logger(__name__)

#: ペルソナ削除で閉じたジョブに残す理由（台帳を読んだ人が経緯を追えるように）。
PERSONA_DELETED_REF = "cancelled:persona-deleted"


def _purge_persona_backlog(persona: str) -> None:
    """削除したペルソナ宛ての台帳ジョブと未処理の inbox 行を閉じる（best-effort）。

    残すと ``_drain_inbox`` が毎巡回で inbox ジョブを積み直し、宛先の無いジョブが
    failed に落ちるまで台帳と inbox を汚し続ける（kanban #292 の残骸）。
    """
    from nous.services.inbox import InboxService
    from nous.services.orchestrator import JOB_DONE, JOB_PENDING, JOB_RUNNING, get_ledger

    ledger = get_ledger()
    for job in ledger.jobs(owner_id=persona):
        if job["status"] in (JOB_PENDING, JOB_RUNNING):
            ledger.finish_job(job["job_id"], JOB_DONE, result_ref=PERSONA_DELETED_REF)
    service = InboxService(ledger)
    # pending_wakeups は宛先で絞れない。当該宛先の行が尽きるまで（500 件ずつ）拾い直す。
    while True:
        rows = [r for r in service.pending_wakeups(limit=500) if r["recipient_id"] == persona]
        if not sum(service.fail_now(str(row["message_id"])) for row in rows):
            break


async def _do_create_persona(persona_name: str) -> dict:
    """Create a new persona. Returns status dict or error dict (with ``status_code``)."""
    settings = get_settings()
    persona_dir = Path(settings.persona_dir) / persona_name
    try:
        # 作成区間: 同名の create/delete と相互排他。後始末の rmtree が他人のディレクトリを消さない
        with AppContextRegistry.creating(persona_name):
            if persona_dir.exists():
                return {"error": f"Persona '{persona_name}' already exists", "status_code": 409}
            # AppContextRegistry.get は既存ペルソナディレクトリを要求するため先に作成する
            try:
                persona_dir.mkdir(parents=True)
            except FileExistsError:
                return {"error": f"Persona '{persona_name}' already exists", "status_code": 409}
            try:
                AppContextRegistry.get(persona_name, for_creation=True)
            except Exception:
                # AppContext 構築失敗。作りかけのディレクトリを残さない
                logger.warning("create_persona init failed: %s", persona_name, exc_info=True)
                try:
                    shutil.rmtree(persona_dir)
                except OSError:
                    # 残すと persona_health の一覧にゴーストとして出続ける
                    logger.warning("failed to clean up %s", persona_dir, exc_info=True)
                return {
                    "error": f"Persona '{persona_name}' initialization failed",
                    "status_code": 500,
                }
            # agent.yaml は初回作成時だけ置く（既存なら触らない）。失敗しても生成自体は成功扱い。
            try:
                create_agent_yaml(settings.data_root, persona_name)
            except OSError:
                logger.warning("create_persona: agent.yaml seed failed for %s", persona_name, exc_info=True)
    except PersonaBusyError as err:
        return {"error": str(err), "status_code": 409}
    return {
        "status": "ok",
        "persona": persona_name,
        "message": f"Persona '{persona_name}' created",
        "status_code": 201,
    }


async def create_persona(request: Request) -> JSONResponse:
    """POST /api/personas — create a new persona."""
    try:
        body = await request.json()
    except (json.JSONDecodeError, TypeError):
        logger.exception("create_persona: invalid JSON body")
        return api_error(400, "Invalid JSON body")
    persona_name = (body.get("name") or "").strip()
    if not persona_name:
        return api_error(400, "Field 'name' is required")
    if not _valid_persona_name(persona_name):
        return api_error(400, "ペルソナ名には英数字・ハイフン・アンダースコアのみ使用できます")
    result = await _do_create_persona(persona_name)
    return api_result(result)


async def _do_delete_persona(persona: str) -> dict:
    """Delete a persona by name. Returns status dict or error dict."""
    settings = get_settings()
    persona_dir = (Path(settings.persona_dir) / persona).resolve()
    root = Path(settings.persona_dir).resolve()
    # ponytail: strict-subdir check; is_relative_to alone would admit persona_dir == root
    if persona_dir == root or not persona_dir.is_relative_to(root):
        return {"error": "Invalid persona name", "status_code": 400}
    if not persona_dir.exists():
        return {"error": f"Persona '{persona}' not found", "status_code": 404}
    # 進行中ターンのスレッドは自前の SQLite 接続を持つ。rmtree を跨ぐと消えた inode に
    # 書き続けるので、ターンが終わるまで削除しない（終了後の新規ターンとの狭い窓は残る）。
    if get_turn_hub().is_running(persona):
        return {"error": f"Persona '{persona}' はターン実行中（終了してから削除する）", "status_code": 409}
    try:
        # 削除区間: rmtree が終わるまで get() に再構築させない（区間への進入自体が原子的）
        with AppContextRegistry.deleting(persona):
            shutil.rmtree(persona_dir)
        # 後片付けの失敗で「削除できた」を覆さない（ディレクトリはもう無い）。
        try:
            _purge_persona_backlog(persona)
        except Exception:
            logger.warning("delete_persona: backlog cleanup failed for %s", persona, exc_info=True)
        return {"status": "ok", "deleted": persona, "status_code": 200}
    except PersonaBusyError as err:
        return {"error": str(err), "status_code": 409}
    except FileNotFoundError:
        # 先行の削除が完走した（DELETE は冪等）
        return {"error": f"Persona '{persona}' not found", "status_code": 404}
    # 最終防衛線: 予期せぬ削除エラー
    except Exception:
        logger.exception("delete_persona failure")
        return {"error": "Internal server error", "status_code": 500}


async def delete_persona(request: Request) -> JSONResponse:
    """DELETE /api/personas/{persona} — delete a persona."""
    persona = _resolve_persona_from_request(request)
    result = await _do_delete_persona(persona)
    return api_result(result)


async def _do_update_persona_profile(persona: str, ctx, body: dict) -> dict:
    """Update persona profile fields. Returns status dict or error dict."""
    updated = []
    if "user_info" in body and isinstance(body["user_info"], dict):
        result = ctx.persona_service.update_user_info(persona, body["user_info"])
        if result.is_ok:
            updated.append("user_info")
    if "persona_info" in body and isinstance(body["persona_info"], dict):
        result = ctx.persona_service.update_persona_info(persona, body["persona_info"])
        if result.is_ok:
            updated.append("persona_info")
    if "relationship_status" in body:
        result = ctx.persona_service.update_relationship(persona, body["relationship_status"])
        if result.is_ok:
            updated.append("relationship_status")
    if not updated:
        return {"error": "No valid fields to update"}
    return {"status": "ok", "updated": updated}


async def update_persona_profile(request: Request) -> JSONResponse:
    """PUT /api/personas/{persona}/profile — update persona profile."""
    persona = _resolve_persona_from_request(request)
    ctx = _safe_get_context(persona)
    if ctx is None:
        return api_error(404, f"Persona '{persona}' not found")
    try:
        body = await request.json()
    except (json.JSONDecodeError, TypeError):
        logger.exception("update_persona_profile: invalid JSON body")
        return api_error(400, "Invalid JSON body")
    try:
        result = await _do_update_persona_profile(persona, ctx, body)
        return api_result(result, default_status=400)
    # 最終防衛線
    except Exception as exc:
        logger.exception("Unexpected error: %s", exc)
        return api_error(500, "Internal server error")
