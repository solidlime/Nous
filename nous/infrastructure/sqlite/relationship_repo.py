"""相手ごとの関係値（計画書 12.5.7、カード #207）。

``relationship_status`` はペルソナ全体で1本の文字列なので、相手が複数いる場面で
「誰への感情か」が混ざる。ここは ``(owner_id, peer_id)`` の組で持ち、向きは片方向
（A→B と B→A は別の行）。テーブルは ``persona/{p}/db/memory.sqlite`` に置く。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nous.domain.shared.time_utils import format_iso, get_now

if TYPE_CHECKING:
    from nous.infrastructure.sqlite.connection import SQLiteConnection


def _clamp(value: int) -> int:
    """0..100 に丸める。CHECK 制約で INSERT が落ちる前にここで整える。

    DB 側の CHECK は最後の砦なので残すが、LLM 抽出の粗い値をそのまま流すと
    1 件の抽出失敗で記憶化のターンごと落ちる。境界はここで吸収する。
    """
    return max(0, min(100, int(value)))


class RelationshipRepository:
    """``relationships`` の読み書き（新しいテーブルは増やさない）。"""

    def __init__(self, connection: SQLiteConnection) -> None:
        self._conn = connection

    @property
    def _db(self):
        return self._conn.get_memory_db()

    def upsert(
        self,
        owner_id: str,
        peer_id: str,
        *,
        trust: int | None = None,
        affinity: int | None = None,
        status: str | None = None,
        evidence_episode: str | None = None,
        source_event_id: str | None = None,
    ) -> None:
        """1組を更新する。``None`` の項目は既存値を保つ（部分更新）。

        新規なら既定 50/50 で作る。``updated_at`` は常に今。
        """
        now = format_iso(get_now())
        trust_v = None if trust is None else _clamp(trust)
        affinity_v = None if affinity is None else _clamp(affinity)
        # INSERT 側は NOT NULL なので COALESCE で既定を入れる。UPDATE 側は同じ値を使うと
        # 部分更新が潰れるので、元の値を保つよう excluded ではなく旧値を参照する。
        self._db.execute(
            """
            INSERT INTO relationships
                (owner_id, peer_id, trust, affinity, status, evidence_episode, source_event_id, updated_at)
            VALUES (?, ?, COALESCE(?, 50), COALESCE(?, 50), COALESCE(?, ''), ?, ?, ?)
            ON CONFLICT(owner_id, peer_id) DO UPDATE SET
                trust            = COALESCE(?, relationships.trust),
                affinity         = COALESCE(?, relationships.affinity),
                status           = COALESCE(?, relationships.status),
                evidence_episode = COALESCE(?, relationships.evidence_episode),
                source_event_id  = COALESCE(?, relationships.source_event_id),
                updated_at       = excluded.updated_at
            """,
            (
                owner_id,
                peer_id,
                trust_v,
                affinity_v,
                status,
                evidence_episode,
                source_event_id,
                now,
                trust_v,
                affinity_v,
                status,
                evidence_episode,
                source_event_id,
            ),
        )
        self._db.commit()

    def for_peer(self, owner_id: str, peer_id: str) -> dict[str, Any] | None:
        """1組を取る。無ければ ``None``。"""
        row = self._db.execute(
            "SELECT owner_id, peer_id, trust, affinity, status, evidence_episode, updated_at "
            "FROM relationships WHERE owner_id = ? AND peer_id = ?",
            (owner_id, peer_id),
        ).fetchone()
        return dict(row) if row is not None else None

    def recent(self, owner_id: str, limit: int = 5) -> list[dict[str, Any]]:
        """更新の新しい順。件数は暴走の歯止め。"""
        rows = self._db.execute(
            "SELECT owner_id, peer_id, trust, affinity, status, evidence_episode, updated_at "
            "FROM relationships WHERE owner_id = ? ORDER BY updated_at DESC LIMIT ?",
            (owner_id, int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]
