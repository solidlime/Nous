"""予算とコストの可視化（S6-8 / kanban #209、計画書 16.4）。

固定するのは3点:

1. **種別ごとの消費**が見えること（台帳は (agent_id, local_date) で種別の次元を持たない）
2. **実額が載っていない走行**（ハンドラが usage を返さなかった）が 0 と区別できること
   ——ここを潰さないと、請求だけが増えて台帳が黙る（16.4 の穴）
3. 同じ kind が短時間に走り続けたら**止まる**こと（#189 で inbox の永久再武装を踏んだ型）

``_tokens_of`` の 0 と None の区別が要の一つなので、そこは単体で固定する。
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from nous.application.workers import scheduler_worker
from nous.application.workers.scheduler_worker import (
    JOB_FAILED,
    SchedulerWorker,
    register_scheduler_jobs,
)
from nous.services.orchestrator import (
    LOOP_MAX_RUNS,
    LOOP_WINDOW_SECONDS,
    OrchestratorLedger,
    today_jst,
)

T0 = datetime(2026, 12, 1, 12, 0, 0)


@pytest.fixture
def awake(monkeypatch):
    """静穏時間と自律フラグの判定を素通しにする。"""
    monkeypatch.setattr(SchedulerWorker, "_assert_awake", lambda self, owner, now, **_: None)


@pytest.fixture
def ledger(tmp_path) -> OrchestratorLedger:
    return OrchestratorLedger(tmp_path / "orch.sqlite")


# ---------------------------------------------------------------- 種別ごとの集計
def test_usage_is_aggregated_per_job_kind(ledger):
    """同じ人形でも、種別が違えば別の行に集計される。"""
    ledger.record_usage("herta", tokens=100, wakeups=1, kind="activity")
    ledger.record_usage("herta", tokens=50, wakeups=1, kind="activity")
    ledger.record_usage("herta", tokens=7, wakeups=1, kind="inbox")

    by_kind = ledger.usage_by_kind("herta")

    assert by_kind["activity"] == {"runs": 2, "tokens": 150, "wakeups": 2, "unreported": 0}
    assert by_kind["inbox"] == {"runs": 1, "tokens": 7, "wakeups": 1, "unreported": 0}


def test_kind_less_usage_still_lands_in_the_wallet(ledger):
    """kind を渡さない記録は財布にだけ入る（既存の呼び元を壊さない）。"""
    ledger.record_usage("herta", tokens=42, wakeups=1)

    assert ledger.usage("herta")["tokens"] == 42
    assert ledger.usage_by_kind("herta") == {}


def test_wallet_is_not_double_counted_by_kind_events(ledger):
    """種別の履歴は財布を書き換えない（集計を書き戻すと履歴を失う）。"""
    ledger.record_usage("herta", tokens=10, wakeups=1, kind="activity")
    ledger.record_usage("herta", tokens=10, wakeups=1, kind="inbox")

    assert ledger.usage("herta")["tokens"] == 20
    assert sum(v["tokens"] for v in ledger.usage_by_kind("herta").values()) == 20


# ---------------------------------------------------------------- 実額の穴
def test_unreported_run_is_not_confused_with_zero_spend(ledger):
    """``reported=False`` は 0 トークンではなく「実額不明」として数える。"""
    ledger.record_usage("herta", tokens=0, wakeups=1, kind="activity", reported=False)
    ledger.record_usage("herta", tokens=0, wakeups=1, kind="activity", reported=True)

    row = ledger.usage_by_kind("herta")["activity"]

    assert row["runs"] == 2
    assert row["tokens"] == 0
    assert row["unreported"] == 1, "実額不明の走行が 0 払いとして黙っている"


def test_tokens_of_distinguishes_missing_usage_from_zero():
    """``_tokens_of`` は usage を返さないハンドラで None（0 ではない）。"""
    assert scheduler_worker._tokens_of({"usage": {"total_tokens": 0}}) == 0
    assert scheduler_worker._tokens_of({"tokens": 0}) == 0
    assert scheduler_worker._tokens_of({"action": "did nothing"}) is None
    assert scheduler_worker._tokens_of(None) is None
    assert scheduler_worker._tokens_of("not a dict") is None
    assert scheduler_worker._tokens_of({"usage": {"total_tokens": 12}}) == 12


def test_handler_without_usage_is_recorded_as_unreported(awake, ledger):
    """usage を返さないハンドラが走っても、黙って 0 払いにならない。"""
    worker = SchedulerWorker(ledger, daily_wakeups=5)
    worker.on("wakeup", lambda job: {"action": "looked around"})
    register_scheduler_jobs(ledger, ["herta"], T0)

    worker.run_cycle(T0)

    row = ledger.usage_by_kind("herta")["wakeup"]
    assert row["runs"] == 1
    assert row["unreported"] == 1


def test_handler_with_zero_usage_is_not_unreported(awake, ledger):
    """usage.total_tokens=0 を明示するハンドラは「実額不明」ではない。"""
    worker = SchedulerWorker(ledger, daily_wakeups=5)
    worker.on("wakeup", lambda job: {"usage": {"total_tokens": 0}})
    register_scheduler_jobs(ledger, ["herta"], T0)

    worker.run_cycle(T0)

    assert ledger.usage_by_kind("herta")["wakeup"]["unreported"] == 0


# ---------------------------------------------------------------- 可視化
def test_budget_report_shows_ratio_and_exhaustion(ledger):
    """予算の使用率と枯渇が 1 つの読み口から見える。"""
    ledger.record_usage("herta", tokens=80, wakeups=2, kind="activity")

    report = ledger.budget_report("herta", daily_tokens=100, daily_wakeups=4)

    assert report["tokens"] == 80
    assert report["token_ratio"] == 0.8
    assert report["wake_ratio"] == 0.5
    assert report["exhausted"] is False
    assert report["by_kind"]["activity"]["tokens"] == 80
    assert report["unreported_runs"] == 0


def test_budget_report_reports_exhaustion(ledger):
    ledger.record_usage("herta", tokens=100, wakeups=1)

    assert ledger.budget_report("herta", daily_tokens=100, daily_wakeups=4)["exhausted"] is True


def test_budget_report_counts_unreported_runs(ledger):
    ledger.record_usage("herta", tokens=0, kind="activity", reported=False)
    ledger.record_usage("herta", tokens=0, kind="inbox", reported=False)

    assert ledger.budget_report("herta")["unreported_runs"] == 2


def test_budget_report_is_read_only(ledger):
    """観測口は何も起こさない（読んだだけで使用量が動かない）。"""
    ledger.record_usage("herta", tokens=5, wakeups=1, kind="activity")
    before = ledger.usage("herta")

    ledger.budget_report("herta")

    assert ledger.usage("herta") == before


# ---------------------------------------------------------------- 無限ループ検出
def test_recent_runs_counts_within_the_window(ledger):
    ledger.record_usage("herta", kind="activity")
    ledger.record_usage("herta", kind="activity")
    ledger.record_usage("herta", kind="inbox")

    assert ledger.recent_runs("activity", LOOP_WINDOW_SECONDS) == 2
    assert ledger.recent_runs("inbox", LOOP_WINDOW_SECONDS) == 1


def test_loop_guard_stops_a_kind_that_runs_too_often(awake, ledger):
    """窓の中で上限回数走った kind は、次のジョブを走らせずに failed で止める。

    周期の設定ミスや再武装の誤りで予算だけが消えるのを、走行履歴から検出する。
    """
    # 窓の中に上限回ぶんの履歴を作る（実走させると 20 回かかる）。
    for _ in range(LOOP_MAX_RUNS):
        ledger.record_usage("herta", tokens=1, wakeups=1, kind="wakeup")

    ran: list[str] = []
    worker = SchedulerWorker(ledger, daily_wakeups=99)
    worker.on("wakeup", lambda job: ran.append(job["job_id"]) or {"tokens": 1})
    register_scheduler_jobs(ledger, ["herta"], T0)

    batch = worker.run_cycle(T0)

    assert ran == [], "ループ検出が効いていない（ハンドラが走った）"
    assert [e["status"] for e in batch] == ["failed"]
    assert batch[0]["reason"] == f"loop:{LOOP_MAX_RUNS}"
    assert ledger.jobs(owner_id="herta")[0]["status"] == JOB_FAILED


def test_loop_guard_lets_a_normal_kind_through(awake, ledger):
    """上限未満なら普通に走る（誤検出しない）。"""
    for _ in range(LOOP_MAX_RUNS - 1):
        ledger.record_usage("herta", tokens=1, wakeups=1, kind="wakeup")

    ran: list[str] = []
    worker = SchedulerWorker(ledger, daily_wakeups=99)
    worker.on("wakeup", lambda job: ran.append(job["job_id"]) or {"tokens": 1})
    register_scheduler_jobs(ledger, ["herta"], T0)

    batch = worker.run_cycle(T0)

    assert len(ran) == 1
    assert [e["status"] for e in batch] == ["done"]


def test_loop_guard_does_not_count_other_kinds(awake, ledger):
    """別の kind の履歴は、その kind の判定に混ぜない。"""
    for _ in range(LOOP_MAX_RUNS):
        ledger.record_usage("herta", tokens=1, wakeups=1, kind="inbox")

    ran: list[str] = []
    worker = SchedulerWorker(ledger, daily_wakeups=99)
    worker.on("wakeup", lambda job: ran.append(job["job_id"]) or {"tokens": 1})
    register_scheduler_jobs(ledger, ["herta"], T0)

    worker.run_cycle(T0)

    assert len(ran) == 1, "inbox の履歴が wakeup の判定に漏れている"


def test_job_id_is_recorded_for_attribution(ledger):
    """どのジョブが焼いたかが履歴から辿れる。"""
    ledger.record_usage("herta", tokens=3, wakeups=1, kind="activity", job_id="activity:herta:2026-12-01")

    with ledger._connect() as conn:  # noqa: SLF001 — 履歴の列を直接見る唯一の口
        row = conn.execute("SELECT job_id FROM usage_events").fetchone()

    assert row["job_id"] == "activity:herta:2026-12-01"


def test_day_boundary_is_jst(ledger):
    """種別ごとの集計も JST のカレンダー日で切る（16.3 と同じ規則）。"""
    day = today_jst()
    ledger.record_usage("herta", tokens=1, kind="activity", local_date=day)

    assert day in ledger.budget_report("herta")["day"]
    assert ledger.usage_by_kind("herta", "1999-01-01") == {}


def test_recent_runs_uses_the_given_moment(ledger):
    """窓の基準は引数の時刻（テストが実時計に依存しない）。"""
    ledger.record_usage("herta", kind="activity")

    assert ledger.recent_runs("activity", LOOP_WINDOW_SECONDS) == 1
    # 履歴は「今」なので、10年後から見れば窓の外。
    assert ledger.recent_runs("activity", LOOP_WINDOW_SECONDS, datetime.now() + timedelta(days=3650)) == 0


def test_budget_report_marks_near_limit_as_warn(ledger):
    """上限に近づいたら level=warn（見る側に閾値の解釈を持たせない）。"""
    from nous.services.orchestrator import WARN_RATIO

    ledger.record_usage("herta", tokens=int(WARN_RATIO * 100), wakeups=1)

    report = ledger.budget_report("herta", daily_tokens=100, daily_wakeups=50)

    assert report["level"] == "warn"
    assert report["exhausted"] is False


def test_budget_report_marks_comfortable_usage_as_ok(ledger):
    ledger.record_usage("herta", tokens=10, wakeups=1)

    assert ledger.budget_report("herta", daily_tokens=100, daily_wakeups=50)["level"] == "ok"


def test_budget_report_marks_exhausted_over_warn(ledger):
    """枯渇は warn より強い（両方に当たるときは exhausted）。"""
    ledger.record_usage("herta", tokens=100, wakeups=1)

    assert ledger.budget_report("herta", daily_tokens=100, daily_wakeups=50)["level"] == "exhausted"
