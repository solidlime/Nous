"""長文記憶の block 索引の書き込み・更新・削除（#395）。

本体の記憶保存を絶対に失敗させないため、すべての例外をここで握って
advisory コード（BLOCK_INDEX_PARTIAL）を返すだけにする。
"""

from __future__ import annotations

import logging

from nous.domain.search.block_split import (
    BLOCK_MIN_CHARS,
    MAX_BLOCK_CHARS,
    MAX_BLOCKS_PER_RECORD,
    split_blocks,
)
from nous.domain.search.diagnostics import BLOCK_INDEX_PARTIAL
from nous.domain.shared.result import Failure

logger = logging.getLogger(__name__)


def _supports(vector_store: object, name: str) -> bool:
    return callable(getattr(vector_store, name, None))


async def replace_memory_blocks(
    vector_store: object,
    persona: str,
    key: str,
    content: str,
    *,
    min_chars: int = BLOCK_MIN_CHARS,
    max_chars: int = MAX_BLOCK_CHARS,
    max_blocks: int = MAX_BLOCKS_PER_RECORD,
    delete_if_short: bool = False,
) -> str | None:
    """作成/更新時に block を再生成する（旧 block 削除→新規 upsert）。

    delete_if_short: 更新で長文→短文になった場合に旧 block を消す。
    新規作成の短文では Qdrant に触らない（追加コストは長文のみ）。
    Returns: advisory code (BLOCK_INDEX_PARTIAL) or None on success/skip.
    """
    if vector_store is None or not key:
        return BLOCK_INDEX_PARTIAL
    try:
        text = content or ""
        if len(text) <= min_chars:
            # 短い記憶に更新された場合だけ、旧 block が残らないように消す。
            if delete_if_short and _supports(vector_store, "delete_blocks"):
                result = await vector_store.delete_blocks(persona, key)  # type: ignore[attr-defined]
                if isinstance(result, Failure):
                    return BLOCK_INDEX_PARTIAL
            return None
        blocks, partial = split_blocks(text, max_chars=max_chars, max_blocks=max_blocks)
        if not blocks:
            return None
        if not _supports(vector_store, "upsert_blocks"):
            return BLOCK_INDEX_PARTIAL
        if _supports(vector_store, "delete_blocks"):
            deleted = await vector_store.delete_blocks(persona, key)  # type: ignore[attr-defined]
            if isinstance(deleted, Failure):
                logger.warning("Block delete-before-upsert failed for %s", key)
        result = await vector_store.upsert_blocks(persona, key, blocks, batch_size=64)  # type: ignore[attr-defined]
        if isinstance(result, Failure):
            logger.warning("Block index upsert failed for %s: %s", key, result.error)
            return BLOCK_INDEX_PARTIAL
        return BLOCK_INDEX_PARTIAL if partial else None
    except Exception:  # noqa: BLE001 — 本体保存を絶対に壊さない
        logger.warning("Block index update failed for %s", key, exc_info=True)
        return BLOCK_INDEX_PARTIAL


async def delete_memory_blocks(vector_store: object, persona: str, key: str) -> str | None:
    """削除時に block を消す。失敗は握って advisory を返す。"""
    if vector_store is None or not key:
        return None
    if not _supports(vector_store, "delete_blocks"):
        return None
    try:
        result = await vector_store.delete_blocks(persona, key)  # type: ignore[attr-defined]
        if isinstance(result, Failure):
            logger.warning("Block delete failed for %s: %s", key, result.error)
            return BLOCK_INDEX_PARTIAL
    except Exception:  # noqa: BLE001
        logger.warning("Block delete failed for %s", key, exc_info=True)
        return BLOCK_INDEX_PARTIAL
    return None
