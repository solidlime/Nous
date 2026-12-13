"""GET/PUT /api/agents/{persona}/settings — agent.yaml（エージェント定義）の編集 API。

読みは load_agent_yaml（壊れた YAML は既定値に落ちる）、書きは生 dict を保ったまま
既知キーだけ差し替える。YAML に無いキー（config.json 側の値）を API の保存で消さない。
"""

from __future__ import annotations

import hashlib
import json
import shutil
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml
from pydantic import ConfigDict, ValidationError
from starlette.responses import JSONResponse

from nous.api.http.deps import _PERSONA_PATTERN, _resolve_persona_from_request
from nous.api.http.errors import api_error
from nous.config.settings import get_settings
from nous.domain.config.agent_yaml import (
    AgentDefinition,
    agent_yaml_path,
    load_agent_yaml,
    save_agent_yaml,
)
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)

# PUT body で上書きを許すキー（id はパスから決める。未知キーは body にあっても無視する）
_EDITABLE_KEYS = ("name", "role", "face", "system_prompt", "model", "enabled_skills", "disabled_tools")


# 顔の許容値は画面が実際に読む画像 = assets/char-*.webp のステム（一覧を二重管理しない）。
_ASSETS_DIR = Path(__file__).resolve().parents[2] / "static-next" / "assets"
_MAX_FACE_BYTES = 5 * 1024 * 1024
_FACE_EDGE = 512


def _allowed_faces() -> set[str]:
    """assets の char-*.webp のステム。画像を読めない配布形態では空＝検証しない（後方互換）。"""
    try:
        return {p.stem.removeprefix("char-") for p in _ASSETS_DIR.glob("char-*.webp")}
    except OSError:
        logger.warning("face validation skipped: cannot list %s", _ASSETS_DIR)
        return set()


class _PreservingDefinition(AgentDefinition):
    """未知キーを落とさない検証用。save_agent_yaml は model_dump(exclude_unset=True) を書くので、
    extra を allow にすれば生 YAML の未知キーもそのまま保存される。"""

    model_config = ConfigDict(extra="allow")


def _persona_exists(persona: str) -> bool:
    """GET /api/personas の一覧と同じ判定（memory.sqlite を持つディレクトリだけが「居る」）。"""
    return (Path(get_settings().persona_dir) / persona / "db" / "memory.sqlite").exists()


def _settings_of(persona: str) -> dict[str, Any]:
    definition = load_agent_yaml(get_settings().data_root, persona) or AgentDefinition(id=persona)
    return definition.model_dump()


def _load_raw(path: Path) -> dict[str, Any]:
    """書き込み用の生 dict。壊れていても上書きを止めない（保存時に検証する）。"""
    if not path.exists():
        return {}
    try:
        data: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        logger.warning("Corrupted agent.yaml at %s, rewriting from body", path)
        return {}
    return data if isinstance(data, dict) else {}


def _write_settings(persona: str, changes: dict[str, Any]) -> JSONResponse | None:
    """既知キーだけ差し替えて agent.yaml に書く。検証に落ちたら 400 の応答を返す。"""
    path = agent_yaml_path(get_settings().data_root, persona)
    raw = _load_raw(path)
    for key in _EDITABLE_KEYS:
        if key in changes:
            raw[key] = changes[key]
    raw["id"] = persona
    try:
        definition = _PreservingDefinition(**raw)
    except ValidationError as exc:
        return api_error(400, exc)
    if path.exists():
        shutil.copyfile(path, path.with_name(path.name + ".bak"))  # 破壊的書き込みの保険（1世代）
    save_agent_yaml(get_settings().data_root, definition)
    return None


def _to_webp(raw: bytes) -> bytes:
    """画像を検証して WebP（最長辺 512px・透過維持）に変換する。開けなければ ValueError。"""
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(BytesIO(raw)) as img:
            img.load()
            alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
            converted = img.convert("RGBA" if alpha else "RGB")
            converted.thumbnail((_FACE_EDGE, _FACE_EDGE))
            out = BytesIO()
            converted.save(out, format="WEBP", quality=90)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError(str(exc)) from exc
    return out.getvalue()


async def get_agent_settings(request: Request) -> JSONResponse:
    """GET /api/agents/{persona}/settings — YAML 不在なら既定値（画面は常に編集できる）。"""
    persona = _resolve_persona_from_request(request)
    if not _persona_exists(persona):
        return api_error(404, f"Persona '{persona}' not found")
    return JSONResponse(_settings_of(persona))


async def put_agent_settings(request: Request) -> JSONResponse:
    """PUT /api/agents/{persona}/settings — 渡された既知キーだけ上書きし、未知キーは保つ。"""
    persona = _resolve_persona_from_request(request)
    try:
        body = await request.json()
    except (json.JSONDecodeError, TypeError):
        logger.exception("put_agent_settings: invalid JSON body")
        return api_error(400, "Invalid JSON body")
    if not isinstance(body, dict):
        return api_error(400, "Body must be a JSON object")
    if not _persona_exists(persona):
        return api_error(404, f"Persona '{persona}' not found")

    face = body.get("face")
    if isinstance(face, str) and face:
        allowed = _allowed_faces()
        if allowed and face not in allowed:
            return api_error(400, f"Unknown face '{face}'")

    failed = _write_settings(persona, body)
    if failed is not None:
        return failed
    return JSONResponse({"saved": True, "settings": _settings_of(persona)})


async def upload_face(request: Request) -> JSONResponse:
    """POST /api/agents/{persona}/face-upload — 画像を WebP にして顔として設定する。"""
    from starlette.datastructures import UploadFile  # noqa: TC002

    persona = _resolve_persona_from_request(request)
    # ファイル名に persona を混ぜるので、既存の流儀（_PERSONA_PATTERN）で綴りを縛る。
    if not _PERSONA_PATTERN.match(persona or "") or not _persona_exists(persona):
        return api_error(404, f"Persona '{persona}' not found")
    form = await request.form()
    upload = form.get("file")
    if not isinstance(upload, UploadFile):
        return api_error(400, "file field required")
    raw = await upload.read()
    if not raw:
        return api_error(400, "file is empty")
    if len(raw) > _MAX_FACE_BYTES:
        return api_error(413, "file too large (max 5MB)")
    try:
        webp = _to_webp(raw)
    except ImportError:
        logger.exception("upload_face: Pillow is not installed")
        return api_error(500, "Image conversion unavailable (Pillow is not installed)")
    except ValueError:
        return api_error(415, "Unsupported image (png/jpeg/webp only)")

    stem = f"up-{persona}-{hashlib.sha256(webp).hexdigest()[:8]}"
    # shortcut: アップロード画像はイメージ内の assets に置くので再デプロイで消える。
    path = _ASSETS_DIR / f"char-{stem}.webp"
    try:
        _ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        path.write_bytes(webp)
    except OSError as exc:
        logger.exception("upload_face: cannot write %s", path)
        return api_error(500, f"Failed to save image: {exc.strerror or exc}")

    failed = _write_settings(persona, {"face": stem})
    if failed is not None:
        return failed
    return JSONResponse({"face": stem, "settings": _settings_of(persona)})


def register_agent_settings_routes(mcp) -> None:
    mcp.custom_route("/api/agents/{persona}/settings", methods=["GET"])(get_agent_settings)
    mcp.custom_route("/api/agents/{persona}/settings", methods=["PUT"])(put_agent_settings)
    mcp.custom_route("/api/agents/{persona}/face-upload", methods=["POST"])(upload_face)
