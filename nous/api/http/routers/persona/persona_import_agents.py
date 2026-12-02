"""pi のサブエージェント定義をペルソナとして取り込む管理用の口（カード #199）。

- ``POST /api/personas/import`` — pi の ``agents/*.md`` を全部ペルソナにする
- ``GET  /api/personas/import/preview`` — 何が入るかを**書かずに**返す

取り込みは外向きの副作用が大きい（ペルソナが増える）ので、プレビューを用意して
管理画面から確認できるようにする。何度呼んでも同じ結果になる（既存は触らない）。
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from starlette.responses import JSONResponse

from nous.application.persona.agent_definitions import load_agents
from nous.application.persona.registration import (
    advisor_persona,
    import_agents,
    persona_id_for,
    resolve_agent_dir,
)
from nous.application.use_cases import AppContextRegistry
from nous.config.settings import get_settings
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)

#: timeline の event_type。Activity タブのフィルタに出す値と揃える。
TIMELINE_EVENT = "persona.imported"


def _existing_personas() -> set[str]:
    return set(AppContextRegistry.all_personas())


async def preview_import(_request: Request) -> JSONResponse:
    """GET /api/personas/import/preview — 取り込み対象と、既に居るかを返す。"""
    agent_dir = resolve_agent_dir(os.environ.get("NOUS_PI_AGENT_DIR"))
    definitions = load_agents(agent_dir)
    existing = _existing_personas()
    # ループの外で1回だけ解決する（毎回定義を読み直さない）。
    advisor = advisor_persona(get_settings())
    rows = []
    for definition in definitions:
        persona = persona_id_for(definition)
        rows.append(
            {
                "persona": persona,
                "display_name": definition.display_name,
                "model": definition.model,
                "role": definition.role,
                "is_advisor": persona == advisor,
                "exists": persona in existing,
            }
        )
    return JSONResponse(
        {"agent_dir": agent_dir, "advisor": advisor, "count": len(rows), "agents": rows}
    )


async def import_definitions(_request: Request) -> JSONResponse:
    """POST /api/personas/import — 取り込む。結果は timeline にも流す。"""
    settings = get_settings()
    try:
        summary = await import_agents(settings)
    except Exception as exc:
        logger.exception("import_definitions failed: %s", exc)
        return JSONResponse({"detail": "Internal server error"}, status_code=500)
    _emit_timeline(summary)
    return JSONResponse(summary.as_dict(), status_code=201 if summary.created else 200)


def _emit_timeline(summary) -> None:
    """人形の遂行ログを活動タイムラインへ流す（カード #199 の要求）。

    ペルソナが増えたこと自体が「誰がいつ居るようになったか」の記録になる。
    失敗しても取り込みは成功なので、ここで握る。

    ``SessionEventRepository`` は ``AppContext`` の接続を受ける（自前でパスを
    開かない）。記録の宛先は herta にする — 取り込んだ人形の AppContext は
    まだ温まっていないが、herta は必ずある。
    """
    try:
        from nous.domain.memory.session_event import SessionEvent
        from nous.domain.memory.session_ids import ACTIVITY_SESSION_PREFIX
        from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

        ctx = AppContextRegistry.get("herta")
        repo = SessionEventRepository(ctx.connection)
        repo.insert(
            SessionEvent(
                session_id=f"{ACTIVITY_SESSION_PREFIX}agents",
                persona="herta",
                event_type=TIMELINE_EVENT,
                summary=f"人形を {len(summary.created)} 体登録（既存 {len(summary.existed)}）",
                metadata={
                    "created": summary.created,
                    "existed": summary.existed,
                    "failed": [f.persona for f in summary.failed],
                },
            )
        )
    except Exception:
        logger.warning("timeline emit failed (取り込み自体は成功)", exc_info=True)


def settings_data_root() -> str:
    return get_settings().data_root
