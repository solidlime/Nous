"""plugin API の資格情報ゲート（1箇所だけに置く）。

`plugin.api_key` は `general.api_key` とは別平面の資格情報で、Pi 拡張や外部 plugin
からの書き込み（`/api/events/ingest`, `/api/wiki/run/{persona}`）だけを守る。
`PersonaMiddleware` はこれらのパスを検査しない（`middleware.is_self_authenticated`
参照）。

**順序の不変条件**: このゲートは persona の解決（`_safe_get_context` → 404）より
**先**に通すこと。逆にすると、資格情報を持たない呼び出しが 404 / 401 / 403 / 500 の
差でペルソナの存在や plugin 設定状態を判定できる（オラクル）。
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

from starlette.responses import JSONResponse

from nous.config.settings import get_settings

if TYPE_CHECKING:  # pragma: no cover
    from starlette.requests import Request


def plugin_key_gate(request: Request) -> JSONResponse | None:
    """plugin API キーを検査する。通れば None、駄目なら応答を返す。

    persona には一切依存しない — 呼び出し元のハンドラでは **先頭**（persona の
    解決より前）で呼ぶこと。persona の解決は AppContext の遅延構築や DB 接続を
    伴うので、無認証の呼び出しに触らせると、ステータスコードだけでなく
    応答時間とログ（`_safe_get_context` は 404 時にスタックトレースを吐く）から
    ペルソナの存在が読める。

    設定は `get_settings()` から読む。`create_app()` が `settings = get_settings()`
    を `AppContextRegistry` に渡すので、`ctx.settings` と**同一インスタンス**。
    """
    plugin_cfg = get_settings().plugin
    if not plugin_cfg.enabled:
        return JSONResponse({"error": "Plugin API is disabled"}, status_code=403)
    if not plugin_cfg.api_key:
        return JSONResponse({"error": "Plugin API misconfigured: api_key not set"}, status_code=500)
    auth_header = request.headers.get("authorization", "")
    if not auth_header.startswith("Bearer "):
        return JSONResponse({"error": "Missing or invalid Authorization header"}, status_code=401)
    token = auth_header.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(token, plugin_cfg.api_key):
        return JSONResponse({"error": "Invalid API key"}, status_code=401)
    return None
