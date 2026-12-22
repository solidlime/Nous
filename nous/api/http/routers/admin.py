from __future__ import annotations

import contextlib
import json
import os
import tempfile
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


def _approval_policy_path() -> str:
    return os.path.join(
        os.environ.get("NOUS_PI_AGENT_DIR") or "/data/pi/agent",
        "approval-policy.json",
    )


def _read_approval_policy() -> dict[str, Any]:
    default: dict[str, Any] = {"allowAll": False, "allowDirs": []}
    try:
        with open(_approval_policy_path(), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError):
        return default
    if not isinstance(raw, dict):
        return default
    allow_all = raw.get("allowAll")
    allow_dirs = raw.get("allowDirs")
    return {
        "allowAll": allow_all if isinstance(allow_all, bool) else False,
        "allowDirs": [d for d in allow_dirs if isinstance(d, str)]
        if isinstance(allow_dirs, list)
        else [],
    }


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

    @mcp.custom_route("/api/approval/policy", methods=["GET"])
    async def get_approval_policy(request: Request) -> JSONResponse:
        gate = _require_admin(request)
        if gate is not None:
            return gate
        return JSONResponse(_read_approval_policy())

    @mcp.custom_route("/api/approval/policy", methods=["PUT"])
    async def put_approval_policy(request: Request) -> JSONResponse:
        """承認ポリシーを保存する。api_key 未設定時は他設定と同じく認証なしで通る。"""
        gate = _require_admin(request)
        if gate is not None:
            return gate
        try:
            body = await request.json()
        except (json.JSONDecodeError, TypeError):
            return api_error(400, "Invalid JSON body")
        if not isinstance(body, dict):
            return api_error(400, "Body must be a JSON object")
        allow_all = body.get("allowAll")
        allow_dirs = body.get("allowDirs")
        if not isinstance(allow_all, bool):
            return api_error(400, "allowAll must be a boolean")
        if not isinstance(allow_dirs, list) or not all(isinstance(d, str) for d in allow_dirs):
            return api_error(400, "allowDirs must be a list of strings")
        if not all(os.path.isabs(d) for d in allow_dirs):
            return api_error(400, "allowDirs must be absolute paths")
        dirs: list[str] = []
        for d in allow_dirs:
            norm = os.path.normpath(d)
            if norm.strip("/") == "":
                return api_error(400, "allowDirs must not contain /")
            if norm not in dirs:
                dirs.append(norm)
        if len(dirs) > 50:
            return api_error(400, "allowDirs must have at most 50 entries")
        policy = {"allowAll": allow_all, "allowDirs": dirs}
        tmp: str | None = None
        try:
            path = _approval_policy_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=os.path.dirname(path),
                prefix=".approval-policy.",
                delete=False,
            ) as f:
                tmp = f.name
                json.dump(policy, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            tmp = None
        except OSError:
            logger.exception("put_approval_policy: write failed")
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
            return api_error(500, "Failed to save approval policy")
        return JSONResponse(policy)

    # d6/d7: rebuild・import・export削除（参照は死にsections＋tests＋docsのみ、liveタブ未使用）
