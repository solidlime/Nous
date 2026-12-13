"""Scheduler（kanban #188）の単体テスト。

固定するのは計画書 フェーズ3 の完了条件「指定頻度で起床し、上限に達すると止まる」。

``_assert_awake`` は実在の persona を ``AppContextRegistry`` から引くため、単体テストでは
必ず差し替える（ここで見たいのは起床の予算と再武装の算術であって、persona の在否ではない）。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from nous.application.workers.scheduler_worker import (
    JOB_DONE,
    JOB_FAILED,
    JOB_PENDING,
    QuietHoursError,
    SchedulerWorker,
    register_scheduler_jobs,
    restrict_wakeup_owners,
    run_once,
)
from nous.services.orchestrator import DEFAULT_DAILY_TOKENS, OrchestratorLedger, today_jst

T0 = datetime(2026, 12, 1, 12, 0, 0)
#: 再帰テスト用。上限に当たらない程度に大きい値。
MIN_WAKEUPS = 32


@pytest.fixture
def awake(monkeypatch):
    """静穏時間と自律フラグの判定を素通しにする（既定は「起こしてよい」）。"""
    monkeypatch.setattr(SchedulerWorker, "_assert_awake", lambda self, owner, now, **_: None)


@pytest.fixture
def ledger(tmp_path) -> OrchestratorLedger:
    return OrchestratorLedger(tmp_path / "orch.sqlite")


def _run_until_stopped(worker: SchedulerWorker, ticks: int = 10) -> tuple[int, list[dict]]:
    """``ticks`` 回まで1時間ずつ進め、止まった（deferred）時点で抜ける。"""
    done = 0
    events: list[dict] = []
    for tick in range(ticks):
        batch = worker.run_cycle(T0 + timedelta(hours=tick))
        events.extend(batch)
        done += sum(1 for e in batch if e["status"] == "done")
        if any(e["status"] == "deferred" for e in batch):
            break
    return done, events


def test_recurs_on_period_until_wakeup_limit(awake, ledger):
    """recur() を設定すると、1回ごとに次の回へ再武装し、上限で止まる。"""
    worker = SchedulerWorker(ledger, daily_wakeups=3)
    seen: list[str] = []
    worker.on("wakeup", lambda job: seen.append(job["job_id"]) or {"tokens": 10})
    worker.recur("wakeup", timedelta(hours=1))
    register_scheduler_jobs(ledger, ["herta"], T0)

    done, events = _run_until_stopped(worker)

    assert done == 3, f"上限3回で止まるはずが {done} 回起きた"
    assert len(seen) == 3
    assert events[-1]["status"] == "deferred"


def test_token_budget_stops_before_wakeup_budget(awake, ledger):
    """回数が残っていても、トークン上限を超えたら止まる。"""
    worker = SchedulerWorker(ledger, daily_tokens=100, daily_wakeups=99)
    worker.on("wakeup", lambda job: {"tokens": 60})
    worker.recur("wakeup", timedelta(hours=1))
    register_scheduler_jobs(ledger, ["herta"], T0)

    done, _ = _run_until_stopped(worker)

    # 60 → 120。2回目は起きるが、3回目は check_budget で止まる。
    assert done == 2
    assert ledger.usage("herta")["tokens"] == 120


def test_budget_is_per_owner_not_shared(awake, ledger):
    """予算は owner ごと。1体が使い切っても他は起きる。"""
    worker = SchedulerWorker(ledger, daily_wakeups=1)
    worker.on("wakeup", lambda job: {"tokens": 0})
    register_scheduler_jobs(ledger, ["herta", "persona"], T0)

    done = [e for e in worker.run_cycle(T0) if e["status"] == "done"]
    assert len(done) == 2


def test_no_handler_does_not_spend_budget(ledger):
    """ハンドラ未登録の kind は claim すらしない（予算も消費しない）。"""
    worker = SchedulerWorker(ledger)
    register_scheduler_jobs(ledger, ["herta"], T0)

    assert worker.run_cycle(T0) == []
    assert ledger.usage("herta")["wakeups"] == 0


def test_quiet_hours_defers_without_spending_budget(monkeypatch, ledger):
    """静穏時間は deferred。予算を消費せず、ジョブは翌日へ送られる（捨てない）。"""

    def asleep(self, owner, now, **kwargs):
        raise QuietHoursError("night")

    monkeypatch.setattr(SchedulerWorker, "_assert_awake", asleep)
    worker = SchedulerWorker(ledger)
    worker.on("wakeup", lambda job: {"tokens": 0})
    register_scheduler_jobs(ledger, ["herta"], T0)

    batch = worker.run_cycle(T0)

    assert [e["status"] for e in batch] == ["deferred"]
    assert ledger.usage("herta")["wakeups"] == 0
    row = ledger.jobs(owner_id="herta")[0]
    assert row["status"] == JOB_PENDING
    assert row["next_run_at"] > T0.isoformat(), "翌日へ送られていない"


def test_handler_error_is_retried_then_fails(awake, ledger):
    """ハンドラの例外は上限まで再試行し、超えたら failed で確定する。

    1回目から failed にすると、レート制限のような一過性の失敗で
    その persona は二度と起きなくなる。
    """
    from nous.application.workers.scheduler_worker import MAX_ATTEMPTS

    def boom(job):
        raise RuntimeError("nope")

    worker = SchedulerWorker(ledger)
    worker.on("wakeup", boom)
    register_scheduler_jobs(ledger, ["herta"], T0)

    first = worker.run_cycle(T0)
    assert first[0]["status"] == "deferred"
    assert ledger.jobs(owner_id="herta")[0]["status"] == JOB_PENDING

    # 上限まで失敗させる（attempts は claim のたびに増える）
    for day in range(1, MAX_ATTEMPTS + 1):
        worker.run_cycle(T0 + timedelta(days=day))
    assert ledger.jobs(owner_id="herta")[0]["status"] == JOB_FAILED


def test_external_kind_is_not_run_twice(awake, ledger):
    """外部 worker が担当すると宣言した kind は Scheduler が触らない（二重起動の防止）。"""
    worker = SchedulerWorker(ledger)
    worker.on("activity", lambda job: {"tokens": 0})
    worker.set_external_owner("activity", "ActivityWorker")
    register_scheduler_jobs(ledger, ["herta"], T0, kind="activity")

    assert worker.run_cycle(T0) == []
    assert ledger.jobs(owner_id="herta")[0]["status"] == JOB_PENDING


def test_run_once_observes_wakeup_then_stop(monkeypatch, ledger):
    """run_once は「起床→作業→予算超過で停止」を1呼び出しで観測できる形。"""
    monkeypatch.setattr(SchedulerWorker, "_assert_awake", lambda self, owner, now, **_: None)

    out = run_once(
        ["herta"],
        ledger=ledger,
        now=T0,
        daily_wakeups=2,
        period=timedelta(hours=1),
        max_ticks=10,
    )

    statuses = [e["status"] for e in out["jobs"]]
    assert statuses.count("done") == 2
    assert statuses[-1] == "deferred"
    assert out["usage"]["herta"]["wakeups"] == 2


def test_run_once_with_handler_records_every_owner(monkeypatch, ledger):
    monkeypatch.setattr(SchedulerWorker, "_assert_awake", lambda self, owner, now, **_: None)
    seen: list[str] = []

    def handler(job):
        seen.append(str(job["owner_id"]))
        return {"tokens": 5}

    out = run_once(
        ["herta", "persona"],
        ledger=ledger,
        now=T0,
        daily_wakeups=4,
        period=timedelta(minutes=30),
        handler=handler,
        max_ticks=10,
    )

    assert sorted(set(seen)) == ["herta", "persona"]
    assert out["jobs"][0]["status"] == "done"


# ---- ルアン・メェイ REVIEW (card #188) の BLOCK 指摘を固定する回帰網 ----


def test_today_jst_does_not_roll_over_after_15_jst():
    """指摘1: aware な JST に +9h すると 15時以降が翌日になる（実測で踏んだ）。"""
    from zoneinfo import ZoneInfo

    from nous.services.orchestrator import today_jst

    for hour in (0, 9, 14, 15, 23):
        moment = datetime(2026, 12, 1, hour, 30, tzinfo=ZoneInfo("Asia/Tokyo"))
        assert today_jst(moment) == "2026-12-01", f"JST {hour}:30 が別の日になった"


def test_today_jst_treats_naive_as_utc():
    """naive は UTC とみなす（JST 15:30 = UTC 06:30 は同日）。"""
    from nous.services.orchestrator import today_jst

    assert today_jst(datetime(2026, 12, 1, 6, 30)) == "2026-12-01"
    assert today_jst(datetime(2026, 12, 1, 15, 30)) == "2026-12-02"


def test_restrict_wakeup_owners_filters_by_allow_list():
    names = ["herta", "p1", "router_test"]
    assert restrict_wakeup_owners(names, []) == names
    assert restrict_wakeup_owners(names, None) == names
    assert restrict_wakeup_owners(names, ["herta", "p1"]) == ["herta", "p1"]


def test_owner_policy_closes_out_of_scope_job_without_budget(awake, ledger):
    """allow-list 外の owner は、登録前から台帳に積まれていても起こさない。

    対象外ジョブを「claim 後の handler で skipped」にすると、起床記録と
    再武装だけは残って予算を焼く（REVIEW 指摘）。ここでは claim 前に閉じ、
    使用量が 1 件も記録されないことを固定する。
    """
    worker = SchedulerWorker(ledger, daily_wakeups=99)
    ran: list[str] = []
    worker.on("activity", lambda job: ran.append(str(job["owner_id"])) or {"tokens": 100})
    worker.recur("activity", timedelta(hours=1))
    register_scheduler_jobs(ledger, ["herta", "junk"], T0, kind="activity")

    worker.set_owner_policy(lambda owner: owner == "herta")
    events = worker.run_cycle(T0)

    assert ran == ["herta"]
    assert any(e.get("reason") == "not_in_wakeup_personas" for e in events)
    assert ledger.usage("junk")["wakeups"] == 0, "対象外 owner の起床を予算に数えている"
    junk_job = ledger.job(f"activity:junk:{today_jst(T0)}")
    assert junk_job is not None and junk_job["status"] == JOB_DONE, "閉じていない（再武装され続ける）"


def test_cycle_hook_registers_personas_created_later(awake, ledger):
    """指摘2: registry は遅延生成。起動後に増えた persona を毎巡回で拾うこと。"""
    worker = SchedulerWorker(ledger, daily_wakeups=99)
    worker.on("wakeup", lambda job: {"tokens": 0})
    present: list[str] = []

    def hook():
        from nous.application.workers.scheduler_worker import register_scheduler_jobs

        register_scheduler_jobs(ledger, list(present), T0)

    worker.on_cycle(hook)
    present.append("herta")
    worker.run_cycle(T0)
    assert ledger.jobs(owner_id="herta"), "起動後に増えた persona が積まれていない"


def test_stale_running_job_is_reclaimed(awake, ledger):
    """指摘5: claim したまま死んだジョブを pending に戻す（lease と同じ規則）。

    基準は ``lease_until``（claim 時刻）。``created_at`` で判定すると、1時間後に
    積んだジョブを誤って回収する（created_at は常に「今より前」なので）。
    """
    register_scheduler_jobs(ledger, ["herta"], T0 - timedelta(hours=3))
    job_id = ledger.jobs(owner_id="herta")[0]["job_id"]
    # 期限を過去にして「claim したまま死んだ」状態を作る
    assert ledger.claim_job(job_id, ttl_seconds=-1)

    worker = SchedulerWorker(ledger)
    worker.on("wakeup", lambda job: {"tokens": 0})
    worker.recur("wakeup", timedelta(hours=1))
    worker.run_cycle()

    assert ledger.jobs(owner_id="herta")[0]["status"] in (JOB_PENDING, JOB_DONE)


def test_transient_failure_is_retried_not_dropped(awake, ledger):
    """指摘4: 一時エラーで捨てない。上限までは翌日へ戻す。"""
    from nous.application.workers.scheduler_worker import MAX_ATTEMPTS

    calls: list[str] = []

    def flaky(job):
        calls.append(job["job_id"])
        raise RuntimeError("rate limited")

    worker = SchedulerWorker(ledger)
    worker.on("wakeup", flaky)
    register_scheduler_jobs(ledger, ["herta"], T0)

    batch = worker.run_cycle(T0)

    assert batch[0]["status"] == "deferred", "1回目から failed にすると二度と起きない"
    assert ledger.jobs(owner_id="herta")[0]["status"] == JOB_PENDING
    assert MAX_ATTEMPTS >= 2


def test_recursive_kind_survives_a_transient_failure(awake, ledger):
    """再帰 kind は成功で failed 予算が戻る（claim で数えると数分で枯れる）。

    claim のたびに attempts を増やす実装だと、成功3回の後に1回失敗した時点で
    上限に達して即 failed になる。実際に踏んだ穴。
    """
    from nous.application.workers.scheduler_worker import MAX_ATTEMPTS

    # job_id は登録時の日付で固定される（wakeup:herta:2026-12-01）。
    # 3回目の成功のあと、4回目で1度だけ失敗させる。
    calls = {"n": 0}

    def handler(job):
        calls["n"] += 1
        if calls["n"] == 4:
            raise RuntimeError("rate limited")
        return {"tokens": 0}

    worker = SchedulerWorker(ledger, daily_wakeups=MIN_WAKEUPS)
    worker.on("wakeup", handler)
    worker.recur("wakeup", timedelta(hours=1))
    register_scheduler_jobs(ledger, ["herta"], T0)

    statuses = []
    for day in range(1, 6):
        statuses.extend(e["status"] for e in worker.run_cycle(T0 + timedelta(days=day)))

    assert "deferred" in statuses, statuses
    assert "failed" not in statuses, f"1回の失敗で failed になった: {statuses}"
    assert MAX_ATTEMPTS >= 2


def test_budget_exhaustion_closes_the_day_and_registers_tomorrow(awake, ledger):
    """予算切れはその日を done で閉じ、翌日は on_cycle が新しいジョブを積む。

    翌日 00:05 へ送ると旧ジョブが新しい日の分と起床を奪い合い、jobs 表が
    1日1行/人ずつ永久に増える（実測で踏んだ）。
    """
    worker = SchedulerWorker(ledger, daily_wakeups=2)
    worker.on("wakeup", lambda job: {"tokens": 0})
    worker.recur("wakeup", timedelta(hours=1))
    register_scheduler_jobs(ledger, ["herta"], T0)

    worker.run_cycle(T0)
    worker.run_cycle(T0 + timedelta(hours=1))
    third = worker.run_cycle(T0 + timedelta(hours=2))

    assert third[0]["status"] == "deferred"
    # その日のジョブは閉じている（翌日送りの pending が残らない）
    assert ledger.jobs(owner_id="herta", status=JOB_PENDING) == []


def test_quiet_hours_defers_to_next_cycle_not_midnight(monkeypatch, ledger):
    """静穏時間は次の巡回へ送る。翌日 00:05 は静穏帯に当たり livelock する。"""

    def asleep(self, owner, now, **kwargs):
        raise QuietHoursError("night")

    monkeypatch.setattr(SchedulerWorker, "_assert_awake", asleep)
    worker = SchedulerWorker(ledger)
    worker.on("wakeup", lambda job: {"tokens": 0})
    worker.recur("wakeup", timedelta(hours=1))
    register_scheduler_jobs(ledger, ["herta"], T0)

    worker.run_cycle(T0)

    row = ledger.jobs(owner_id="herta")[0]
    assert row["status"] == JOB_PENDING
    assert row["next_run_at"] == (T0 + timedelta(hours=1)).isoformat(), "翌日 00:05 へ送っている"
    assert row["result_ref"] == "quiet:night", "原因が台帳から読めない"


def test_missing_owner_fails_instead_of_deferring_forever(ledger):
    """存在しない owner のジョブは failed で閉じる。

    ``_assert_awake`` が PersonaNotFoundError を QuietHoursError に潰していたため、
    消えた persona のジョブが毎巡回 defer され続けていた（owner=8085 等の無限滞留）。
    """
    worker = SchedulerWorker(ledger)
    worker.on("wakeup", lambda job: {"tokens": 0})
    ledger.add_job("wakeup:ghost:1", "wakeup", "nonexistent-owner-xyz", next_run_at=T0)

    first = worker.run_cycle(T0)

    assert [e["status"] for e in first] == ["failed"]
    row = ledger.job("wakeup:ghost:1")
    assert row["status"] == JOB_FAILED
    assert row["result_ref"].startswith("owner-unavailable:")
    assert worker.run_cycle(T0 + timedelta(hours=1)) == [], "閉じたジョブを次の巡回で触っている"


def test_reap_marks_failed_after_max_attempts(ledger):
    """計画書 14.4: 期限切れは再 queue、attempts 上限で failed。"""
    from nous.application.workers.scheduler_worker import MAX_ATTEMPTS
    from nous.services.orchestrator import OrchestratorLedger as L

    job_id = "wakeup:herta:2026-12-01"
    ledger.add_job(job_id, "wakeup", "herta", next_run_at=T0)
    assert ledger.claim_job(job_id, ttl_seconds=-1)
    for _ in range(MAX_ATTEMPTS):
        ledger.record_failure(job_id)

    assert isinstance(ledger, L)
    ledger.reap_stale_jobs()

    assert ledger.jobs(owner_id="herta")[0]["status"] == JOB_FAILED


# ---- ルアン・メェイ REVIEW (card #189) の BLOCK 指摘を固定する回帰網 ----


def test_owner_policy_does_not_touch_inbox_or_dev(awake, ledger):
    """allow-list 外の宛先でも、相談の配達（inbox）と人間の依頼（dev）は届ける。

    policy を kind 無差別にすると、実在の persona 宛の consult が DONE で握り潰され
    二度と届かない（``_drain_inbox`` は job_id を INSERT OR IGNORE で積むため復活しない）。
    """
    ran: list[str] = []
    worker = SchedulerWorker(ledger, daily_wakeups=99)
    for kind in ("inbox", "dev"):
        worker.on(kind, lambda job: ran.append(str(job["kind"])) or {"action": "ok"})
    ledger.add_job("inbox:junk:abc", "inbox", "junk", next_run_at=T0)
    ledger.add_job("dev:junk:x", "dev", "junk", next_run_at=T0)
    worker.set_owner_policy(lambda owner: False)

    worker.run_cycle(T0)

    assert sorted(ran) == ["dev", "inbox"], "inbox/dev が allow-list で握り潰された"


def test_inbox_job_closes_after_one_run_and_never_rearms(awake, ledger):
    """指摘2: ``kind="inbox"`` は1回で閉じ、再武装しない。

    相談を ``activity`` のジョブとして積むと、``recur("activity")`` に引かれて
    1件の相談が周期ごとに永久に起床とトークン予算を焼く（実測で踏んだ）。
    ``recur`` を張らない kind は ``_rearm_or_finish`` が ``JOB_DONE`` で閉じる。
    """
    calls: list[str] = []
    worker = SchedulerWorker(ledger, daily_wakeups=99)
    worker.on("inbox", lambda job: calls.append(job["job_id"]) or {"action": "replied"})
    # activity は周期つき。inbox がこれに引っ張られないことを同じ台帳で確かめる。
    worker.recur("activity", timedelta(seconds=60))
    job_id = "inbox:ruan:abc123"
    ledger.add_job(job_id, "inbox", "ruan", next_run_at=T0)

    first = worker.run_cycle(T0)
    assert [e["status"] for e in first] == ["done"]
    assert ledger.job(job_id)["status"] == JOB_DONE

    # 2周目（周期ぶん先）。同じジョブは走らない。
    for tick in range(1, 4):
        worker.run_cycle(T0 + timedelta(seconds=60 * tick))
    assert calls == [job_id], f"inbox ジョブが再武装している: {calls}"
    assert ledger.job(job_id)["status"] == JOB_DONE
    assert [w["job_id"] for w in worker.woken].count(job_id) == 1


def test_dev_job_runs_even_when_autonomy_is_off(monkeypatch, ledger):
    """人間が積んだ開発依頼は、自律設定と静穏時間で止めない。

    実機で踏んだ: テストスタックの herta は ``autonomy_enabled`` が偽で、
    ``/api/dev/task`` で積んだジョブが ``quiet:autonomy disabled`` のまま
    何時間も pending で残った。依頼は自発活動でも通知でもない。
    """

    def refuse(self, owner, now, **kwargs):
        raise QuietHoursError("autonomy disabled")

    monkeypatch.setattr(SchedulerWorker, "_assert_awake", refuse)
    ran: list[str] = []
    worker = SchedulerWorker(ledger)
    worker.on("dev", lambda job: ran.append(job["job_id"]) or {"tokens": 1})
    ledger.add_job("dev:demo:abc", "dev", "herta", target_ref="/tmp/w", next_run_at=T0)

    worker.run_cycle(T0)

    assert ran == ["dev:demo:abc"], "dev ジョブが自律設定で止められている"


def test_inbox_still_respects_quiet_hours(monkeypatch, ledger):
    """dev の例外を inbox に広げていない（静穏帯に他人の相談で叩き起こさない）。"""
    seen: list[dict] = []

    def asleep(self, owner, now, **kwargs):
        seen.append(kwargs)
        raise QuietHoursError("night")

    monkeypatch.setattr(SchedulerWorker, "_assert_awake", asleep)
    worker = SchedulerWorker(ledger)
    worker.on("inbox", lambda job: {"action": "replied"})
    ledger.add_job("inbox:ruan:abc", "inbox", "ruan", next_run_at=T0)

    worker.run_cycle(T0)

    assert seen and seen[0]["respect_autonomy"] is False, "inbox の既存の扱いが変わっている"
    assert ledger.job("inbox:ruan:abc")["status"] == JOB_PENDING


def test_dev_job_budget_exhaustion_defers_instead_of_closing(awake, ledger):
    """予算切れで dev 依頼を DONE にしない（依頼が黙って消える）。"""
    worker = SchedulerWorker(ledger)
    worker.on("dev", lambda job: {"tokens": 1})
    ledger.record_usage("herta", tokens=DEFAULT_DAILY_TOKENS)
    ledger.add_job("dev:demo:zzz", "dev", "herta", target_ref="/tmp/w", next_run_at=T0)

    worker.run_cycle(T0)

    row = ledger.job("dev:demo:zzz")
    assert row["status"] == JOB_PENDING, "予算切れで依頼が閉じている"
    assert row["result_ref"] == "deferred:budget"
    # 翌日 00:05 は新しい予算窓の先頭。dev は静穏時間を飛ばすので livelock しない。
    assert row["next_run_at"] == (T0 + timedelta(days=1)).replace(hour=0, minute=5).isoformat()


def test_quiet_defer_keeps_dev_pending_at_the_next_cycle(ledger):
    """busy を「後回し」にしたとき、依頼が PENDING のまま次サイクルへ移ること（60秒）。

    ``_run_dev`` の WorkerBusy は昔 ``{"action": "busy"}`` の**正常結果**で返っていて、
    run_cycle が成功と見て JOB_DONE で閉じていた（依頼が黙って消える。ルアン・メェイ指摘）。
    ``QuietHoursError`` に投げ直すことで、ここの分岐に乗って PENDING で残る。
    """

    def busy_as_deferred(job: dict) -> dict:
        raise QuietHoursError("worker busy: worker:dev")

    # 静穏時間と自律のゲートは飛ばさせる（dev は元々飛ばすが、この筋書きは busy だけを見たい）。
    worker = SchedulerWorker(ledger)
    worker.on("dev", busy_as_deferred)
    # 予算は残っている（busy で暗礁に乗り上げるだけで、金は使わない）。
    ledger.add_job("dev:demo:busy", "dev", "herta", target_ref="/tmp/w", next_run_at=T0)

    worker.run_cycle(T0)

    row = ledger.job("dev:demo:busy")
    assert row["status"] == JOB_PENDING, "busy で依頼が閉じている"
    assert row["result_ref"] == "quiet:worker busy: worker:dev"
    # recur を張らない kind は既定の 60 秒先へ送る（翌日 00:05 ではない）。
    assert row["next_run_at"] == (T0 + timedelta(seconds=60)).isoformat()
    assert ledger.usage("herta")["wakeups"] == 0, "後回しなのに起床を使っている"


def test_activity_period_does_not_pull_inbox_job(awake, ledger):
    """指摘2: ``recur("activity")`` があっても inbox ジョブの周期は生えない。"""
    worker = SchedulerWorker(ledger, daily_wakeups=99)
    worker.on("inbox", lambda job: {"action": "replied"})
    worker.on("activity", lambda job: {"action": "nothing"})
    worker.recur("activity", timedelta(seconds=60))
    ledger.add_job("inbox:ruan:def456", "inbox", "ruan", next_run_at=T0)

    worker.run_cycle(T0)

    assert "inbox" not in worker._periods, "inbox に周期が生えると永久に起き続ける"


def test_inbox_handler_skips_when_the_row_is_not_pending(awake, ledger, personas):
    personas("herta", "ruan")
    r"""指摘1: 2周目・ack 済みでは起床しない（\`\`skipped\`\` を返して即閉じる）。

    ack は注入時に付くので、同じジョブがもう一度走っても行は pending ではない。
    ここで起きると1件の相談が二度読まれ、トークンも二重に焼ける。
    判定は main.py の \`\`_run_inbox_job\`\` と同じ（公開の口だけで引く）。
    """
    from nous.services.inbox import InboxService

    inbox = InboxService(ledger)
    message_id = inbox.send("herta", ["ruan"], "consult", {"text": "相談"}, now=T0)[0]
    assert inbox.ack(message_id), "前提: 注入時に ack 済み"

    woke: list[str] = []

    def handler(job: dict) -> dict:
        row = next((r for r in inbox.pending_wakeups() if r["message_id"] == message_id), None)
        if row is None:
            return {"action": "skipped", "reason": "not pending"}
        woke.append(message_id)
        return {"action": "replied"}

    worker = SchedulerWorker(ledger, daily_wakeups=99)
    worker.on("inbox", handler)
    job_id = f"inbox:ruan:{message_id}"
    ledger.add_job(job_id, "inbox", "ruan", next_run_at=T0)

    worker.run_cycle(T0)

    assert woke == [], "ack 済みの行で起きている"
    assert ledger.job(job_id)["status"] == JOB_DONE
    assert ledger.job(job_id)["result_ref"] == "skipped"


def test_inbox_handler_wakes_for_a_pending_row(awake, ledger, personas):
    personas("herta", "ruan")
    """対照: pending なら1回だけ起きる（ack は注入側が付ける）。"""
    from nous.services.inbox import InboxService

    inbox = InboxService(ledger)
    message_id = inbox.send("herta", ["ruan"], "consult", {"text": "相談"}, now=T0)[0]
    woke: list[str] = []

    def handler(job: dict) -> dict:
        row = next((r for r in inbox.pending_wakeups() if r["message_id"] == message_id), None)
        if row is None:
            return {"action": "skipped", "reason": "not pending"}
        inbox.ack(message_id)
        woke.append(message_id)
        return {"action": "replied"}

    worker = SchedulerWorker(ledger, daily_wakeups=99)
    worker.on("inbox", handler)
    ledger.add_job(f"inbox:ruan:{message_id}", "inbox", "ruan", next_run_at=T0)

    worker.run_cycle(T0)
    worker.run_cycle(T0 + timedelta(seconds=60))

    assert woke == [message_id]


def test_due_jobs_compare_instants_not_strings(ledger: OrchestratorLedger) -> None:
    """``next_run_at`` と ``now`` のオフセットが違っても期限を正しく判定すること。

    保存は ``get_now()`` の ``+09:00`` 付き ISO。以前は ISO 文字列をそのまま比べて
    いたので、``now`` に UTC を渡すと ``"...+00:00" <= "...+09:00"`` が辞書順で
    嘘になり、期限の来たジョブを丸ごと見落とした（実 HTTP の検証で踏んだ）。
    """
    jst = ZoneInfo("Asia/Tokyo")
    # 04:50 JST = 前日 19:50 UTC。UTC で渡すと文字列では「まだ」に見える時刻。
    ledger.add_job("dev:a:1", "dev", "herta", next_run_at=datetime(2026, 12, 2, 4, 50, tzinfo=jst))

    assert [j["job_id"] for j in ledger.due_jobs(datetime(2026, 12, 1, 19, 51, tzinfo=UTC))] == ["dev:a:1"]
    assert ledger.due_jobs(datetime(2026, 12, 1, 19, 49, tzinfo=UTC)) == []
