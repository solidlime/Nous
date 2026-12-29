from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from starlette.responses import JSONResponse

from nous.config.settings import get_settings
from nous.domain.config.agent_yaml import load_agent_yaml
from nous.infrastructure import runtime_status
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)


async def _do_health() -> dict:
    """Return health check dict."""
    from nous import __version__  # noqa: PLC0415  — avoids circular import

    settings = get_settings()
    try:
        from qdrant_client import QdrantClient

        client = QdrantClient(url=settings.qdrant.url, api_key=settings.qdrant.api_key)
        client.get_collections()
        qdrant_ok = True
        client.close()
    except Exception as qdrant_exc:
        logger.warning("Health check: Qdrant unreachable")
        qdrant_ok = False
        runtime_status.report("qdrant", ok=False, url=settings.qdrant.url, error=str(qdrant_exc))
    else:
        runtime_status.report("qdrant", ok=True, url=settings.qdrant.url, error="")

    # health はモデルを cold load しない: snapshot を読むだけ。未報告は未ロード扱い。
    snapshot = runtime_status.snapshot()
    components: dict[str, dict] = {}
    for name in ("embedding", "reranker", "tokenizer"):
        state = dict(snapshot.get(name, {}))
        state.setdefault("loaded", False)
        components[name] = state
    qdrant_state = dict(snapshot.get("qdrant", {}))
    qdrant_state["ok"] = qdrant_ok
    components["qdrant"] = qdrant_state

    from nous.config.security_diagnostics import security_summary

    return {
        "status": "ok",
        "version": __version__,
        # どの版が動いているかを外から見えるようにする。コミット sha は docker.yml が
        # build-arg で焼く。これが無かったため、2026-12-04 まで本番が 11-30 の
        # イメージのまま（#199 以降の修正を欠いたまま）と気づかなかった。
        "build": os.environ.get("NOUS_BUILD_SHA", "unknown"),
        "qdrant": "connected" if qdrant_ok else "unavailable",
        "components": components,
        "security": security_summary(settings),
    }


async def health(request: Request) -> JSONResponse:  # noqa: ARG001
    """GET /health — health check."""
    return JSONResponse(await _do_health())


async def _do_list_personas() -> list:
    """Return sorted list of persona names (those with memory.sqlite)."""
    settings = get_settings()
    data_path = Path(settings.persona_dir)
    if data_path.exists():
        return sorted([d.name for d in data_path.iterdir() if d.is_dir() and (d / "db" / "memory.sqlite").exists()])
    return []


async def list_personas(request: Request) -> JSONResponse:
    """GET /api/personas — list personas."""
    personas = await _do_list_personas()
    # personas は従来通り文字列の配列。role/model は別キーで足す（既存の消費側を壊さない）
    data_root = get_settings().data_root
    agents = {p: a for p in personas if (a := load_agent_yaml(data_root, p)) is not None}
    return JSONResponse(
        {
            "personas": personas,
            "names": {p: a.name for p, a in agents.items()},
            "roles": {p: a.role for p, a in agents.items()},
            "models": {p: a.model for p, a in agents.items()},
            "faces": {p: a.face for p, a in agents.items()},
        }
    )
