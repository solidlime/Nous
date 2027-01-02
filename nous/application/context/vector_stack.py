"""Vector stack: embedding / reranker / Qdrant store / search engine (責務3+5ベクトル系).

AppContext（composition root の facade）が継承する mixin。
初期化・プロパティ・ベクトル同期イベント購読の実装本体を担う。

状態属性（_vector_store, _embedding, _reranker, _search_engine, _search_engine_lock,
_vector_store_lock/_ready/_init_started）は AppContext のインスタンス上に
保持される（テストが直接代入する互換属性でもある）。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from typing import TYPE_CHECKING

from nous.domain.search.engine import SearchEngine, invalidate_query_cache
from nous.domain.search.ranker import (
    ChainedRanker,
    EmotionRecallBiasRanker,
    RRFRanker,
    TopicAffinityRanker,
)
from nous.domain.shared.result import Failure, Success
from nous.infrastructure.embedding.model import EmbeddingModel

if TYPE_CHECKING:
    import numpy as np

    from nous.config.settings import Settings
    from nous.domain.memory.graph import EntityService
    from nous.domain.memory.service import MemoryService
    from nous.domain.search.judge import DecisionJudge
    from nous.infrastructure.embedding.reranker import RerankerModel
    from nous.infrastructure.qdrant.adapter import QdrantVectorStore
    from nous.infrastructure.sqlite.entity_repo import SQLiteEntityRepository
    from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository

logger = logging.getLogger(__name__)
_CALIBRATION_LOCK = threading.Lock()


class VectorStackMixin:
    """ベクトル検証スタックの実装（責務3 + 5のベクトル系イベント購読）。"""

    if TYPE_CHECKING:
        # ホスト（AppContext）が提供する属性の型宣言（mixin 公式パターン）。
        settings: Settings
        persona: str
        memory_repo: SQLiteMemoryRepository
        entity_repo: SQLiteEntityRepository
        entity_service: EntityService
        memory_service: MemoryService
        _vector_store: QdrantVectorStore | None
        _vector_store_lock: threading.Lock
        _vector_store_ready: threading.Event
        _vector_store_init_started: bool
        _embedding: EmbeddingModel | None
        _reranker: RerankerModel | None
        _search_engine: SearchEngine | None
        _search_engine_lock: threading.Lock

    # ------------------------------------------------------------------
    # 初期化（旧 _init_vector / _preload_background の本体）
    # ------------------------------------------------------------------

    def _init_vector(self) -> None:
        """Initialize embedding model, reranker, and vector store placeholders.

        Depends on: _init_storage (self.settings).
        Models are instantiated here; background preloading happens in _preload_background.
        """
        # Vector store (lazy, exactly-once init guarded by lock + event)
        self._vector_store: QdrantVectorStore | None = None
        self._vector_store_lock = threading.Lock()
        self._vector_store_ready = threading.Event()
        self._vector_store_init_started = False
        self._embedding: EmbeddingModel | None = None
        self._reranker: RerankerModel | None = None
        self._search_engine: SearchEngine | None = None
        self._search_engine_lock = threading.Lock()

        # Instantiate reranker model
        from nous.infrastructure.embedding.reranker import RerankerModel

        reranker = RerankerModel(
            model_name=self.settings.reranker.model,
            enabled=self.settings.reranker.enabled,
        )
        self._reranker = reranker

        # EmbeddingModel (eager init; preload thread launched in _preload_background)
        embedding = EmbeddingModel(config=self.settings.embedding)
        self._embedding = embedding

    def _preload_background(self) -> None:
        """Start background daemon threads for model preloading and warmup.

        Depends on: _init_vector (self._reranker, self._embedding),
        _init_storage (self.memory_repo, etc.), _init_services (self.event_bus).
        All threads are daemon — they never block shutdown.
        """
        # 1. Reranker model preload
        reranker = self._reranker
        if reranker is not None and reranker.enabled:
            import threading

            def _safe_preload() -> None:
                try:
                    reranker._load_model()
                except Exception:
                    logger.warning("Reranker preload failed (will lazy-load on first use)", exc_info=True)

            threading.Thread(target=_safe_preload, daemon=True).start()

        # 2. Embedding model preload
        import threading as _embed_threading

        embedding = self._embedding
        if embedding is not None:

            def _preload_embedding() -> None:
                try:
                    embedding._ensure_loaded()
                except Exception:
                    logger.warning("EmbeddingModel preload failed (will lazy-load on first use)", exc_info=True)

            _embed_threading.Thread(target=_preload_embedding, daemon=True).start()

        # 3. Sudachi dictionary preload (lazy-download on first use otherwise)
        import threading

        def _safe_preload_sudachi() -> None:
            try:
                from nous.domain.memory.sudachi_extractor import SudachiExtractor

                # Trigger dict download by creating instance and calling extract
                SudachiExtractor().extract("")
                logger.debug("Sudachi dictionary preloaded successfully")
            except Exception:
                logger.warning("Sudachi preload failed (will retry on first use)", exc_info=True)
            try:
                from nous.infrastructure.sqlite import fts_tokenize

                fts_tokenize._get_tokenizer()
            except Exception:
                logger.debug("FTS Sudachi preload failed (will retry on first use)", exc_info=True)

        threading.Thread(target=_safe_preload_sudachi, daemon=True).start()

        # 4. Vector store background init (Qdrant may be unavailable or slow)
        # The vector_store property handles lazy-init on first access.
        import threading as _threading

        _threading.Thread(target=self._init_vector_store, daemon=True).start()

        # 5. SearchEngine background warmup (reduce latency on first search)
        def _warmup_search_engine() -> None:
            try:
                _ = self.search_engine  # プロパティアクセスで全戦略を初期化
                logger.debug("SearchEngine warmed up")
            except Exception:
                logger.warning("SearchEngine warmup failed (will init on first use)", exc_info=True)

        _threading.Thread(target=_warmup_search_engine, daemon=True).start()

    # ------------------------------------------------------------------
    # 公開プロパティ（旧 AppContext のプロパティ本体）
    # ------------------------------------------------------------------

    @property
    def vector_store(self) -> QdrantVectorStore | None:
        """Lazy-init vector store. Returns None if Qdrant unavailable or collection creation fails."""
        if self._vector_store is None:
            try:
                asyncio.get_running_loop()
                # Running inside an event loop — cannot block here.
                # Caller should use await ctx._init_vector_store_async() explicitly.
            except RuntimeError:
                # No running loop — safe to block on the guarded init.
                self._init_vector_store()
        return self._vector_store

    @property
    def embedding_model(self) -> EmbeddingModel:
        if self._embedding is None:
            self._embedding = EmbeddingModel(self.settings.embedding)
        return self._embedding

    @property
    def search_engine(self) -> SearchEngine:
        # 生フィールド (_vector_store) ではなく lazy-init 付きプロパティを参照する。
        # 起動時の warmup thread はこれで vector store の初期化完了を待ってから
        # build する（以前は初期化中に semantic=None の engine を永久キャッシュしていた）。
        vector_store = self.vector_store
        if self._search_engine is not None and (vector_store is None or self._search_engine._semantic is not None):
            return self._search_engine
        with self._search_engine_lock:
            # 二重 build 防止（並行アクセス時）。
            if self._search_engine is not None and (vector_store is None or self._search_engine._semantic is not None):
                return self._search_engine
            from nous.application.use_cases import QdrantSemanticSearch, SQLiteKeywordSearch

            keyword = SQLiteKeywordSearch(self.memory_repo)
            semantic = QdrantSemanticSearch(vector_store, self.memory_repo) if vector_store else None

            async def _retrieve_candidate_vectors(keys: list[str]) -> dict[str, np.ndarray]:
                """key 指定で Qdrant から stored vector を 1 バッチ取得（候选 re-encode 排除用）。"""
                if vector_store is None:
                    return {}
                result = await vector_store.retrieve_vectors(getattr(semantic, "persona", ""), keys)
                return result.value if isinstance(result, Success) else {}

            def _resolve_decision_judge() -> DecisionJudge | None:
                """per-persona ChatConfig から Jev 型判定ゲート用 judge を生成（未設定時 None）。"""
                from nous.infrastructure.llm.decision_judge import resolve_decision_judge

                return resolve_decision_judge(self.memory_repo)

            ranker = ChainedRanker(
                RRFRanker(),
                EmotionRecallBiasRanker(),
                TopicAffinityRanker(),
            )
            search_engine = SearchEngine(
                keyword,
                semantic,
                ranker,
                memory_repo=self.memory_repo,
                reranker=self._reranker,
                entity_service=self.entity_service,
                link_repo=self.entity_repo,
                # embedding_model property は呼ばない（cold load 防止）:
                # rank_policy 段が要求した時点で lazy に解決する。
                embedding_provider=lambda: getattr(self, "_embedding", None),
                # cross-encoder rerank 段（NOUS_SEARCH__RERANK_ENABLED）と item 5 の
                # bm25 バー（NOUS_SEARCH__INJECTION_MAX_BM25）は engine 側で
                # 呼び出し時に Settings を読む（hot_reload）。ここで焼き込まない。
                vector_retriever=_retrieve_candidate_vectors,
                decision_judge=_resolve_decision_judge(),
            )
            # worker 経路ではハンドラの set_persona が走らないため、生成時に必ず伝播させる
            search_engine.set_persona(self.persona)
            # Wire search engine to memory service for memory evolution
            self.memory_service.set_search_engine(search_engine)
            self._search_engine = search_engine
            # rebuild 時（初回 build 含む）に query cache を無効化する。旧
            # semantic-less engine が keyword-only 結果を cache していると、
            # rebuild 後も TTL(30s) の間 stale を返すため（module-level cache）。
            invalidate_query_cache()
        return self._search_engine

    # ------------------------------------------------------------------
    # Vector store initialization（旧 _init_vector_store / _init_vector_store_async の本体）
    # ------------------------------------------------------------------

    def _init_vector_store(self) -> None:
        """Ensure Qdrant collection exists for this persona — exactly once.

        Called from a daemon thread (AppContext.__init__) and lazily from the
        vector_store property. The lock guarantees only one caller runs the
        async init; the event unblocks the others once it completes.
        """
        with self._vector_store_lock:
            if self._vector_store_init_started:
                started_elsewhere = True
            else:
                self._vector_store_init_started = True
                started_elsewhere = False
        if started_elsewhere:
            self._vector_store_ready.wait()
            return
        try:
            result = asyncio.run(self._init_vector_store_async())
            if result is not None:
                self._vector_store = result
        finally:
            self._vector_store_ready.set()

    async def _init_vector_store_async(self) -> QdrantVectorStore | None:
        """Async vector store initialization (connect + ensure collection)."""
        # QdrantClientManager / QdrantVectorStore は use_cases モジュール経由で
        # 解決する（既存テストが nous.application.use_cases 名前空間を patch して
        # 差し替えるため。直接 import だと差し替え対象が変わってしまう）。
        from nous.application import use_cases

        mgr = None
        try:
            mgr = use_cases.QdrantClientManager(self.settings.qdrant.url, self.settings.qdrant.api_key)
            await mgr.connect()
            if await mgr.health_check():
                emb = self.embedding_model
                vs = use_cases.QdrantVectorStore(mgr, emb, self.settings.qdrant.collection_prefix)
                result = await vs.ensure_collection(self.persona)
                if isinstance(result, Failure):
                    logger.warning(
                        "VectorStore collection creation failed for '%s': %s",
                        self.persona,
                        result.error,
                    )
                    return None
                self._start_embedding_migration(vs)
                return vs
        except Exception as _e:
            logger.debug("VectorStore async init failed (Qdrant unavailable?): %s", _e)
        finally:
            if mgr is not None:
                with contextlib.suppress(Exception):
                    await mgr.close()
        return None

    # ------------------------------------------------------------------
    # Semantic floor calibration (shared by startup migration & admin API)
    # ------------------------------------------------------------------

    @staticmethod
    def _run_semantic_floor_calibration(
        *,
        embedding: EmbeddingModel,
        persona: str,
        data_root: str,
        settings_snapshot: Settings,
        force: bool = False,
    ) -> dict[str, object]:
        import random
        import sqlite3
        import time
        from pathlib import Path

        from nous.domain.search.calibration import (
            calibrate_from_embeddings,
            clear_calibration_cache,
            default_calibration_path,
            is_stale,
            load_calibration,
            save_calibration,
        )
        from nous.models.memory import is_state_marker

        search_cfg = getattr(settings_snapshot, "search", None)
        if not force and (search_cfg is None or not getattr(search_cfg, "semantic_floor_enabled", True)):
            return {"status": "skipped", "reason": "disabled"}
        raw_path = getattr(search_cfg, "semantic_floor_calibration_path", None) if search_cfg is not None else None
        out_path = Path(raw_path) if raw_path else default_calibration_path(settings_snapshot)
        db_path = Path(data_root) / "persona" / persona / "db" / "memory.sqlite"
        if not db_path.exists():
            return {"status": "skipped", "reason": "no_database", "persona": persona}
        if not _CALIBRATION_LOCK.acquire(blocking=False):
            return {"status": "busy", "error": "calibration_in_progress"}
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                rows = con.execute(
                    "SELECT content, COALESCE(lifecycle_status, 'active') FROM memories "
                    "WHERE content IS NOT NULL AND content != ''"
                ).fetchall()
            finally:
                con.close()
            all_texts = [
                str(content)
                for content, lc in rows
                if lc != "tombstoned" and str(content).strip() and not is_state_marker(str(content))
            ]
            current_corpus_size = len(all_texts)
            emb_cfg = getattr(embedding, "config", None)
            emb_model = str(getattr(emb_cfg, "model", "") or "")
            emb_dims = getattr(emb_cfg, "dimensions", None)
            if not force:
                existing = load_calibration(out_path)
                if existing is not None and not is_stale(
                    existing, emb_model, emb_dims, current_corpus_size=current_corpus_size
                ):
                    return {
                        "status": "fresh",
                        "floor": existing.floor,
                        "sample_size": existing.sample_size,
                        "corpus_size": existing.corpus_size,
                        "current_corpus_size": current_corpus_size,
                    }
            if current_corpus_size < 30:
                return {
                    "status": "skipped",
                    "reason": "insufficient_samples",
                    "corpus_size": current_corpus_size,
                }
            texts = random.Random(0).sample(all_texts, 200) if current_corpus_size > 200 else list(all_texts)

            def _encode_micro_batches(items: list[str], *, is_query: bool) -> list[list[float]]:
                import numpy as np

                out: list[list[float]] = []
                batch_size = 8
                for i in range(0, len(items), batch_size):
                    batch = items[i : i + batch_size]
                    vecs = embedding.encode_batch(batch, is_query=is_query)
                    arr = np.asarray(vecs, dtype=float)
                    out.extend(list(map(float, row)) for row in arr)
                    if i + batch_size < len(items):
                        time.sleep(0.05)
                return out

            doc_vecs = _encode_micro_batches(texts, is_query=False)
            query_vecs = _encode_micro_batches([t[:80] for t in texts], is_query=True)
            dims_out = emb_dims if isinstance(emb_dims, int) else (len(doc_vecs[0]) if doc_vecs else None)
            artifact = calibrate_from_embeddings(
                doc_vecs,
                query_vectors=query_vecs,
                mode="percentile",
                percentile=90.0,
                max_pairs=4096,
                seed=0,
                model=emb_model,
                dimensions=dims_out,
                corpus_size=current_corpus_size,
            )
            save_calibration(out_path, artifact)
            clear_calibration_cache()
            invalidate_query_cache()
            logger.info(
                "Auto-calibrated semantic floor for '%s': mode=%s floor=%.4f null_mean=%.4f null_std=%.4f samples=%d corpus=%d -> %s",
                persona,
                artifact.mode,
                artifact.floor,
                artifact.null_mean,
                artifact.null_std,
                artifact.sample_size,
                current_corpus_size,
                out_path,
            )
            return {
                "status": "calibrated",
                "persona": persona,
                "floor": artifact.floor,
                "null_mean": artifact.null_mean,
                "null_std": artifact.null_std,
                "sample_size": artifact.sample_size,
                "corpus_size": artifact.corpus_size,
                "measured_at": artifact.measured_at,
                "model": artifact.model,
                "dimensions": artifact.dimensions,
            }
        except Exception:
            logger.warning("Auto semantic floor calibration failed for '%s'", persona, exc_info=True)
            return {"status": "error", "error": "calibration_failed"}
        finally:
            _CALIBRATION_LOCK.release()

    def calibrate_semantic_floor(self, *, force: bool = False) -> dict[str, object]:
        """Run semantic floor calibration for this persona context."""
        emb = self.embedding_model
        return self._run_semantic_floor_calibration(
            embedding=emb,
            persona=self.persona,
            data_root=self.settings.data_root,
            settings_snapshot=self.settings,
            force=force,
        )

    def _start_embedding_migration(self, vector_store: QdrantVectorStore) -> None:
        """Launch stale-embedding re-encode in a daemon thread (non-blocking, fail-open).

        モデル/次元変更後の全 point 再エンコードは実測 ~0.7s/件（1160件で ~14分）かかる
        ため、起動経路をブロックしない。fingerprint 一致 point は触らないので中断しても
        各部分適用は有効なベクトルを持ち、次回起動で残りが再開される（既存の
        `_preload_background` と同じ「専用 daemon thread + asyncio.run」方式に揃える）。

        共有 client_manager は別イベントループから触ると client を再生成し合って
        thrash するため、このスレッド専用の QdrantClientManager を張る。
        """
        persona = self.persona
        data_root = self.settings.data_root
        settings_snapshot = self.settings
        url = self.settings.qdrant.url
        api_key = self.settings.qdrant.api_key
        prefix = self.settings.qdrant.collection_prefix
        embedding = vector_store.embedding  # ロード済みモデルを共有（ONNX は thread-safe）

        def _load_live_keys() -> set[str] | None:
            import sqlite3
            from pathlib import Path

            from nous.models.memory import is_state_marker

            db_path = Path(data_root) / "persona" / persona / "db" / "memory.sqlite"
            if not db_path.exists():
                return None
            try:
                con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                try:
                    rows = con.execute(
                        "SELECT key, COALESCE(lifecycle_status, 'active'), COALESCE(content, '') FROM memories"
                    ).fetchall()
                finally:
                    con.close()
                return {str(k) for k, lc, c in rows if lc != "tombstoned" and not is_state_marker(c)}
            except Exception:
                logger.warning("Failed to read live SQLite keys for '%s' orphan reconciliation", persona, exc_info=True)
                return None

        def _load_live_rows() -> list[tuple[str, str, str]] | None:
            import sqlite3
            from pathlib import Path

            from nous.models.memory import is_state_marker

            db_path = Path(data_root) / "persona" / persona / "db" / "memory.sqlite"
            if not db_path.exists():
                return None
            try:
                con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                try:
                    rows = con.execute(
                        "SELECT key, COALESCE(content, ''), COALESCE(lifecycle_status, 'active') "
                        "FROM memories WHERE content IS NOT NULL AND content != '' ORDER BY created_at DESC"
                    ).fetchall()
                finally:
                    con.close()
                return [
                    (str(k), str(c), str(lc))
                    for k, c, lc in rows
                    if lc != "tombstoned" and str(c).strip() and not is_state_marker(str(c))
                ]
            except Exception:
                logger.warning("Failed to read live SQLite rows for '%s' vector backfill", persona, exc_info=True)
                return None

        def _refresh_live_rows(keys: list[str]) -> list[tuple[str, str, str]]:
            import sqlite3
            from pathlib import Path

            from nous.models.memory import is_state_marker

            if not keys:
                return []
            db_path = Path(data_root) / "persona" / persona / "db" / "memory.sqlite"
            if not db_path.exists():
                return []
            try:
                placeholders = ",".join("?" for _ in keys)
                sql = (
                    "SELECT key, COALESCE(content, ''), COALESCE(lifecycle_status, 'active') "  # nosec B608 -- IN-list is "?" placeholders; values bound via sqlite params
                    "FROM memories WHERE key IN (" + placeholders + ")"
                )
                con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                try:
                    rows = con.execute(sql, tuple(keys)).fetchall()
                finally:
                    con.close()
                by_key = {
                    str(k): (str(k), str(c), str(lc))
                    for k, c, lc in rows
                    if lc != "tombstoned" and str(c).strip() and not is_state_marker(str(c))
                }
                return [by_key[k] for k in keys if k in by_key]
            except Exception:
                logger.debug("Failed to refresh SQLite rows for '%s' vector backfill", persona, exc_info=True)
                return []

        def _auto_calibrate_floor() -> None:
            self._run_semantic_floor_calibration(
                embedding=embedding,
                persona=persona,
                data_root=data_root,
                settings_snapshot=settings_snapshot,
                force=False,
            )

        def _run() -> None:
            from nous.application import use_cases

            calibrated = False

            async def _migrate() -> None:
                nonlocal calibrated
                mgr = use_cases.QdrantClientManager(url, api_key)
                try:
                    await mgr.connect()
                    if not await mgr.health_check():
                        logger.warning("Embedding migration skipped for '%s': Qdrant unhealthy", persona)
                        return
                    store = use_cases.QdrantVectorStore(mgr, embedding, prefix)
                    if callable(getattr(store, "reconcile_orphans", None)):
                        rec_res = await store.reconcile_orphans(persona, _load_live_keys)
                        if isinstance(rec_res, Success) and isinstance(rec_res.value, int) and rec_res.value > 0:
                            invalidate_query_cache()
                    result = await store.reencode_stale(persona, batch_size=embedding.config.batch_size)
                    if isinstance(result, Failure):
                        logger.warning("Embedding migration failed for '%s': %s", persona, result.error)
                    await asyncio.to_thread(_auto_calibrate_floor)
                    calibrated = True
                    if callable(getattr(store, "backfill_missing", None)):
                        search_cfg = getattr(settings_snapshot, "search", None)
                        bf_res = await store.backfill_missing(
                            persona,
                            _load_live_rows,
                            batch_size=4,
                            yield_sleep_s=0.4,
                            refresh_rows_fn=_refresh_live_rows,
                            block_min_chars=int(getattr(search_cfg, "block_min_chars", 739) or 739),
                            block_max_chars=int(getattr(search_cfg, "block_max_chars", 739) or 739),
                            block_max_blocks=int(getattr(search_cfg, "block_max_blocks", 512) or 512),
                        )
                        if isinstance(bf_res, Failure) or (
                            isinstance(bf_res, Success) and isinstance(bf_res.value, int) and bf_res.value > 0
                        ):
                            invalidate_query_cache()
                finally:
                    await mgr.close()

            try:
                asyncio.run(_migrate())
            except Exception:
                logger.warning("Embedding migration thread failed (search unaffected)", exc_info=True)
            if not calibrated:
                _auto_calibrate_floor()

        threading.Thread(target=_run, name=f"embedding-migration-{persona}", daemon=True).start()

    # ------------------------------------------------------------------
    # Vector store sync event handlers（旧 AppContext のハンドラ本体）
    # ------------------------------------------------------------------

    async def _on_memory_vector_upsert(self, event_type: str, data: dict) -> None:
        """Sync memory to vector store when created or updated.

        Best-effort: failures are logged as warnings and never interrupt the
        main flow. If vector_store is not yet initialized, the sync is skipped
        (the memory will be indexed on next background init or explicit call).
        """
        if self._vector_store is None:
            return
        try:
            key = data.get("key", "")
            persona = data.get("persona", self.persona)
            mem_result = self.memory_repo.find_by_key(key)
            if isinstance(mem_result, Success) and mem_result.value is not None:
                # Never resurrect tombstoned memories or index state markers into the vector store
                if getattr(mem_result.value, "lifecycle_status", "active") == "tombstoned":
                    logger.debug("Vector sync skipped (tombstoned): %s", key)
                    return
                from nous.models.memory import is_state_marker

                if is_state_marker(mem_result.value.content or ""):
                    logger.debug("Vector sync skipped and deleted (state marker): %s", key)
                    await self._vector_store.delete(persona, key)
                    from nous.application.memory.block_index import delete_memory_blocks

                    await delete_memory_blocks(self._vector_store, persona, key)
                    return
                lifecycle_status = getattr(mem_result.value, "lifecycle_status", "active")
                await self._vector_store.upsert(
                    persona,
                    key,
                    mem_result.value.content,
                    lifecycle_status=lifecycle_status,
                )
                # #395: 長文記憶の block 索引も再生成（失敗しても本体保存は壊さない）。
                from nous.application.memory.block_index import replace_memory_blocks

                search_cfg = getattr(self.settings, "search", None)
                advisory = await replace_memory_blocks(
                    self._vector_store,
                    persona,
                    key,
                    mem_result.value.content,
                    min_chars=int(getattr(search_cfg, "block_min_chars", 739) or 739),
                    max_chars=int(getattr(search_cfg, "block_max_chars", 739) or 739),
                    max_blocks=int(getattr(search_cfg, "block_max_blocks", 512) or 512),
                    delete_if_short=event_type == "memory.updated",
                )
                if advisory:
                    logger.debug("Block index skipped/partial for %s: %s", key, advisory)
            else:
                logger.warning("Vector sync: memory not found for key: %s", key)
        except Exception:
            logger.warning("Vector sync failed for memory: %s", data.get("key", "?"), exc_info=True)

    async def _on_memory_vector_delete(self, event_type: str, data: dict) -> None:
        """Delete memory vector when tombstoned.

        Best-effort: failures are logged as warnings.
        """
        if self._vector_store is None:
            return
        try:
            key = data.get("key", "")
            persona = data.get("persona", self.persona)
            await self._vector_store.delete(persona, key)
            from nous.application.memory.block_index import delete_memory_blocks

            await delete_memory_blocks(self._vector_store, persona, key)
        except Exception:
            logger.warning("Vector delete failed for memory: %s", data.get("key", "?"), exc_info=True)

    async def _on_memory_cache_invalidate(self, event_type: str, data: dict) -> None:
        """Drop cached query results so writes are immediately visible in search."""
        invalidate_query_cache()
