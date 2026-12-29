"""既存の長文記憶に block 索引を張るバックフィル CLI（#395）。

使い方:
    python scripts/backfill_memory_blocks.py --dry-run
    python scripts/backfill_memory_blocks.py --persona herta
    python scripts/backfill_memory_blocks.py --persona herta --dry-run

冪等（uuid5 の block point を delete→upsert、または upsert 上書き）。
1 件の失敗でも他の記憶・他の persona を止めない。
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nous.domain.search.block_split import (  # noqa: E402
    MAX_BLOCK_CHARS,
    MAX_BLOCKS_PER_RECORD,
    split_blocks,
)
from nous.domain.search.diagnostics import BLOCK_INDEX_PARTIAL  # noqa: E402

logger = logging.getLogger("backfill_memory_blocks")


def plan_blocks(
    content: str,
    *,
    min_chars: int = 739,
    max_chars: int = MAX_BLOCK_CHARS,
    max_blocks: int = MAX_BLOCKS_PER_RECORD,
) -> list[str]:
    """block 索引の対象なら分割結果を返す（短い記憶は空リスト）。"""
    text = content or ""
    if len(text) <= min_chars:
        return []
    blocks, _partial = split_blocks(text, max_chars=max_chars, max_blocks=max_blocks)
    return blocks


def _persona_names(persona_dir: str, only: list[str] | None) -> list[str]:
    if only:
        return list(only)
    base = Path(persona_dir)
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir() and not p.name.startswith("."))


async def _run_for_persona(settings, persona: str, *, dry_run: bool) -> tuple[int, int, int]:
    """Returns (scanned, indexed, failed)."""
    from nous.infrastructure.sqlite.connection import SQLiteConnection

    conn = SQLiteConnection(settings.persona_dir, persona)
    db = conn.get_memory_db()
    search_cfg = getattr(settings, "search", None)
    min_chars = int(getattr(search_cfg, "block_min_chars", 739) or 739)
    max_chars = int(getattr(search_cfg, "block_max_chars", MAX_BLOCK_CHARS) or MAX_BLOCK_CHARS)
    max_blocks = int(getattr(search_cfg, "block_max_blocks", MAX_BLOCKS_PER_RECORD) or MAX_BLOCKS_PER_RECORD)
    rows = db.execute(
        "SELECT key, content FROM memories WHERE lifecycle_status != 'tombstoned' AND length(content) > ?",
        (min_chars,),
    ).fetchall()
    scanned = len(rows)
    if dry_run:
        total_blocks = 0
        for row in rows:
            blocks = plan_blocks(
                row["content"], min_chars=min_chars, max_chars=max_chars, max_blocks=max_blocks
            )
            total_blocks += len(blocks)
        print(f"[dry-run] persona={persona}: long_memories={scanned}, planned_blocks={total_blocks}")
        return scanned, total_blocks, 0

    vector_store = None
    mgr = None
    try:
        from nous.application import use_cases

        mgr = use_cases.QdrantClientManager(settings.qdrant.url, settings.qdrant.api_key)
        await mgr.connect()
        if not await mgr.health_check():
            print(f"[skip] persona={persona}: Qdrant unhealthy", file=sys.stderr)
            return scanned, 0, scanned
        from nous.infrastructure.embedding.model import EmbeddingModel

        embedding = EmbeddingModel(config=settings.embedding)
        vector_store = use_cases.QdrantVectorStore(mgr, embedding, settings.qdrant.collection_prefix)
        ensured = await vector_store.ensure_collection(persona)
        if getattr(ensured, "is_ok", False) is not True:
            print(f"[skip] persona={persona}: ensure_collection failed: {ensured}", file=sys.stderr)
            return scanned, 0, scanned

        from nous.application.memory.block_index import replace_memory_blocks

        indexed = 0
        failed = 0
        for row in rows:
            key = row["key"]
            try:
                advisory = await replace_memory_blocks(
                    vector_store,
                    persona,
                    key,
                    row["content"],
                    min_chars=min_chars,
                    max_chars=max_chars,
                    max_blocks=max_blocks,
                )
                if advisory == BLOCK_INDEX_PARTIAL:
                    failed += 1
                    logger.warning("partial/failed block index: persona=%s key=%s", persona, key)
                else:
                    indexed += 1
            except Exception:  # noqa: BLE001 — 1 件の失敗で他を止めない
                failed += 1
                logger.warning("block backfill failed: persona=%s key=%s", persona, key, exc_info=True)
        print(f"[done] persona={persona}: long_memories={scanned}, indexed={indexed}, failed={failed}")
        return scanned, indexed, failed
    except Exception:  # noqa: BLE001
        logger.warning("persona backfill failed: %s", persona, exc_info=True)
        return scanned, 0, scanned
    finally:
        if mgr is not None:
            try:
                await mgr.close()
            except Exception:  # noqa: BLE001
                pass


async def _main(args: argparse.Namespace) -> None:
    from nous.config.settings import get_settings

    settings = get_settings()
    if args.data_root:
        settings.data_root = args.data_root
    personas = _persona_names(settings.persona_dir, args.persona)
    totals = [0, 0, 0]
    for persona in personas:
        try:
            scanned, indexed, failed = await _run_for_persona(settings, persona, dry_run=args.dry_run)
            totals[0] += scanned
            totals[1] += indexed
            totals[2] += failed
        except Exception:  # noqa: BLE001
            logger.warning("persona failed: %s", persona, exc_info=True)
            totals[2] += 1
    print(f"[total] personas={len(personas)}, scanned={totals[0]}, indexed={totals[1]}, failed={totals[2]}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Backfill block vectors for long memories")
    parser.add_argument("--dry-run", action="store_true", help="count only, do not write Qdrant")
    parser.add_argument("--persona", action="append", default=None, help="persona name (repeatable)")
    parser.add_argument("--data-root", default=None, help="override data root")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_main(args))


if __name__ == "__main__":
    main()
