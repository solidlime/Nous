from __future__ import annotations

import contextvars
import logging
import os
import re
import secrets
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

# Per-request persona resolved from HTTP headers.
_persona_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("_persona_var", default=None)

_PERSONA_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

# ルート内で自前の資格情報検査（plugin API key）を行うパス。ここでは general 鍵の
# 検査をしない — 両平面の鍵は別物で、Authorization ヘッダは1本しかないため、
# middleware が検査すると strict モードで plugin 平面が構造的に全滅する
# (pi_rpc_bridge.py の「plugin 鍵と general 鍵は別ゲート」という前提に違反する)。
#
# 不変条件: ここに入れたパスは、必ずルート側で plugin 鍵を検査すること。
# 追加時は tests/unit/test_plugin_auth.py のペアリングテストに1行足す。
_SELF_AUTH_EXACT = frozenset({"/api/events/ingest"})
# 監視エンドポイント。秘密を返さず、docker healthcheck がヘッダを持てない。
# strict モードでここを 401 にするとコンテナが永久に unhealthy になる。
_PUBLIC_EXACT = frozenset({"/health"})
# persona を path に持つ自己認証ルート。**前方一致にしない** — 将来この配下に
# ゲート無しのルートが増えたとき、無言で除外される穴になる。
_SELF_AUTH_RE = re.compile(r"^/api/wiki/run/[a-zA-Z0-9_-]{1,64}$")


def is_self_authenticated(path: str) -> bool:
    """そのパスが自前の資格情報検査を持つか（middleware は鍵を検査しない）。"""
    return path in _SELF_AUTH_EXACT or _SELF_AUTH_RE.match(path) is not None


def _env_persona() -> str | None:
    """Resolve persona from environment variables."""
    return os.environ.get("PERSONA") or os.environ.get("NOUS_DEFAULT_PERSONA") or None


class PersonaAuthError(Exception):
    """Raised when the ``NOUS_API_KEY`` check fails. Maps to HTTP 401."""

    status_code = 401


def _resolve_api_key(api_key: str | None) -> str:
    """Return the effective API key.

    Explicit *api_key* wins; otherwise resolve via
    ``RuntimeConfigManager.get_effective_value("general", "api_key")``
    (override > ``NOUS_API_KEY`` env > ``Settings.api_key``). ``get_settings``
    is ``lru_cache``-d so it must not be read directly here.
    """
    if api_key is not None:
        return api_key.strip() if api_key else ""
    try:
        from nous.config.runtime_config import RuntimeConfigManager

        value, _ = RuntimeConfigManager().get_effective_value("general", "api_key")
    except Exception:
        logger.warning(
            "_resolve_api_key: runtime config lookup failed, falling back to NOUS_API_KEY env",
            exc_info=True,
        )
        value = None
    if value is None:
        return (os.environ.get("NOUS_API_KEY") or "").strip()
    return str(value).strip() if value else ""


def _keys_equal(provided: str, expected: str) -> bool:
    """Constant-time key comparison (``False`` on non-ASCII input)."""
    try:
        return secrets.compare_digest(provided, expected)
    except TypeError:
        return False


def verify_bearer(authorization: str | None, effective_key: str) -> bool:
    """Return True when *authorization* is exactly ``Bearer <effective_key>``."""
    if not authorization or not effective_key:
        return False
    scheme, _, token = authorization.strip().partition(" ")
    return scheme == "Bearer" and bool(token) and _keys_equal(token, effective_key)


def bearer_from_query(query_string: str | bytes | None) -> str | None:
    """Return the ``token`` query param as a Bearer-equivalent credential.

    EventSource (SSE) clients cannot send an ``Authorization`` header, so the
    dashboard passes ``?token=<api_key>`` for SSE endpoints. The header wins
    when both are present. Accepted tradeoff: the token may appear in access
    logs; a cookie/login session design is the proper long-term fix.
    """
    if not query_string:
        return None
    from urllib.parse import parse_qs

    if isinstance(query_string, bytes):
        query_string = query_string.decode("latin-1")
    values = parse_qs(query_string).get("token")
    token = values[0].strip() if values else ""
    return token or None


def _valid_persona(value: object) -> str | None:
    """Return stripped *value* when it matches ``_PERSONA_PATTERN``, else None."""
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if stripped and _PERSONA_PATTERN.match(stripped):
        return stripped
    return None


def resolve_persona(
    path_param: str | None,
    authorization: str | None,
    x_persona: str | None,
    *,
    default: str | None = None,
    api_key: str | None = None,
) -> str:
    """Resolve the request persona with unified priority.

    Priority: ``path_param`` > ``Bearer`` > ``X-Persona`` > ``default`` > env
    (``PERSONA`` / ``NOUS_DEFAULT_PERSONA``).

    Auth model (oracle Q1 contract):

    - ``NOUS_API_KEY=""`` (default) is a documented dev pass-through: the
      ``Bearer`` token is treated as the persona name (pattern-validated).
    - When ``NOUS_API_KEY`` (or *api_key*) is non-empty, strict mode applies:
      ``Authorization: Bearer <api_key>`` must match exactly, otherwise
      :class:`PersonaAuthError` (HTTP 401) is raised. The Bearer value is
      *only* a credential then — the persona comes from ``path_param`` /
      ``X-Persona`` / ``default`` / env.

    Path params are always pattern-validated; an invalid ``path_param``
    raises :class:`ValueError` (closes the unvalidated pass-through hole).
    Raises :class:`PersonaRequiredError` when no persona can be resolved.
    """
    effective_key = _resolve_api_key(api_key)
    if effective_key:
        if not verify_bearer(authorization, effective_key):
            raise PersonaAuthError("Invalid or missing API key")
        if path_param is not None and str(path_param).strip():
            checked = _valid_persona(path_param)
            if checked is None:
                raise ValueError(f"Invalid persona in path: {path_param!r}")
            return checked
        for candidate in (x_persona, default):
            checked = _valid_persona(candidate) if candidate is not None else None
            if checked is None and candidate is not None and isinstance(candidate, str) and candidate.strip():
                raise ValueError(f"Invalid persona header value: {candidate!r}")
            if checked:
                return checked
        env = _env_persona()
        if env and env.strip():
            return env
        raise PersonaRequiredError(
            "No persona configured. Create a persona via the WebUI or set the PERSONA environment variable."
        )

    # Dev pass-through (NOUS_API_KEY empty): Bearer doubles as persona name.
    if path_param is not None and str(path_param).strip():
        checked = _valid_persona(path_param)
        if checked is None:
            raise ValueError(f"Invalid persona in path: {path_param!r}")
        return checked
    if authorization and authorization.startswith("Bearer "):
        token = authorization[7:].strip()
        if token and _PERSONA_PATTERN.match(token):
            return token
    if x_persona:
        stripped = x_persona.strip()
        if stripped and _PERSONA_PATTERN.match(stripped):
            return stripped
    if default is not None:
        return default
    env = _env_persona()
    if env is not None:
        return env
    raise PersonaRequiredError(
        "No persona configured. Create a persona via the WebUI or set the PERSONA environment variable."
    )


def resolve_persona_from_headers(
    authorization: str | None = None,
    x_persona: str | None = None,
    *,
    default: str | None = None,
) -> str | None:
    """Resolve persona from HTTP headers with environment fallback.

    Priority: Bearer token > X-Persona header > *default* > environment variable.
    """
    if authorization and authorization.startswith("Bearer "):
        token = authorization[7:].strip()
        if token and _PERSONA_PATTERN.match(token):
            return token
    if x_persona:
        stripped = x_persona.strip()
        if stripped and _PERSONA_PATTERN.match(stripped):
            return stripped
    if default is not None:
        return default
    return _env_persona()


# Backward-compatible alias
def resolve_persona_from_token(authorization: str | None = None) -> str | None:
    """Resolve persona from Bearer token or environment."""
    return resolve_persona_from_headers(authorization=authorization)


def get_current_persona() -> str:
    """Get the persona for the current request.

    Returns the value set by :class:`PersonaMiddleware` (via *contextvars*),
    falling back to environment variables when running outside an HTTP
    request (e.g. stdio transport).

    Raises:
        PersonaRequiredError: When no persona can be resolved.
    """
    val = _persona_var.get()
    # Avoid treating empty string as valid persona
    if val and val.strip():
        return val
    env = _env_persona()
    if env and env.strip():
        return env
    raise PersonaRequiredError(
        "No persona configured. Create a persona via the WebUI or set the PERSONA environment variable."
    )


class PersonaMiddleware:
    """ASGI middleware: extracts persona from HTTP headers into a contextvar.

    Priority: path param > ``Authorization: Bearer`` > ``X-Persona`` >
              environment variables ``PERSONA`` / ``NOUS_DEFAULT_PERSONA``.
    When ``NOUS_API_KEY`` is non-empty, a mismatched Bearer short-circuits
    with HTTP 401 (credential-only mode, persona from path/X-Persona only).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            # 静的画面（JS/CSS）は鍵を要求しない。<script src> はヘッダを送れないので、
            # 鍵を設定した瞬間に JS が 401 JSON になり dashboard が起動できなくなる。
            # 静的画面に秘密は無い（秘密は $DATA_ROOT 側）。
            path = str(scope.get("path", ""))
            if path.startswith(("/static/", "/static-next/")):
                await self.app(scope, receive, send)
                return
            # 監視面は鍵を要求しない。healthcheck はヘッダを送れないので、strict モードで
            # ここを 401 にするとコンテナが恒久的に unhealthy になる（実機で踏んだ）。
            if path in _PUBLIC_EXACT:
                await self.app(scope, receive, send)
                return
            # 自己認証ルート: 鍵も persona も検査・解決しない（両方ルートが所有する）。
            # ここで persona を解決すると、plugin 鍵がペルソナ名として解釈される。
            if is_self_authenticated(path):
                await self.app(scope, receive, send)
                return
            authorization: str | None = None
            x_persona: str | None = None

            for name, value in scope.get("headers", []):
                lower_name = name if isinstance(name, bytes) else name.encode()
                if lower_name == b"authorization":
                    authorization = value.decode("latin-1") if isinstance(value, bytes) else value
                elif lower_name == b"x-persona":
                    x_persona = value.decode("latin-1") if isinstance(value, bytes) else value

            # SSE (EventSource) cannot send headers: fall back to ?token=.
            if not authorization:
                query_token = bearer_from_query(scope.get("query_string"))
                if query_token:
                    authorization = f"Bearer {query_token}"

            _params = scope.get("path_params")
            path_param = _params.get("persona") if isinstance(_params, dict) else None
            try:
                persona: str | None = resolve_persona(path_param, authorization, x_persona)
            except PersonaAuthError:
                body = b'{"detail":"Invalid API key"}'
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode("latin-1")),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return
            except (PersonaRequiredError, ValueError):
                # No/invalid persona pre-routing: leave unset, deps.py
                # re-resolves post-routing and raises the proper 400/401.
                persona = None
            token = _persona_var.set(persona)
            try:
                await self.app(scope, receive, send)
            finally:
                _persona_var.reset(token)
        else:
            await self.app(scope, receive, send)


class PersonaRequiredError(Exception):
    """Raised when a persona is required but none is configured."""

    pass
