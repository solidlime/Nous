"""Shared error response helpers for HTTP routers.

The HTTP error body has **one** shape (kanban #218), the same envelope the MCP
face uses (``nous/api/mcp/_envelope.py``)::

    {"ok": false, "data": null, "error": {"code": "...", "message": "..."}, "detail": "..."}

``detail`` is a **deprecated mirror** of ``error.message`` kept for one release
so that FastAPI-style clients and the current frontend keep working. It is
removed in v5 together with ``?compat=legacy`` (see ``nous/api/http/compat.py``).
Read ``error.message``; do not add new readers of ``detail``.
"""

from __future__ import annotations

from typing import Any

from starlette.responses import JSONResponse

# Status → error code. The vocabulary is deliberately small and shared with the
# MCP envelope; only add a code here when no existing one fits.
_CODE_BY_STATUS: dict[int, str] = {
    400: "VALIDATION_ERROR",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    500: "INTERNAL",
    503: "UNAVAILABLE",
}


def error_body(status_code: int, message: Any, code: str | None = None) -> dict[str, Any]:
    """Build the canonical error body (dict form, for tests and callers alike)."""
    return {
        "ok": False,
        "data": None,
        "error": {"code": code or _CODE_BY_STATUS.get(status_code, "INTERNAL"), "message": str(message)},
        # Deprecated mirror — removed in v5.
        "detail": str(message),
    }


def api_error(
    status_code: int, message: Any, *, code: str | None = None, **extra: Any
) -> JSONResponse:
    """Canonical HTTP error response.

    ``extra`` merges status flags that are part of a route's contract
    (``healthy``, ``connected``, ``success``, ``retry_after`` …). Do not use it
    to carry a second error message.
    """
    body = error_body(status_code, message, code)
    body.update(extra)
    return JSONResponse(body, status_code=status_code)


def error_from_result(result, status_code: int = 500) -> JSONResponse:
    """Return a canonical error response for a ``Failure`` result."""
    return api_error(status_code, result.error)


def api_result(result: dict[str, Any], *, default_status: int = 500, ok_status: int = 200) -> JSONResponse:
    """Respond from a handler result dict that may carry ``error`` / ``status_code``.

    Error results go through the canonical body; ``status_code`` is consumed and
    every other key is merged so route-specific contract flags survive. Success
    results drop ``status_code`` too, falling back to ``ok_status``.
    """
    status = result.pop("status_code", None)
    if "error" not in result:
        return JSONResponse(result, status_code=status or ok_status)
    message = result.pop("error")
    return api_error(status or default_status, message, **result)
