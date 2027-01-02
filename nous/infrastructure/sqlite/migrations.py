"""Database migration routines for Nous SQLite stores.

All functions are designed to be *idempotent* — safe to run multiple
times against the same database.

Migration version tracking
--------------------------
Migrations are assigned sequential version numbers.  A ``_migration_version``
table (created by :meth:`~nous.infrastructure.sqlite.connection.SQLiteConnection.initialize_schema`)
records which versions have been applied.  On each run, only pending
migrations are executed.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from nous.infrastructure.logging.structured import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def run_migrations(db_conn: sqlite3.Connection, persona: str) -> None:
    """Run all pending DB-side migrations on *memory* database *db_conn*.

    Parameters
    ----------
    db_conn:
        An open connection to the per-persona ``memory.sqlite`` database.
    persona:
        Persona identifier used for logging and one-shot migration scoping.
    """
    _ensure_version_table(db_conn)
    applied = _get_applied_versions(db_conn)

    # 版番号は連番とは限らない（v3 は欠番）。MAX(version) との比較で判定すると、
    # 欠番を後から埋めたときに既存 DB では永久に走らない。
    for version, desc, func in MIGRATIONS:
        if version not in applied:
            logger.info("Applying v%d: %s (persona='%s')", version, desc, persona)
            func(db_conn, persona)
            _record_version(db_conn, version)

    logger.info("Migrations complete for persona '%s'", persona)


# ---------------------------------------------------------------------------
# Version helpers
# ---------------------------------------------------------------------------


def _ensure_version_table(db_conn: sqlite3.Connection) -> None:
    """Create ``_migration_version`` if it somehow doesn't exist yet (atomic)."""
    own_txn = not db_conn.in_transaction
    if own_txn:
        db_conn.execute("BEGIN")
    try:
        db_conn.execute(
            "CREATE TABLE IF NOT EXISTS _migration_version (    version INTEGER PRIMARY KEY,    applied_at TEXT NOT NULL)"
        )
    except Exception:
        if own_txn:
            db_conn.rollback()
        raise
    if own_txn:
        db_conn.execute("COMMIT")


def _get_applied_versions(db_conn: sqlite3.Connection) -> set[int]:
    """Return every recorded migration version."""
    try:
        rows = db_conn.execute("SELECT version FROM _migration_version").fetchall()
    except sqlite3.OperationalError:
        return set()
    return {row["version"] for row in rows}


def _record_version(db_conn: sqlite3.Connection, version: int) -> None:
    """Record that *version* was successfully applied."""
    db_conn.execute(
        "INSERT OR IGNORE INTO _migration_version(version, applied_at) VALUES (?, ?)",
        (version, datetime.now(UTC).isoformat()),
    )
    db_conn.commit()


# ---------------------------------------------------------------------------
# Individual migration helpers  (all idempotent)
# ---------------------------------------------------------------------------


def _migrate_add_last_consumed_at(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Add ``last_consumed_at`` column to ``memories`` if missing."""
    try:
        db_conn.execute("ALTER TABLE memories ADD COLUMN last_consumed_at TEXT")
        db_conn.commit()
        logger.info("Added last_consumed_at column to memories (migration)")
    except sqlite3.OperationalError:
        pass  # column already exists


def _migrate_fts_backfill(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Backfill the FTS5 index from the ``memories`` table when empty.

    This handles the case of an existing database that was created before the
    FTS5 index was introduced.
    """
    count = db_conn.execute("SELECT COUNT(*) as cnt FROM memories_fts").fetchone()["cnt"]
    if count > 0:
        return

    existing = db_conn.execute("SELECT COUNT(*) as cnt FROM memories").fetchone()["cnt"]
    if existing > 0:
        db_conn.execute(
            "INSERT INTO memories_fts(rowid, content, memories_key) SELECT rowid, content, key FROM memories"
        )
        db_conn.commit()
        logger.info("FTS5 index backfilled: %d documents", existing)


def _migrate_cleanup_orphan_strengths_v4(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Delete orphan memory_strength records whose memory_key has been removed."""
    cursor = db_conn.execute("DELETE FROM memory_strength WHERE memory_key NOT IN (SELECT key FROM memories)")
    delete_count = cursor.rowcount
    db_conn.commit()
    logger.info("Cleaned up %d orphan memory_strength records", delete_count)


def _migrate_add_persona_to_emotion_history_v5(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Add persona column to emotion_history and rebuild index."""
    try:
        db_conn.execute("ALTER TABLE emotion_history ADD COLUMN persona TEXT NOT NULL DEFAULT ''")
        db_conn.commit()
        logger.info("Added persona column to emotion_history (migration v5)")
    except sqlite3.OperationalError:
        pass  # column already exists

    # Rebuild the index: old idx_emotion_history_persona was on timestamp (misnamed)
    try:
        db_conn.execute("DROP INDEX IF EXISTS idx_emotion_history_persona")
        db_conn.execute("CREATE INDEX IF NOT EXISTS idx_emotion_history_persona ON emotion_history(persona)")
        db_conn.execute("CREATE INDEX IF NOT EXISTS idx_emotion_history_timestamp ON emotion_history(timestamp DESC)")
        db_conn.commit()
    except sqlite3.OperationalError:
        logger.debug("emotion_history index rebuild skipped (already applied)", exc_info=True)


def _migrate_remove_chat_kind_v6(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Replace kind='chat' with kind='semantic' for existing records.

    'chat' was removed from VALID_KINDS; existing records with this value
    are updated to the default 'semantic' kind. Idempotent — safe to run
    multiple times.
    """
    cursor = db_conn.execute("UPDATE memories SET kind = 'semantic' WHERE kind = 'chat'")
    affected = cursor.rowcount
    if affected:
        db_conn.commit()
        logger.info("Migration v6: updated %d records from kind='chat' to 'semantic'", affected)
    else:
        logger.info("Migration v6: no records with kind='chat' found")


def _migrate_add_superseded_by_v7(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Add ``superseded_by`` column + index to ``memories`` (bitemporal chain)."""
    try:
        db_conn.execute("ALTER TABLE memories ADD COLUMN superseded_by TEXT")
        db_conn.commit()
        logger.info("Added superseded_by column to memories (migration v7)")
    except sqlite3.OperationalError:
        pass  # column already exists
    try:
        db_conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_superseded_by ON memories(superseded_by)")
        db_conn.commit()
    except sqlite3.OperationalError:
        logger.debug("superseded_by index creation skipped (already applied)", exc_info=True)


def _migrate_mot_thoughts_v8(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Create ``mot_thoughts`` table + indexes (MoT high-confidence traces)."""
    from nous.infrastructure.sqlite.mot_thoughts import ensure_thoughts_table  # noqa: PLC0415

    ensure_thoughts_table(db_conn)
    db_conn.commit()
    logger.info("Created mot_thoughts table (migration v8)")


def _migrate_delete_reflection_meta_v9(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Delete legacy per-turn reflection meta-memories (tag ``_reflection_meta``).

    The legacy ``maybe_run_reflection`` stored its last-trigger timestamp as a
    meta-memory tagged ``_reflection_meta`` (importance 0.1).  Periodic
    reflection replaced that per-turn path entirely, so these records are
    obsolete.  Tags are stored as JSON arrays; the LIKE pattern matches the
    ``get_by_tags`` / one-shot migration convention (quoted tag inside).
    Strength records are removed first (memory_crud_repo.delete convention).
    Idempotent — safe to run repeatedly.
    """
    columns = {row[1] for row in db_conn.execute("PRAGMA table_info(memories)").fetchall()}
    if "tags" not in columns:
        # Minimal/legacy table without a tags column cannot hold
        # _reflection_meta rows; skip (best-effort, same as other vN guards).
        return
    strengths = db_conn.execute(
        "DELETE FROM memory_strength WHERE memory_key IN (SELECT key FROM memories WHERE tags LIKE ?)",
        ('%"_reflection_meta"%',),
    ).rowcount
    cursor = db_conn.execute("DELETE FROM memories WHERE tags LIKE ?", ('%"_reflection_meta"%',))
    memories = cursor.rowcount
    db_conn.commit()
    logger.info(
        "Migration v9: deleted %d reflection_meta memories (%d strength records)",
        memories,
        strengths,
    )


# ---------------------------------------------------------------------------
# Migration registry  (ordered by version)
# ---------------------------------------------------------------------------
# Defined at module level so ``run_migrations`` can reference it.  All helper
# functions are already defined above by this point.


def _migrate_memory_blocks_persona_v11(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Add ``persona`` to ``memory_blocks`` and move the PK to (persona, block_name).

    SQLite cannot alter a primary key in place, so the table is rebuilt: the new
    table is created from the canonical DDL (see ``schema._MEMORY_SCHEMA``), rows
    are copied with ``persona='default'``, and the old table is dropped.  Existing
    data is preserved.  Idempotent — a table that already has the persona column
    is left untouched.
    """
    columns = {row[1] for row in db_conn.execute("PRAGMA table_info(memory_blocks)").fetchall()}
    if not columns or "persona" in columns:
        return

    db_conn.execute("BEGIN")
    try:
        db_conn.execute("ALTER TABLE memory_blocks RENAME TO memory_blocks_pre_v11")
        db_conn.execute(
            """CREATE TABLE memory_blocks (
                persona TEXT NOT NULL DEFAULT 'default',
                block_name TEXT NOT NULL,
                content TEXT NOT NULL,
                block_type TEXT DEFAULT 'custom',
                max_tokens INTEGER DEFAULT 500,
                priority INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                metadata TEXT DEFAULT '{}',
                PRIMARY KEY (persona, block_name)
            )"""
        )
        db_conn.execute(
            "INSERT INTO memory_blocks "
            "(persona, block_name, content, block_type, max_tokens, priority, created_at, updated_at, metadata) "
            "SELECT 'default', block_name, content, block_type, max_tokens, priority, created_at, updated_at, "
            "COALESCE(metadata, '{}') FROM memory_blocks_pre_v11"
        )
        migrated = db_conn.execute("SELECT COUNT(*) FROM memory_blocks").fetchone()[0]
        db_conn.execute("DROP TABLE memory_blocks_pre_v11")
        db_conn.execute("COMMIT")
    except Exception:
        db_conn.rollback()
        raise
    logger.info("Migration v11: memory_blocks rebuilt with persona PK (%d rows)", migrated)


def _migrate_fts_sudachi_retokenize(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Re-tokenize the FTS5 index with Sudachi morphemes (v10).

    Pre-v10 index rows hold raw text; ``unicode61`` treats a CJK run as ONE
    token, so morpheme-level Japanese queries never match. Rewrite every row
    with the segmented form (see ``fts_tokenize``). No-op on empty indexes.
    """
    # local import: keeps migrations import-light when the step is unused
    from nous.infrastructure.sqlite.fts_tokenize import tokenize_for_fts

    rows = db_conn.execute("SELECT rowid, content FROM memories_fts").fetchall()
    if not rows:
        return
    for row in rows:
        db_conn.execute(
            "UPDATE memories_fts SET content = ? WHERE rowid = ?",
            (tokenize_for_fts(row["content"]), row["rowid"]),
        )
    db_conn.commit()
    logger.info("FTS index re-tokenized with Sudachi: %d documents", len(rows))


def _migrate_curation_runs_v12(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Create ``curation_runs`` table + index (daily curation state machine, B-6).

    One row per curation attempt: ``status`` is ``done`` or ``failed``.
    ``started_at``/``finished_at`` are wall-clock timestamps of the attempt.
    The worker reads the latest rows to decide whether it is due and to count
    consecutive failures (7 → halted until manual reset).
    """
    db_conn.execute(
        """
        CREATE TABLE IF NOT EXISTS curation_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            persona TEXT NOT NULL,
            status TEXT NOT NULL,
            error TEXT,
            started_at TEXT,
            finished_at TEXT
        )
        """
    )
    db_conn.execute("CREATE INDEX IF NOT EXISTS idx_curation_runs_persona ON curation_runs(persona, started_at)")
    db_conn.commit()
    logger.info("Created curation_runs table (migration v12)")


def _migrate_fts_prune_ghosts_v14(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Drop FTS rows whose rowid no longer exists in ``memories`` (kanban #74).

    ``INSERT OR REPLACE`` の暗黙 DELETE は ``recursive_triggers`` が OFF だと
    トリガを発火しないため、同じ key の古い FTS 行が rowid 付きで残る。
    参照側の rowid と突き合わせて消す。
    """
    cursor = db_conn.execute("DELETE FROM memories_fts WHERE rowid NOT IN (SELECT rowid FROM memories)")
    deleted = cursor.rowcount
    db_conn.commit()
    if deleted:
        logger.info("Pruned %d ghost rows from memories_fts", deleted)


def _migrate_add_context_state_revision_v16(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Add ``revision`` column to ``context_state`` (optimistic locking).

    ``NOT NULL DEFAULT 0`` なので既存行は 0 で埋まる。backfill は要らない。
    """
    try:
        db_conn.execute("ALTER TABLE context_state ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
        db_conn.commit()
        logger.info("Added revision column to context_state (migration v16)")
    except sqlite3.OperationalError:
        pass  # column already exists


def _migrate_h5_stability_clamp_v13(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """audit H5: 感情 gain で膨らんだ旧 stability を 1 回だけ初期値 1.0 に clamp する。

    旧 DecayWorker の `_h5_stability_clamp_once` を decay ワーカー廃止に伴い移設。
    one-shot 保証は `_migration_version` の v13 行そのもの（新しいフラグ無し）。
    LTM 行は昇格由来の stability なので対象外。
    """
    # 古い/最小のスキーマ（列が未作成）では何もしない。v11 と同じ PRAGMA ガード。
    columns = {row[1] for row in db_conn.execute("PRAGMA table_info(memory_strength)").fetchall()}
    if "stability" not in columns or "is_ltm" not in columns:
        return
    cursor = db_conn.execute(
        "UPDATE memory_strength SET stability = 1.0 WHERE stability > 1.0 AND COALESCE(is_ltm, 0) = 0"
    )
    clamped = cursor.rowcount
    db_conn.commit()
    if clamped:
        logger.info("H5 migration: clamped emotion-inflated stability on %d rows", clamped)


def _migrate_backfill_persona_v15(
    db_conn: sqlite3.Connection,
    persona: str,
) -> None:
    """Fill in ``persona`` on rows written before the column meant anything.

    v5 added ``emotion_history.persona`` with ``DEFAULT ''`` and v11 rebuilt
    ``memory_blocks`` copying old rows as ``'default'``; nothing ever filled
    those in, so pre-migration emotion history and blocks disappeared from every
    persona-scoped read (kanban #80). The DB is per-persona, so those rows belong
    to *persona*. ``UPDATE OR IGNORE`` on memory_blocks skips a row whose
    (persona, block_name) pair already exists.
    """
    if not persona:
        return

    emotions = 0
    if "persona" in {row[1] for row in db_conn.execute("PRAGMA table_info(emotion_history)").fetchall()}:
        emotions = db_conn.execute("UPDATE emotion_history SET persona = ? WHERE persona = ''", (persona,)).rowcount

    blocks = 0
    if persona != "default" and "persona" in {
        row[1] for row in db_conn.execute("PRAGMA table_info(memory_blocks)").fetchall()
    }:
        blocks = db_conn.execute(
            "UPDATE OR IGNORE memory_blocks SET persona = ? WHERE persona = 'default'",
            (persona,),
        ).rowcount

    db_conn.commit()
    if emotions or blocks:
        logger.info("Migration v15: backfilled persona='%s' (%d emotion rows, %d blocks)", persona, emotions, blocks)


def _migrate_create_entity_alias_v17(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Create the declarative entity_alias table (idempotent)."""
    db_conn.execute(
        """
        CREATE TABLE IF NOT EXISTS entity_alias (
            persona TEXT NOT NULL,
            canonical TEXT NOT NULL,
            alias TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (persona, canonical, alias)
        )
        """
    )
    db_conn.execute("CREATE INDEX IF NOT EXISTS idx_entity_alias_persona ON entity_alias(persona)")
    db_conn.commit()


def _migrate_create_ontology_v18(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Create ontology relation tables and indexes (idempotent)."""
    db_conn.execute(
        """
        CREATE TABLE IF NOT EXISTS relation_types (
            name          TEXT PRIMARY KEY,
            inverse_of    TEXT,
            transitive    INTEGER NOT NULL DEFAULT 0 CHECK (transitive IN (0, 1)),
            functional    INTEGER NOT NULL DEFAULT 0 CHECK (functional IN (0, 1)),
            symmetric     INTEGER NOT NULL DEFAULT 0 CHECK (symmetric IN (0, 1)),
            domain_type   TEXT,
            range_type    TEXT,
            created_at    TEXT NOT NULL
        )
        """
    )
    db_conn.execute(
        """
        CREATE TABLE IF NOT EXISTS relation_facts (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            subject     TEXT NOT NULL,
            predicate   TEXT NOT NULL REFERENCES relation_types(name),
            object      TEXT NOT NULL,
            valid_from  TEXT NOT NULL,
            valid_to    TEXT,
            recorded_at TEXT NOT NULL,
            UNIQUE (subject, predicate, object, valid_from),
            CHECK (valid_to IS NULL OR valid_to > valid_from)
        )
        """
    )
    db_conn.execute("CREATE INDEX IF NOT EXISTS idx_relation_facts_subject ON relation_facts(subject)")
    db_conn.execute("CREATE INDEX IF NOT EXISTS idx_relation_facts_object ON relation_facts(object)")
    db_conn.execute("CREATE INDEX IF NOT EXISTS idx_relation_facts_predicate ON relation_facts(predicate)")
    db_conn.commit()


def _migrate_add_relation_type_symmetric_v19(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Add relation_types.symmetric to databases created by the old v18 schema."""
    table = db_conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'relation_types'").fetchone()
    if table is None:
        return
    columns = {row[1] for row in db_conn.execute("PRAGMA table_info(relation_types)").fetchall()}
    if "symmetric" not in columns:
        db_conn.execute(
            "ALTER TABLE relation_types ADD COLUMN symmetric INTEGER NOT NULL DEFAULT 0 CHECK (symmetric IN (0, 1))"
        )
    db_conn.commit()


def _migrate_add_relation_evidence_v20(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Add relation_facts.evidence and create relation_extraction_state (#407)."""
    fact_table = db_conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'relation_facts'"
    ).fetchone()
    if fact_table is not None:
        columns = {row[1] for row in db_conn.execute("PRAGMA table_info(relation_facts)").fetchall()}
        if "evidence" not in columns:
            db_conn.execute("ALTER TABLE relation_facts ADD COLUMN evidence TEXT NOT NULL DEFAULT '[]'")
    db_conn.execute(
        """
        CREATE TABLE IF NOT EXISTS relation_extraction_state (
            source       TEXT PRIMARY KEY,
            content_hash TEXT NOT NULL,
            extracted_at TEXT NOT NULL,
            facts_added  INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    db_conn.commit()


def _migrate_create_memory_feedback_v21(
    db_conn: sqlite3.Connection,
    persona: str,  # noqa: ARG001
) -> None:
    """Create append-only memory_feedback log table (#416)."""
    db_conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            query TEXT,
            key TEXT,
            kind TEXT NOT NULL CHECK(kind IN ('useful','stale','duplicate','missing','zero_hit')),
            note TEXT
        )
        """
    )
    db_conn.execute("CREATE INDEX IF NOT EXISTS idx_memory_feedback_created_at ON memory_feedback(created_at DESC)")
    db_conn.execute("CREATE INDEX IF NOT EXISTS idx_memory_feedback_kind ON memory_feedback(kind)")
    db_conn.commit()


def _migrate_add_memory_entities_entity_index_v22(db_conn, persona: str) -> None:  # noqa: ARG001
    """Add index on memory_entities(entity_id) for entity-filtered lookups."""
    exists = db_conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_entities'").fetchone()
    if exists is not None:
        db_conn.execute("CREATE INDEX IF NOT EXISTS idx_memory_entities_entity ON memory_entities(entity_id)")
    db_conn.commit()


MIGRATIONS = [
    (1, "Add last_consumed_at column to memories", _migrate_add_last_consumed_at),
    (2, "Backfill FTS5 index", _migrate_fts_backfill),
    (4, "cleanup_orphan_strengths", _migrate_cleanup_orphan_strengths_v4),
    (5, "Add persona column to emotion_history", _migrate_add_persona_to_emotion_history_v5),
    (6, "Replace kind='chat' with 'semantic'", _migrate_remove_chat_kind_v6),
    (7, "Add superseded_by column to memories", _migrate_add_superseded_by_v7),
    (8, "Create mot_thoughts table", _migrate_mot_thoughts_v8),
    (9, "Delete legacy reflection_meta memories", _migrate_delete_reflection_meta_v9),
    (10, "Re-tokenize FTS index with Sudachi morphemes", _migrate_fts_sudachi_retokenize),
    (11, "Add persona to memory_blocks and rebuild PK", _migrate_memory_blocks_persona_v11),
    (12, "Create curation_runs table", _migrate_curation_runs_v12),
    (13, "Clamp emotion-inflated stability once (H5)", _migrate_h5_stability_clamp_v13),
    (14, "Prune ghost rows from FTS index", _migrate_fts_prune_ghosts_v14),
    (15, "Backfill persona on pre-migration emotion_history/memory_blocks rows", _migrate_backfill_persona_v15),
    (16, "Add revision column to context_state", _migrate_add_context_state_revision_v16),
    (17, "Create entity_alias table", _migrate_create_entity_alias_v17),
    (18, "Create ontology relation tables", _migrate_create_ontology_v18),
    (19, "Add symmetric column to relation_types", _migrate_add_relation_type_symmetric_v19),
    (20, "Add relation evidence and extraction state table", _migrate_add_relation_evidence_v20),
    (21, "Create memory_feedback log table", _migrate_create_memory_feedback_v21),
    (22, "Add index on memory_entities(entity_id)", _migrate_add_memory_entities_entity_index_v22),
]
