"""Avatar pack HTTP routes — manifest と画像ファイルの配信。

保存先は ``{data_root}/persona/{persona}/media/avatar/``。
M1 ではパック未設定（rig.json 無し）の 404 が正常系。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from starlette.responses import FileResponse, JSONResponse, Response

from nous.api.http.errors import api_error
from nous.api.http.routers.chat.chat_stream import _resolve_request
from nous.config.settings import get_settings
from nous.infrastructure.persona_layout import persona_media_dir

if TYPE_CHECKING:
    from starlette.requests import Request

_ALLOWED_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".webp": "image/webp",
}

_CACHE_HEADERS = {"Cache-Control": "private, no-cache"}


def _avatar_dir(persona: str) -> Path:
    return Path(persona_media_dir(get_settings().data_root, persona)) / "avatar"


async def get_avatar_manifest(request: Request) -> Response:
    """GET /api/chat/{persona}/avatar/manifest — rig.json とその版を返す。"""
    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")
    root = _avatar_dir(persona).resolve()
    rig_path = (root / "rig.json").resolve()
    if not rig_path.is_relative_to(root) or not rig_path.is_file():
        return api_error(404, "Avatar pack not found")
    raw = rig_path.read_bytes()
    try:
        rig = json.loads(raw)
    except ValueError:
        return api_error(500, "Invalid avatar rig")
    version = hashlib.sha256(raw).hexdigest()
    return JSONResponse({"rig": rig, "version": version}, headers=_CACHE_HEADERS)


async def serve_avatar_file(request: Request) -> Response:
    """GET /api/chat/{persona}/avatar/files/{path} — パック配下の画像を返す。"""
    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")

    rel = request.path_params.get("path", "")
    if not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        return api_error(400, "Invalid path")
    if any(not part or part == ".." or part.startswith(".") for part in rel.split("/")):
        return api_error(400, "Invalid path")

    mime = _ALLOWED_TYPES.get(PurePosixPath(rel).suffix.lower())
    if mime is None:
        return api_error(404, "File not found")

    root = _avatar_dir(persona).resolve()
    target = (root / rel).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        return api_error(404, "File not found")

    st = target.stat()
    etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
    headers = {**_CACHE_HEADERS, "ETag": etag}
    inm = request.headers.get("if-none-match")
    if inm and (inm.strip() == "*" or etag in [t.strip() for t in inm.split(",")]):
        return Response(status_code=304, headers=headers)
    return FileResponse(target, media_type=mime, headers=headers)
