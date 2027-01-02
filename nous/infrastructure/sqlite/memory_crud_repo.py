from __future__ import annotations

import json
from typing import Any

from nous.domain.memory.entities import Memory
from nous.domain.shared.errors import RepositoryError
from nous.domain.shared.result import Failure, Result, Success
from nous.domain.shared.time_utils import format_iso, get_now
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.sqlite import fts_tokenize
from nous.infrastructure.sqlite._utils import _parse_json_list

logger = get_logger(__name__)

# audit M1 — interference: 似ているが同一ではない（0.85-0.95）記憶が繰り返し
# 書かれると既存側の interference_count を +1 し、閾値で統合レビューに載せる。
# レビューは新テーブルではなく session_events に残す（背景 worker と同じ作法）。
INTERFERENCE_MERGE_REVIEW_AT = 3
MERGE_REVIEW_EVENT_TYPE = "memory.merge_review"


class MemoryCrudMixin:
    """Mixin providing CRUD operations for SQLiteMemoryRepository."""

    # 合成先 (SQLiteRepository) が提供する属性の型宣言。mypy の混入先誤検知を消す。
    _db: Any

    ALLOWED_FIELDS = frozenset(
        {
            "content",
            "updated_at",
            "tags",
            "importance",
            "emotion",
            "emotion_intensity",
            "physical_state",
            "mental_state",
            "environment",
            "relationship_status",
            "action_tag",
            "source_context",
            "related_keys",
            "summary_ref",
            "equipped_items",
            "access_count",
            "last_accessed",
            "privacy_level",
            "body_state",
            "state_snapped_at",
            "lifecycle_status",
            "last_consumed_at",
            "kind",
            "episodic_time",
            "episodic_place",
            "episodic_people",
            "source_type",
            "confidence",
            "derived_from",
            "valid_from",
            "valid_until",
            "superseded_by",
        }
    )
    """Updatable columns for :meth:`update` (SQL-injection allowlist, oracle Q8)."""

    @staticmethod
    def _active_where() -> str:
        """Return WHERE clause fragment to exclude tombstoned memories."""
        return "lifecycle_status != 'tombstoned'"

    def save(self, memory: Memory) -> Result[str, RepositoryError]:
        """Persist a Memory entity. Returns the memory key on success."""
        try:
            now = format_iso(get_now())
            self._db.execute("BEGIN IMMEDIATE")
            self._db.execute(
                """
                INSERT INTO memories (
                    key, content, created_at, updated_at, tags, importance,
                    emotion, emotion_intensity, physical_state, mental_state,
                    environment, relationship_status, source_context,
                    related_keys, summary_ref, equipped_items, access_count,
                    last_accessed, privacy_level, body_state, state_snapped_at,
                    lifecycle_status, last_consumed_at,
                    kind, episodic_time, episodic_place, episodic_people,
                    source_type, confidence, derived_from,
                    valid_from, valid_until, superseded_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    content = excluded.content,
                    created_at = excluded.created_at,
                    updated_at = excluded.updated_at,
                    tags = excluded.tags,
                    importance = excluded.importance,
                    emotion = excluded.emotion,
                    emotion_intensity = excluded.emotion_intensity,
                    physical_state = excluded.physical_state,
                    mental_state = excluded.mental_state,
                    environment = excluded.environment,
                    relationship_status = excluded.relationship_status,
                    source_context = excluded.source_context,
                    related_keys = excluded.related_keys,
                    summary_ref = excluded.summary_ref,
                    equipped_items = excluded.equipped_items,
                    access_count = excluded.access_count,
                    last_accessed = excluded.last_accessed,
                    privacy_level = excluded.privacy_level,
                    body_state = excluded.body_state,
                    state_snapped_at = excluded.state_snapped_at,
                    lifecycle_status = excluded.lifecycle_status,
                    last_consumed_at = excluded.last_consumed_at,
                    kind = excluded.kind,
                    episodic_time = excluded.episodic_time,
                    episodic_place = excluded.episodic_place,
                    episodic_people = excluded.episodic_people,
                    source_type = excluded.source_type,
                    confidence = excluded.confidence,
                    derived_from = excluded.derived_from,
                    valid_from = excluded.valid_from,
                    valid_until = excluded.valid_until,
                    superseded_by = excluded.superseded_by
                """,
                (
                    memory.key,
                    memory.content,
                    format_iso(memory.created_at),
                    now,
                    json.dumps(memory.tags, ensure_ascii=False),
                    memory.importance,
                    memory.emotion,
                    memory.emotion_intensity,
                    memory.physical_state,
                    memory.mental_state,
                    memory.environment,
                    memory.relationship_status,
                    memory.source_context,
                    json.dumps(memory.related_keys, ensure_ascii=False),
                    memory.summary_ref,
                    memory.equipped_items,
                    memory.access_count,
                    format_iso(memory.last_accessed) if memory.last_accessed else None,
                    memory.privacy_level,
                    json.dumps(memory.body_state, ensure_ascii=False) if memory.body_state else None,
                    format_iso(memory.state_snapped_at) if memory.state_snapped_at else None,
                    memory.lifecycle_status,
                    format_iso(memory.last_consumed_at) if memory.last_consumed_at else None,
                    memory.kind,
                    memory.episodic_time,
                    memory.episodic_place,
                    json.dumps(memory.episodic_people, ensure_ascii=False) if memory.episodic_people else None,
                    memory.source_type,
                    memory.confidence,
                    memory.derived_from,
                    format_iso(memory.valid_from) if memory.valid_from else None,
                    format_iso(memory.valid_until) if memory.valid_until else None,
                    memory.superseded_by,
                ),
            )
            # T4-A: Insert initial memory_strength record so WebUI shows a
            # strength value. 減衰ワーカー廃止後は値が更新されないが、テーブルは
            # 履歴として残す。INSERT OR IGNORE preserves any existing record.
            self._db.execute(
                """
                INSERT OR IGNORE INTO memory_strength (memory_key, strength, stability, recall_count)
                VALUES (?, 1.0, 1.0, 0)
                """,
                (memory.key,),
            )
            self._db.commit()
            self._fts_retokenize(memory.key, memory.content)
            logger.info("Memory saved: %s", memory.key)
            return Success(memory.key)
        except Exception as e:
            self._db.rollback()
            logger.error("Failed to save memory %s: %s", memory.key, e)
            return Failure(RepositoryError(str(e)))

    def note_interference(
        self, key: str, other_key: str, similarity: float, persona: str = "default"
    ) -> Result[int, RepositoryError]:
        """Bump ``interference_count`` for *key* (audit M1).

        When the count reaches ``INTERFERENCE_MERGE_REVIEW_AT`` the pair
        (key, other_key) is queued for merge review as a ``session_events``
        row. One row per pair: summary is deterministic and checked first.
        Best-effort by contract — callers must not let a failure block a write.
        """
        try:
            self._db.execute(
                """
                INSERT INTO memory_strength (memory_key, interference_count)
                VALUES (?, 1)
                ON CONFLICT(memory_key) DO UPDATE SET
                    interference_count = interference_count + 1
                """,
                (key,),
            )
            row = self._db.execute(
                "SELECT interference_count FROM memory_strength WHERE memory_key = ?", (key,)
            ).fetchone()
            count = int(row["interference_count"]) if row is not None else 0
            if count >= INTERFERENCE_MERGE_REVIEW_AT:
                summary = f"merge review: {key} ~ {other_key}"[:200]
                exists = self._db.execute(
                    "SELECT 1 FROM session_events WHERE event_type = ? AND summary = ? LIMIT 1",
                    (MERGE_REVIEW_EVENT_TYPE, summary),
                ).fetchone()
                if exists is None:
                    self._db.execute(
                        """
                        INSERT INTO session_events
                            (session_id, persona, event_type, timestamp, summary, detail, metadata_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            "memory_write",
                            persona,
                            MERGE_REVIEW_EVENT_TYPE,
                            format_iso(get_now()),
                            summary,
                            None,
                            json.dumps(
                                {"keys": [key, other_key], "similarity": similarity, "interference_count": count},
                                ensure_ascii=False,
                            ),
                        ),
                    )
            self._db.commit()
            return Success(count)
        except Exception as e:
            self._db.rollback()
            logger.error("Failed to note interference for %s: %s", key, e)
            return Failure(RepositoryError(str(e)))

    def find_by_key(self, key: str) -> Result[Memory | None, RepositoryError]:
        """Find a single memory by its key."""
        row = self._db.execute("SELECT * FROM memories WHERE key = ?", (key,)).fetchone()
        if row is None:
            return Success(None)
        return Success(self._row_to_memory(row))

    def find_by_keys(self, keys: list[str]) -> Result[dict[str, Memory], RepositoryError]:
        """複数 key を 1 クエリで取得する（ベクトル検索の N+1 回避用）。"""
        if not keys:
            return Success({})
        placeholders = ",".join("?" for _ in keys)
        rows = self._db.execute(
            f"SELECT * FROM memories WHERE key IN ({placeholders})",  # 値は全てバインド; 識別子なし  # nosec B608
            tuple(keys),
        ).fetchall()
        return Success({row["key"]: self._row_to_memory(row) for row in rows})

    def find_by_content_exact(self, content: str) -> Result[Memory | None, RepositoryError]:
        """Find a memory by exact content match (case-insensitive, excludes tombstoned)."""
        row = self._db.execute(
            f"SELECT * FROM memories WHERE LOWER(content) = LOWER(?) AND {self._active_where()} LIMIT 1",  # values bound via sqlite params; identifiers from internal constants  # nosec B608
            (content.strip(),),
        ).fetchone()
        if row is None:
            return Success(None)
        return Success(self._row_to_memory(row))

    def find_recent(self, limit: int = 10, offset: int = 0) -> Result[list[Memory], RepositoryError]:
        """Return the most recently *created* memories with optional pagination offset.

        Ordered by created_at (not updated_at): enrichment/quality edits refresh
        updated_at, and ordering by it would resurface old memories as "recent"
        — the "old memory treated as latest" bug. "Recent" means recently
        experienced, i.e. created.
        """
        rows = self._db.execute(
            f"SELECT * FROM memories WHERE {self._active_where()} ORDER BY created_at DESC LIMIT ? OFFSET ?",  # values bound via sqlite params; identifiers from internal constants  # nosec B608
            (limit, offset),
        ).fetchall()
        return Success([self._row_to_memory(r) for r in rows])

    def update(self, key: str, **kwargs: Any) -> Result[Memory, RepositoryError]:
        """Update specific fields of a memory."""
        unknown = set(kwargs) - self.ALLOWED_FIELDS
        if unknown:
            raise ValueError(f"Unknown memory fields: {sorted(unknown)}")
        try:
            self._db.execute("BEGIN IMMEDIATE")
            existing = self._db.execute("SELECT * FROM memories WHERE key = ?", (key,)).fetchone()
            if existing is None:
                self._db.rollback()
                return Failure(RepositoryError(f"Memory not found: {key}"))

            updates: dict[str, Any] = {}
            for field, value in kwargs.items():
                if field in ("tags", "related_keys"):
                    updates[field] = json.dumps(value, ensure_ascii=False)
                elif field in ("created_at", "updated_at", "last_accessed") and value is not None:
                    updates[field] = format_iso(value) if not isinstance(value, str) else value
                elif field == "lifecycle_status":
                    updates[field] = str(value)
                else:
                    updates[field] = value
            updates["updated_at"] = format_iso(get_now())

            set_clause = ", ".join(f"{k} = ?" for k in updates)
            values = list(updates.values()) + [key]
            self._db.execute(
                f"UPDATE memories SET {set_clause} WHERE key = ?",  # set_clause keys from update kwargs; values bound via params  # nosec B608
                values,
            )

            updated_row = self._db.execute("SELECT * FROM memories WHERE key = ?", (key,)).fetchone()
            self._db.commit()
            if "content" in updates:
                self._fts_retokenize(key, str(updates["content"]))
            else:
                # memories_au トリガが raw の content を入れ直すので、メタ更新でも
                # トークン化をやり直さないと Sudachi 分割が生テキストに戻る (kanban #74)。
                self._fts_retokenize(key, str(updated_row["content"]))
            logger.info("Memory updated: %s", key)
            return Success(self._row_to_memory(updated_row))
        except Exception as e:
            self._db.rollback()
            logger.error("Failed to update memory %s: %s", key, e)
            return Failure(RepositoryError(str(e)))

    def _fts_retokenize(self, key: str, content: str) -> None:
        """Replace the trigger-inserted raw FTS content with Sudachi tokens.

        The FTS sync triggers copy raw text; morpheme-level Japanese queries
        need the segmented form (see ``fts_tokenize``). Best-effort: on failure
        the raw row stays, degrading to the pre-tokenizer behavior.
        """
        try:
            self._db.execute(
                "UPDATE memories_fts SET content = ? WHERE rowid = (SELECT rowid FROM memories WHERE key = ?)",
                (fts_tokenize.tokenize_for_fts(content), key),
            )
            self._db.commit()
        except Exception as e:
            logger.debug("FTS retokenize skipped for %s: %s", key, e)

    def delete(self, key: str) -> Result[None, RepositoryError]:
        """Delete a memory and its strength record."""
        try:
            self._db.execute("BEGIN IMMEDIATE")
            self._db.execute("DELETE FROM memory_strength WHERE memory_key = ?", (key,))
            self._db.execute("DELETE FROM memories WHERE key = ?", (key,))
            self._db.commit()
            logger.info("Memory deleted: %s", key)
            return Success(None)
        except Exception as e:
            self._db.rollback()
            logger.error("Failed to delete memory %s: %s", key, e)
            return Failure(RepositoryError(str(e)))

    _KEY_BATCH = 500  # SQLite の変数上限に収まるチャンク幅

    def delete_many(self, keys: list[str]) -> Result[int, RepositoryError]:
        """物理削除（不可逆）。memories と、それを参照する行を全部消す。

        memories_fts は memories_ad トリガが消すので明示削除しない。
        途中で失敗したら rollback して 0 件として返す（半端な削除を残さない）。
        """
        unique = list(dict.fromkeys(keys))
        deleted = 0
        try:
            # チャンク分割は SQLite のバインド変数上限を避けるためのもので、
            # トランザクションは全チャンクで 1 つ（kanban #77）。途中で commit すると
            # 2 チャンク目で失敗したとき半分だけ消えたまま Failure を返し、
            # 呼び手は「 0 件削除」と誤解する。
            self._db.execute("BEGIN IMMEDIATE")
            for start in range(0, len(unique), self._KEY_BATCH):
                chunk = unique[start : start + self._KEY_BATCH]
                marks = ",".join("?" for _ in chunk)
                sql = f"DELETE FROM memory_strength WHERE memory_key IN ({marks})"  # nosec B608
                self._db.execute(sql, chunk)
                sql = f"DELETE FROM memory_entities WHERE memory_key IN ({marks})"  # nosec B608
                self._db.execute(sql, chunk)
                sql = f"DELETE FROM memory_versions WHERE memory_key IN ({marks})"  # nosec B608
                self._db.execute(sql, chunk)
                sql = f"DELETE FROM memory_links WHERE source_key IN ({marks}) OR target_key IN ({marks})"  # nosec B608
                self._db.execute(sql, [*chunk, *chunk])
                sql = f"DELETE FROM memories WHERE key IN ({marks})"  # nosec B608
                cursor = self._db.execute(sql, chunk)
                deleted += max(0, cursor.rowcount)
            self._db.commit()
        except Exception as e:
            self._db.rollback()
            logger.error("Failed to delete %d memories: %s", len(unique), e)
            return Failure(RepositoryError(str(e)))
        logger.info("Memories deleted: %d", deleted)
        return Success(deleted)

    def find_obsolete(self) -> Result[list[dict], RepositoryError]:
        """Wiki が吸収済み / decay が退けた記憶（key と種別）。

        archived と tombstoned と consolidated（旧 gist）が対象。Zero Inbox では
        これらは物理削除して良いが、**consolidated は Wiki が本文を持っていない**
        （gist は Wiki の topic 候補から除外される）ので、呼び手は消す前に退避すること。

        ``consolidated`` は新規生成がもう起きない（旧 consolidation worker は 2026-11 に撤去）ため、
        この条件は**過去データの掃除専用**。
        """
        rows = self._db.execute(
            "SELECT key, lifecycle_status, source_type FROM memories"
            " WHERE lifecycle_status IN ('archived', 'tombstoned') OR source_type = 'consolidated'"
        ).fetchall()
        return Success(
            [
                {
                    "key": row["key"],
                    "lifecycle_status": row["lifecycle_status"],
                    "source_type": row["source_type"],
                }
                for row in rows
            ]
        )

    def dump_rows(self, keys: list[str]) -> Result[list[dict], RepositoryError]:
        """削除前の退避用に、記憶の中身を読み出す（読み取り専用）。"""
        out: list[dict] = []
        unique = list(dict.fromkeys(keys))
        try:
            for start in range(0, len(unique), self._KEY_BATCH):
                chunk = unique[start : start + self._KEY_BATCH]
                marks = ",".join("?" for _ in chunk)
                rows = self._db.execute(
                    "SELECT key, content, tags, kind, lifecycle_status, source_type, created_at,"
                    " updated_at, importance, source_context FROM memories"
                    f" WHERE key IN ({marks})",  # nosec B608 -- marks are "?" placeholders
                    chunk,
                ).fetchall()
                out.extend(dict(row) for row in rows)
        except Exception as e:
            return Failure(RepositoryError(str(e)))
        return Success(out)

    def count(self) -> Result[int, RepositoryError]:
        """Count total memories."""
        row = self._db.execute(
            f"SELECT COUNT(*) as cnt FROM memories WHERE {self._active_where()}"  # values bound via sqlite params; identifiers from internal constants  # nosec B608
        ).fetchone()
        return Success(row["cnt"])

    def find_all(self) -> Result[list[Memory], RepositoryError]:
        """Return all memories."""
        rows = self._db.execute(
            f"SELECT * FROM memories WHERE {self._active_where()} ORDER BY updated_at DESC"  # values bound via sqlite params; identifiers from internal constants  # nosec B608
        ).fetchall()
        return Success([self._row_to_memory(r) for r in rows])

    def find_changes_since(
        self,
        since_iso: str,
        project: str | None = None,
        limit: int = 100,
        before_ts: str | None = None,
        before_key: str | None = None,
    ) -> Result[list[Memory], RepositoryError]:
        """Rows created or updated since *since_iso*, including tombstoned rows.

        Keyset pagination uses (before_ts, before_key) in DESC time, ASC key order.
        """
        try:
            params: list[Any] = [since_iso, since_iso]
            ts_expr = "COALESCE(updated_at, created_at)"
            where = f"(julianday({ts_expr}) >= julianday(?) OR julianday(created_at) >= julianday(?))"
            if project:
                where += " AND tags LIKE ?"
                params.append(f'%"project:{project}"%')
            if before_ts is not None and before_key is not None:
                where += (
                    f" AND (julianday({ts_expr}) < julianday(?) OR (julianday({ts_expr}) = julianday(?) AND key > ?))"
                )
                params.extend([before_ts, before_ts, before_key])
            params.append(limit + 1)
            rows = self._db.execute(
                f"SELECT * FROM memories WHERE {where}"  # noqa: S608  # nosec B608 — where is internal, values bound
                f" ORDER BY {ts_expr} DESC, key ASC LIMIT ?",
                tuple(params),
            ).fetchall()
            return Success([self._row_to_memory(r) for r in rows])
        except Exception as e:
            logger.error("Failed to query memory changes: %s", e)
            return Failure(RepositoryError(str(e)))

    def find_open_questions(
        self,
        project: str | None = None,
        since_iso: str | None = None,
        limit: int | None = None,
        before_ts: str | None = None,
        before_key: str | None = None,
    ) -> Result[list[Memory], RepositoryError]:
        """SQL-filtered active open-question memories (newest first, key ASC tiebreak)."""
        try:
            ts_expr = "COALESCE(updated_at, created_at)"
            conditions = [self._active_where(), "tags LIKE ?", "source_context LIKE ?"]
            params: list[Any] = ['%"open-question"%', "open-question:%"]
            if project:
                conditions.append("tags LIKE ?")
                params.append(f'%"project:{project}"%')
            if since_iso is not None:
                conditions.append(f"(julianday({ts_expr}) >= julianday(?) OR julianday(created_at) >= julianday(?))")
                params.extend([since_iso, since_iso])
            if before_ts is not None and before_key is not None:
                conditions.append(
                    f"(julianday({ts_expr}) < julianday(?) OR (julianday({ts_expr}) = julianday(?) AND key > ?))"
                )
                params.extend([before_ts, before_ts, before_key])
            sql = (
                "SELECT * FROM memories WHERE "  # nosec B608 — internal conditions
                + " AND ".join(conditions)  # noqa: S608
                + f" ORDER BY {ts_expr} DESC, key ASC"
            )
            if limit is not None:
                sql += " LIMIT ?"
                params.append(limit)
            rows = self._db.execute(sql, tuple(params)).fetchall()
            return Success([self._row_to_memory(r) for r in rows])
        except Exception as e:
            logger.error("Failed to query open questions: %s", e)
            return Failure(RepositoryError(str(e)))

    def tombstone(self, key: str) -> Result[None, RepositoryError]:
        """Logically delete a memory by setting lifecycle_status to 'tombstoned'."""
        try:
            now = format_iso(get_now())
            self._db.execute(
                "UPDATE memories SET lifecycle_status = 'tombstoned', updated_at = ? WHERE key = ?",
                (now, key),
            )
            logger.info("Memory tombstoned: %s", key)
            return Success(None)
        except Exception as e:
            logger.error("Failed to tombstone memory %s: %s", key, e)
            return Failure(RepositoryError(str(e)))

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_json_dict(value: str | None) -> dict | None:
        """Parse a JSON dict column. Returns None for empty/null."""
        if not value:
            return None
        try:
            raw = json.loads(value)
            return raw if isinstance(raw, dict) else None
        except (json.JSONDecodeError, TypeError):
            return None

    @staticmethod
    def _parse_iso_or_none(value: str | None):
        """Parse ISO datetime string or return None."""
        if not value:
            return None
        from nous.domain.shared.time_utils import parse_iso

        return parse_iso(value)

    def _row_to_memory(self, row) -> Memory:
        """Convert a database row to a Memory entity."""
        row_keys = row.keys() if hasattr(row, "keys") else []
        return Memory(
            key=row["key"],
            content=row["content"],
            created_at=self._parse_iso_or_none(row["created_at"]) or get_now(),
            updated_at=self._parse_iso_or_none(row["updated_at"]) or get_now(),
            importance=row["importance"] if row["importance"] is not None else 0.5,
            emotion=row["emotion"] or "neutral",
            emotion_intensity=row["emotion_intensity"] or 0.0,
            tags=_parse_json_list(row["tags"]),
            privacy_level=row["privacy_level"] or "internal",
            physical_state=row["physical_state"],
            mental_state=row["mental_state"],
            environment=row["environment"],
            relationship_status=row["relationship_status"],
            source_context=row["source_context"],
            related_keys=_parse_json_list(row["related_keys"]),
            summary_ref=row["summary_ref"],
            equipped_items=row["equipped_items"],
            access_count=row["access_count"] or 0,
            last_accessed=self._parse_iso_or_none(row["last_accessed"]) if "last_accessed" in row_keys else None,
            body_state=self._parse_json_dict(row["body_state"]) if "body_state" in row_keys else None,
            state_snapped_at=self._parse_iso_or_none(row["state_snapped_at"])
            if "state_snapped_at" in row_keys
            else None,
            lifecycle_status=row["lifecycle_status"] if "lifecycle_status" in row_keys else "active",
            last_consumed_at=self._parse_iso_or_none(row["last_consumed_at"])
            if "last_consumed_at" in row_keys
            else None,
            # kind fields (safe defaults for old rows)
            kind=row["kind"] if "kind" in row_keys else "semantic",
            episodic_time=row["episodic_time"] if "episodic_time" in row_keys else None,
            episodic_place=row["episodic_place"] if "episodic_place" in row_keys else None,
            episodic_people=row["episodic_people"] if "episodic_people" in row_keys else None,
            # source provenance (safe defaults for old rows)
            source_type=row["source_type"] if "source_type" in row_keys else "user_stated",
            confidence=row["confidence"] if "confidence" in row_keys else 1.0,
            derived_from=row["derived_from"] if "derived_from" in row_keys else None,
            # temporal validity (safe defaults for old rows)
            valid_from=self._parse_iso_or_none(row["valid_from"]) if "valid_from" in row_keys else None,
            valid_until=self._parse_iso_or_none(row["valid_until"]) if "valid_until" in row_keys else None,
            superseded_by=row["superseded_by"] if "superseded_by" in row_keys else None,
        )
