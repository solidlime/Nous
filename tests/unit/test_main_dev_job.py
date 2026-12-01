"""``main._run_dev_job`` の busy 経路（カード #190 / ルアン・メェイの指摘）。

開発ワーカーは同時1（計画書 12.5.3）。lease を誰かが握っているとき ``run_worker`` は
``WorkerBusy`` を投げる。かつてここは ``{"action": "busy"}`` の**正常結果**に変換されて
いたので、run_cycle が「成功」と見て ``JOB_DONE`` で閉じ、依頼が黙って消えた。
``QuietHoursError``（＝失敗ではなく後回し）に投げ直すことで、PENDING のまま次の巡回へ
回る。ここはその一段目だけを固定する（スケジューラ側の扱いは
``tests/unit/test_scheduler_worker.py::test_quiet_defer_keeps_dev_pending_at_the_next_cycle``）。
"""

from __future__ import annotations

import pytest

from nous.application.workers.scheduler_worker import QuietHoursError
from nous.main import _run_dev_job
from nous.services import dev_worker


def test_worker_busy_becomes_a_deferral_not_a_result(monkeypatch: pytest.MonkeyPatch) -> None:
    def busy(job: dict) -> dict:
        raise dev_worker.WorkerBusy("worker:dev は使用中")

    monkeypatch.setattr(dev_worker, "run_worker", busy)

    with pytest.raises(QuietHoursError) as excinfo:
        _run_dev_job({"job_id": "dev:demo:1", "owner_id": "herta"})

    assert "worker busy" in str(excinfo.value), "原因が result_ref から読めない"


def test_successful_run_is_returned_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    """後回しの例外が、正常な結果まで飲み込んでいないこと。"""
    expected = {"action": "diff_ready", "approval_id": "ap-1", "diff_hash": "ab" * 32}
    monkeypatch.setattr(dev_worker, "run_worker", lambda job: expected)

    assert _run_dev_job({"job_id": "dev:demo:2"}) == expected
