from __future__ import annotations

import html
from pathlib import Path
from typing import TYPE_CHECKING

from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, JSONResponse

from nous.api.http.deps import _resolve_persona_from_request
from nous.api.http.errors import api_error
from nous.api.http.routers.persona.persona_helpers import _resolve_request

# データ組み立ては persona_views へ切り出してある。旧画面を消すときに
# 新画面 v2 が使う数字まで一緒に消えないよう、ここでは再輸出だけする
# （persona_dashboard_v2.py と test_move_tool.py はこの経路で import している）。
from nous.api.http.routers.persona.persona_views import (  # noqa: F401
    _build_equipment,
    _build_generated_images,
    _build_items,
    _build_recent,
    _build_relationship_highlights,
    _build_state_memories,
    _build_stats_context,
    _latest_self_portrait,
    _place_since,
)
from nous.config.settings import get_settings
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)



async def _render_old_dashboard(persona: str | None = None) -> str:
    """旧 /dashboard の HTML。S8 の削除対象。

    0 人のときだけ新画面へ逃がす。旧 setup ページが `static/setup.js` と
    `static/vendor/lucide.min.js` を読んでおり、旧 static の削除で最初の1人を
    作る入口ごと消えるため。#221 でその入口は新画面へ移したので、この分岐は
    もう要らないが、`/dashboard` を直接叩かれる経路のために残してある。
    """
    if persona is None:
        settings = get_settings()
        data_path = Path(settings.persona_dir)
        persona_count = 0
        if data_path.exists():
            persona_count = len(
                [d for d in data_path.iterdir() if d.is_dir() and (d / "db" / "memory.sqlite").exists()]
            )
        if persona_count == 0:
            return _render_next_page(None)

    from nous.api.http.dashboard import render_dashboard

    return render_dashboard(persona)


async def dashboard_page(request: Request) -> HTMLResponse:
    """GET / — 新画面（改訂21）。ここが本番の入口。

    S8（#203）の 8群 32 操作の parity 実測が揃ったので、既定を新画面にした。
    旧画面は `/dashboard/{persona}` にだけ残してある（削除予定日まで退路）。
    戻すときはこの関数を `_render_old_dashboard(persona)` に替えるだけでよい。
    """
    try:
        persona = _resolve_persona_from_request(request)
    except HTTPException:
        # まだ 1 人も居ない。新画面は 0 人でも開く（作成フォームが要る）。
        persona = None
    return HTMLResponse(_render_next_page(persona))


async def dashboard_page_persona(request: Request) -> HTMLResponse:
    """GET /dashboard/{persona} — 旧画面。S8 で消すまで退路として残す。"""
    persona = _resolve_persona_from_request(request)
    return HTMLResponse(await _render_old_dashboard(persona))


def _render_next_page(persona: str | None) -> str:
    """新画面の器（改訂21）。0 人でも開く（最初の1人を作る入口を兼ねる）。"""
    who = html.escape(persona or "")
    return f"""<!DOCTYPE html>
<html lang="ja"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Nous</title>
<link rel="icon" type="image/png" href="/static-next/icon.png">
<link rel="stylesheet" href="/static-next/next.css">
</head><body>
<div id="app" data-persona="{who}"></div>
<script type="module" src="/static-next/app.js"></script>
</body></html>"""


async def next_dashboard_page(request: Request) -> HTMLResponse:
    """GET /next — 新画面の器（改訂21）。persona 無しでも開く（/ と同じ扱い）。"""
    try:
        persona = _resolve_persona_from_request(request)
    except HTTPException:
        persona = None
    return HTMLResponse(_render_next_page(persona))


async def next_dashboard_page_persona(request: Request) -> HTMLResponse:
    """GET /next/{persona} — 新画面の器（persona 付き）。"""
    persona = _resolve_persona_from_request(request)
    return HTMLResponse(_render_next_page(persona))



async def _do_dashboard_data(persona: str, ctx) -> dict:
    """Return dashboard data dict for persona（v1: 全セクション一括）。"""
    stats, context = _build_stats_context(persona, ctx)
    return {
        "persona": persona,
        "stats": stats,
        "context": context,
        "recent": _build_recent(ctx, 50),
        "equipment": _build_equipment(ctx),
        "items": _build_items(ctx),
        "relationship_highlights": _build_relationship_highlights(ctx),
        "state_memories": _build_state_memories(ctx),
        "latest_self_portrait": _latest_self_portrait(persona),
        "generated_images": _build_generated_images(persona, ctx),
    }


async def dashboard_data(request: Request) -> JSONResponse:
    """GET /api/dashboard/{persona} — dashboard data JSON."""
    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, f"Persona '{persona}' not found")
    try:
        return JSONResponse(await _do_dashboard_data(persona, ctx))
    # 最終防衛線
    except Exception as exc:
        logger.exception("Unexpected error: %s", exc)
        return api_error(500, "Internal server error")
