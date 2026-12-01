"""承認キュー（S6-4 / kanban #190、計画書 16.3・16.5）。

核心は **diff_hash が変わったら merge を通さない** こと。承認後に中身が差し替わった
行を着地させない、という一点がこの台帳の存在理由。
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import TYPE_CHECKING, cast

import pytest

from nous.services.approvals import (
    AlreadyDecided,
    ApprovalNotFound,
    ApprovalService,
    Expired,
    HashMismatch,
    NotApproved,
)
from nous.services.orchestrator import OrchestratorLedger

pytestmark = pytest.mark.unit

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext

_BASE = "a" * 40


@pytest.fixture
def service(tmp_path) -> ApprovalService:
    return ApprovalService(OrchestratorLedger(tmp_path / "orchestrator.sqlite"))


def _request(service: ApprovalService, job_id: str = "job-1", **over: object) -> str:
    args: dict[str, object] = {
        "project": "nous",
        "base_commit": _BASE,
        "diff_hash": "d" * 64,
        "tree_hash": "t" * 40,
        "patch_ref": "artifacts/job-1.diff",
        "summary": "1行の変更",
    }
    args.update(over)
    return service.request(job_id, **args)  # type: ignore[arg-type]


def test_request_appears_in_pending(service):
    approval_id = _request(service)

    rows = service.pending("nous")

    assert [row["approval_id"] for row in rows] == [approval_id]
    assert rows[0]["status"] == "pending"
    assert rows[0]["diff_hash"] == "d" * 64


def test_second_request_for_same_job_reuses_row(service):
    first = _request(service)
    second = _request(service, diff_hash="e" * 64)

    assert first == second
    assert len(service.pending("nous")) == 1


def test_decide_allow_then_already_decided(service):
    approval_id = _request(service)

    row = service.decide(approval_id, "allow", "madam")

    assert row["status"] == "approved"
    assert row["reviewer"] == "madam"
    with pytest.raises(AlreadyDecided):
        service.decide(approval_id, "allow", "madam")


def test_decide_deny_is_rejected_and_not_mergeable(service):
    approval_id = _request(service)

    assert service.decide(approval_id, "deny", "madam")["status"] == "rejected"
    with pytest.raises(NotApproved):
        service.claim_for_merge(approval_id, "d" * 64)


def test_claim_for_merge_rejects_diff_hash_mismatch(service):
    """完了条件の核心。承認した diff と違う hash では着地させない。"""
    approval_id = _request(service)
    service.decide(approval_id, "allow", "madam")

    with pytest.raises(HashMismatch):
        service.claim_for_merge(approval_id, "f" * 64)

    # 正しい hash なら通る（拒否だけして通らない実装にしない）。
    row = service.claim_for_merge(approval_id, "d" * 64)
    assert row["approval_id"] == approval_id
    assert service.mark_merged(approval_id)["status"] == "merged"


def test_claim_for_merge_requires_approval(service):
    approval_id = _request(service)

    with pytest.raises(NotApproved):
        service.claim_for_merge(approval_id, "d" * 64)
    with pytest.raises(ApprovalNotFound):
        service.claim_for_merge("nope", "d" * 64)


def test_expired_pending_is_confirmed_and_not_decidable(service):
    approval_id = _request(service, ttl_seconds=0)

    assert service.expire() == [approval_id]
    row = service.get(approval_id)
    assert row is not None
    assert row["status"] == "expired"
    with pytest.raises(Expired):
        service.decide(approval_id, "allow", "madam")


def test_decide_after_deadline_is_expired_without_expire_sweep(service):
    """expire() を回していなくても、期限を過ぎた pending は決定できない（16.5）。"""
    approval_id = _request(service, ttl_seconds=0)

    with pytest.raises(Expired):
        service.decide(approval_id, "allow", "madam")


def test_decide_unknown_is_not_found(service):
    with pytest.raises(ApprovalNotFound):
        service.decide("nope", "allow", "madam")


def test_pending_filters_by_project_and_include_all_crosses(service):
    _request(service, "job-a", project="nous")
    _request(service, "job-b", project="other")

    assert [row["job_id"] for row in service.pending("nous")] == ["job-a"]
    assert [row["job_id"] for row in service.pending("nous", include_all=True)] == ["job-a", "job-b"]


def test_pending_hides_rows_past_deadline(service):
    from nous.domain.shared.time_utils import get_now

    _request(service, "job-old", ttl_seconds=60, now=get_now() - timedelta(hours=2))
    _request(service, "job-new")

    assert [row["job_id"] for row in service.pending("nous")] == ["job-new"]


class TestToolApproval:
    """モデル面の ``approval`` ツール（12.5.9: op の権限クラスをまたがない）。"""

    async def _call(self, tmp_path, monkeypatch, op: str, **kwargs) -> dict:
        from nous.api.mcp._tools_approval import _tool_approval

        led = OrchestratorLedger(tmp_path / "orchestrator.sqlite")
        monkeypatch.setattr("nous.services.orchestrator.get_ledger", lambda *a, **k: led)
        raw: str = await _tool_approval(
            cast("AppContext", None),  # request は ctx を使わない（型だけ満たす）
            "011",
            op,
            job_id="job-1",
            project="nous",
            base_commit="a" * 40,
            diff_hash="d" * 64,
            tree_hash="t" * 40,
            patch_ref="artifacts/job-1.patch",
            summary="1行",
            **kwargs,
        )
        body: dict = json.loads(raw)
        return body

    async def test_request_creates_approval(self, tmp_path, monkeypatch):
        body = await self._call(tmp_path, monkeypatch, "request")

        assert body["ok"] is True
        assert len(body["data"]["approval_id"]) == 32

    async def test_decide_is_refused_from_model_surface(self, tmp_path, monkeypatch):
        """モデルから承認の判断は下せない（自分で承認する箱にしない）。"""
        body = await self._call(tmp_path, monkeypatch, "decide", approval_id="x", decision="allow")

        assert body["ok"] is False
        assert body["error"]["code"] == "VALIDATION_ERROR"

    async def test_unknown_op_is_refused(self, tmp_path, monkeypatch):
        body = await self._call(tmp_path, monkeypatch, "merge")

        assert body["ok"] is False
