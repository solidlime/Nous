from __future__ import annotations

import json
from typing import TYPE_CHECKING

from nous.domain.persona.entities import (
    BodyStateRecord,
    EmotionRecord,
    PersonaState,
)
from nous.domain.shared.errors import ConflictError, RepositoryError
from nous.domain.shared.result import Failure, Result, Success
from nous.domain.shared.time_utils import format_iso, get_now, parse_iso
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.sqlite._utils import _parse_or_none
from nous.infrastructure.sqlite.base_repo import SQLiteRepository

logger = get_logger(__name__)

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime


class SQLitePersonaRepository(SQLiteRepository):
    """SQLite-backed implementation of the PersonaRepository protocol."""

    # ------------------------------------------------------------------
    # Persona state (bi-temporal)
    # ------------------------------------------------------------------

    def get_current_state(self, persona: str) -> Result[PersonaState, RepositoryError]:
        """Build the current persona state from context_state, user_info, persona_info."""
        try:
            # Get current context values (valid_until IS NULL means "current")
            rows = self._db.execute(
                """
                SELECT key, value, valid_from FROM context_state
                WHERE persona = ? AND valid_until IS NULL
                """,
                (persona,),
            ).fetchall()
            state_map: dict[str, str] = {row["key"]: row["value"] for row in rows}
            state_updated_at: dict[str, datetime] = {}
            for row in rows:
                _ts = _parse_or_none(row["valid_from"])
                if _ts is not None:
                    state_updated_at[row["key"]] = _ts

            # Get user_info
            user_rows = self._db.execute(
                "SELECT key, value FROM user_info WHERE persona = ?",
                (persona,),
            ).fetchall()
            user_info = {row["key"]: row["value"] for row in user_rows}

            # Get persona_info
            persona_rows = self._db.execute(
                "SELECT key, value, updated_at FROM persona_info WHERE persona = ?",
                (persona,),
            ).fetchall()
            persona_info = {}
            persona_info_updated_at: dict[str, datetime] = {}
            for row in persona_rows:
                try:
                    persona_info[row["key"]] = json.loads(row["value"])
                except (json.JSONDecodeError, TypeError):
                    persona_info[row["key"]] = row["value"]
                _ts = _parse_or_none(row["updated_at"])
                if _ts is not None:
                    persona_info_updated_at[row["key"]] = _ts

            return Success(
                PersonaState(
                    persona=persona,
                    emotion=state_map.get("emotion", "neutral"),
                    emotion_intensity=float(state_map.get("emotion_intensity", "0.0")),
                    secondary_emotion=state_map.get("secondary_emotion") or None,
                    secondary_emotion_intensity=_safe_float(state_map.get("secondary_emotion_intensity")) or 0.0,
                    physical_state=state_map.get("physical_state"),
                    mental_state=state_map.get("mental_state"),
                    environment=state_map.get("environment"),
                    relationship_status=state_map.get("relationship_status"),
                    fatigue=_safe_float(state_map.get("fatigue")),
                    warmth=_safe_float(state_map.get("warmth")),
                    arousal=_safe_float(state_map.get("arousal")),
                    heart_rate=_safe_float(state_map.get("heart_rate")),
                    pain=_safe_float(state_map.get("pain")),
                    appearance=state_map.get("appearance"),
                    user_info=user_info,
                    persona_info=persona_info,
                    last_conversation_time=_resolve_last_conversation_time(self._db, state_map),
                    last_state_update=_parse_or_none(state_map.get("last_state_update")),
                    last_checked_at=_parse_or_none(state_map.get("last_checked_at")),
                    state_updated_at=state_updated_at,
                    persona_info_updated_at=persona_info_updated_at,
                )
            )
        except Exception as e:
            logger.error("Failed to get persona state for '%s': %s", persona, e)
            return Failure(RepositoryError(str(e)))

    def update_state(
        self,
        persona: str,
        key: str,
        value: str,
        source: str | None = None,
        expected_revision: int | None = None,
    ) -> Result[int, RepositoryError]:
        """Update a single state key using bi-temporal pattern.

        1. Close the current record (set valid_until = now)
        2. Insert a new record with valid_from = now

        ``expected_revision`` が None なら無条件（後勝ち、従来の挙動）。値が入って
        いれば現在の revision と一致することを要求し、齟齬があれば
        :class:`ConflictError` を返して**なにも書かない**。

        Returns:
            成功時は書き込んだ新しい revision（``(persona, key)`` ごとに単調増加）。
        """
        try:
            now = format_iso(get_now())
            self._db.execute("BEGIN IMMEDIATE")
            # 現在行の revision は BEGIN IMMEDIATE の中で読む（外で読むと、読んでから
            # 書くまでの間に別の書き手が入れて取り越される）。
            current = self._db.execute(
                """
                SELECT revision FROM context_state
                WHERE persona = ? AND key = ? AND valid_until IS NULL
                """,
                (persona, key),
            ).fetchone()
            current_revision = int(current["revision"]) if current else 0
            if expected_revision is not None and expected_revision != current_revision:
                self._db.rollback()
                logger.warning(
                    "State conflict: persona=%s key=%s expected=%s actual=%s",
                    persona,
                    key,
                    expected_revision,
                    current_revision,
                )
                return Failure(
                    ConflictError(
                        f"state revision conflict: {persona}/{key} "
                        f"expected {expected_revision}, actual {current_revision}",
                        persona=persona,
                        key=key,
                        expected=expected_revision,
                        actual=current_revision,
                    )
                )
            new_revision = current_revision + 1 if current else 0
            # Close current record
            self._db.execute(
                """
                UPDATE context_state
                SET valid_until = ?
                WHERE persona = ? AND key = ? AND valid_until IS NULL
                """,
                (now, persona, key),
            )
            # Insert new record
            self._db.execute(
                """
                INSERT INTO context_state (persona, key, value, valid_from, change_source, revision)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (persona, key, value, now, source, new_revision),
            )
            self._db.commit()
            logger.info("State updated: persona=%s key=%s revision=%s", persona, key, new_revision)
            return Success(new_revision)
        except Exception as e:
            self._db.rollback()
            logger.error("Failed to update state %s/%s: %s", persona, key, e)
            return Failure(RepositoryError(str(e)))

    def get_state_revision(self, persona: str, key: str) -> Result[int | None, RepositoryError]:
        """現在値の revision を返す。行が無ければ ``Success(None)``。

        書き手が「読む → 考える → 書く」の間隙を埋めるために、値を読んだ時点の
        revision を控えておき、``update_state(expected_revision=…)`` に渡す。
        """
        try:
            row = self._db.execute(
                """
                SELECT revision FROM context_state
                WHERE persona = ? AND key = ? AND valid_until IS NULL
                """,
                (persona, key),
            ).fetchone()
            return Success(int(row["revision"]) if row else None)
        except Exception as e:
            logger.error("Failed to read state revision %s/%s: %s", persona, key, e)
            return Failure(RepositoryError(str(e)))

    def get_state_revisions(
        self,
        persona: str,
        keys: Iterable[str],
    ) -> Result[dict[str, int | None], RepositoryError]:
        """複数 key の現在 revision を1クエリで返す。行が無い key は ``None``。

        **値を読むより先にこれを呼ぶこと。** 途中で他の書き手が入っても
        「古い revision で新しい値を読む」ことになり、衝突として**失敗側**に
        転ぶ（fail-closed）。逆順だと新しい revision と古い値が揃ってしまい、
        ガードがすり抜ける。
        """
        wanted = list(dict.fromkeys(keys))
        if not wanted:
            return Success({})
        try:
            placeholders = ",".join("?" * len(wanted))
            rows = self._db.execute(
                f"""
                SELECT key, revision FROM context_state
                WHERE persona = ? AND valid_until IS NULL AND key IN ({placeholders})
                """,  # noqa: S608 - placeholders は key 数から生成（値はバインド）  # nosec B608
                (persona, *wanted),
            ).fetchall()
            found = {row["key"]: int(row["revision"]) for row in rows}
            return Success({key: found.get(key) for key in wanted})
        except Exception as e:
            logger.error("Failed to read state revisions %s: %s", persona, e)
            return Failure(RepositoryError(str(e)))

    # ------------------------------------------------------------------
    # Emotion history
    # ------------------------------------------------------------------

    def add_emotion_record(self, persona: str, record: EmotionRecord) -> Result[None, RepositoryError]:
        """Add an emotion record to history."""
        try:
            now = format_iso(get_now())
            self._db.execute(
                """
                INSERT INTO emotion_history
                    (emotion_type, intensity, timestamp, trigger_memory_key, context, persona)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    record.emotion,
                    record.intensity,
                    format_iso(record.timestamp) if record.timestamp else now,
                    record.trigger_memory_key,
                    record.context,
                    persona,
                ),
            )
            logger.info("Emotion record added: %s (%.1f)", record.emotion, record.intensity)
            return Success(None)
        except Exception as e:
            logger.error("Failed to add emotion record: %s", e)
            return Failure(RepositoryError(str(e)))

    def get_emotion_history(self, persona: str, limit: int = 20) -> Result[list[EmotionRecord], RepositoryError]:
        """Get recent emotion history."""
        try:
            rows = self._db.execute(
                """
                SELECT * FROM emotion_history
                WHERE persona = ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (persona, limit),
            ).fetchall()
            return Success([self._row_to_emotion_record(r) for r in rows])
        except Exception as e:
            logger.error("Failed to get emotion history: %s", e)
            return Failure(RepositoryError(str(e)))

    def get_emotion_history_by_days(self, persona: str, days: int = 7) -> Result[list[EmotionRecord], RepositoryError]:
        """Get emotion history for the last N days, ordered by timestamp ascending."""
        try:
            from datetime import timedelta

            cutoff = get_now() - timedelta(days=days)
            rows = self._db.execute(
                """
                SELECT * FROM emotion_history
                WHERE persona = ? AND timestamp >= ?
                ORDER BY timestamp ASC
                """,
                (persona, cutoff.isoformat()),
            ).fetchall()
            return Success([self._row_to_emotion_record(r) for r in rows])
        except Exception as e:
            logger.error("Failed to get emotion history by days: %s", e)
            return Failure(RepositoryError(str(e)))

    # ------------------------------------------------------------------
    # Body state history
    # ------------------------------------------------------------------

    def add_body_state_record(
        self,
        persona: str,
        body_state_dict: dict[str, float | None],
        context: str | None = None,
    ) -> Result[None, RepositoryError]:
        """Insert a body state record into history."""
        try:
            self._db.execute(
                """
                INSERT INTO body_state_history
                    (persona_id, fatigue, warmth, arousal, heart_rate, pain, context)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    persona,
                    body_state_dict.get("fatigue"),
                    body_state_dict.get("warmth"),
                    body_state_dict.get("arousal"),
                    body_state_dict.get("heart_rate"),
                    body_state_dict.get("pain"),
                    context,
                ),
            )
            return Success(None)
        except Exception as e:
            logger.error("Failed to add body state record for '%s': %s", persona, e)
            return Failure(RepositoryError(str(e)))

    def get_body_state_history(self, persona: str, limit: int = 20) -> Result[list[BodyStateRecord], RepositoryError]:
        """Get recent body state history records (latest first)."""
        try:
            rows = self._db.execute(
                """
                SELECT * FROM body_state_history
                WHERE persona_id = ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (persona, limit),
            ).fetchall()
            return Success([self._row_to_body_state_record(r) for r in rows])
        except Exception as e:
            logger.error("Failed to get body state history for '%s': %s", persona, e)
            return Failure(RepositoryError(str(e)))

    def get_body_state_history_by_days(
        self, persona: str, days: int = 7
    ) -> Result[list[BodyStateRecord], RepositoryError]:
        """Get body state history for the last N days, ordered by timestamp ascending."""
        try:
            from datetime import timedelta

            from nous.domain.shared.time_utils import get_now

            cutoff = get_now() - timedelta(days=days)
            rows = self._db.execute(
                """
                SELECT * FROM body_state_history
                WHERE persona_id = ? AND timestamp >= ?
                ORDER BY timestamp ASC
                """,
                (persona, cutoff.isoformat()),
            ).fetchall()
            return Success([self._row_to_body_state_record(r) for r in rows])
        except Exception as e:
            logger.error("Failed to get body state history by days for '%s': %s", persona, e)
            return Failure(RepositoryError(str(e)))

    # ------------------------------------------------------------------
    # User / Persona info (key-value store)
    # ------------------------------------------------------------------

    def set_user_info(self, persona: str, key: str, value: str) -> Result[None, RepositoryError]:
        """Set a user info key-value pair (upsert)."""
        try:
            now = format_iso(get_now())
            self._db.execute(
                """
                INSERT OR REPLACE INTO user_info (persona, key, value, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (persona, key, value, now),
            )
            return Success(None)
        except Exception as e:
            logger.error("Failed to set user_info %s/%s: %s", persona, key, e)
            return Failure(RepositoryError(str(e)))

    def set_persona_info(self, persona: str, key: str, value: str) -> Result[None, RepositoryError]:
        """Set a persona info key-value pair (upsert)."""
        try:
            now = format_iso(get_now())
            self._db.execute(
                """
                INSERT OR REPLACE INTO persona_info (persona, key, value, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (persona, key, value, now),
            )
            return Success(None)
        except Exception as e:
            logger.error("Failed to set persona_info %s/%s: %s", persona, key, e)
            return Failure(RepositoryError(str(e)))

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_emotion_record(row) -> EmotionRecord:
        return EmotionRecord(
            id=row["id"],
            emotion=row["emotion_type"],
            intensity=row["intensity"] or 0.5,
            timestamp=parse_iso(row["timestamp"]),
            trigger_memory_key=row["trigger_memory_key"],
            context=row["context"],
        )

    @staticmethod
    def _row_to_body_state_record(row) -> BodyStateRecord:
        return BodyStateRecord(
            id=row["id"],
            persona=row["persona_id"],
            fatigue=row["fatigue"],
            warmth=row["warmth"],
            arousal=row["arousal"],
            heart_rate=row["heart_rate"],
            pain=row["pain"],
            timestamp=parse_iso(row["timestamp"]),
            context=row["context"],
        )


def _resolve_last_conversation_time(db, state_map: dict):
    """Return the authoritative last conversation time.

    The stored context_state value is the single source of truth. Memories are
    only a legacy fallback for rows predating the stored value — introspection
    and other background writers create memories without any conversation, so
    the old max() merge let them reset decay clocks (spec 2026-09-12 A1).
    """
    stored_time = _parse_or_none(state_map.get("last_conversation_time"))
    if stored_time is not None:
        return stored_time
    try:
        row = db.execute("SELECT MAX(COALESCE(updated_at, created_at)) AS last_activity FROM memories").fetchone()
        if row and row[0]:
            return parse_iso(row[0])
    except Exception:
        pass
    return None


def _safe_float(value: str | None) -> float | None:
    """Safely convert a string to float, returning None on failure."""
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None
