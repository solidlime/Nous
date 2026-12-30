from __future__ import annotations

from typing import TYPE_CHECKING

from starlette.responses import JSONResponse, Response

from nous.api.http.errors import api_error
from nous.api.http.routers.chat.chat_stream import _resolve_request
from nous.config.settings import get_settings
from nous.domain.config.chat_config import ChatConfig, ChatConfigFileRepository
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.persona_layout import persona_uploads_dir

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)

# その場で描画してよい MIME（許可リスト）。SVG はスクリプトを運べるので含めない。
_INLINE_MIME = frozenset(
    {
        "image/jpeg",
        "image/png",
        "image/gif",
        "image/webp",
        "image/avif",
        "image/bmp",
        "audio/mpeg",
        "audio/wav",
        "video/mp4",
        "application/pdf",
    }
)


# ── pure logic layer (_do_*) ───────────────────────────────────────


async def _do_execute_chat_tool(persona: str, ctx, body: dict) -> dict:
    """Execute a builtin memory tool and return result dict."""
    from nous.application.chat.tools.builtin import execute_tool

    repo = ChatConfigFileRepository(get_settings().data_root)
    config = repo.get(persona)
    ctx.search_engine.set_persona(persona)

    tool_name = body.get("tool", "")
    tool_input = body.get("input", {})

    result = await execute_tool(ctx, config, tool_name, tool_input)
    if isinstance(result, dict) and "status" in result:
        return result
    return {
        "status": "ok" if result else "error",
        "key": result.get("memory_key", "") if isinstance(result, dict) else "",
        "message": str(result) if not isinstance(result, dict) else result.get("response", ""),
    }


async def _do_attachment_upload(persona: str, ctx, filename: str, file_bytes: bytes) -> dict:
    """Save uploaded file to host FS and return metadata dict."""
    import mimetypes
    import os
    from pathlib import Path

    settings = get_settings()
    uploads_dir = Path(persona_uploads_dir(settings.data_root, persona))
    uploads_dir.mkdir(parents=True, exist_ok=True)

    safe_name = os.path.basename(filename).replace("..", "").strip()
    if not safe_name:
        safe_name = "upload"

    dest = uploads_dir / safe_name
    counter = 0
    stem = dest.stem
    suffix = dest.suffix
    while dest.exists() or dest.is_symlink():
        counter += 1
        dest = uploads_dir / f"{stem}_{counter}{suffix}"
    safe_name = dest.name

    dest.write_bytes(file_bytes)

    mime_type, _ = mimetypes.guess_type(safe_name)
    mime_type = mime_type or "application/octet-stream"
    size = dest.stat().st_size

    return {
        "filename": safe_name,
        "url": f"/api/chat/{persona}/attachment/{safe_name}",
        # sandbox からは /root/uploads に見える（/mnt/nous/uploads への symlink）。
        "workspace_path": f"/root/uploads/{safe_name}",
        "mime_type": mime_type,
        "size": size,
    }


async def _do_attachment_serve(persona: str, ctx, filename: str) -> dict | None:
    """Resolve file path and mime type for an uploaded attachment. Returns None if not found."""
    import mimetypes
    from pathlib import Path

    settings = get_settings()
    file_path = Path(persona_uploads_dir(settings.data_root, persona)) / filename
    if not file_path.exists():
        return None

    mime_type, _ = mimetypes.guess_type(filename)
    mime_type = mime_type or "application/octet-stream"
    return {"file_path": str(file_path), "mime_type": mime_type}


# ── HTTP adapter layer ─────────────────────────────────────────────


async def attachment_upload(request: Request) -> JSONResponse:
    """POST /api/chat/{persona}/attachment/upload — upload file attachment."""
    from starlette.datastructures import UploadFile  # noqa: TC002

    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")

    form = await request.form()
    upload = form.get("file")
    if not isinstance(upload, UploadFile) or not upload:
        return api_error(400, "file field required")

    repo = ChatConfigFileRepository(get_settings().data_root)
    try:
        config = repo.get(persona)
    except Exception:
        config = ChatConfig(persona=persona)
    limit = config.max_attachment_bytes

    filename = upload.filename or "upload"
    file_bytes = await _read_limited(upload, limit)
    if file_bytes is None:
        return api_error(413, f"file too large (max {limit // (1024 * 1024)} MB)")
    return JSONResponse(await _do_attachment_upload(persona, ctx, filename, file_bytes))


async def _read_limited(upload, limit: int) -> bytes | None:
    """上限を超えたら None を返す。

    ``await upload.read()`` は全量を一度にヒープへ載せるので、数十 GB の
    1 リクエストでプロセスが落ちる（kanban #76）。インライン上限を先に見て、
    無い場合は 1MB ずつ読んで超過した時点で捨てる。
    """
    size = getattr(upload, "size", None)
    if size is not None and size > limit:
        return None
    buf = bytearray()
    while chunk := await upload.read(1024 * 1024):
        buf.extend(chunk)
        if len(buf) > limit:
            return None
    return bytes(buf)


async def attachment_serve(request: Request) -> Response:
    """GET /api/chat/{persona}/attachment/{filename} — serve uploaded file.

    エージェントも uploads に書ける（attach_file）ため、HTML 等を**そのまま描画させない**。
    表示するのは画像・音声・動画・PDF だけで、それ以外は attachment にする。
    """
    import os
    from urllib.parse import quote

    from starlette.responses import FileResponse

    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")

    filename = request.path_params.get("filename", "")
    safe_name = os.path.basename(filename).replace("..", "").strip()
    if not safe_name:
        return api_error(400, "Invalid filename")

    result = await _do_attachment_serve(persona, ctx, safe_name)
    if result is None:
        return api_error(404, "File not found")

    # nosniff は middleware（nous/api/http/middleware.py）が全レスポンスに付ける
    headers: dict[str, str] = {}
    if result["mime_type"] not in _INLINE_MIME:
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(safe_name)}"
    return FileResponse(result["file_path"], media_type=result["mime_type"], headers=headers)


async def execute_chat_tool(request: Request) -> JSONResponse:
    """POST /api/chat/{persona}/tool — execute a builtin memory tool."""
    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")

    try:
        body = await request.json()
    except (ValueError, TypeError):  # 不正 JSON・不正 UTF-8 も 400 で返す（#89）
        return api_error(400, "Invalid JSON body")
    if not isinstance(body, dict):
        # JSON として妥当でも object でなければ body.get が落ちる（#89 review）
        return api_error(400, "Invalid JSON body")
    tool_name = body.get("tool", "")
    if not tool_name:
        return api_error(400, "tool name required", status="error")

    try:
        result = await _do_execute_chat_tool(persona, ctx, body)
        return JSONResponse(result)
    except Exception:  # 最終防衛線
        logger.exception("execute_chat_tool: tool execution failed")
        return api_error(500, "Tool execution failed", status="error")
