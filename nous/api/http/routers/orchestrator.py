"""Scheduler の観測と手動起床（kanban #188、計画書 フェーズ3）。

既定では**読むだけ**。起床を実際に起こすのは ``POST /api/orchestrator/tick`` だけで、
しかも ``workers.scheduler_enabled=true`` のときだけ。緊急で回す口を既定で開けると、
誰でも予算を焼ける（計画書 5章の上限が意味を失う）。

GET は台帳を読むだけで何も起こさない —— 実機で「予算が減ったか」「次はいつか」を
見るための口。ここが無いとフェーズ3の完了条件（起床→作業→予算超過で停止）を
外から観測できない。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from starlette.responses import JSONResponse

from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)

#: 一度の手動 tick で進める最大回数（暴走の歯止め）。
_MAX_TICKS = 64


def register_orchestrator_routes(mcp) -> None:
    @mcp.custom_route("/api/orchestrator/status", methods=["GET"])
    async def orchestrator_status(request: Request) -> JSONResponse:
        """台帳の現在高。ペルソナ別の当日使用量・ジョブ・lease。

        ``budget`` は S6-8 で足した可視化用のブロック。日次・人形ごと・
        ジョブ種別ごとのトークン消費と、実額が台帳に載っていない走行の数を返す。
        台帳（:Table:`agent_usage`）はキーが (agent_id, local_date) で種別の
        次元を持たないので、種別ごとは走行履歴（:Table:`usage_events`）から取る。
        """
        try:
            from nous.config.settings import get_settings
            from nous.services.orchestrator import get_ledger, today_jst

            ledger = get_ledger()
            day = today_jst()
            owners = {job["owner_id"] for job in ledger.jobs()}
            workers = get_settings().workers
            return JSONResponse(
                {
                    "day": day,
                    "usage": {owner: ledger.usage(owner, day) for owner in sorted(owners)},
                    "budget": {
                        owner: ledger.budget_report(
                            owner,
                            daily_tokens=workers.scheduler_daily_tokens,
                            daily_wakeups=workers.scheduler_daily_wakeups,
                            local_date=day,
                        )
                        for owner in sorted(owners)
                    },
                    "jobs": ledger.jobs(),
                    "leases": ledger.leases(status="active"),
                }
            )
        except Exception as exc:
            logger.exception("orchestrator_status failed: %s", exc)
            return JSONResponse({"error": "Internal server error"}, status_code=500)

    @mcp.custom_route("/api/orchestrator/tick", methods=["POST"])
    async def orchestrator_tick(request: Request) -> JSONResponse:
        """手で1巡回す（``workers.scheduler_enabled`` のときだけ）。

        戻り値の ``jobs`` が「起床→作業→予算超過で停止」の観測記録そのもの。
        """
        from nous.config.settings import get_settings

        settings = get_settings()
        if not settings.workers.scheduler_enabled:
            return JSONResponse(
                {"error": "workers.scheduler_enabled is false"},
                status_code=409,
            )

        try:
            body = await request.json()
        except (json.JSONDecodeError, TypeError):
            body = {}
        if not isinstance(body, dict):
            body = {}

        from nous.application.workers.scheduler_worker import run_once
        from nous.config.settings import get_settings as _settings

        ticks = body.get("max_ticks", 1)
        try:
            max_ticks = max(1, min(_MAX_TICKS, int(ticks)))
        except (TypeError, ValueError):
            max_ticks = 1

        workers = _settings().workers
        try:
            out: dict[str, Any] = run_once(
                body.get("owners") or None,
                max_ticks=max_ticks,
                # 常駐 Scheduler と同じ上限を使う。渡さないと DEFAULT_*(2M/24) に落ち、
                # 同じ台帳に二つの違う上限が並走する。
                daily_tokens=workers.scheduler_daily_tokens,
                daily_wakeups=workers.scheduler_daily_wakeups,
            )
            return JSONResponse(out)
        except Exception as exc:
            logger.exception("orchestrator_tick failed: %s", exc)
            return JSONResponse({"error": str(exc)[:500]}, status_code=500)
