"""SQLite-backed implementation of the EntityRepository protocol."""

from __future__ import annotations

import json

from nous.domain.memory.graph import Entity, EntityGraph, EntityRelation
from nous.domain.memory.memory_link import LINK_TYPES, MemoryLink
from nous.domain.shared.errors import RepositoryError
from nous.domain.shared.result import Failure, Result, Success
from nous.domain.shared.time_utils import format_iso, get_now
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.sqlite.base_repo import SQLiteRepository

logger = get_logger(__name__)

# typing provenance の信頼順序: llm > sudachi > regex > unknown(不在)。
# 上位の信頼源だけが下位を上書きできる。
_TRUST_RANK = {"regex": 1, "sudachi": 2, "llm": 3}


class SQLiteEntityRepository(SQLiteRepository):
    """SQLite-backed entity graph repository."""

    # ------------------------------------------------------------------
    # Entity CRUD
    # ------------------------------------------------------------------

    def save_entity(self, entity: Entity) -> Result[None, RepositoryError]:
        """Insert or update an entity (bump mention_count & last_seen)."""
        try:
            now = format_iso(get_now())
            metadata_json = json.dumps(entity.metadata, ensure_ascii=False) if entity.metadata else "{}"
            self._db.execute(
                """
                INSERT INTO entities (id, entity_type, first_seen, last_seen, mention_count, metadata)
                VALUES (?, ?, ?, ?, 1, ?)
                ON CONFLICT(id) DO UPDATE SET
                    last_seen = ?,
                    mention_count = mention_count + 1,
                    metadata = CASE WHEN excluded.metadata != '{}' THEN excluded.metadata ELSE entities.metadata END
                """,
                (
                    entity.id,
                    entity.entity_type,
                    entity.first_seen or now,
                    entity.last_seen or now,
                    metadata_json,
                    entity.last_seen or now,
                ),
            )
            return Success(None)
        except Exception as e:
            logger.error("Failed to save entity %s: %s", entity.id, e)
            return Failure(RepositoryError(str(e)))

    def get_entity(self, entity_id: str) -> Result[Entity | None, RepositoryError]:
        try:
            row = self._db.execute("SELECT * FROM entities WHERE id = ?", (entity_id,)).fetchone()
            if row is None:
                return Success(None)
            return Success(self._row_to_entity(row))
        except Exception as e:
            logger.error("Failed to get entity %s: %s", entity_id, e)
            return Failure(RepositoryError(str(e)))

    def find_entities(
        self, query: str, entity_type: str | None = None, limit: int = 20
    ) -> Result[list[Entity], RepositoryError]:
        try:
            if entity_type:
                rows = self._db.execute(
                    "SELECT * FROM entities WHERE id LIKE ? AND entity_type = ? ORDER BY mention_count DESC LIMIT ?",
                    (f"%{query}%", entity_type, limit),
                ).fetchall()
            else:
                rows = self._db.execute(
                    "SELECT * FROM entities WHERE id LIKE ? ORDER BY mention_count DESC LIMIT ?",
                    (f"%{query}%", limit),
                ).fetchall()
            return Success([self._row_to_entity(r) for r in rows])
        except Exception as e:
            logger.error("Failed to find entities for '%s': %s", query, e)
            return Failure(RepositoryError(str(e)))

    def update_entity_type(
        self,
        entity_id: str,
        entity_type: str,
        typed_by: str,
    ) -> Result[bool, RepositoryError]:
        """Trust-gated type update; returns True iff the update was applied.

        Trust order ``llm > sudachi > regex > unknown``: an update lands only
        when *typed_by* strictly outranks the entity's current
        ``metadata.typed_by`` (absent = unknown = lowest). Read-modify-write
        keeps other metadata keys intact and runs in one transaction so a
        concurrent writer cannot interleave. ``last_seen`` is deliberately
        left untouched (backfill must not bump recency).
        """
        import contextlib

        rank = _TRUST_RANK.get(typed_by)
        if rank is None:
            return Failure(RepositoryError(f"unknown typed_by: {typed_by!r}"))
        try:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute("SELECT metadata FROM entities WHERE id = ?", (entity_id,)).fetchone()
                if row is None:
                    self._db.execute("ROLLBACK")
                    return Success(False)
                meta: dict = {}
                if row["metadata"]:
                    with contextlib.suppress(json.JSONDecodeError, TypeError):
                        parsed = json.loads(row["metadata"])
                        if isinstance(parsed, dict):
                            meta = parsed
                if _TRUST_RANK.get(str(meta.get("typed_by")), 0) >= rank:
                    self._db.execute("ROLLBACK")
                    return Success(False)
                meta["typed_by"] = typed_by
                self._db.execute(
                    "UPDATE entities SET entity_type = ?, metadata = ? WHERE id = ?",
                    (entity_type, json.dumps(meta, ensure_ascii=False), entity_id),
                )
                self._db.execute("COMMIT")
                return Success(True)
            except Exception:
                with contextlib.suppress(Exception):
                    self._db.execute("ROLLBACK")
                raise
        except Exception as e:
            logger.error("Failed to update entity type %s: %s", entity_id, e)
            return Failure(RepositoryError(str(e)))

    def list_entities_without_typed_by(self, limit: int = 500) -> list[dict]:
        """Return the typist worklist: entities with no ``metadata.typed_by``.

        Includes regex-typed rows (untrusted provenance) and ``unknown`` rows.
        Ordered by mention_count desc so hubs are typed first.
        """
        try:
            rows = self._db.execute(
                "SELECT id, entity_type, metadata FROM entities "
                "WHERE metadata IS NULL OR metadata NOT LIKE '%\"typed_by\"%' "
                "ORDER BY mention_count DESC, id LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.error("Failed to list untyped entities: %s", e)
            return []

    def get_representative_snippets(self, entity_ids: list[str], per_entity: int = 2) -> dict[str, list[str]]:
        """Return up to *per_entity* top-importance memory excerpts per entity."""
        if not entity_ids:
            return {}
        try:
            placeholders = ", ".join("?" for _ in entity_ids)
            rows = self._db.execute(
                "SELECT me.entity_id, m.content FROM memory_entities me "  # nosec B608 -- IN-list is "?" placeholders; values bound via sqlite params
                "JOIN memories m ON m.key = me.memory_key "
                f"WHERE me.entity_id IN ({placeholders}) "
                "ORDER BY me.entity_id, m.importance DESC, m.key",
                (*entity_ids,),
            ).fetchall()
        except Exception as e:
            logger.error("Failed to get snippets for %d entities: %s", len(entity_ids), e)
            return {}
        out: dict[str, list[str]] = {}
        for r in rows:
            bucket = out.setdefault(r["entity_id"], [])
            if len(bucket) >= per_entity:
                continue
            content = (r["content"] or "").strip().replace("\n", " ")
            if content:
                bucket.append(content)
        return out

    # ------------------------------------------------------------------
    # Relations
    # ------------------------------------------------------------------

    def save_relation(self, relation: EntityRelation) -> Result[None, RepositoryError]:
        try:
            now = format_iso(get_now())
            # Use empty string sentinel for NULL memory_key so UNIQUE constraint works
            memory_key = relation.memory_key or ""
            self._db.execute(
                """
                INSERT OR IGNORE INTO entity_relations
                    (source_entity, target_entity, relation_type, memory_key, confidence, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    relation.source_entity,
                    relation.target_entity,
                    relation.relation_type,
                    memory_key,
                    relation.confidence,
                    relation.created_at or now,
                ),
            )
            return Success(None)
        except Exception as e:
            logger.error("Failed to save relation %s->%s: %s", relation.source_entity, relation.target_entity, e)
            return Failure(RepositoryError(str(e)))

    def get_relations(self, entity_id: str, direction: str = "both") -> Result[list[EntityRelation], RepositoryError]:
        try:
            if direction == "outgoing":
                rows = self._db.execute(
                    "SELECT * FROM entity_relations WHERE source_entity = ?",
                    (entity_id,),
                ).fetchall()
            elif direction == "incoming":
                rows = self._db.execute(
                    "SELECT * FROM entity_relations WHERE target_entity = ?",
                    (entity_id,),
                ).fetchall()
            else:
                rows = self._db.execute(
                    "SELECT * FROM entity_relations WHERE source_entity = ? OR target_entity = ?",
                    (entity_id, entity_id),
                ).fetchall()
            return Success([self._row_to_relation(r) for r in rows])
        except Exception as e:
            logger.error("Failed to get relations for %s: %s", entity_id, e)
            return Failure(RepositoryError(str(e)))

    # ------------------------------------------------------------------
    # Memory ↔ Entity links
    # ------------------------------------------------------------------

    def link_memory_entity(
        self, memory_key: str, entity_id: str, role: str = "mentioned"
    ) -> Result[None, RepositoryError]:
        try:
            self._db.execute(
                "INSERT OR IGNORE INTO memory_entities (memory_key, entity_id, role) VALUES (?, ?, ?)",
                (memory_key, entity_id, role),
            )
            return Success(None)
        except Exception as e:
            logger.error("Failed to link memory %s → entity %s: %s", memory_key, entity_id, e)
            return Failure(RepositoryError(str(e)))

    def get_entity_memories(self, entity_id: str, limit: int = 50) -> Result[list[str], RepositoryError]:
        try:
            rows = self._db.execute(
                "SELECT memory_key FROM memory_entities WHERE entity_id = ? LIMIT ?",
                (entity_id, limit),
            ).fetchall()
            return Success([r["memory_key"] for r in rows])
        except Exception as e:
            logger.error("Failed to get memories for entity %s: %s", entity_id, e)
            return Failure(RepositoryError(str(e)))

    def get_memory_entities(self, memory_key: str) -> Result[list[Entity], RepositoryError]:
        try:
            rows = self._db.execute(
                """
                SELECT e.* FROM entities e
                JOIN memory_entities me ON e.id = me.entity_id
                WHERE me.memory_key = ?
                """,
                (memory_key,),
            ).fetchall()
            return Success([self._row_to_entity(r) for r in rows])
        except Exception as e:
            logger.error("Failed to get entities for memory %s: %s", memory_key, e)
            return Failure(RepositoryError(str(e)))

    def upsert_link(
        self,
        source_key: str,
        target_key: str,
        link_type: str = "semantic",
        strength: float = 0.1,
        eta: float = 0.05,
        similarity: float | None = None,
    ) -> Result[None, RepositoryError]:
        """Atomically strengthen a Hebbian link (single-statement upsert).

        Pattern separation (O'Reilly & McClelland 1994, brain-sim design §3.7):
        when ``similarity`` is given, links below ``brain_link_separation_threshold``
        (default 0.75) are not created — low-similarity pairs stay separated.
        Callers without a similarity signal (legacy) are unaffected.

        Oja-normalized update on conflict (T3): with y = current weight and
        coact = ``strength``,
        ``weight = MIN(1.0, MAX(0.5, w + η·c − η·w²·c))`` — self-normalizing,
        converges without pinning at 1.0 and never breaches the 0.5 floor.
        New edge starts at weight 0.5 + strength; co_activation_count bumps
        and last_activated refreshes. Read-modify-write is forbidden by
        design — the ON CONFLICT clause makes the update atomic.
        """
        if link_type not in LINK_TYPES:
            return Failure(RepositoryError(f"Invalid link_type: {link_type!r}. Must be one of {sorted(LINK_TYPES)}"))
        if similarity is not None:
            from nous.domain.memory.query_service import resolve_brain_config

            threshold = resolve_brain_config(self)["brain_link_separation_threshold"]
            if similarity < threshold:
                logger.debug(
                    "link %s->%s below separation threshold (%.3f < %.3f); skipped",
                    source_key,
                    target_key,
                    similarity,
                    threshold,
                )
                return Success(None)
        try:
            now = format_iso(get_now())
            self._db.execute(
                """
                INSERT INTO memory_links (source_key, target_key, weight, link_type, co_activation_count, last_activated)
                VALUES (?, ?, 0.5 + ?, ?, 1, ?)
                ON CONFLICT(source_key, target_key, link_type) DO UPDATE SET
                    weight = MIN(1.0, MAX(0.5, weight + ? * ? - ? * weight * weight * ?)),
                    co_activation_count = co_activation_count + 1,
                    last_activated = ?
                """,
                (source_key, target_key, strength, link_type, now, eta, strength, eta, strength, now),
            )
            try:
                from nous.domain.memory.wiring_events import emit as _wiring_emit
                from nous.domain.memory.wiring_events import repo_persona as _repo_persona

                row = self._db.execute(
                    "SELECT weight FROM memory_links WHERE source_key = ? AND target_key = ? AND link_type = ?",
                    (source_key, target_key, link_type),
                ).fetchone()
                if row is not None:
                    _wiring_emit(
                        "link_fire",
                        source=source_key,
                        target=target_key,
                        weight=float(row["weight"]),
                        meta={"link_type": link_type, "coact": strength, "persona": _repo_persona(self)},
                    )
            except Exception:
                logger.debug("wiring emit failed for %s->%s", source_key, target_key, exc_info=True)
            return Success(None)
        except Exception as e:
            logger.error("Failed to upsert link %s->%s: %s", source_key, target_key, e)
            return Failure(RepositoryError(str(e)))

    def get_links_for_keys(self, keys: list[str], limit: int = 1000) -> list[MemoryLink]:
        """Return associative links for spreading activation.

        Union read: entity co-occurrence edges (weight=0.5) form the base
        graph; persistent memory_links edges (Hebbian, including ``summarizes``
        edges from source memory to gist) override same-pair co-occurrence
        weights and add pairs that share no entity. When multiple link_types
        exist for the same ``(src, dst)`` pair, the strongest weight wins.
        Persistent edges are expanded in both directions (SA reads outgoing only).
        Day-1 behaviour is unchanged when memory_links is empty.
        """
        if not keys:
            return []
        links: dict[tuple[str, str], MemoryLink] = {}
        try:
            placeholders = ", ".join("?" for _ in keys)
            rows = self._db.execute(
                "SELECT DISTINCT me1.memory_key AS src, me2.memory_key AS dst "  # nosec B608 -- IN-list is "?" placeholders; values bound via sqlite params
                "FROM memory_entities me1 "
                "JOIN memory_entities me2 ON me1.entity_id = me2.entity_id "
                f"WHERE me1.memory_key IN ({placeholders}) AND me2.memory_key != me1.memory_key "
                "ORDER BY src, dst LIMIT ?",
                (*keys, limit),
            ).fetchall()
            for r in rows:
                links[(r["src"], r["dst"])] = MemoryLink(
                    source_key=r["src"], target_key=r["dst"], weight=0.5, link_type="semantic"
                )

            link_rows = self._db.execute(
                "SELECT * FROM memory_links "  # nosec B608 -- IN-list is "?" placeholders; values bound via sqlite params
                f"WHERE source_key IN ({placeholders}) OR target_key IN ({placeholders}) "
                "ORDER BY weight DESC, source_key, target_key LIMIT ?",
                (*keys, *keys, limit),
            ).fetchall()
            best_persistent: dict[tuple[str, str], float] = {}
            for r in link_rows:
                try:
                    w = float(r["weight"])
                    for src, dst in ((r["source_key"], r["target_key"]), (r["target_key"], r["source_key"])):
                        if best_persistent.get((src, dst), -1.0) >= w:
                            continue
                        # Build first so a corrupt row cannot poison best_persistent for this pair
                        link = MemoryLink(
                            source_key=src,
                            target_key=dst,
                            weight=w,
                            link_type=r["link_type"],
                            co_activation_count=(
                                1 if r["co_activation_count"] is None else int(r["co_activation_count"])
                            ),
                            last_activated=r["last_activated"],
                        )
                        best_persistent[(src, dst)] = w
                        links[(src, dst)] = link
                except (ValueError, TypeError) as e:
                    logger.warning(
                        "Skipping invalid memory_link %s->%s (type=%r): %s",
                        r["source_key"],
                        r["target_key"],
                        r["link_type"],
                        e,
                    )
            return list(links.values())[:limit]
        except Exception as e:
            logger.error("Failed to get links for %d keys: %s", len(keys), e)
            return []

    def get_summarized_source_keys(self, keys: list[str]) -> set[str]:
        """Return the subset of *keys* already summarised by a gist.

        ``memory_links`` rows written by consolidation are
        ``source memory -> gist`` with ``link_type='summarizes'``. The
        consolidation worker uses this to stop re-gistifying the same
        archived memory every cycle (cumulative gists otherwise pile up).
        """
        if not keys:
            return set()
        try:
            placeholders = ", ".join("?" for _ in keys)
            rows = self._db.execute(
                "SELECT DISTINCT source_key FROM memory_links "  # nosec B608 -- IN-list is "?" placeholders; values bound via sqlite params
                f"WHERE link_type = 'summarizes' AND source_key IN ({placeholders})",
                tuple(keys),
            ).fetchall()
            return {str(r["source_key"]) for r in rows}
        except Exception as e:
            # Best-effort: a failure must not stop consolidation (the worst case
            # is the pre-filter behaviour, which is merely wasteful).
            logger.error("Failed to read summarized source keys: %s", e)
            return set()

    def count_linked_memory_keys(self) -> Result[int, RepositoryError]:
        """memory_entities に紐づく DISTINCT memory_key 数を返す（linked_ratio算出用）。"""
        try:
            row = self._db.execute(
                "SELECT COUNT(DISTINCT memory_key) AS cnt FROM memory_entities WHERE memory_key != ''"
            ).fetchone()
            return Success(int(row["cnt"]) if row else 0)
        except Exception as e:
            logger.error("Failed to count linked memory keys: %s", e)
            return Failure(RepositoryError(str(e)))

    def get_entities_for_memories(self, memory_keys: list[str], limit: int = 50) -> list[dict]:
        """Return entities mentioned in the given memories, ordered by mention_count desc.

        Two-stage query so *limit* applies to distinct entities (top-N hubs),
        not raw rows. Each row carries ``memory_key`` so callers can build
        memory→entity edges; rows are restricted to the visible entity set.
        """
        if not memory_keys:
            return []
        try:
            placeholders = ", ".join("?" for _ in memory_keys)
            # Stage 1: pick distinct top-N entities by mention_count.
            id_rows = self._db.execute(
                "SELECT e.id FROM memory_entities me "  # nosec B608 -- IN-list is "?" placeholders; values bound via sqlite params
                "JOIN entities e ON e.id = me.entity_id "
                f"WHERE me.memory_key IN ({placeholders}) "
                "GROUP BY e.id ORDER BY MAX(e.mention_count) DESC, e.id LIMIT ?",
                (*memory_keys, limit),
            ).fetchall()
            ids = [r["id"] for r in id_rows]
            if not ids:
                return []
            # Stage 2: fetch memory_key-bearing rows for the visible set within requested memories.
            id_placeholders = ", ".join("?" for _ in ids)
            rows = self._db.execute(
                "SELECT e.id, e.id AS label, e.entity_type AS type, e.mention_count, e.metadata, me.memory_key "  # nosec B608 -- IN-list is "?" placeholders; values bound via sqlite params
                "FROM memory_entities me "
                "JOIN entities e ON e.id = me.entity_id "
                f"WHERE me.entity_id IN ({id_placeholders}) AND me.memory_key IN ({placeholders}) "
                "ORDER BY e.mention_count DESC, e.id",
                (*ids, *memory_keys),
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.error("Failed to get entities for %d memories: %s", len(memory_keys), e)
            return []

    def get_relations_between_entities(self, entity_ids: list[str]) -> list[dict]:
        """Return relations whose *both* endpoints are within *entity_ids*."""
        if not entity_ids:
            return []
        try:
            placeholders = ", ".join("?" for _ in entity_ids)
            rows = self._db.execute(
                "SELECT source_entity AS source_id, target_entity AS target_id, "  # nosec B608 -- IN-list is "?" placeholders; values bound via sqlite params
                "relation_type AS relation, confidence "
                f"FROM entity_relations WHERE source_entity IN ({placeholders}) "
                f"AND target_entity IN ({placeholders})",
                (*entity_ids, *entity_ids),
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.error("Failed to get relations between %d entities: %s", len(entity_ids), e)
            return []

    # ------------------------------------------------------------------
    # Graph traversal
    # ------------------------------------------------------------------

    def get_entity_graph(self, entity_id: str, depth: int = 1) -> Result[EntityGraph, RepositoryError]:
        """Build a sub-graph centred on *entity_id* up to *depth* hops."""
        try:
            if isinstance(depth, bool) or not isinstance(depth, int):
                return Failure(RepositoryError("depth must be an integer"))
            if depth < 1 or depth > 10:
                return Failure(RepositoryError("depth must be between 1 and 10"))
            center_result = self.get_entity(entity_id)
            if isinstance(center_result, Failure):
                return Failure(center_result.error)
            center = center_result.value
            if center is None:
                return Failure(RepositoryError(f"Entity not found: {entity_id}"))

            # Undirected reachability via recursive CTE. UNION (not UNION ALL)
            # absorbs cycles; (node, dist) pairs are bounded by the depth guard.
            reach_cte = """
                WITH RECURSIVE reach(node, dist) AS (
                    SELECT ?, 0
                    UNION
                    SELECT CASE
                        WHEN er.source_entity = reach.node THEN er.target_entity
                        ELSE er.source_entity
                    END, reach.dist + 1
                    FROM reach
                    JOIN entity_relations er
                      ON er.source_entity = reach.node OR er.target_entity = reach.node
                    WHERE reach.dist < ?
                ),
                nodes(node, dist) AS (
                    SELECT node, MIN(dist) FROM reach GROUP BY node
                )
            """
            related_entities = [
                self._row_to_entity(r)
                for r in self._db.execute(
                    reach_cte  # nosec B608 -- static CTE, values bound via sqlite params
                    + " SELECT e.* FROM entities e JOIN nodes n ON n.node = e.id "
                    "WHERE n.dist BETWEEN 1 AND ? ORDER BY n.dist, e.id",
                    (entity_id, depth, depth),
                ).fetchall()
            ]
            all_relations = [
                self._row_to_relation(r)
                for r in self._db.execute(
                    reach_cte  # nosec B608 -- static CTE, values bound via sqlite params
                    + " SELECT DISTINCT er.* FROM entity_relations er "
                    "JOIN nodes n ON n.dist < ? "
                    "AND (er.source_entity = n.node OR er.target_entity = n.node) "
                    "ORDER BY er.source_entity, er.target_entity, er.relation_type, er.memory_key",
                    (entity_id, depth, depth),
                ).fetchall()
            ]

            # Collect memory keys
            mem_result = self.get_entity_memories(entity_id)
            memories = [] if isinstance(mem_result, Failure) else mem_result.value

            return Success(
                EntityGraph(
                    center=center,
                    relations=all_relations,
                    related_entities=related_entities,
                    related_memories=memories,
                )
            )
        except Exception as e:
            logger.error("Failed to get entity graph for %s: %s", entity_id, e)
            return Failure(RepositoryError(str(e)))

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_entity(row) -> Entity:
        metadata = {}
        if row["metadata"]:
            import contextlib

            with contextlib.suppress(json.JSONDecodeError, TypeError):
                metadata = json.loads(row["metadata"])
        return Entity(
            id=row["id"],
            entity_type=row["entity_type"],
            first_seen=row["first_seen"],
            last_seen=row["last_seen"],
            mention_count=row["mention_count"],
            metadata=metadata,
        )

    @staticmethod
    def _row_to_relation(row) -> EntityRelation:
        memory_key = row["memory_key"]
        if memory_key == "":
            memory_key = None
        return EntityRelation(
            source_entity=row["source_entity"],
            target_entity=row["target_entity"],
            relation_type=row["relation_type"],
            memory_key=memory_key,
            confidence=row["confidence"],
            created_at=row["created_at"],
        )
