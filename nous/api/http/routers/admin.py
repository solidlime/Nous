from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError
from starlette.responses import JSONResponse

from nous.api.http.errors import api_error
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)

#: Minimum length for a non-empty ``general.api_key`` value (oracle Q9).
_API_KEY_MIN_LENGTH = 16

#: 認証なしで書き換えられると事故になる設定カテゴリ（API キー設定済みのときだけ要求）。
#: ``qdrant.*`` は埋め込み先の差し替え＝データの持ち出し/破棄、``server.*`` は
#: バインド先、``mcp_security.*`` は Host/Origin 検証の無効化。
_DANGEROUS_CATEGORIES = frozenset({"server", "mcp_security", "qdrant"})
#: ``general.api_key`` 未設定（開発既定）のときは書き込み自体を拒否するカテゴリ
#: （oracle PLAN 審査 #8 — api_key 素通し状態で CORS * やプラグ鍵を書けると
#: 同一 LAN の任意ページから API を叩ける攻撃面になる。api_keys は Phase 1 で
#: SETTINGS_META に登録されるカテゴリだが、先に入れておく）。
_STRICT_CATEGORIES = frozenset({"cors", "plugin", "api_keys"})
_DANGEROUS_KEYS = frozenset(
    {
        ("general", "persona_dir"),
        # 任意の HF リポジトリをロードさせられる（重い処理の外部起動）。
        ("embedding", "model"),
        ("reranker", "model"),
    }
)


def _is_dangerous(category: str, key: str) -> bool:
    return category in _DANGEROUS_CATEGORIES or (category, key) in _DANGEROUS_KEYS


def _require_admin(request: Request) -> JSONResponse | None:
    """``general.api_key`` が設定されていれば Bearer 一致を要求する。

    未設定（初回起動・開発）は素通し — そうしないとキーを立てる前に
    何も設定できなくなる。認証ソースはミドルウェアと同じ（ヘッダ優先、
    無ければ ``?token=``）に揃える。
    """
    from nous.api.mcp.middleware import bearer_from_query, verify_bearer
    from nous.config.runtime_config import RuntimeConfigManager

    current, _ = RuntimeConfigManager().get_effective_value("general", "api_key")
    current = current if isinstance(current, str) else ""
    if not current.strip():
        return None
    provided = request.headers.get("authorization")
    if not provided:
        query_params = getattr(request, "query_params", None)
        query_token = bearer_from_query(str(query_params)) if query_params is not None else None
        if query_token:
            provided = f"Bearer {query_token}"
    if verify_bearer(provided, current.strip()):
        return None
    return api_error(401, "Valid API key required")


def _api_key_gate(request: Request, value: Any) -> JSONResponse | None:
    """Enforce the ``general.api_key`` PUT auth rule (oracle Q9).

    Returns a ``JSONResponse`` (401/400) when the request is rejected,
    else None to let the update proceed.
    """
    gate = _require_admin(request)
    if gate is not None:
        return gate
    if value and (not isinstance(value, str) or len(value) < _API_KEY_MIN_LENGTH):
        return api_error(400, f"API key must be at least {_API_KEY_MIN_LENGTH} characters")
    return None


def register_admin_routes(mcp) -> None:
    @mcp.custom_route("/api/settings", methods=["GET"])
    async def get_settings(request: Request) -> JSONResponse:
        try:
            from nous.config.runtime_config import RuntimeConfigManager

            config = RuntimeConfigManager()
            return JSONResponse(config.get_all())
        # 最終防衛線
        except Exception as exc:
            logger.exception("Unexpected error: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/settings", methods=["PUT"])
    async def update_settings(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except (json.JSONDecodeError, TypeError):
            logger.exception("update_settings: invalid JSON body")
            return api_error(400, "Invalid JSON body")
        if not isinstance(body, dict):
            return api_error(400, "Expected JSON object")
        category = body.get("category")
        key = body.get("key")
        value = body.get("value")
        if not category or not key:
            return api_error(400, "Fields 'category' and 'key' are required")
        if category == "general" and key == "api_key":
            # Oracle Q9: empty effective key = first-boot bootstrap (no auth);
            # non-empty = old-key Bearer required to change or clear ("").
            # Non-empty values shorter than 16 chars are rejected (400).
            gate = _api_key_gate(request, value)
            if gate is not None:
                return gate
        elif category in _STRICT_CATEGORIES:
            # 審査 #8: strict カテゴリは api_key 未設定だと read-only。設定済みなら
            # 危険カテゴリと同じ Bearer 要求を重ねる。
            from nous.config.runtime_config import RuntimeConfigManager

            current, _ = RuntimeConfigManager().get_effective_value("general", "api_key")
            current = current if isinstance(current, str) else ""
            if not current.strip():
                return api_error(403, "Set general.api_key before editing this category (read-only while unset)")
            gate = _require_admin(request)
            if gate is not None:
                logger.warning("update_settings: unauthenticated attempt on %s.%s", category, key)
                return gate
        elif _is_dangerous(category, key):
            # 設定済みの API キーを Bearer で出せないなら危険なキーは触らせない。
            gate = _require_admin(request)
            if gate is not None:
                logger.warning("update_settings: unauthenticated attempt on %s.%s", category, key)
                return gate
        try:
            from nous.config.runtime_config import RuntimeConfigManager

            config = RuntimeConfigManager()
            result = config.update(category, key, value)
            if result.get("restart_required"):
                return JSONResponse(content=result, status_code=200)
            status_code = 200 if result.get("success") else 400
            return JSONResponse(result, status_code=status_code)
        except ValidationError as exc:
            # UI は type=text で全て文字列を送る → RCM 側でフィールド型に coerce
            # できなければ検証エラーとして 400（oracle 審査 #2 — 従来は 500 落ち）。
            logger.warning("update_settings: invalid value for %s.%s: %s", category, key, exc)
            return api_error(400, f"Invalid value for {category}.{key}: {exc.title}", success=False)
        # 最終防衛線
        except Exception as exc:
            logger.exception("Unexpected error: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/settings/diagnostics", methods=["GET"])
    async def settings_diagnostics(request: Request) -> JSONResponse:  # noqa: ARG001
        """公開運用セキュリティ診断（kanban #6）。読み取り専用・値は返さない。"""
        try:
            from nous.config.security_diagnostics import diagnose_security
            from nous.config.settings import get_settings

            warnings = diagnose_security(get_settings())
            return JSONResponse(
                {
                    "ok": not warnings,
                    "warnings": [w.to_dict() for w in warnings],
                }
            )
        # 最終防衛線
        except Exception as exc:
            logger.exception("Unexpected error: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/settings/status", methods=["GET"])
    async def settings_status(request: Request) -> JSONResponse:
        try:
            from nous.config.runtime_config import RuntimeConfigManager

            config = RuntimeConfigManager()
            return JSONResponse(
                {
                    "reload_status": config.reload_status.get_all(),
                }
            )
        # 最終防衛線
        except Exception as exc:
            logger.exception("Unexpected error: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/settings/calibration", methods=["GET"])
    async def settings_calibration(request: Request) -> JSONResponse:  # noqa: ARG001
        """Return current semantic_floor calibration artifact status (read-only)."""
        try:
            import sqlite3
            from pathlib import Path

            from nous.application.use_cases import AppContextRegistry
            from nous.config.settings import get_settings
            from nous.domain.search.calibration import (
                default_calibration_path,
                is_stale,
                load_calibration_cached,
            )
            from nous.models.memory import is_state_marker

            settings = get_settings()
            search_cfg = getattr(settings, "search", None)
            raw_path = getattr(search_cfg, "semantic_floor_calibration_path", None) if search_cfg else None
            cal_path = Path(raw_path) if raw_path else default_calibration_path(settings)
            artifact = load_calibration_cached(cal_path)
            emb_model = str(getattr(settings.embedding, "model", "") or "")
            emb_dims = getattr(settings.embedding, "dimensions", None)

            current_corpus_size: int | None = None
            snap = AppContextRegistry.snapshot()
            if snap:
                import asyncio

                persona = snap[0][0]
                db_path = Path(settings.data_root) / "persona" / persona / "db" / "memory.sqlite"
                if db_path.exists():

                    def _count_live_memories() -> int | None:
                        try:
                            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                            try:
                                rows = con.execute(
                                    "SELECT content, COALESCE(lifecycle_status, 'active') FROM memories "
                                    "WHERE content IS NOT NULL AND content != ''"
                                ).fetchall()
                            finally:
                                con.close()
                            return sum(
                                1
                                for c, lc in rows
                                if lc != "tombstoned" and str(c).strip() and not is_state_marker(str(c))
                            )
                        except Exception:
                            logger.debug("calibration status corpus count failed", exc_info=True)
                            return None

                    current_corpus_size = await asyncio.to_thread(_count_live_memories)

            if artifact is None:
                return JSONResponse(
                    {
                        "calibrated": False,
                        "stale": True,
                        "floor": None,
                        "null_mean": None,
                        "null_std": None,
                        "sample_size": None,
                        "corpus_size": None,
                        "current_corpus_size": current_corpus_size,
                        "measured_at": None,
                        "model": emb_model,
                        "dimensions": emb_dims,
                    }
                )
            return JSONResponse(
                {
                    "calibrated": True,
                    "stale": is_stale(artifact, emb_model, emb_dims, current_corpus_size=current_corpus_size),
                    "floor": artifact.floor,
                    "null_mean": artifact.null_mean,
                    "null_std": artifact.null_std,
                    "sample_size": artifact.sample_size,
                    "corpus_size": artifact.corpus_size,
                    "current_corpus_size": current_corpus_size,
                    "measured_at": artifact.measured_at,
                    "model": artifact.model,
                    "dimensions": artifact.dimensions,
                }
            )
        except Exception as exc:
            logger.exception("Unexpected error: %s", exc)
            return api_error(500, "Internal server error")

    @mcp.custom_route("/api/settings/recalibrate", methods=["POST"])
    async def settings_recalibrate(request: Request) -> JSONResponse:
        """Trigger semantic_floor recalibration (admin-guarded when general.api_key is set)."""
        import asyncio

        gate = _require_admin(request)
        if gate is not None:
            return gate
        try:
            raw_body = await request.body()
            body: dict[str, Any] = {}
            if raw_body:
                parsed = json.loads(raw_body)
                if not isinstance(parsed, dict):
                    return api_error(400, "Expected JSON object")
                body = parsed
        except (json.JSONDecodeError, TypeError):
            return api_error(400, "Invalid JSON body")
        try:
            from nous.application.use_cases import AppContextRegistry

            raw_force = body.get("force", True)
            if isinstance(raw_force, bool):
                force = raw_force
            elif isinstance(raw_force, str) and raw_force.strip().lower() in ("true", "false", "1", "0"):
                force = raw_force.strip().lower() in ("true", "1")
            else:
                return api_error(400, "Field 'force' must be a boolean")
            wanted_persona = body.get("persona")
            snap = AppContextRegistry.snapshot()
            ctx = None
            if isinstance(wanted_persona, str) and wanted_persona.strip():
                target = wanted_persona.strip()
                ctx = next((c for name, c in snap if name == target), None)
                if ctx is None:
                    return api_error(404, f"Persona '{target}' not found")
            elif snap:
                ctx = snap[0][1]
            if ctx is None:
                return api_error(404, "No active persona context available")
            result = await asyncio.to_thread(ctx.calibrate_semantic_floor, force=force)
            status_val = result.get("status")
            if status_val == "busy":
                return api_error(409, "Calibration already in progress")
            if status_val == "error":
                return api_error(500, "Calibration failed")
            return JSONResponse(result, status_code=200)
        except Exception as exc:
            logger.exception("Unexpected error: %s", exc)
            return api_error(500, "Internal server error")

    # d6/d7: rebuild・import・export削除（参照は死にsections＋tests＋docsのみ、liveタブ未使用）
