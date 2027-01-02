from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.tools.base import Tool
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import MCPError

if TYPE_CHECKING:
    from starlette.requests import Request

from nous import __version__
from nous.api.http.routes import register_http_routes
from nous.api.mcp.middleware import PersonaMiddleware
from nous.api.mcp.tools import register_tools
from nous.application.use_cases import AppContextRegistry
from nous.config.settings import get_settings
from nous.infrastructure.logging.structured import get_logger, setup_logging

# Set HF_HOME early, before any module triggers huggingface_hub import
# This must happen before huggingface_hub.constants is evaluated
_data_root = os.environ.get("NOUS_DATA_ROOT", str(Path(__file__).resolve().parent.parent / "data"))
os.environ.setdefault("HF_HOME", str(Path(_data_root) / "cache" / "huggingface"))

# ── Monkey-patch Tool.run() to re-raise MCPError (preserves JSON-RPC error codes) ──
# MCPServer's Tool.run() wraps all exceptions in ToolError, but MCPError must
# propagate unwrapped so the low-level MCP server can convert it to a proper
# JSON-RPC error response (e.g. -32000 PERSONA_REQUIRED). Persona *resolution*
# failures are translated to the common tool envelope instead (audit C1), so
# `X-Persona: <unknown>` yields error.code=NOT_FOUND rather than ToolError's
# opaque "Error executing tool <name>" text (v4.0.1).
_original_tool_run = Tool.run

from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from nous.api.mcp._envelope import ToolErrorCode, tool_error  # noqa: E402
from nous.domain.shared.errors import PersonaNotFoundError, PersonaValidationError  # noqa: E402

_PERSONA_ERROR_CODES: dict[type[BaseException], ToolErrorCode] = {
    PersonaNotFoundError: ToolErrorCode.NOT_FOUND,
    PersonaValidationError: ToolErrorCode.VALIDATION_ERROR,
}


def _persona_error_envelope(exc: BaseException) -> str | None:
    """Return the C1 envelope for a persona resolution failure, else None.

    Tool.run() re-wraps what the tool body raised and chains the original with
    ``raise ... from exc`` (``__cause__``), so the *explicit* chain is walked —
    ``__context__`` is deliberately not followed: it can hold an already-handled
    persona error raised while a different failure was being reported.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        code = _PERSONA_ERROR_CODES.get(type(current))
        if code is not None:
            return tool_error(code, str(current))
        current = current.__cause__
    return None


async def _patched_tool_run(self, arguments, context=None, convert_result=False):
    try:
        # fastmcp Tool.run の context 引数は Optional を受ける（型は None を許さず宣言される）
        return await _original_tool_run(self, arguments, context, convert_result)  # pyright: ignore[reportArgumentType]
    except ToolError as e:
        cause = e.__cause__ or e.__context__
        if isinstance(cause, MCPError):
            raise cause from None
        envelope = _persona_error_envelope(e)
        if envelope is not None:
            # Persona resolution sits below every tool, so no tool body can wrap it.
            return self.fn_metadata.convert_result(envelope) if convert_result else envelope
        raise
    except MCPError:
        raise


# fastmcp の Tool.run をエラー変換パッチで置き換える（monkey patch: setattr で割当てる）
setattr(Tool, "run", _patched_tool_run)  # noqa: B010


def _install_mcp_allowlist() -> None:
    """SDK は完全一致と `:*` 接頭辞しか見ないため、CIDR/ワイルドカード対応の照合に差し替える."""
    from mcp.server.transport_security import TransportSecurityMiddleware

    from nous.config.mcp_allowlist import host_allowed, origin_allowed

    logger = logging.getLogger(__name__)

    def _validate_host(self, host: str | None) -> bool:
        if not host:
            return False
        if host_allowed(self.settings.allowed_hosts, host):
            return True
        logger.warning("Invalid Host header: %s", host)
        return False

    def _validate_origin(self, origin: str | None) -> bool:
        if not origin:
            return True
        if origin_allowed(self.settings.allowed_origins, origin):
            return True
        logger.warning("Invalid Origin header: %s", origin)
        return False

    setattr(TransportSecurityMiddleware, "_validate_host", _validate_host)  # noqa: B010
    setattr(TransportSecurityMiddleware, "_validate_origin", _validate_origin)  # noqa: B010


_install_mcp_allowlist()


def _parse_allowlist(value: object, default: list[str]) -> list[str]:
    """Coerce a WebUI override (comma-separated str), env string, or list into a host list."""
    if isinstance(value, list) and value:
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str) and value.strip():
        from nous.config.settings import _parse_str_list

        parsed = _parse_str_list(value)
        if parsed:
            return parsed
    return default


def _default_transport_security() -> TransportSecuritySettings:
    """Allowlist for the MCP SDK's DNS-rebinding protection.

    The SDK auto-enables protection with a localhost-only allowlist, which
    421-rejects intra-docker clients (mcp-hub → Host: nous:26262).
    Values come from Settings defaults, environment, or WebUI overrides
    (mcp_security.* — restart to apply). Protection itself stays ON.
    Entries accept exact matches, `host:*`, wildcards and CIDR (see mcp_allowlist).
    """
    from nous.config.runtime_config import RuntimeConfigManager
    from nous.config.settings import McpSecurityConfig

    defaults = McpSecurityConfig()
    cfg = RuntimeConfigManager()
    hosts, _ = cfg.get_effective_value("mcp_security", "allowed_hosts")
    origins, _ = cfg.get_effective_value("mcp_security", "allowed_origins")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_parse_allowlist(hosts, defaults.allowed_hosts),
        allowed_origins=_parse_allowlist(origins, defaults.allowed_origins),
    )


class MemoryFastMCP(MCPServer):
    """MCPServer subclass injecting PersonaMiddleware + SecurityHeaders + CORS."""

    def _add_cors_middleware(self, app):
        from starlette.middleware.cors import CORSMiddleware

        from nous.api.http.middleware import SecurityHeadersMiddleware

        settings = get_settings()
        cfg = settings.cors
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cfg.allowed_origins,
            allow_credentials=cfg.allow_credentials,
            allow_methods=cfg.allow_methods,
            allow_headers=cfg.allow_headers,
        )
        app.add_middleware(SecurityHeadersMiddleware)

    def streamable_http_app(self, **kwargs):
        kwargs.setdefault("json_response", True)
        kwargs.setdefault("stateless_http", True)
        if "transport_security" not in kwargs:
            kwargs["transport_security"] = _default_transport_security()
        app = super().streamable_http_app(**kwargs)
        app.add_middleware(PersonaMiddleware)
        self._add_cors_middleware(app)
        return app

    def sse_app(self, **kwargs):
        if "transport_security" not in kwargs:
            kwargs["transport_security"] = _default_transport_security()
        app = super().sse_app(**kwargs)
        app.add_middleware(PersonaMiddleware)
        self._add_cors_middleware(app)
        return app


def _mount_static_files(mcp: MemoryFastMCP) -> None:
    """Mount /static/ と /static-next/ を配信する（改訂21）。

    /static-next/ が本番の画面（S8 で `/` に切替済み）。旧 /static/ の実体は削除済みで、
    このマウントは URL を 404 のまま残すためだけに置いてある（撤去は別カード）。
    """
    import mimetypes

    from starlette.responses import FileResponse, Response

    roots = {
        "/static": Path(__file__).resolve().parent / "api" / "http" / "static",
        "/static-next": Path(__file__).resolve().parent / "api" / "http" / "static-next",
    }

    def _serve(prefix: str):
        static_dir = roots[prefix]

        async def serve_static(request: Request):  # noqa: F821
            filepath = request.path_params.get("filepath", "").lstrip("/")
            safe_path = Path(filepath).as_posix().lstrip("/")

            full_path = (static_dir / safe_path).resolve()
            if not full_path.is_relative_to(static_dir.resolve()):
                return Response("Not Found", status_code=404)
            if not full_path.is_file():
                return Response("Not Found", status_code=404)

            mime_type, _ = mimetypes.guess_type(str(full_path))
            if full_path.suffix == ".wasm":
                # 環境によって guess_type が None / 誤値を返すため明示する（WASM は正しい MIME 必須）。
                mime_type = "application/wasm"
            # サブモジュールは ?v= で版付けできない。更新がキャッシュで隠れないよう毎回確かめさせる。
            return FileResponse(
                str(full_path),
                media_type=mime_type or "application/octet-stream",
                headers={"Cache-Control": "no-cache"},
            )

        return serve_static

    for prefix in roots:
        mcp.custom_route(f"{prefix}/{{filepath:path}}", methods=["GET", "HEAD"])(_serve(prefix))


def create_app(*, start_workers: bool = False) -> MemoryFastMCP:
    """Create and configure the MCPServer application."""
    # get_settings()（シングルトン）を使う: RuntimeConfigManager の setattr が
    # AppContextRegistry 配下の全 ctx.settings に届く同一インスタンスを保証する
    # （oracle PLAN 審査 #1 — 従来は Settings() の別インスタンスを ctx に渡しており
    # ホットリロードが RCM 内部で完結して ctx に届いていなかった）。
    from nous.config.runtime_config import RuntimeConfigManager

    settings = get_settings()
    setup_logging(settings.log_level)
    logger = get_logger("main")

    # 起動時に overrides を Settings へ適用する（再起動後も非 hot 変更が効く保証 — 審査 #1）。
    RuntimeConfigManager().apply_overrides_to_settings()

    logger.info("Starting Nous v%s on %s:%s", __version__, settings.server.host, settings.server.port)

    # 公開運用の危険な組み合わせは起動時に 1 度だけ警告する（既定の dev 構成は許容）。
    from nous.config.security_diagnostics import diagnose_security

    for warning in diagnose_security(settings):
        logger.warning("security[%s]: %s %s", warning.code, warning.message, warning.hint)

    AppContextRegistry.configure(settings)

    # ディレクトリ構造を確保
    settings.ensure_directories()

    # Seed default skills if directory is empty (Docker volume mount may have hidden bundled skills)
    try:
        _default_skills = Path("/opt/nous/default-skills")
        _skills_path = Path(settings.skills_dir)
        if _default_skills.exists() and _default_skills.is_dir():
            _has_skills = (
                any(
                    (_skills_path / d / "SKILL.md").exists()
                    for d in os.listdir(str(_skills_path))
                    if (_skills_path / d).is_dir()
                )
                if _skills_path.exists()
                else False
            )
            if not _has_skills:
                import shutil

                for item in _default_skills.iterdir():
                    dest = _skills_path / item.name
                    if item.is_dir() and not dest.exists():
                        shutil.copytree(str(item), str(dest))
                    elif item.is_file() and not dest.exists():
                        shutil.copy2(str(item), str(dest))
                logger.info("Seeded default skills from %s", str(_default_skills))
    except Exception:
        logger.debug("Skill seeding skipped", exc_info=True)

    # Seed default Pi extensions (Docker volume mount may hide bundled extensions)
    try:
        _default_pi_ext = Path("/opt/nous/default-pi-extensions")
        if _default_pi_ext.exists() and _default_pi_ext.is_dir():
            import shutil

            _pi_ext_path = Path(os.environ.get("NOUS_PI_AGENT_DIR", "/data/pi/agent")) / "extensions"
            _pi_ext_path.mkdir(parents=True, exist_ok=True)
            for item in _default_pi_ext.iterdir():
                if item.name == "_selfcheck.mjs":
                    continue
                dest = _pi_ext_path / item.name
                if item.is_dir() and not dest.exists():
                    shutil.copytree(str(item), str(dest))
                elif item.is_file() and not dest.exists():
                    shutil.copy2(str(item), str(dest))
            logger.info("Seeded default Pi extensions from %s", str(_default_pi_ext))
    except Exception:
        logger.debug("Pi extension seeding skipped", exc_info=True)

    # HF_HOME is already set at module level — no need to set again

    # version=__version__ so MCP clients see which build they are talking to in
    # the initialize handshake (the SDK default is an empty string).
    mcp = MemoryFastMCP("Nous", version=__version__)

    # Auto-import on startup
    if settings.import_dir:
        try:
            from nous.application.memory.auto_import import run_auto_import

            results = run_auto_import(settings)
            if results:
                for persona, counts in results.items():
                    logger.info("Auto-imported persona '%s': %s", persona, counts)
        except Exception:
            logger.exception("Auto-import failed")

    register_tools(mcp)
    register_http_routes(mcp)

    # Mount static files for dashboard CSS/JS
    _mount_static_files(mcp)

    # Health check endpoint (docker-compose healthcheck)
    @mcp.custom_route("/health", methods=["GET", "HEAD"])
    async def health(request: Request):  # noqa: F811
        import json as _json

        from starlette.responses import Response

        status: dict[str, Any] = {"status": "healthy", "services": {}}

        # Check Qdrant (blocking client call off the event loop)
        try:

            def _check_qdrant() -> None:
                from qdrant_client import QdrantClient

                client = QdrantClient(url=settings.qdrant.url, api_key=settings.qdrant.api_key)
                try:
                    client.get_collections()
                finally:
                    client.close()

            await asyncio.to_thread(_check_qdrant)
            status["services"]["qdrant"] = "ok"
        except Exception as e:
            status["services"]["qdrant"] = f"error: {e}"
            status["status"] = "degraded"

        return Response(
            _json.dumps(status, ensure_ascii=False),
            media_type="application/json",
            status_code=200 if status["status"] == "healthy" else 503,
        )

    if start_workers:
        # Start background workers (references kept for graceful shutdown in main())
        from nous.application.workers.wiki_worker import WikiWorker

        # ドリーミング（wiki 編纂）。既定無効: NOUS_WIKI__ENABLED=true で有効化。
        # start() 自体は enabled を見ない（compose で env を渡し忘れると「started」だけ出て
        # 毎回無言で早期 return する状態になる）ので、ここで警告する。
        wiki_worker = WikiWorker(settings)
        if not settings.wiki.enabled:
            logger.warning("WikiWorker is disabled (NOUS_WIKI__ENABLED is not true): wiki will not be compiled")
        wiki_worker.start()
        _workers.append(wiki_worker)

        # Hot-reload callbacks for embedding/reranker/qdrant (idempotent).
        from nous.config.runtime_config import register_model_reload_callbacks

        register_model_reload_callbacks(RuntimeConfigManager())

    return mcp


# Module-level registry of background workers created by create_app(start_workers=True).
# main() drains these on shutdown (stop → join → close_all_async).
_workers: list = []


async def _shutdown_async() -> None:
    """Graceful shutdown on the current running loop: stop workers → drain → close async resources.

    Order matters (#081): workers must be fully stopped before closing
    Qdrant/SQLite connections they may still be using.
    Each step is exception-isolated so one failure cannot skip the rest.
    """
    from nous.application.use_cases import AppContextRegistry
    from nous.domain.memory.service import drain_background_tasks
    from nous.infrastructure.logging.structured import get_logger

    logger = get_logger("main")

    try:
        for worker in _workers:
            try:
                worker.stop(timeout=5)
            except Exception:
                logger.exception("Shutdown: worker stop failed")
    finally:
        _workers.clear()

    try:
        await drain_background_tasks(timeout=10.0)
    except Exception:
        logger.exception("Shutdown: background task drain failed")

    try:
        await AppContextRegistry.close_all_async()
    except Exception:
        logger.exception("Shutdown: close_all_async failed")


def _shutdown() -> None:
    """Synchronous backward-compatible shutdown entry point."""
    asyncio.run(_shutdown_async())


def main() -> None:
    """Run the Nous server."""
    import uvicorn

    settings = get_settings()

    async def _serve() -> None:
        mcp = create_app(start_workers=True)
        app = mcp.streamable_http_app(json_response=True, stateless_http=True)
        server = uvicorn.Server(uvicorn.Config(app, host=settings.server.host, port=settings.server.port))
        try:
            await server.serve()
        finally:
            await _shutdown_async()

    asyncio.run(_serve())


if __name__ == "__main__":
    main()
