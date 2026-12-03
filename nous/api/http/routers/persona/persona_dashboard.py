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



async def _do_dashboard_page(persona: str | None = None) -> str:
    """Return rendered dashboard HTML for persona, or setup page if no personas exist."""
    if persona is None:
        settings = get_settings()
        data_path = Path(settings.persona_dir)
        persona_count = 0
        if data_path.exists():
            persona_count = len(
                [d for d in data_path.iterdir() if d.is_dir() and (d / "db" / "memory.sqlite").exists()]
            )
        if persona_count == 0:
            return _render_setup_page()

    from nous.api.http.dashboard import render_dashboard

    return render_dashboard(persona)


async def dashboard_page(request: Request) -> HTMLResponse:
    """GET / — root dashboard or setup page."""
    return HTMLResponse(await _do_dashboard_page())


async def dashboard_page_persona(request: Request) -> HTMLResponse:
    """GET /dashboard/{persona} — persona-specific dashboard."""
    persona = _resolve_persona_from_request(request)
    return HTMLResponse(await _do_dashboard_page(persona))


def _render_next_page(persona: str | None) -> str:
    """作り直し中の新画面（改訂21）。旧 /dashboard は無傷のまま並走させる。"""
    who = html.escape(persona or "")
    return f"""<!DOCTYPE html>
<html lang="ja"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Nous</title>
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


def _render_setup_page() -> str:
    """Return minimal setup HTML when no persona exists."""
    return r"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Nous — Setup</title>
<link rel="icon" type="image/png" href="/static/icon.png">
<script src="/static/vendor/lucide.min.js"></script>
<link rel="stylesheet" href="/static/styles/variables.css">
<style>
  body {
    background: linear-gradient(135deg, #0f0a1a 0%, #1a1035 50%, #0f0a1a 100%);
    min-height: 100vh; display: flex; align-items: center; justify-content: center;
    font-family: system-ui, -apple-system, sans-serif;
    margin: 0; padding: 20px;
  }
  .glass {
    background: rgba(255,255,255,0.04);
    backdrop-filter: blur(16px);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 20px;
    padding: 40px;
    max-width: 440px;
    width: 100%;
    box-shadow: 0 8px 40px rgba(0,0,0,0.4);
  }
  .glass-input {
    background: rgba(255,255,255,0.06);
    border: 1px solid rgba(255,255,255,0.12);
    border-radius: 12px;
    color: rgba(255,255,255,0.9);
    padding: 12px 16px;
    width: 100%;
    box-sizing: border-box;
    outline: none;
    transition: border-color 0.2s;
  }
  .glass-input:focus { border-color: var(--accent-blue); box-shadow: var(--focus-ring); }
  .glass-btn {
    background: rgba(255,255,255,0.08);
    border: 1px solid rgba(255,255,255,0.12);
    border-radius: 12px;
    color: rgba(255,255,255,0.9);
    padding: 10px 24px;
    cursor: pointer;
    transition: background 0.2s, filter 0.2s;
    font-size: 0.95rem;
  }
  .glass-btn:hover { background: rgba(255,255,255,0.14); }
  .btn-primary {
    /* #115: accent follows the main theme token (variables.css), not a
       hard-coded violet. Hover darkens via filter so it tracks the token. */
    background: var(--accent-purple);
    border: none;
    color: white;
  }
  .btn-primary:hover { filter: brightness(0.85); }
  .text-muted { color: rgba(255,255,255,0.5); font-size: 0.85rem; }
</style>
</head>
<body>
<div class="glass">
  <div style="display:flex;align-items:center;gap:12px;margin-bottom:24px">
    <i data-lucide="brain" style="width:2rem;height:2rem;color:var(--accent-purple)"></i>
    <div>
      <h1 style="font-size:1.5rem;font-weight:700;color:white;margin:0">Nous</h1>
      <p style="margin:2px 0 0 0" class="text-muted">Welcome! Let's set up your first persona.</p>
    </div>
  </div>

  <p style="color:rgba(255,255,255,0.7);margin-bottom:20px;line-height:1.5">
    A <strong>persona</strong> is your AI companion's identity — memories, emotions,
    and state are scoped per persona. Create one to get started.
  </p>

  <form id="setup-form">
    <label style="display:block;font-size:0.9rem;color:rgba(255,255,255,0.8);margin-bottom:6px">
      Persona name
    </label>
    <input type="text" id="persona-name" class="glass-input"
      placeholder="e.g. assistant, friend, scholar"
      maxlength="50" pattern="[a-zA-Z0-9_\-]{1,50}"
      title="Letters, numbers, hyphens, underscores (1-50 chars)"
      autofocus required>
    <p class="text-muted" style="margin:6px 0 0 0">
      Allowed: letters, numbers, underscores, hyphens (1-50 chars)
    </p>

    <div id="error-msg" style="color:var(--accent-red);font-size:0.85rem;margin-top:10px;display:none"></div>

    <button type="submit" id="create-btn" class="glass-btn btn-primary"
      style="width:100%;margin-top:20px;padding:12px;font-size:1rem;font-weight:600">
      <i data-lucide="sparkles" style="width:1.1rem;height:1.1rem;vertical-align:middle"></i>
      Create Persona
    </button>
  </form>
</div>

<script src="/static/setup.js" defer></script>
</body>
</html>"""
