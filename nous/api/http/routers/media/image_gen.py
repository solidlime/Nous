from __future__ import annotations

import json
from typing import TYPE_CHECKING

from starlette.responses import JSONResponse

from nous.api.http.deps import _resolve_persona_from_request, _safe_get_context
from nous.api.http.errors import api_error
from nous.infrastructure.image_gen.health import ImageGenHealthChecker
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)


def register_image_gen_routes(mcp) -> None:

    @mcp.custom_route("/api/image-gen/health", methods=["GET"])
    async def check_image_gen_health(request: Request) -> JSONResponse:
        """ComfyUI 接続確認 (GET /api/image-gen/health?url=http://...)"""
        url = request.query_params.get("url", "")
        if not url:
            return api_error(400, "url query parameter required", healthy=False)

        checker = ImageGenHealthChecker(url)
        healthy = await checker.check()
        return JSONResponse(
            {
                "healthy": healthy,
                "url": url,
                "message": "ComfyUI is reachable" if healthy else "ComfyUI is unreachable",
            }
        )

    @mcp.custom_route("/api/chat/{persona}/image-gen/test", methods=["POST"])
    async def test_image_gen(request: Request) -> JSONResponse:
        """画像生成テストエンドポイント (POST /api/chat/{persona}/image-gen/test)"""
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if not ctx:
            return api_error(404, "Persona not found")

        try:
            body = await request.json()
        except (json.JSONDecodeError, TypeError):
            return api_error(400, "Invalid JSON body")

        from nous.config.settings import get_settings
        from nous.domain.config.chat_config import ChatConfigFileRepository
        from nous.infrastructure.image_gen.comfyui import ComfyUIProvider

        repo = ChatConfigFileRepository(get_settings().data_root)
        config = repo.get(persona)

        if not config or not getattr(config, "image_gen_enabled", False):
            return api_error(400, "Image generation is disabled")

        prompt = body.get("prompt", "").strip()
        comfyui_url = getattr(config, "image_gen_comfyui_url", "") or body.get("comfyui_url", "http://localhost:8188")

        provider = ComfyUIProvider(
            api_url=comfyui_url,
            width=body.get("width", getattr(config, "image_gen_comfyui_width", 1024)),
            height=body.get("height", getattr(config, "image_gen_comfyui_height", 1024)),
            workflow_template=getattr(config, "image_gen_comfyui_workflow_template", ""),
            workflow_source=getattr(config, "image_gen_comfyui_workflow_source", "local"),
            workflow_name=getattr(config, "image_gen_comfyui_workflow_name", ""),
            timeout_seconds=getattr(config, "image_gen_comfyui_timeout_seconds", 180),
        )

        try:
            generated = await provider.generate(
                prompt=prompt,
                size=f"{body.get('width', 1024)}x{body.get('height', 1024)}",
                quality="standard",
                n=1,
                negative_prompt=body.get("negative_prompt") or getattr(config, "image_gen_negative_prompt", "") or "",
            )
        except Exception:
            return api_error(500, "Image generation failed")

        if not generated:
            return api_error(500, "No images generated")

        return JSONResponse(
            {
                "ok": True,
                "images": [
                    {
                        "base64": generated[0].base64,
                        "revised_prompt": generated[0].revised_prompt,
                        "size": generated[0].size,
                        "node_id": generated[0].node_id,
                        "node_title": generated[0].node_title,
                    }
                ],
            }
        )
