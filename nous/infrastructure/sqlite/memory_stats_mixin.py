from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from nous.domain.shared.errors import RepositoryError
from nous.domain.shared.result import Failure, Result, Success
from nous.domain.shared.time_utils import format_iso, get_now, parse_iso
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from nous.domain.memory.entities import Memory

logger = get_logger(__name__)


class MemoryStatsMixin:
    """Mixin providing paginated queries, stats, search logging, and smart queries."""

    # 合成先 (SQLiteRepository / MemoryCrudMixin) が提供する属性・メソッドの宣言。
    _db: Any

    if TYPE_CHECKING:

        @staticmethod
        def _active_where() -> str: ...

        def _row_to_memory(self, row: Any) -> Memory: ...

    # ------------------------------------------------------------------
    # Paginated queries (dashboard)
    # ------------------------------------------------------------------

    def find_with_pagination(
        self,
        page: int = 1,
        per_page: int = 20,
        tag: str | None = None,
        query: str | None = None,
        sort_order: str = "desc",
        offset: int | None = None,
    ) -> Result[tuple[list[Memory], int], RepositoryError]:
        """Return paginated memories with optional filtering.

        Returns (memories, total_count) tuple.
        """
        conditions: list[str] = [self._active_where()]
        params: list[str] = []

        if tag:
            conditions.append("tags LIKE ?")
            # JSON 配列の完全一致。`%{tag}%` だと work が homework/network に当たる。
            params.append(f'%"{tag}"%')
        if query:
            conditions.append("content LIKE ?")
            params.append(f"%{query}%")

        where_clause = " WHERE " + " AND ".join(conditions)
        order = "ASC" if sort_order.lower() == "asc" else "DESC"

        # pi-lens-ignore: python-sql-injection -- where_clause is internal constants, values bound via params
        count_row = self._db.execute(
            f"SELECT COUNT(*) as cnt FROM memories{where_clause}",  # noqa: S608  # nosec B608 — variables are placeholder-protected, safe against SQL injection
            params,
        ).fetchone()
        total_count: int = count_row["cnt"]

        sql_offset = max(0, offset) if offset is not None else (max(page, 1) - 1) * per_page
        # pi-lens-ignore: python-sql-injection -- order/where are allowlisted internal fragments, values bound
        rows = self._db.execute(
            f"SELECT * FROM memories{where_clause} ORDER BY updated_at {order} LIMIT ? OFFSET ?",  # order whitelisted; where_clause internally built; params bound  # nosec B608
            [*params, per_page, sql_offset],
        ).fetchall()

        return Success(([self._row_to_memory(r) for r in rows], total_count))

    def get_by_tags(self, tags: list[str], include_consumed: bool = False) -> Result[list[Memory], RepositoryError]:
        """Get memories that contain ALL specified tags."""
        if not tags:
            return Success([])
        match_conditions = ["tags LIKE ?" for _ in tags]
        params = [f'%"{t}"%' for t in tags]
        all_conditions = [self._active_where(), *match_conditions]
        if not include_consumed:
            all_conditions.append("last_consumed_at IS NULL")
        where = " AND ".join(all_conditions)
        # pi-lens-ignore: python-sql-injection -- where built from internal conditions, values bound
        rows = self._db.execute(
            f"SELECT * FROM memories WHERE {where} ORDER BY updated_at DESC",  # where built from internal conditions; params bound  # nosec B608
            params,
        ).fetchall()
        return Success([self._row_to_memory(r) for r in rows])

    def get_by_tag_groups(
        self,
        groups: list[list[str]],
        include_consumed: bool = False,
    ) -> Result[dict[tuple[str, ...], list[Memory]], RepositoryError]:
        """Fetch multiple AND-tag groups in a single SQLite scan.

        Returns a mapping keyed by ``tuple(group)`` preserving ``updated_at DESC``
        order within each group.
        """
        valid_groups = [tuple(t for t in g if t) for g in groups if g and any(g)]
        if not valid_groups:
            return Success({})
        or_clauses: list[str] = []
        params: list[str] = []
        for grp in valid_groups:
            and_clause = " AND ".join("tags LIKE ?" for _ in grp)
            or_clauses.append(f"({and_clause})")
            params.extend(f'%"{t}"%' for t in grp)
        all_conditions = [self._active_where(), f"({' OR '.join(or_clauses)})"]
        if not include_consumed:
            all_conditions.append("last_consumed_at IS NULL")
        where = " AND ".join(all_conditions)
        # pi-lens-ignore: python-sql-injection -- where built from internal constants; values bound via params
        rows = self._db.execute(
            f"SELECT * FROM memories WHERE {where} ORDER BY updated_at DESC",  # nosec B608
            params,
        ).fetchall()
        out: dict[tuple[str, ...], list[Memory]] = {grp: [] for grp in valid_groups}
        for row in rows:
            mem = self._row_to_memory(row)
            mem_tags = set(mem.tags or ())
            for grp in valid_groups:
                if all(t in mem_tags for t in grp):
                    out[grp].append(mem)
        return Success(out)

    # ------------------------------------------------------------------
    # Smart recent + Search log + Gap alert
    # ------------------------------------------------------------------

    def find_smart_recent(self, limit: int = 8) -> Result[list[Memory], RepositoryError]:
        """Get memories ranked by importance * recency * strength."""
        rows = self._db.execute(
            f"""
            SELECT m.*,
                m.importance * 0.4 +
                (1.0 / (1.0 + (julianday('now') - julianday(m.created_at)) * 0.1)) * 0.3 +
                COALESCE(ms.strength, 0.5) * 0.3 AS smart_score
            FROM memories m
            LEFT JOIN memory_strength ms ON m.key = ms.memory_key
            WHERE {self._active_where()}
            ORDER BY smart_score DESC
            LIMIT ?
            """,  # values bound via sqlite params; identifiers from internal constants  # nosec B608
            (limit,),
        ).fetchall()
        return Success([self._row_to_memory(r) for r in rows])

    def log_search(self, query: str, mode: str, result_count: int) -> Result[None, RepositoryError]:
        """Log a search query for topic detection."""
        try:
            self._db.execute(
                "INSERT INTO search_log (query, mode, result_count, searched_at) VALUES (?, ?, ?, datetime('now'))",
                (query, mode, result_count),
            )
            return Success(None)
        except Exception as e:
            logger.error("Failed to log search: %s", e)
            return Failure(RepositoryError(str(e)))

    def record_memory_feedback(
        self, query: str | None, key: str | None, kind: str, note: str | None = None
    ) -> Result[int, RepositoryError]:
        """Append a feedback/zero-hit row (#416)."""
        from nous.domain.shared.time_utils import format_iso, get_now

        if query is not None:
            query = query[:2000]
        if note is not None:
            note = note[:1000]
        try:
            cur = self._db.execute(
                "INSERT INTO memory_feedback (created_at, query, key, kind, note) VALUES (?, ?, ?, ?, ?)",
                (format_iso(get_now()), query, key, kind, note),
            )
            self._db.commit()
            return Success(int(cur.lastrowid))
        except Exception as e:
            logger.error("Failed to record memory feedback: %s", e)
            return Failure(RepositoryError(str(e)))

    def get_recent_searches(self, limit: int = 5) -> Result[list[dict], RepositoryError]:
        """Get recent search queries."""
        rows = self._db.execute(
            "SELECT query, mode, result_count, searched_at FROM search_log ORDER BY searched_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return Success([dict(r) for r in rows])

    def get_memory_index(self) -> Result[dict, RepositoryError]:
        """Get compressed memory index for context snapshot."""
        total = self._db.execute(
            f"SELECT COUNT(*) as cnt FROM memories WHERE {self._active_where()}"  # values bound via params; identifiers from internal constants  # nosec B608
        ).fetchone()["cnt"]  # values bound via sqlite params; identifiers from internal constants  # nosec B608

        tag_rows = self._db.execute(f"""
            SELECT tags FROM memories WHERE {self._active_where()} AND tags IS NOT NULL AND tags != '' AND tags != '[]'
        """).fetchall()  # values bound via sqlite params; identifiers from internal constants  # nosec B608
        tag_dist: dict[str, int] = {}
        for row in tag_rows:
            try:
                tags = json.loads(row["tags"]) if isinstance(row["tags"], str) else row["tags"]
                if isinstance(tags, list):
                    for t in tags:
                        tag_dist[t] = tag_dist.get(t, 0) + 1
            except (json.JSONDecodeError, TypeError):
                pass
        top_tags = sorted(tag_dist.items(), key=lambda x: x[1], reverse=True)[:10]

        emotion_rows = self._db.execute(f"""
            SELECT emotion, COUNT(*) as cnt FROM memories
            WHERE {self._active_where()} AND emotion IS NOT NULL AND emotion != ''
            GROUP BY emotion ORDER BY cnt DESC
        """).fetchall()  # values bound via sqlite params; identifiers from internal constants  # nosec B608
        emotion_dist = [(r["emotion"], r["cnt"]) for r in emotion_rows[:8]]
        emotion_others = max(0, len(emotion_rows) - 8)

        from datetime import timedelta

        from nous.domain.shared.time_utils import format_iso, get_now

        cutoff = format_iso(get_now() - timedelta(days=365))
        timeline_rows = self._db.execute(
            f"""
            SELECT strftime('%Y-%m', created_at) as month, COUNT(*) as cnt
            FROM memories
            WHERE {self._active_where()} AND created_at >= ?
            GROUP BY month ORDER BY month
        """,  # values bound via sqlite params; identifiers from internal constants  # nosec B608
            (cutoff,),
        ).fetchall()
        timeline = [(r["month"], r["cnt"]) for r in timeline_rows]

        high_imp = self._db.execute(
            f"SELECT COUNT(*) as cnt FROM memories WHERE {self._active_where()} AND importance >= 0.8"  # values bound via sqlite params; identifiers from internal constants  # nosec B608
        ).fetchone()["cnt"]

        return Success(
            {
                "total": total,
                "top_tags": top_tags,
                "emotion_dist": emotion_dist,
                "emotion_others": emotion_others,
                "timeline": timeline,
                "high_importance_count": high_imp,
            }
        )

    def find_relationship_highlights(self, limit: int = 5) -> Result[list, RepositoryError]:
        """Find important relationship-related memories."""
        rows = self._db.execute(
            f"""
            SELECT * FROM memories
            WHERE importance >= 0.7
            AND {self._active_where()}
            AND (
                tags LIKE '%relationship%'
                OR tags LIKE '%first_meeting%'
                OR tags LIKE '%milestone%'
                OR tags LIKE '%promise%'
                OR tags LIKE '%important_moment%'
                OR tags LIKE '%nickname%'
                OR tags LIKE '%shared_experience%'
            )
            ORDER BY importance DESC, created_at ASC
            LIMIT ?
        """,  # values bound via sqlite params; identifiers from internal constants  # nosec B608
            (limit,),
        ).fetchall()
        return Success([self._row_to_memory(r) for r in rows])

    def find_top_by_importance(self, limit: int = 15) -> Result[list[Memory], RepositoryError]:
        """Find memories ranked purely by importance descending."""
        rows = self._db.execute(
            f"SELECT * FROM memories WHERE {self._active_where()} ORDER BY importance DESC LIMIT ?",  # values bound via sqlite params; identifiers from internal constants  # nosec B608
            (limit,),
        ).fetchall()
        return Success([self._row_to_memory(r) for r in rows])

    def mark_consumed(self, keys: list[str]) -> Result[int, RepositoryError]:
        """Mark one-shot memories as consumed (idempotent: only NULL rows are stamped)."""
        unique_keys = list(dict.fromkeys(k for k in keys if isinstance(k, str) and k))
        if not unique_keys:
            return Success(0)
        now_iso = format_iso(get_now())
        updated = 0
        try:
            self._db.execute("BEGIN IMMEDIATE")
            for i in range(0, len(unique_keys), 500):
                chunk = unique_keys[i : i + 500]
                placeholders = ",".join("?" for _ in chunk)
                # pi-lens-ignore: python-sql-injection -- placeholders is internal '?' list, values bound via params
                cur = self._db.execute(
                    f"UPDATE memories SET last_consumed_at = ? WHERE key IN ({placeholders}) AND last_consumed_at IS NULL",  # nosec B608
                    [now_iso, *chunk],
                )
                updated += max(0, int(cur.rowcount or 0))
            self._db.commit()
            return Success(updated)
        except Exception as e:
            self._db.rollback()
            logger.error("mark_consumed failed: %s", e)
            return Failure(RepositoryError(str(e)))

    def record_recall(self, keys: list[str], *, min_interval_seconds: int = 600) -> Result[int, RepositoryError]:
        """Record recall events for existing memories, gated by spacing interval."""
        unique_keys = list(dict.fromkeys(k for k in keys if isinstance(k, str) and k))
        if not unique_keys:
            return Success(0)
        now = get_now()
        now_iso = format_iso(now)
        updated = 0
        try:
            self._db.execute("BEGIN IMMEDIATE")
            for key in unique_keys:
                last_row = self._db.execute(
                    "SELECT last_recall FROM memory_strength WHERE memory_key = ?", (key,)
                ).fetchone()
                if last_row is not None and last_row["last_recall"]:
                    try:
                        last = parse_iso(str(last_row["last_recall"]))
                        if last.tzinfo is None:
                            last = last.replace(tzinfo=now.tzinfo)
                        if abs((now - last).total_seconds()) < min_interval_seconds:
                            continue
                    except Exception:
                        logger.debug("record_recall: unparseable last_recall for %s", key, exc_info=True)
                exists = self._db.execute("SELECT 1 FROM memories WHERE key = ?", (key,)).fetchone()
                if exists is None:
                    continue
                self._db.execute(
                    """
                    INSERT INTO memory_strength (memory_key, strength, stability, recall_count, last_recall)
                    VALUES (?, 1.0, 1.15, 1, ?)
                    ON CONFLICT(memory_key) DO UPDATE SET
                        recall_count = COALESCE(recall_count, 0) + 1,
                        stability = MIN(10.0, COALESCE(stability, 1.0) * 1.15),
                        strength = MIN(1.0, COALESCE(strength, 1.0) + 0.15 * (1.0 - COALESCE(strength, 1.0))),
                        last_recall = excluded.last_recall
                    """,
                    (key, now_iso),
                )
                self._db.execute(
                    "UPDATE memories SET access_count = COALESCE(access_count, 0) + 1, last_accessed = ? WHERE key = ?",
                    (now_iso, key),
                )
                updated += 1
            self._db.commit()
            return Success(updated)
        except Exception as e:
            self._db.rollback()
            logger.error("record_recall failed: %s", e)
            return Failure(RepositoryError(str(e)))

    def record_unused_injection(
        self,
        keys: list[str],
        *,
        min_interval_seconds: int = 600,
        decay_factor: float = 0.88,
        floor: float = 0.15,
    ) -> Result[int, RepositoryError]:
        """Decay strength for injected memories that the reply did not reference."""
        unique_keys = list(dict.fromkeys(k for k in keys if isinstance(k, str) and k))
        if not unique_keys:
            return Success(0)
        now = get_now()
        now_iso = format_iso(now)
        updated = 0
        try:
            self._db.execute("BEGIN IMMEDIATE")
            for key in unique_keys:
                last_row = self._db.execute(
                    "SELECT last_utility FROM memory_strength WHERE memory_key = ?", (key,)
                ).fetchone()
                if last_row is not None and last_row["last_utility"]:
                    try:
                        last = parse_iso(str(last_row["last_utility"]))
                        if last.tzinfo is None:
                            last = last.replace(tzinfo=now.tzinfo)
                        if abs((now - last).total_seconds()) < min_interval_seconds:
                            continue
                    except Exception:
                        logger.debug("record_unused_injection: unparseable last_utility for %s", key, exc_info=True)
                exists = self._db.execute("SELECT 1 FROM memories WHERE key = ?", (key,)).fetchone()
                if exists is None:
                    continue
                initial = max(floor, round(1.0 * decay_factor, 6))
                self._db.execute(
                    """
                    INSERT INTO memory_strength (memory_key, strength, stability, recall_count, last_utility)
                    VALUES (?, ?, 1.0, 0, ?)
                    ON CONFLICT(memory_key) DO UPDATE SET
                        strength = MAX(?, COALESCE(strength, 1.0) * ?),
                        last_utility = excluded.last_utility
                    """,
                    (key, initial, now_iso, floor, decay_factor),
                )
                updated += 1
            self._db.commit()
            return Success(updated)
        except Exception as e:
            self._db.rollback()
            logger.error("record_unused_injection failed: %s", e)
            return Failure(RepositoryError(str(e)))

    def get_strengths(self, keys: list[str]) -> Result[dict[str, dict[str, Any]], RepositoryError]:
        """Fetch memory_strength rows by key in chunks."""
        unique_keys = list(dict.fromkeys(k for k in keys if isinstance(k, str) and k))
        if not unique_keys:
            return Success({})
        result: dict[str, dict[str, Any]] = {}
        try:
            for i in range(0, len(unique_keys), 500):
                chunk = unique_keys[i : i + 500]
                placeholders = ",".join("?" for _ in chunk)
                # pi-lens-ignore: python-sql-injection -- placeholders is internal '?' list, values bound via params
                rows = self._db.execute(
                    f"SELECT memory_key, strength, stability, recall_count, last_recall FROM memory_strength WHERE memory_key IN ({placeholders})",  # nosec B608
                    chunk,
                ).fetchall()
                for row in rows:
                    result[row["memory_key"]] = {
                        "strength": float(row["strength"]) if row["strength"] is not None else 1.0,
                        "stability": float(row["stability"]) if row["stability"] is not None else 1.0,
                        "recall_count": int(row["recall_count"]) if row["recall_count"] is not None else 0,
                        "last_recall": row["last_recall"],
                    }
            return Success(result)
        except Exception as e:
            logger.error("get_strengths failed: %s", e)
            return Failure(RepositoryError(str(e)))
