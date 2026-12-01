"""GET /api/orchestrator/status と POST /api/orchestrator/tick（kanban #188）。

観測口は**読むだけ**、起床の口は ``workers.scheduler_enabled`` のときだけ開く——
この2点が崩れると、誰でも予算を焼ける（計画書 5章の上限が無意味になる）。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from starlette.requests import Request

from nous.api.http.routers import orchestrator
from nous.application.workers import scheduler_worker
from nous.services.orchestrator import (
    DEFAULT_DAILY_WAKEUPS,
    OrchestratorLedger,
    reset_ledger_cache,
)

pytestmark = pytest.mark.unit

if TYPE_CHECKING:
    from collections.abc import Iterator


def _request(body: dict[str, Any] | None = None) -> Request:
    payload = json.dumps(body or {}).encode()
    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": payload, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/orchestrator/tick",
        "headers": [],
        "query_string": b"",
    }
    return Request(scope, receive)


class _FakeMCP:
    """``mcp.custom_route`` の登録を捕まえるだけの器。"""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], Any] = {}

    def custom_route(self, path: str, methods: list[str]):
        def deco(fn):
            for method in methods:
                self.routes[(method, path)] = fn
            return fn

        return deco


@pytest.fixture
def routes() -> dict[tuple[str, str], Any]:
    mcp = _FakeMCP()
    orchestrator.register_orchestrator_routes(mcp)
    return mcp.routes


@pytest.fixture
def ledger(tmp_path, monkeypatch) -> Iterator[OrchestratorLedger]:
    """ルートも run_once も ``get_ledger()`` を引くので、そこを差し替える。

    ``data_root`` は実物（本番の台帳）を指すため、fixture で作った台帳を
    ``get_ledger`` 経由で見せないと、テストだけ別のファイルを見ることになる。
    """
    led = OrchestratorLedger(tmp_path / "orchestrator.sqlite")
    monkeypatch.setattr("nous.services.orchestrator.get_ledger", lambda *a, **k: led)
    monkeypatch.setattr("nous.application.workers.scheduler_worker.get_ledger", lambda *a, **k: led)
    reset_ledger_cache()
    yield led
    reset_ledger_cache()


async def test_status_lists_usage_jobs_and_leases(routes, ledger):
    ledger.add_job("wakeup:herta:2026-12-01", "wakeup", "herta")
    ledger.record_usage("herta", tokens=42, wakeups=1)

    resp = await routes[("GET", "/api/orchestrator/status")](_request())
    body = json.loads(bytes(resp.body))

    assert resp.status_code == 200
    assert body["usage"]["herta"]["tokens"] == 42
    assert [j["owner_id"] for j in body["jobs"]] == ["herta"]
    assert body["leases"] == []


async def test_status_is_read_only(routes, ledger):
    """観測口は予算を1も動かさない。"""
    resp = await routes[("GET", "/api/orchestrator/status")](_request())
    body = json.loads(bytes(resp.body))
    assert all(v["tokens"] == 0 and v["wakeups"] == 0 for v in body["usage"].values())


async def test_tick_refused_when_scheduler_disabled(routes, monkeypatch):
    """既定（scheduler_enabled=false）では起床の口は 409。"""
    from nous.config.settings import get_settings

    monkeypatch.setattr(get_settings().workers, "scheduler_enabled", False)

    resp = await routes[("POST", "/api/orchestrator/tick")](_request())

    assert resp.status_code == 409


async def test_tick_runs_until_budget_stops(routes, ledger, monkeypatch):
    """有効時は「起床→作業→予算超過で停止」が HTTP 越しに観測できる（フェーズ3の完了条件）。"""
    from nous.config.settings import get_settings

    monkeypatch.setattr(get_settings().workers, "scheduler_enabled", True)
    monkeypatch.setattr(scheduler_worker.SchedulerWorker, "_assert_awake", lambda self, owner, now, **_: None)

    resp = await routes[("POST", "/api/orchestrator/tick")](_request({"owners": ["herta"], "max_ticks": 30}))
    body = json.loads(bytes(resp.body))

    assert resp.status_code == 200
    statuses = [e["status"] for e in body["jobs"]]
    assert statuses.count("done") == DEFAULT_DAILY_WAKEUPS, statuses
    assert statuses[-1] == "deferred", statuses
    assert body["usage"]["herta"]["wakeups"] == 24


async def test_tick_clamps_max_ticks(routes, ledger, monkeypatch):
    """max_ticks は上限で切る（暴走の歯止め）。"""
    from nous.config.settings import get_settings

    monkeypatch.setattr(get_settings().workers, "scheduler_enabled", True)
    monkeypatch.setattr(scheduler_worker.SchedulerWorker, "_assert_awake", lambda self, owner, now, **_: None)

    calls: list[int] = []

    def fake_run_once(*_a, **kwargs):
        calls.append(kwargs.get("max_ticks", 0))
        return {"jobs": [], "usage": {}, "day": "2026-12-01"}

    # router は関数内 import で scheduler_worker の属性を実行時に見る。差し替えるのは1本だけ。
    import nous.application.workers.scheduler_worker as sw

    monkeypatch.setattr(sw, "run_once", fake_run_once)

    await routes[("POST", "/api/orchestrator/tick")](_request({"max_ticks": 10_000}))

    assert calls == [orchestrator._MAX_TICKS]
