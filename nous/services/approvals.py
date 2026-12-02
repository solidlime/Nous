"""承認キュー — ``runtime/orchestrator.sqlite`` の ``approvals``（S6-4 / kanban #190）。

計画書 16.3・16.5 の規則だけを持つ薄い口。口は2つで、役割が違う:

- ワーカー側: 承認を**求める**（request）
- 管理側: 承認を**決める**（decide）と**着地させる**（claim_for_merge）

行は不変。差し替えは新しい行（16.3）。``claim_for_merge`` が diff_hash を照合するのが
この台帳の存在理由で、承認した diff と違うものを着地させない（D3）。
"""

from __future__ import annotations

import uuid
from contextlib import closing
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from nous.infrastructure.logging.structured import get_logger
from nous.services.inbox import _aware, _iso

if TYPE_CHECKING:
    import sqlite3

    from nous.services.orchestrator import OrchestratorLedger

logger = get_logger(__name__)

#: 承認の期限の既定（24h）。人間が寝ている間に承認待ちが溜まり続けないようにする。
DEFAULT_TTL_SECONDS = 86400.0

#: 状態の語彙（16.5）。merged は着地済みの終状態。
STATUS_PENDING, STATUS_APPROVED, STATUS_REJECTED, STATUS_MERGED, STATUS_EXPIRED = (
    "pending",
    "approved",
    "rejected",
    "merged",
    "expired",
)

#: decide で受ける決定（allow → approved / deny → rejected）。
DECISIONS = {"allow": STATUS_APPROVED, "deny": STATUS_REJECTED}


class ApprovalNotFound(RuntimeError):  # noqa: N818 — 計画書 16.5 の語（NotFound で確定）
    """未知の approval_id。"""


class AlreadyDecided(RuntimeError):  # noqa: N818 — 計画書 16.5 の語（Decided）
    """決定済みの行を決定しようとした。行は不変なので上書きしない（16.3）。"""


class Expired(RuntimeError):  # noqa: N818 — 計画書 16.5 の語
    """期限切れ。承認待ちは TTL で失効し、pending には戻さない（16.5）。"""


class NotApproved(RuntimeError):  # noqa: N818 — 計画書 16.5 の語
    """承認されていない行は着地させない。"""


class HashMismatch(RuntimeError):  # noqa: N818 — 計画書 16.5 の語
    """diff_hash が承認時と違う。承認した diff ではないので着地させない（D3）。"""


class ApprovalService:
    """``approvals`` の薄い口。台帳（``OrchestratorLedger``）と同じ DB を共有する。"""

    def __init__(self, ledger: OrchestratorLedger | None = None) -> None:
        # 省略時はプロセスの台帳（get_ledger）を見る。HTTP の口は台帳を組み立てない。
        if ledger is None:
            from nous.services.orchestrator import get_ledger

            ledger = get_ledger()
        self.ledger = ledger

    # ---------------------------------------------------------------- 請求
    def request(
        self,
        job_id: str,
        project: str,
        base_commit: str,
        diff_hash: str,
        tree_hash: str,
        patch_ref: str,
        summary: str,
        ttl_seconds: float | None = None,
        now: datetime | None = None,
    ) -> str:
        """行を1つ作り ``approval_id`` を返す。同一 job_id の pending があれば既存を返す。

        ``approvals_pending_job`` は部分一意索引なので、二重 request は
        ``INSERT OR IGNORE`` で弾かれ、引き直すと既存の行が返る。新しい行を作らせない。
        """
        moment = _aware(now)
        approval_id = uuid.uuid4().hex
        ttl = DEFAULT_TTL_SECONDS if ttl_seconds is None else ttl_seconds
        with self.ledger._tx() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO approvals "
                "(approval_id, job_id, project, base_commit, diff_hash, tree_hash, patch_ref, summary, "
                "status, reviewer, decided_at, expires_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)",
                (
                    approval_id,
                    job_id,
                    project,
                    base_commit,
                    diff_hash,
                    tree_hash,
                    patch_ref,
                    summary,
                    STATUS_PENDING,
                    _iso(moment + timedelta(seconds=ttl)),
                    _iso(moment),
                ),
            )
            row = conn.execute(
                "SELECT approval_id FROM approvals WHERE job_id = ? AND status = ?",
                (job_id, STATUS_PENDING),
            ).fetchone()
        created = str(row["approval_id"]) if row is not None else approval_id
        if created == approval_id:
            logger.debug("approvals 請求 job=%s project=%s id=%s", job_id, project, approval_id)
        return created

    # ---------------------------------------------------------------- 決定
    def decide(self, approval_id: str, decision: str, reviewer: str, now: datetime | None = None) -> dict[str, Any]:
        """pending → approved / rejected。決定済みは AlreadyDecided、期限切れは Expired。

        期限の判定は ``expire()`` の巡回を待たず、ここでも行う。掃除が回る前の
        数分間に決定が通ると、16.5 の「期限切れは失効」が窓の分だけ破れる。
        """
        status = DECISIONS.get(decision)
        if status is None:
            raise ValueError(f"decision が不正: {decision}（allow/deny）")
        moment = _aware(now)
        with self.ledger._tx() as conn:
            row = self._fetch(conn, approval_id)
            if row is None:
                raise ApprovalNotFound(approval_id)
            self._assert_open(row, moment)
            conn.execute(
                "UPDATE approvals SET status = ?, reviewer = ?, decided_at = ? WHERE approval_id = ?",
                (status, reviewer, _iso(moment), approval_id),
            )
            updated = self._fetch(conn, approval_id)
        return dict(updated) if updated is not None else dict(row)

    # ---------------------------------------------------------------- 参照
    def get(self, approval_id: str) -> dict[str, Any] | None:
        with closing(self.ledger._connect()) as conn:
            row = self._fetch(conn, approval_id)
        return dict(row) if row is not None else None

    def pending(
        self,
        project: str | None = None,
        *,
        include_all: bool = False,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """未決定の承認待ち。既定は指定 project のみ、``include_all`` で横断（8章）。

        期限を過ぎた行は返さない。``expire()`` が確定させるまでの数分間、
        画面に「まだ決められる」行として出さないため。
        """
        clauses = ["status = ?", "expires_at > ?"]
        params: list[Any] = [STATUS_PENDING, _iso(now)]
        if not include_all and project:
            clauses.append("project = ?")
            params.append(project)
        with closing(self.ledger._connect()) as conn:
            # pi-lens-ignore: python-sql-injection — where は静的な節の連結で、値は params にバインド
            # nosec B608 — clauses はリテラル節だけを積み、値は第二引数の params。
            rows = conn.execute(
                f"SELECT * FROM approvals WHERE {' AND '.join(clauses)} ORDER BY created_at, rowid",  # nosec B608
                tuple(params),
            ).fetchall()
        return [dict(row) for row in rows]

    # ---------------------------------------------------------------- 失効
    def expire(self, now: datetime | None = None) -> list[str]:
        """期限を過ぎた pending を expired で確定させる（16.5）。pending には戻さない。"""
        moment_iso = _iso(now)
        with self.ledger._tx() as conn:
            rows = conn.execute(
                "SELECT approval_id FROM approvals WHERE status = ? AND expires_at <= ?",
                (STATUS_PENDING, moment_iso),
            ).fetchall()
            ids = [str(row["approval_id"]) for row in rows]
            if ids:
                conn.executemany(
                    "UPDATE approvals SET status = ?, decided_at = ? WHERE approval_id = ?",
                    [(STATUS_EXPIRED, moment_iso, approval_id) for approval_id in ids],
                )
        return ids

    # ---------------------------------------------------------------- 着地
    def claim_for_merge(self, approval_id: str, diff_hash: str) -> dict[str, Any]:
        """着地の前提を確かめて行を返す（D3）。実在の git 操作はここではやらない。

        ``approved`` でない、または diff_hash が承認時と違えば通さない。**状態は変えない** ——
        実際の merge が失敗した行を merged にしては、承認を食い潰すことになる。
        """
        with closing(self.ledger._connect()) as conn:
            row = self._fetch(conn, approval_id)
        if row is None:
            raise ApprovalNotFound(approval_id)
        if row["status"] != STATUS_APPROVED:
            raise NotApproved(f"{approval_id} は {row['status']}（approved ではない）")
        if str(row["diff_hash"]) != diff_hash:
            raise HashMismatch(f"{approval_id}: 承認時の diff と違う")
        return dict(row)

    def mark_merged(self, approval_id: str) -> dict[str, Any]:
        """approved → merged。着地が済んだ行だけがここへ来る。"""
        with self.ledger._tx() as conn:
            cursor = conn.execute(
                "UPDATE approvals SET status = ? WHERE approval_id = ? AND status = ?",
                (STATUS_MERGED, approval_id, STATUS_APPROVED),
            )
            if cursor.rowcount != 1:
                raise NotApproved(f"{approval_id} は approved ではない")
            row = self._fetch(conn, approval_id)
        return dict(row) if row is not None else {}

    # ---------------------------------------------------------------- 内部
    @staticmethod
    def _fetch(conn: sqlite3.Connection, approval_id: str) -> sqlite3.Row | None:
        row: sqlite3.Row | None = conn.execute(
            "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
        ).fetchone()
        return row

    @staticmethod
    def _assert_open(row: sqlite3.Row, moment: datetime) -> None:
        """決定してよい行か。終状態は AlreadyDecided、期限切れは Expired。"""
        status = str(row["status"])
        if status == STATUS_EXPIRED:
            raise Expired(str(row["approval_id"]))
        if status != STATUS_PENDING:
            raise AlreadyDecided(f"{row['approval_id']} は {status}")
        if str(row["expires_at"]) <= _iso(moment):
            raise Expired(f"{row['approval_id']} は期限切れ（{row['expires_at']}）")
