"""承認キューのモデル向けツール — approval(op=request|decide|merge)（S6-4 / 12.5.9）。

**op の権限クラスをまたがない**（12.5.9）。``request`` はワーカーが自分の作業の承認を
求めるときの口で、``decide`` / ``merge` は人間・管理側の口。モデル面から判断だけを
差し替えられると、承認キューは「自分で承認する箱」になり意味を失う。判断と着地は
HTTP の口（``/api/dev/approvals/{id}/decide|merge``）にだけ開ける。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from nous.api.mcp._envelope import ToolErrorCode, tool_error, tool_ok

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext

OPS = ("request", "decide", "merge")

#: モデル面から呼べる op。decide / merge は管理側（HTTP）だけ。
MODEL_OPS = ("request",)


def _service():
    from nous.services.approvals import ApprovalService
    from nous.services.orchestrator import get_ledger

    return ApprovalService(get_ledger())


async def _tool_approval(
    ctx: AppContext,
    persona: str,
    op: str,
    job_id: str = "",
    project: str = "",
    base_commit: str = "",
    diff_hash: str = "",
    tree_hash: str = "",
    patch_ref: str = "",
    summary: str = "",
    approval_id: str = "",
    decision: str = "",
) -> str:
    """承認キュー。モデル面で使えるのは request だけ（12.5.9 の権限クラス）。

    request: 作業の diff（``diff_hash``・``tree_hash``・``patch_ref``）を固定して承認を待つ。
    同一 job_id に pending があれば既存の approval_id を返す（行を増やさない）。
    decide / merge は管理側（HTTP）の口。モデルからは呼べない。
    """
    if op not in OPS:
        return tool_error(ToolErrorCode.VALIDATION_ERROR, f"op が不正: {op}（{'|'.join(OPS)}）")
    if op not in MODEL_OPS:
        # 権限クラスを越える op は「無い」として断る。案内だけ HTTP の口に向ける。
        return tool_error(
            ToolErrorCode.VALIDATION_ERROR,
            f"{op} は管理側の口（/api/dev/approvals/{{id}}）にある。モデル面からは呼べない",
            op=op,
        )
    missing = [
        name
        for name, value in (
            ("job_id", job_id),
            ("project", project),
            ("base_commit", base_commit),
            ("diff_hash", diff_hash),
            ("tree_hash", tree_hash),
            ("patch_ref", patch_ref),
            ("summary", summary),
        )
        if not value
    ]
    if missing:
        return tool_error(ToolErrorCode.VALIDATION_ERROR, f"{', '.join(missing)} が必要", op=op)
    try:
        created = _service().request(job_id, project, base_commit, diff_hash, tree_hash, patch_ref, summary)
    except Exception as exc:  # 台帳が落ちたら envelope で返す（例外は投げない）
        return tool_error(ToolErrorCode.INTERNAL, str(exc)[:500], op=op)
    return tool_ok({"approval_id": created}, op=op)


__all__ = ["MODEL_OPS", "OPS", "_tool_approval"]
