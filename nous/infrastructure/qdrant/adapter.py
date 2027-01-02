from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

import numpy as np

from nous.domain.shared.errors import VectorStoreError
from nous.domain.shared.result import Failure, Result, Success
from nous.infrastructure import runtime_status
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from nous.infrastructure.embedding.model import EmbeddingModel
    from nous.infrastructure.qdrant.client import QdrantClientManager

logger = get_logger(__name__)


class QdrantVectorStore:
    """Vector store adapter for memory search using Qdrant."""

    def __init__(
        self,
        client_manager: QdrantClientManager,
        embedding_model: EmbeddingModel,
        collection_prefix: str = "memory_",
    ) -> None:
        self.client_manager = client_manager
        self.embedding = embedding_model
        self.collection_prefix = collection_prefix

    def collection_name(self, persona: str) -> str:
        """Get the collection name for a persona."""
        return f"{self.collection_prefix}{persona}"

    def embedding_fingerprint(self, content: str) -> str:
        """sha256(model_name + dimensions + content) — 再 encode 要否の判定に使う。

        モデル名と MRL 切り詰め次元の両方を混ぜることで、モデル変更でも次元変更でも
        全再計算になる（同一モデルで dimensions だけ変えた場合の取りこぼしを防ぐ）。
        """
        config = getattr(self.embedding, "config", None)
        model_name = getattr(config, "model", "") or ""
        dimensions = getattr(config, "dimensions", None)
        return hashlib.sha256(f"{model_name}\x1f{dimensions}\x1f{content}".encode()).hexdigest()

    # ------------------------------------------------------------------
    # Async API (all methods are async, using AsyncQdrantClient)
    # ------------------------------------------------------------------

    async def ensure_collection(self, persona: str) -> Result[None, VectorStoreError]:
        """Create the Qdrant collection for a persona if it does not exist."""
        name = self.collection_name(persona)
        try:
            from qdrant_client.models import Distance, VectorParams

            client = await self.client_manager.get_client()
            collections = (await client.get_collections()).collections
            if any(c.name == name for c in collections):
                return await self._validate_collection_dimension(client, name, persona)
            dim = await self.embedding.async_dimension()
            await client.create_collection(
                collection_name=name,
                vectors_config=VectorParams(
                    size=dim,
                    distance=Distance.COSINE,
                ),
            )
            logger.info("Created Qdrant collection: %s", name)
            return Success(None)
        except Exception as e:
            err_str = str(e)
            if "No such file or directory" in err_str or "storage" in err_str.lower():
                logger.error(
                    "Failed to ensure collection %s: %s\n"
                    "HINT: Qdrant's storage directory is missing. "
                    "Run via `docker-compose up -d` so the ./data/qdrant volume is mounted, "
                    "or pre-create the storage directory before starting Qdrant standalone.",
                    name,
                    e,
                )
            else:
                logger.error("Failed to ensure collection %s: %s", name, e)
            return Failure(VectorStoreError(str(e)))

    async def _validate_collection_dimension(
        self,
        client,
        name: str,
        persona: str,
    ) -> Result[None, VectorStoreError]:
        """Reject an existing collection whose vector size != embedding.dimension.

        モデル/次元変更後に旧次元のコレクションをそのまま使うと検索が無言で
        壊れるため、明示的に失敗させて再構築を促す。
        """
        expected = await self.embedding.async_dimension()
        info = await client.get_collection(collection_name=name)
        vectors_config = getattr(getattr(getattr(info, "config", None), "params", None), "vectors", None)
        if isinstance(vectors_config, dict):
            vectors_config = next(iter(vectors_config.values()), None)
        actual = getattr(vectors_config, "size", None)
        if actual is not None and actual != expected:
            model = getattr(getattr(self.embedding, "config", None), "model", "?")
            message = (
                f"Qdrant collection '{name}' has vector size {actual}, but embedding "
                f"model '{model}' produces {expected}-dim vectors. Vector search would be "
                f"meaningless. Rebuild the collection: delete '{name}' and restart, or call "
                f"rebuild_collection('{persona}') to re-index all memories."
            )
            logger.error("Embedding dimension mismatch: %s", message)
            return Failure(VectorStoreError(message))
        return Success(None)

    async def upsert(
        self,
        persona: str,
        key: str,
        content: str,
        metadata: dict | None = None,
        lifecycle_status: str = "active",
    ) -> Result[None, VectorStoreError]:
        """Embed and upsert a memory into the vector store.

        fingerprint が同一の既存 point は再 encode しない（ASIST fingerprint 方式）。
        旧 point（fingerprint 無し）は同一内容なら encode 済みとみなし、payload に
        fingerprint を付けるだけにする。判定に使う retrieve が失敗した場合は
        fail-open（再 encode）で従来挙動に落ちる。
        """
        try:
            from qdrant_client.models import PointStruct

            client = await self.client_manager.get_client()
            name = self.collection_name(persona)
            point_id = self._key_to_id(key)
            fingerprint = self.embedding_fingerprint(content)

            existing = await self._fetch_payload(client, name, point_id)
            if existing is not None and existing.get("content") == content:
                lifecycle_payload: dict = {}
                current_lifecycle = existing.get("lifecycle_status")
                if current_lifecycle != lifecycle_status and (
                    current_lifecycle is not None or lifecycle_status != "active"
                ):
                    lifecycle_payload["lifecycle_status"] = lifecycle_status
                prev = existing.get("embedding_fingerprint")
                if prev is None:
                    # 旧 point: 既に embed 済みなので payload だけ更新（再 encode しない）。
                    payload_update = {"embedding_fingerprint": fingerprint, **lifecycle_payload}
                    await client.set_payload(
                        collection_name=name,
                        payload=payload_update,
                        points=[point_id],
                    )
                    logger.info("Backfilled embedding_fingerprint for key: %s", key)
                    return Success(None)
                if prev == fingerprint:
                    if lifecycle_payload:
                        await client.set_payload(
                            collection_name=name,
                            payload=lifecycle_payload,
                            points=[point_id],
                        )
                        logger.info(
                            "Synced lifecycle_status=%s for key: %s",
                            lifecycle_status,
                            key,
                        )
                    logger.debug("Skipped re-encode (fingerprint unchanged): %s", key)
                    return Success(None)

            vector = await self.embedding.async_encode(content, is_query=False)
            payload: dict = {
                "key": key,
                "content": content,
                "embedding_fingerprint": fingerprint,
                "lifecycle_status": lifecycle_status,
                "created_at": datetime.now(UTC).isoformat(),
            }
            if metadata:
                payload.update(metadata)

            point = PointStruct(
                id=point_id,
                vector=vector.tolist(),
                payload=payload,
            )
            await client.upsert(
                collection_name=name,
                points=[point],
            )
            logger.info("Upserted vector for key: %s", key)
            return Success(None)
        except Exception as e:
            logger.error("Failed to upsert vector for %s: %s", key, e)
            return Failure(VectorStoreError(str(e)))

    async def _fetch_payload(self, client, collection: str, point_id: str) -> dict | None:
        """既存 point の payload を取る（無し = 空 dict、取得失敗 = None）。"""
        try:
            records = await client.retrieve(
                collection_name=collection,
                ids=[point_id],
                with_payload=True,
                with_vectors=False,
            )
            return dict(records[0].payload or {}) if records else {}
        except Exception as e:
            logger.debug("Fingerprint lookup failed for %s (re-encode): %s", point_id, e)
            return None

    async def search(
        self,
        persona: str,
        query: str,
        limit: int = 10,
    ) -> Result[list[tuple[str, float]], VectorStoreError]:
        """Semantic search with pure vector similarity. Returns list of (memory_key, score)."""
        if not self.embedding.is_loaded:
            # Cold start: kick off a single background load (self-healing) and
            # fall back to keyword/FTS rather than blocking this request for
            # seconds. ensure_loaded_background() guards against thread storms.
            # Report the state so recall can surface a degraded advisory instead
            # of treating this as "no hits".
            runtime_status.report("embedding", loaded=False, error="embedding model not loaded (cold start)")
            self.embedding.ensure_loaded_background()
            return Success([])
        try:
            vector = await self.embedding.async_encode(query, is_query=True)
        except Exception as e:
            logger.error("Failed to search vectors for '%s': %s", query, e)
            runtime_status.report(
                "embedding",
                loaded=self.embedding.is_loaded,
                error=f"encode failed: {e}",
            )
            return Failure(VectorStoreError(str(e)))
        try:
            client = await self.client_manager.get_client()
            from qdrant_client.models import FieldCondition, Filter, MatchValue

            response = await client.query_points(
                collection_name=self.collection_name(persona),
                query=vector.tolist(),
                limit=limit,
                query_filter=Filter(
                    must_not=[
                        FieldCondition(key="point_kind", match=MatchValue(value="block")),
                        FieldCondition(key="lifecycle_status", match=MatchValue(value="tombstoned")),
                    ]
                ),
            )
            results = response.points if response else []
        except Exception as e:
            logger.error("Failed to search vectors for '%s': %s", query, e)
            runtime_status.report("qdrant", ok=False, error=str(e))
            return Failure(VectorStoreError(str(e)))
        runtime_status.report("qdrant", ok=True, error="")
        return Success(
            [
                (r.payload.get("key", ""), r.score)  # type: ignore[union-attr]
                for r in results
                if r.payload
            ],
        )

    @staticmethod
    def block_point_id(key: str, block_index: int) -> str:
        """block point の決定的 ID（uuid5）。再 upsert しても同じ ID に冪等。"""
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"nous:block:{key}:{block_index}"))

    async def upsert_blocks(
        self,
        persona: str,
        key: str,
        blocks: list[str],
        batch_size: int = 64,
        *,
        yield_sleep_s: float = 0.0,
        should_commit_fn: Callable[[], bool] | None = None,
    ) -> Result[int, VectorStoreError]:
        """長文記憶の block を埋め込んで block payload 付きで upsert する（#395）。"""
        if not blocks:
            return Success(0)
        try:
            from qdrant_client.models import PointStruct

            client = await self.client_manager.get_client()
            name = self.collection_name(persona)
            step = max(1, int(batch_size or 1))
            total = 0
            for start in range(0, len(blocks), step):
                if should_commit_fn is not None and not should_commit_fn():
                    return Success(total)
                batch = blocks[start : start + step]
                vectors = await self.embedding.async_encode_batch(batch, is_query=False)
                if should_commit_fn is not None and not should_commit_fn():
                    return Success(total)
                points: list[PointStruct] = []
                for offset, (text, vec) in enumerate(zip(batch, vectors, strict=True)):
                    block_index = start + offset
                    points.append(
                        PointStruct(
                            id=self.block_point_id(key, block_index),
                            vector=vec.tolist(),
                            payload={
                                "key": key,
                                "memory_key": key,
                                "persona": persona,
                                "point_kind": "block",
                                "content": text,
                                "block_index": block_index,
                                "block_count": len(blocks),
                                "embedding_fingerprint": self.embedding_fingerprint(text),
                            },
                        )
                    )
                await client.upsert(collection_name=name, points=points)
                total += len(points)
                if yield_sleep_s > 0 and start + step < len(blocks):
                    await asyncio.sleep(yield_sleep_s)
            logger.info("Upserted %d block vectors for key: %s", total, key)
            return Success(total)
        except Exception as e:
            logger.error("Failed to upsert blocks for %s: %s", key, e)
            return Failure(VectorStoreError(str(e)))

    async def search_blocks(
        self,
        persona: str,
        query: str,
        limit: int = 32,
    ) -> Result[list[tuple[str, float]], VectorStoreError]:
        """block 用ベクトル検索（1 クエリ・limit 有界）。"""
        if not self.embedding.is_loaded:
            self.embedding.ensure_loaded_background()
            return Success([])
        try:
            from qdrant_client.models import FieldCondition, Filter, MatchValue

            bounded = max(1, min(int(limit or 1), 64))
            vector = await self.embedding.async_encode(query, is_query=True)
            client = await self.client_manager.get_client()
            response = await client.query_points(
                collection_name=self.collection_name(persona),
                query=vector.tolist(),
                limit=bounded,
                query_filter=Filter(must=[FieldCondition(key="point_kind", match=MatchValue(value="block"))]),
            )
            points = response.points if response else []
            return Success(
                [
                    (str(r.payload.get("memory_key") or r.payload.get("key") or ""), float(r.score))
                    for r in points
                    if r.payload
                ]
            )
        except Exception as e:
            logger.error("Failed to search blocks for '%s': %s", query, e)
            return Failure(VectorStoreError(str(e)))

    async def delete_blocks(self, persona: str, key: str) -> Result[None, VectorStoreError]:
        """記憶に紐づく block point を filter delete で消す。"""
        try:
            from qdrant_client.models import FieldCondition, Filter, MatchValue

            client = await self.client_manager.get_client()
            await client.delete(
                collection_name=self.collection_name(persona),
                points_selector=Filter(
                    must=[
                        FieldCondition(key="point_kind", match=MatchValue(value="block")),
                        FieldCondition(key="memory_key", match=MatchValue(value=key)),
                    ]
                ),
            )
            return Success(None)
        except Exception as e:
            logger.error("Failed to delete blocks for %s: %s", key, e)
            return Failure(VectorStoreError(str(e)))

    async def upsert_batch(
        self,
        persona: str,
        memories: list[tuple[str, str]],
        batch_size: int = 64,
    ) -> Result[int, VectorStoreError]:
        """Batch upsert multiple memories. Returns count of upserted points."""
        if not memories:
            return Success(0)
        try:
            from qdrant_client.models import PointStruct

            contents = [content for _, content in memories]
            vectors = await self.embedding.async_encode_batch(contents, is_query=False)
            client = await self.client_manager.get_client()
            now_iso = datetime.now(UTC).isoformat()
            total = 0
            for i in range(0, len(memories), batch_size):
                batch = memories[i : i + batch_size]
                batch_vectors = vectors[i : i + batch_size]
                points: list[PointStruct] = []
                for (key, content), vec in zip(batch, batch_vectors, strict=True):
                    points.append(
                        PointStruct(
                            id=self._key_to_id(key),
                            vector=vec.tolist(),
                            payload={
                                "key": key,
                                "content": content,
                                "embedding_fingerprint": self.embedding_fingerprint(content),
                                "lifecycle_status": "active",
                                "created_at": now_iso,
                            },
                        )
                    )
                await client.upsert(
                    collection_name=self.collection_name(persona),
                    points=points,
                )
                total += len(points)
            logger.info(
                "Batch upserted %d vectors for persona: %s",
                total,
                persona,
            )
            return Success(total)
        except Exception as e:
            logger.error("Failed to batch upsert for '%s': %s", persona, e)
            return Failure(VectorStoreError(str(e)))

    async def reencode_stale(
        self,
        persona: str,
        batch_size: int = 32,
    ) -> Result[int, VectorStoreError]:
        """Re-encode points whose embedding_fingerprint is stale.

        モデルまたは MRL 次元の変更後、旧空間のベクトルを持つ point を新しい空間で
        再エンコードして上書きする。fingerprint が一致する point は触らないため
        再実行可能（中断しても各部分適用は新旧どちらかの有効なベクトルを持つ）。
        戻り値は再エンコードした件数。
        """
        name = self.collection_name(persona)
        started = time.monotonic()
        try:
            client = await self.client_manager.get_client()
            info = await client.get_collection(collection_name=name)
            total = info.points_count or 0
            logger.info("Embedding migration: scanning %d points in %s", total, name)
            scanned = 0
            reencoded = 0
            missing_block_content = 0
            offset = None
            pending: list[tuple] = []
            while True:
                records, offset = await client.scroll(
                    collection_name=name,
                    limit=batch_size,
                    offset=offset,
                    with_payload=True,
                    with_vectors=False,
                )
                if not records:
                    break
                for rec in records:
                    scanned += 1
                    payload = dict(rec.payload or {})
                    content = payload.get("content", "")
                    if not content:
                        if payload.get("point_kind") == "block":
                            missing_block_content += 1
                        continue
                    if payload.get("embedding_fingerprint") == self.embedding_fingerprint(content):
                        continue
                    pending.append((rec.id, payload))
                    if len(pending) >= batch_size:
                        reencoded += await self._reencode_points(client, name, pending)
                        pending.clear()
                        logger.info(
                            "Embedding migration: %d re-encoded (%d/%d scanned) in %s",
                            reencoded,
                            scanned,
                            total,
                            name,
                        )
                if offset is None:
                    break
            if pending:
                reencoded += await self._reencode_points(client, name, pending)
            if missing_block_content:
                logger.warning(
                    "Embedding migration: %d legacy block points missing content were skipped in %s",
                    missing_block_content,
                    name,
                )
            logger.info(
                "Embedding migration complete for %s: %d re-encoded / %d scanned in %.1fs",
                name,
                reencoded,
                scanned,
                time.monotonic() - started,
            )
            return Success(reencoded)
        except Exception as e:
            logger.error(
                "Embedding migration failed for %s (partial results are valid; re-run to resume): %s",
                name,
                e,
            )
            return Failure(VectorStoreError(str(e)))

    async def _reencode_points(self, client, name: str, pending: list[tuple]) -> int:
        """Re-encode and upsert one batch of stale points (payload preserved)."""
        from qdrant_client.models import PointStruct

        contents = [payload.get("content", "") for _, payload in pending]
        vectors = await self.embedding.async_encode_batch(contents, is_query=False)
        points = []
        for (point_id, payload), content, vec in zip(pending, contents, vectors, strict=True):
            new_payload = dict(payload)
            new_payload["embedding_fingerprint"] = self.embedding_fingerprint(content)
            points.append(PointStruct(id=point_id, vector=vec.tolist(), payload=new_payload))
        await client.upsert(collection_name=name, points=points)
        return len(points)

    async def retrieve_vectors(
        self,
        persona: str,
        keys: list[str],
        *,
        expected_contents: dict[str, str] | None = None,
    ) -> Result[dict[str, np.ndarray], VectorStoreError]:
        """Fetch stored vectors by memory keys in ONE batch (no re-encode).

        Returns ``{memory_key: vector}`` for points that exist in Qdrant.
        Keys without a point are simply absent from the mapping — callers
        treat them as cosine-less (SQLite-only memories).
        When ``expected_contents`` is provided, points whose payload
        ``embedding_fingerprint`` disagrees with the expected content are
        omitted so callers re-encode cleanly during model migrations.
        """
        if not keys:
            return Success({})
        try:
            client = await self.client_manager.get_client()
            ids = [self._key_to_id(k) for k in keys]
            records = await client.retrieve(
                collection_name=self.collection_name(persona),
                ids=ids,
                with_payload=True,
                with_vectors=True,
            )
            vectors: dict[str, np.ndarray] = {}
            for rec in records:
                payload = rec.payload or {}
                key = payload.get("key", "")
                if not key:
                    continue
                if expected_contents is not None and key in expected_contents:
                    prev_fp = payload.get("embedding_fingerprint")
                    if prev_fp != self.embedding_fingerprint(expected_contents[key]):
                        continue
                # qdrant の型定義上 vector は宽い union だが、upsert は list[float] のみ書く
                vec = cast("list[float]", rec.vector)
                if vec is not None:
                    vectors[key] = np.asarray(vec, dtype=float)
            return Success(vectors)
        except Exception as e:
            logger.error("Failed to retrieve vectors for '%s' (%d keys): %s", persona, len(keys), e)
            return Failure(VectorStoreError(str(e)))

    async def reconcile_orphans(
        self,
        persona: str,
        live_keys_fn: Callable[[], set[str] | None],
    ) -> Result[int, VectorStoreError]:
        """Delete orphan, tombstoned, and state-marker points from Qdrant.

        Scrolls the entire collection FIRST and only snapshots ``live_keys_fn()``
        AFTER scrolling finishes so concurrent inserts created mid-scroll are
        never mistakenly treated as orphans.
        """
        from nous.models.memory import is_state_marker

        collection = self.collection_name(persona)
        try:
            from qdrant_client.models import ExtendedPointId, PointIdsList

            client = await self.client_manager.get_client()
            scanned: list[tuple[ExtendedPointId, str, str]] = []
            offset = None
            while True:
                records, offset = await client.scroll(
                    collection_name=collection,
                    limit=256,
                    offset=offset,
                    with_payload=True,
                    with_vectors=False,
                )
                for rec in records:
                    payload = rec.payload or {}
                    key = str(payload.get("memory_key") or payload.get("key") or "")
                    content = str(payload.get("content") or "")
                    scanned.append((rec.id, key, content))
                if offset is None:
                    break

            live_keys = live_keys_fn()
            if live_keys is None or len(live_keys) == 0:
                logger.warning(
                    "Qdrant orphan reconciliation skipped for '%s': live SQLite key set unavailable or empty",
                    persona,
                )
                return Success(0)

            orphan_ids = [
                pid for pid, key, content in scanned if not key or key not in live_keys or is_state_marker(content)
            ]
            for i in range(0, len(orphan_ids), 100):
                await client.delete(
                    collection_name=collection,
                    points_selector=PointIdsList(points=orphan_ids[i : i + 100]),
                )
            logger.info(
                "Qdrant orphan reconciliation for '%s': scanned=%d live_sqlite=%d deleted=%d",
                persona,
                len(scanned),
                len(live_keys),
                len(orphan_ids),
            )
            return Success(len(orphan_ids))
        except Exception as e:
            logger.warning("Qdrant orphan reconciliation failed for '%s': %s", persona, e)
            return Failure(VectorStoreError(str(e)))

    async def backfill_missing(
        self,
        persona: str,
        live_rows_fn: Callable[[], list[tuple[str, str, str]] | None],
        *,
        batch_size: int = 4,
        yield_sleep_s: float = 0.4,
        refresh_rows_fn: Callable[[list[str]], list[tuple[str, str, str]]] | None = None,
        block_min_chars: int = 0,
        block_max_chars: int = 739,
        block_max_blocks: int = 512,
    ) -> Result[int, VectorStoreError]:
        """Backfill live SQLite memories missing from Qdrant in throttled micro-batches.

        Scrolls Qdrant FIRST and snapshots ``live_rows_fn()`` AFTER scrolling so
        concurrent writes are not missed. Each micro-batch is immediately upserted
        with ``embedding_fingerprint`` and ``lifecycle_status``, making this
        resumable and idempotent across restarts.
        """
        from nous.models.memory import is_state_marker

        name = self.collection_name(persona)
        started = time.monotonic()
        try:
            from qdrant_client.models import PointStruct

            client = await self.client_manager.get_client()
            existing_main_keys: set[str] = set()
            existing_block_parents: set[str] = set()
            offset = None
            while True:
                records, offset = await client.scroll(
                    collection_name=name,
                    limit=256,
                    offset=offset,
                    with_payload=True,
                    with_vectors=False,
                )
                for rec in records:
                    payload = rec.payload or {}
                    if payload.get("point_kind") == "block":
                        parent = str(payload.get("memory_key") or payload.get("key") or "")
                        if parent:
                            existing_block_parents.add(parent)
                    else:
                        key = str(payload.get("key") or "")
                        if key:
                            existing_main_keys.add(key)
                if offset is None:
                    break

            live_rows = live_rows_fn()
            if not live_rows:
                logger.info(
                    "Qdrant missing-vector backfill skipped for '%s': live SQLite rows unavailable or empty",
                    persona,
                )
                return Success(0)

            def _filter_rows(rows: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
                seen: set[str] = set()
                kept: list[tuple[str, str, str]] = []
                for k, c, lc in rows:
                    if not k or k in seen:
                        continue
                    if not c.strip() or lc == "tombstoned" or is_state_marker(c):
                        continue
                    seen.add(k)
                    kept.append((k, c, lc))
                return kept

            filtered_live = _filter_rows(live_rows)
            missing_main = [row for row in filtered_live if row[0] not in existing_main_keys]
            effective_batch = max(1, int(batch_size or 1))
            upserted = 0
            for i in range(0, len(missing_main), effective_batch):
                batch = missing_main[i : i + effective_batch]
                if refresh_rows_fn is not None:
                    batch = _filter_rows(refresh_rows_fn([k for k, _, _ in batch]))
                    if not batch:
                        continue
                contents = [c for _, c, _ in batch]
                vectors = await self.embedding.async_encode_batch(contents, is_query=False)
                # encode 中（J4125 で数秒）に削除・編集された行は復活・上書きしない。
                if refresh_rows_fn is not None:
                    post_rows = _filter_rows(refresh_rows_fn([k for k, _, _ in batch]))
                    post_map = {rk: (rc, rlc) for rk, rc, rlc in post_rows}
                    encoded_pairs = [
                        ((k, c, lc), vec)
                        for (k, c, lc), vec in zip(batch, vectors, strict=True)
                        if post_map.get(k) == (c, lc)
                    ]
                else:
                    encoded_pairs = list(zip(batch, vectors, strict=True))
                if encoded_pairs:
                    now_iso = datetime.now(UTC).isoformat()
                    points = [
                        PointStruct(
                            id=self._key_to_id(k),
                            vector=vec.tolist(),
                            payload={
                                "key": k,
                                "content": c,
                                "embedding_fingerprint": self.embedding_fingerprint(c),
                                "lifecycle_status": lc or "active",
                                "created_at": now_iso,
                            },
                        )
                        for (k, c, lc), vec in encoded_pairs
                    ]
                    await client.upsert(collection_name=name, points=points)
                    upserted += len(points)
                    processed = min(i + effective_batch, len(missing_main))
                    if processed == len(missing_main) or (upserted - len(points)) // 100 < upserted // 100:
                        logger.info(
                            "Qdrant missing-vector backfill progress for '%s': %d/%d upserted",
                            persona,
                            upserted,
                            len(missing_main),
                        )
                if yield_sleep_s > 0 and i + effective_batch < len(missing_main):
                    await asyncio.sleep(yield_sleep_s)

            blocks_backfilled = 0
            if block_min_chars > 0:
                from nous.application.memory.block_index import replace_memory_blocks

                missing_blocks = [
                    (k, c) for k, c, _ in filtered_live if len(c) > block_min_chars and k not in existing_block_parents
                ]
                for idx, (k, c) in enumerate(missing_blocks):
                    expected_c = c
                    if refresh_rows_fn is not None:
                        refreshed = _filter_rows(refresh_rows_fn([k]))
                        refreshed = [(rk, rc, rlc) for rk, rc, rlc in refreshed if len(rc) > block_min_chars]
                        if not refreshed:
                            continue
                        expected_c = refreshed[0][1]

                    if refresh_rows_fn is not None:
                        _refresh_fn = refresh_rows_fn

                        def _still_matches(
                            target_k: str = k,
                            target_c: str = expected_c,
                            refresh_fn: Callable[[list[str]], list[tuple[str, str, str]]] = _refresh_fn,
                        ) -> bool:
                            return any(
                                rk == target_k and rc == target_c for rk, rc, _ in _filter_rows(refresh_fn([target_k]))
                            )

                        should_commit_fn: Callable[[], bool] | None = _still_matches
                    else:
                        should_commit_fn = None

                    advisory = await replace_memory_blocks(
                        self,
                        persona,
                        k,
                        expected_c,
                        min_chars=block_min_chars,
                        max_chars=block_max_chars,
                        max_blocks=block_max_blocks,
                        delete_if_short=False,
                        batch_size=effective_batch,
                        yield_sleep_s=yield_sleep_s,
                        should_commit_fn=should_commit_fn,
                    )
                    if refresh_rows_fn is not None:
                        after = _filter_rows(refresh_rows_fn([k]))
                        if not after:
                            # encode 中に tombstone/削除された場合は孤立 block を残さない。
                            await self.delete_blocks(persona, k)
                        elif advisory is None and any(rk == k and rc == expected_c for rk, rc, _ in after):
                            blocks_backfilled += 1
                    elif advisory is None:
                        blocks_backfilled += 1
                    if yield_sleep_s > 0 and idx + 1 < len(missing_blocks):
                        await asyncio.sleep(yield_sleep_s)

            logger.info(
                "Qdrant missing-vector backfill for '%s': existing=%d live_sqlite=%d missing=%d upserted=%d blocks=%d in %.1fs",
                persona,
                len(existing_main_keys),
                len(filtered_live),
                len(missing_main),
                upserted,
                blocks_backfilled,
                time.monotonic() - started,
            )
            return Success(upserted)
        except Exception as e:
            logger.warning(
                "Qdrant missing-vector backfill failed for '%s' (partial results are valid; re-run to resume): %s",
                persona,
                e,
            )
            return Failure(VectorStoreError(str(e)))

    async def delete(self, persona: str, key: str) -> Result[None, VectorStoreError]:
        """Delete a point from the vector store."""
        try:
            from qdrant_client.models import PointIdsList

            await (await self.client_manager.get_client()).delete(
                collection_name=self.collection_name(persona),
                points_selector=PointIdsList(points=[self._key_to_id(key)]),
            )
            logger.info("Deleted vector for key: %s", key)
            return Success(None)
        except Exception as e:
            logger.error("Failed to delete vector for %s: %s", key, e)
            return Failure(VectorStoreError(str(e)))

    async def count(self, persona: str) -> Result[int, VectorStoreError]:
        """Count points in the persona's collection."""
        try:
            info = await (await self.client_manager.get_client()).get_collection(
                collection_name=self.collection_name(persona),
            )
            return Success(info.points_count or 0)
        except Exception as e:
            logger.error("Failed to count vectors for '%s': %s", persona, e)
            return Failure(VectorStoreError(str(e)))

    async def rebuild_collection(self, persona: str) -> Result[None, VectorStoreError]:
        """Delete and recreate collection for a persona."""
        name = self.collection_name(persona)
        try:
            try:
                await (await self.client_manager.get_client()).delete_collection(name)
                logger.info("Deleted collection: %s", name)
            except Exception:
                logger.debug(
                    "Collection %s did not exist, skipping delete",
                    name,
                )
            return await self.ensure_collection(persona)
        except Exception as e:
            logger.error("Failed to rebuild collection '%s': %s", name, e)
            return Failure(VectorStoreError(str(e)))

    @staticmethod
    def _key_to_id(key: str) -> str:
        """Convert a memory key to a deterministic UUID-like hex string for Qdrant."""
        return hashlib.md5(key.encode(), usedforsecurity=False).hexdigest()

    async def reconnect(
        self,
        new_url: str | None = None,
        new_api_key: str | None = None,
    ) -> dict:
        """Reconnect the Qdrant client. Delegates to client_manager."""
        return await self.client_manager.reconnect(new_url=new_url, new_api_key=new_api_key)

    async def get_connection_status(self) -> dict:
        """Return connection status. Delegates to client_manager."""
        return await self.client_manager.get_connection_status()
