#!/usr/bin/env python3
"""Backfill memories.related_keys deterministically from entity co-occurrence.

Stdlib only; run inside the container against the SQLite memory DB.

Example:
    python scripts/backfill_related_keys.py --db /data/persona/x/db/memory.sqlite
    python scripts/backfill_related_keys.py --db /data/persona/x/db/memory.sqlite --apply
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import time
from collections import defaultdict
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence


def _compute(
    mentions_by_memory: Mapping[str, Iterable[str]],
    existing_related: Mapping[str, Sequence[str]],
    top_k: int = 8,
    max_df: int = 200,
    min_score: float = 0.5,
    max_related: int = 20,
) -> tuple[dict[str, list[str]], list[tuple[str, int, float]]]:
    mentions: dict[str, list[str]] = {
        key: list(dict.fromkeys(ents)) for key, ents in mentions_by_memory.items()
    }
    n = len(mentions)
    if n == 0:
        result = {
            key: list(dict.fromkeys(existing_related.get(key, ())))
            for key in existing_related
        }
        return result, []

    entity_to_memories: dict[str, list[str]] = defaultdict(list)
    for memory_key, ents in mentions.items():
        for entity_id in ents:
            entity_to_memories[entity_id].append(memory_key)

    scores: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    entity_stats: list[tuple[str, int, float]] = []
    for entity_id, mems in entity_to_memories.items():
        df = len(mems)
        idf = math.log((n + 1) / (df + 1)) + 1.0
        entity_stats.append((entity_id, df, idf))
        if df < 2 or df > max_df:
            continue
        for i in range(df):
            a = mems[i]
            ca = scores[a]
            for j in range(i + 1, df):
                b = mems[j]
                ca[b] += idf
                scores[b][a] += idf

    edges: set[tuple[str, str]] = set()
    for memory_key in mentions:
        candidates = [
            (score, other)
            for other, score in scores.get(memory_key, {}).items()
            if other != memory_key and score >= min_score
        ]
        candidates.sort(key=lambda item: (-item[0], item[1]))
        for _score, other in candidates[:top_k]:
            edges.add((memory_key, other) if memory_key < other else (other, memory_key))

    neighbours: dict[str, set[str]] = defaultdict(set)
    for a, b in edges:
        neighbours[a].add(b)
        neighbours[b].add(a)

    all_keys = list(mentions)
    all_keys.extend(key for key in existing_related if key not in mentions)
    result: dict[str, list[str]] = {}
    for memory_key in all_keys:
        if not neighbours.get(memory_key):
            # 共起相手がいない記憶は既存 related_keys をそのまま温存（順序・件数維持）。
            result[memory_key] = list(dict.fromkeys(existing_related.get(memory_key, ())))
            continue
        combined = set(existing_related.get(memory_key, ())) | neighbours.get(memory_key, set())
        ranked = sorted(
            combined,
            key=lambda other: (-scores.get(memory_key, {}).get(other, 0.0), other),
        )
        result[memory_key] = ranked[:max_related] if max_related >= 0 else ranked
    return result, entity_stats


def compute_related(
    mentions_by_memory: Mapping[str, Iterable[str]],
    existing_related: Mapping[str, Sequence[str]],
    top_k: int = 8,
    max_df: int = 200,
    min_score: float = 0.5,
    max_related: int = 20,
) -> dict[str, list[str]]:
    """Return merged related_keys per memory from shared-entity idf scores.

    idf = log((N + 1) / (df + 1)) + 1.0. Entities with df > max_df are
    excluded from co-occurrence. Each memory picks its top_k neighbours with
    score >= min_score; selections are unioned symmetrically. Existing
    related_keys are kept, then capped deterministically by score desc, key asc.
    """
    return _compute(
        mentions_by_memory,
        existing_related,
        top_k=top_k,
        max_df=max_df,
        min_score=min_score,
        max_related=max_related,
    )[0]


def _parse_related(raw: object) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return list(dict.fromkeys(str(x) for x in raw))
    try:
        parsed = json.loads(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return list(dict.fromkeys(str(x) for x in parsed))


def load_inputs(
    conn: sqlite3.Connection,
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    rows = conn.execute(
        "SELECT key, related_keys FROM memories WHERE lifecycle_status = 'active'"
    ).fetchall()
    mentions_by_memory: dict[str, list[str]] = {row[0]: [] for row in rows}
    existing_related: dict[str, list[str]] = {
        row[0]: _parse_related(row[1]) for row in rows
    }
    mention_rows = conn.execute(
        "SELECT me.memory_key, me.entity_id FROM memory_entities me "
        "JOIN memories m ON m.key = me.memory_key "
        "WHERE m.lifecycle_status = 'active'"
    ).fetchall()
    for memory_key, entity_id in mention_rows:
        if memory_key in mentions_by_memory:
            mentions_by_memory[memory_key].append(str(entity_id))
    return mentions_by_memory, existing_related


def run(
    db_path: str,
    apply: bool = False,
    top_k: int = 8,
    max_df: int = 200,
    min_score: float = 0.5,
    max_related: int = 20,
) -> dict[str, object]:
    started = time.monotonic()
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        conn.isolation_level = None
        mentions_by_memory, existing_related = load_inputs(conn)
        source_mentions = {k: v for k, v in mentions_by_memory.items() if v}
        new_related, entity_stats = _compute(
            source_mentions,
            existing_related,
            top_k=top_k,
            max_df=max_df,
            min_score=min_score,
            max_related=max_related,
        )

        updates: list[tuple[str, str]] = []
        for memory_key, related in new_related.items():
            if related == existing_related.get(memory_key, []):
                continue
            updates.append((json.dumps(related, ensure_ascii=False), memory_key))

        total_edges: set[tuple[str, str]] = set()
        for memory_key, related in new_related.items():
            for other in related:
                if memory_key < other:
                    total_edges.add((memory_key, other))
                elif other < memory_key:
                    total_edges.add((other, memory_key))

        updated_rows = 0
        if apply and updates:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for related_json, memory_key in updates:
                    conn.execute(
                        "UPDATE memories SET related_keys = ? WHERE key = ?",
                        (related_json, memory_key),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            updated_rows = len(updates)

        top_shared = sorted(entity_stats, key=lambda item: (-item[1], item[0]))[:10]
        elapsed = round(time.monotonic() - started, 3)
        return {
            "applied": bool(apply),
            "target_memories": len(existing_related),
            "memories_with_mentions": len(source_mentions),
            "unique_edges": len(total_edges),
            "changed_rows": len(updates),
            "updated_rows": updated_rows,
            "excluded_frequent_entities": sum(
                1 for _e, df, _i in entity_stats if df > max_df
            ),
            "top_shared_entities": [
                {"entity_id": e, "df": df, "idf": round(idf, 4)}
                for e, df, idf in top_shared
            ],
            "elapsed_sec": elapsed,
        }
    finally:
        conn.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Backfill memories.related_keys from entity co-occurrence (deterministic)."
    )
    parser.add_argument("--db", required=True, help="Path to SQLite memory DB")
    parser.add_argument("--apply", action="store_true", help="Write changes (default: dry-run)")
    parser.add_argument("--top-k", type=int, default=8, help="Neighbours per memory (default 8)")
    parser.add_argument(
        "--max-df", type=int, default=200, help="Exclude entities with df above this (default 200)"
    )
    parser.add_argument(
        "--min-score", type=float, default=0.5, help="Minimum score (default 0.5)"
    )
    parser.add_argument(
        "--max-related", type=int, default=20, help="Maximum related_keys per memory (default 20)"
    )
    args = parser.parse_args(argv)
    stats = run(
        args.db,
        apply=args.apply,
        top_k=args.top_k,
        max_df=args.max_df,
        min_score=args.min_score,
        max_related=args.max_related,
    )
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

