"""SearchEngine: strategy orchestration, RRF fusion, and final recall scoring.

本モジュールの責務: 各 strategy（keyword / semantic / FTS）の結果を取得し、
RRF/減衰段（ranker）で融合・ランク付けする。

``SearchQuery.rank_policy`` の指定時のみ、真の recall 経路（chat pipeline の
memory retrieval）向け最終スコア段として複合スコア
（recency + importance + relevance（絶対コサイン）+ reflection penalty）を
post-filter 後に適用する。``rank_policy=None`` の経路（exploration / dup_check /
reflection / admin 検索など）は従来の RRF/減衰段で完結し、policy は一切作用しない。
"""

from __future__ import annotations

import asyncio
import inspect
import re
import threading
import time
from collections import OrderedDict
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from nous.domain.memory.felt import felt_match
from nous.domain.search.block_split import BLOCK_EXAMINED_CAP, BLOCK_RESERVATION
from nous.domain.search.cache import (  # noqa: F401  (再輸出: 呼び出し側とテストの経路維持)
    _CACHE_MAX,
    _CACHE_TTL_S,
    _cache_get,
    _cache_put,
    _query_cache,
    _query_lock,
    invalidate_query_cache,
)
from nous.domain.search.decision import (  # noqa: F401  (再輸出: _BYPASS_WARN_MAX)
    _BYPASS_WARN_MAX,
    DecisionMixin,
)
from nous.domain.search.diagnostics import (
    BLOCK_INDEX_PARTIAL,
    EMBEDDING_ERROR,
    EMBEDDING_UNAVAILABLE,
    QDRANT_UNAVAILABLE,
    RERANKER_FAILED,
    SEMANTIC_FALLBACK,
    TOKENIZER_UNAVAILABLE,
)
from nous.domain.search.filters import FilterMixin
from nous.domain.search.graph import GraphMixin
from nous.domain.search.models import (  # noqa: F401  (再輸出: 21 箇所の import 経路維持)
    ContentEncoder,
    SearchQuery,
    SearchResult,
)
from nous.domain.search.scoring import (
    _DECISION_TIME_FLOOR,  # noqa: F401  (再輸出)
    _dedupe_keep_best,
    _effective_time_weight,
    _query_terms,
    compute_strength_signal,
    final_rank_key,
    infer_query_kind_intent,
    mmr_select,
)
from nous.domain.search.token_kind_gate import (
    passes_bm25_bar,
)
from nous.domain.shared.result import Failure, Result, Success
from nous.domain.shared.time_utils import (
    compute_recency_decay,
    ensure_aware,
    get_now,
    parse_date_range,
)
from nous.infrastructure import runtime_status
from nous.models.memory import is_intimate, is_state_marker

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime

    import numpy as np

    from nous.domain.memory.entities import Memory
    from nous.domain.search.judge import DecisionJudge
    from nous.domain.search.ranker import ResultRanker
    from nous.domain.search.strategies import (
        KeywordSearchStrategy,
        SemanticSearchStrategy,
    )
    from nous.domain.search.time_cue import TimeCue
    from nous.domain.shared.errors import SearchError
    from nous.infrastructure.sqlite.mot_thoughts import MotThought


from nous.infrastructure.logging.structured import get_logger

logger = get_logger(__name__)

# Query result cache: key -> (monotonic timestamp, results). TTL-only invalidation.
# FTS OR fallback（設計書 or_fallback_design.md §2d）: AND プールがこの件数未満なら
# OR で 1 回だけ追加探する。config 化は YAGNI。
FTS_OR_FALLBACK_MIN = 3


def _merge_fts_groups(
    and_results: list[tuple[Memory, float]],
    or_results: list[tuple[Memory, float]],
) -> list[tuple[Memory, float]]:
    """AND/OR の FTS 結果を key で dedup 統合し、高スコアを残す。

    これを挟まないと同キーが ranker に二度入り、RRF の rank 加算が二重計上される。
    スコア降順で返す。
    """
    merged: dict[str, tuple[Memory, float]] = {}
    for m, s in [*and_results, *or_results]:
        if m.key not in merged or s > merged[m.key][1]:
            merged[m.key] = (m, s)
    return sorted(merged.values(), key=lambda x: x[1], reverse=True)


class SearchEngine(DecisionMixin, FilterMixin, GraphMixin):
    """Orchestrates search strategies and produces ranked results.

    ``DecisionMixin`` と ``FilterMixin`` は S4 #206 で切り出した部分。``self`` を
    共有するので状態の受け渡しは無く、``SearchEngine._filter_by_*`` も従来どおり
    解決する（MRO 経由）。
    """

    def __init__(
        self,
        keyword_search: KeywordSearchStrategy,
        semantic_search: SemanticSearchStrategy | None = None,
        ranker: ResultRanker | None = None,
        memory_repo=None,
        reranker=None,
        link_repo=None,
        entity_service=None,
        embedding_provider: Callable[[], ContentEncoder | None] | None = None,
        vector_retriever: Callable[[list[str]], Awaitable[dict[str, np.ndarray]]] | None = None,
        rerank_enabled: bool | None = None,
        injection_max_bm25: dict[str, float] | None = None,
        decision_judge: DecisionJudge | None = None,
    ) -> None:
        self._keyword = keyword_search
        self._semantic = semantic_search
        self._ranker = ranker
        self._memory_repo = memory_repo
        self._reranker = reranker
        self._link_repo = link_repo
        self._entity_service = entity_service
        self._embedding_provider = embedding_provider
        # Qdrant から key 指定で stored vector を取る口（候选 re-encode の排除用）。
        # None のとき cosine を持たない候補は relevance 0.0 で fail-open（re-encode しない）。
        self._vector_retriever = vector_retriever
        # None（既定）= 呼び出し時に Settings.search.rerank_enabled /
        # .injection_max_bm25 を読む（hot_reload 対応）。明示値はテスト・検証用の
        # 上書きとして優先する。
        self._rerank_enabled = rerank_enabled
        self._reranker_unloaded_warned = False
        # item 5: FTS OR-fallback 候補の bm25 バー（dominantTokenKind 別、正の大きさ）。
        # None のときは呼び出し時に Settings.search.injection_max_bm25 を読む。
        self._injection_max_bm25 = None if injection_max_bm25 is None else dict(injection_max_bm25)
        # Jev 型判定ゲート用の judge（None のとき decision gate は完全 no-op）。
        self._decision_judge = decision_judge
        # decision_bypass の warn は chat 経路で gate を on にすると、1 ターンに
        # user/last_assistant の並行 2 クエリ分だけ出る。相関 ID（turn_id、無ければ
        # request_id）単位で初回のみ warning し、以降は debug に降格する。回数・理由は
        # decision_bypass emit の bypass_count で追える（可観測性は emit 側が担う）。
        # LRU で上限を切る（request_id を渡す ad-hoc 経路で無限に増やさない）。
        self._bypass_warned: OrderedDict[str, int] = OrderedDict()
        self._bypass_warn_lock = threading.Lock()

    def _semantic_embedding_loaded(self) -> bool | None:
        """semantic strategy の埋め込みがロード済みか（fake では None = 不明）。"""
        emb = getattr(getattr(getattr(self._semantic, "vector_store", None), "embedding", None), "is_loaded", None)
        return emb if isinstance(emb, bool) else None

    def _add_embedding_unloaded_advisory(self, query: SearchQuery) -> bool:
        if self._semantic_embedding_loaded() is False:
            query.diagnostics.add_advisory(EMBEDDING_UNAVAILABLE, "embedding model not loaded; semantic search skipped")
            return True
        return False

    def _add_semantic_failure_advisory(self, query: SearchQuery) -> None:
        """semantic 失敗で keyword に落ちた事実と、その原因（embedding / qdrant）を残す。"""
        query.diagnostics.add_advisory(SEMANTIC_FALLBACK, "semantic search failed; fell back to keyword")
        emb = runtime_status.get("embedding")
        err = str(emb.get("error") or "")
        if emb.get("loaded") is False:
            if err.startswith("encode failed"):
                query.diagnostics.add_advisory(EMBEDDING_ERROR, err)
            else:
                query.diagnostics.add_advisory(EMBEDDING_UNAVAILABLE, err or "embedding model not loaded")
            return
        qd = runtime_status.get("qdrant")
        if qd.get("ok") is False:
            query.diagnostics.add_advisory(QDRANT_UNAVAILABLE, str(qd.get("error") or "qdrant unavailable"))
        else:
            query.diagnostics.add_advisory(QDRANT_UNAVAILABLE, "semantic backend failed")

    def _add_tokenizer_advisory_if_unavailable(self, query: SearchQuery) -> None:
        st = runtime_status.get("tokenizer")
        if st.get("loaded") is False:
            query.diagnostics.add_advisory(
                TOKENIZER_UNAVAILABLE,
                str(st.get("error") or "Sudachi tokenizer unavailable; FTS keeps raw text"),
            )

    def _post_filter(self, results: list[SearchResult], query: SearchQuery) -> list[SearchResult]:
        """Apply per-request filters/sort outside the query cache.

        Bitemporal recall rule, always enforced:
        ``lifecycle != tombstoned AND (valid_until IS NULL OR valid_until > valid_at)``
        with ``valid_at`` defaulting to now.
        """
        filtered = self._filter_out_tombstoned(results)
        if query.lifecycle_status is not None:
            filtered = self._filter_by_lifecycle(filtered, query.lifecycle_status)
        filtered = self._filter_by_emotion(filtered, query.emotion)
        filtered = self._filter_by_min_importance(filtered, query.min_importance)
        filtered = self._filter_by_kind(filtered, query.kind)
        filtered = self._filter_by_tags(filtered, query.tags)
        if query.related_to_key:
            related_keys = self._related_memory_keys(query.related_to_key, query)
            filtered = [r for r in filtered if r.memory.key in related_keys]
        if query.entity:
            entity_keys = self._entity_memory_keys(query.entity, query)
            filtered = [r for r in filtered if r.memory.key in entity_keys]
        effective_valid_at = query.valid_at if query.valid_at is not None else get_now()
        filtered = self._filter_by_valid_at(filtered, effective_valid_at)
        # 状態マーカーは記憶ではない（#215）。保存側で止めているが、それ以前の行が
        # 残るので想起側でも落とす。chat の memory_retriever は独自に落としていたが、
        # REST/MCP の検索は素通しだった（本番実測: 「今日の天気」の top30 のうち 27 件）。
        filtered = [r for r in filtered if not is_state_marker(r.memory.content or "")]
        # 機微な回想は、問いがそれを求めていない限り候補から外す（#256）。
        # コーパスの 12.2% が性的語彙を含むのに、中性クエリの top30 では 23% を占めた。
        if not is_intimate(query.text):
            filtered = [r for r in filtered if not is_intimate(r.memory.content or "")]
        if query.sort == "updated_at":
            filtered.sort(key=lambda r: r.memory.updated_at, reverse=True)
        return filtered

    def _query_cache_key(self, query: SearchQuery, mode: str) -> tuple | None:
        """Build the cache key for cacheable queries, or None to skip caching."""
        if mode not in ("hybrid", "semantic", "smart") or not query.text.strip():
            return None
        persona = self._semantic.persona if self._semantic is not None else "default"
        # Engine identity: the module-level cache is shared across engines, so
        # include per-engine state (repo) to prevent cross-engine/persona leaks.
        engine_id = id(self._memory_repo) if self._memory_repo is not None else id(self)
        return (
            engine_id,
            persona,
            query.text,
            mode,
            query.top_k,
            tuple(query.tags) if query.tags else None,
            query.related_to_key,
            query.entity,
            query.date_range,
            query.min_importance,
            query.kind,
            query.importance_weight,
            query.recency_weight,
            query.vector_weight,
            query.keyword_weight,
            query.similarity_threshold,
            query.sort,
            query.lifecycle_status,
            query.valid_at,
            query.decision_enabled,
            query.decision_model,
            query.decision_threshold,
            query.max_hops,
            query.mood_emotion,
            round(float(query.mood_intensity or 0.0), 1) if query.mood_emotion else 0.0,
            query.rerank_override,
            # rank_policy は既存契約（cache key 末尾）を保つため最後に置く。
            query.rank_policy,
        )

    async def search(self, query: SearchQuery) -> Result[list[SearchResult], SearchError]:
        """Execute search using the specified mode.

        Modes:
            - ``hybrid`` (default): Keyword + semantic RRF fusion. Falls back to keyword-only
              if no vector store is configured.
            - ``keyword``: SQLite keyword search only (fast, exact matches).
            - ``semantic``: Qdrant vector search only (semantic similarity).
            - ``smart``: Query expansion + multi-pass hybrid search merged with RRF.
            - Any other value: falls back to hybrid.
        """
        if query.diagnostics.trace_enabled:
            trace_from, trace_to = parse_date_range(query.date_range)
            query.diagnostics.record(
                "filters",
                query=query.text,
                tags=query.tags,
                date_from=trace_from.isoformat() if trace_from else None,
                date_to=trace_to.isoformat() if trace_to else None,
                top_k=query.top_k,
                mode=query.mode or "hybrid",
            )
        # decision gate + multi-hop (#011): max_hops>1 の decision 経路のみ別ルート。
        # max_hops==1 / decision_enabled=False は現行経路と完全一致（hop ループなし）。
        if query.decision_enabled and query.max_hops > 1:
            return await self._search_with_hops(query)

        # Parse date_range once for all strategies
        date_from, date_to = parse_date_range(query.date_range)

        mode = query.mode or "hybrid"
        cache_key = self._query_cache_key(query, mode)
        if query.diagnostics.trace_enabled:
            # trace はキャッシュヒット時に再構築できないため trace 有効時はバイパスする
            # （trace は明示要求時のみなのでオーバーヘッドは有界）。
            cache_key = None
        if cache_key is not None:
            cached = _cache_get(cache_key)
            if cached is not None:
                # cache は strategy 出力（finalize 前）を保持し、policy / post-filter
                # はリクエスト毎に適用（policy は cache key に含まれる）。
                return Success(await self._finalize(cached, query))

        if mode == "keyword":
            result = self._keyword_search(query, date_from, date_to)
        elif mode == "semantic":
            result = await self._semantic_search(query, date_from, date_to)
        elif mode == "smart":
            result = await self._smart_search(query)
        else:
            result = await self._hybrid_search(query, date_from, date_to)

        if isinstance(result, Failure):
            return result
        # Never cache empty results: cold-start fallbacks (e.g. embedding not
        # loaded yet) would otherwise poison the cache for the full TTL.
        if cache_key is not None and result.value:
            _cache_put(cache_key, result.value)
        recalled = await self._finalize(result.value, query)
        return Success(recalled)

    async def _finalize(
        self,
        candidates: list[SearchResult],
        query: SearchQuery,
    ) -> list[SearchResult]:
        """Post-filter →（rank_policy 指定時）複合スコア段 → top_k で切る。

        「フィルタ後に切る」を唯一の切り口とする。cache hit / fresh 双方で
        同一の最終加工を保証する。
        """
        final, _ = await self._finalize_with_meta(candidates, query)
        # 単発経路は hop ループに入らないので、終端理由は hop 上限と同義。
        self._emit_converge(final, query, hop=1, reason="max_hops")
        return final

    async def _finalize_with_meta(
        self,
        candidates: list[SearchResult],
        query: SearchQuery,
        hop: int = 1,
    ) -> tuple[list[SearchResult], float]:
        """Post-filter → rank_policy → decision gate → top_k。

        戻り値は ``(kept, sufficiency)``。``decision_enabled=False`` のとき
        gate は no-op で sufficiency は常に 1.0（現行と完全一致）。
        """
        filtered = self._post_filter(candidates, query)
        vec_cache: dict[str, Any] = {}
        if query.rank_policy is not None:
            filtered = await self._apply_rank_policy(filtered, query, vec_cache=vec_cache)
        sufficiency = 1.0
        if query.decision_enabled:
            filtered, sufficiency = await self._apply_decision_gate(filtered, query, hop)
            # 時間減衰は gate **後**の並べ替えにのみ効かせる。採否（jev >= threshold）にも
            # 停止条件（sufficiency >= threshold）にも混ぜない — 混ぜると実効閾値が
            # threshold ÷ 時間重みになり、閾値の意味が二重化する。
            if query.decision_time_weight > 0.0 and filtered:
                for r in filtered:
                    r.time_weight = _effective_time_weight(r.memory.created_at)
                filtered.sort(key=lambda r: final_rank_key(r.score, r.time_weight), reverse=True)
        elif query.diagnostics.trace_enabled:
            query.diagnostics.record(
                "gate",
                enabled=False,
                threshold=query.decision_threshold,
                passed=len(filtered),
                dropped=[],
            )
        apply_mmr = bool(
            query.rank_policy is not None
            and query.rank_policy.mmr_lambda > 0.0
            and len(filtered) > 2
            and query.sort != "updated_at"
        )
        if apply_mmr:
            filtered = await self._apply_mmr(filtered, query, pre_fetched=vec_cache)
        kept = self._apply_time_cue(filtered, query, preserve_order=apply_mmr)
        if query.diagnostics.trace_enabled:
            query.diagnostics.record(
                "final",
                count=len(kept),
                results=[{"key": r.memory.key, "score": round(float(r.score), 4)} for r in kept[:20]],
            )
        return kept, sufficiency

    def _apply_calibration_gate(
        self,
        results: list[SearchResult],
        query: SearchQuery,
    ) -> list[SearchResult]:
        """semantic arm の生コサインを artifact.floor で足切りする（fail-open）。

        keyword 専用モードなど semantic シグナルが無い経路からは呼ばない。
        artifact 不在は pass-through + info advisory、stale はゲート無効 + warn advisory。
        """
        try:
            from nous.config.settings import get_settings  # noqa: PLC0415 — 呼び出し時読み

            settings = get_settings()
        except Exception:
            return results

        cfg = settings.search
        if not cfg.semantic_floor_enabled:
            query.diagnostics.record(
                "calibration",
                enabled=False,
                mode=None,
                floor=None,
                rejected_count=0,
                kept_count=len(results),
                artifact_model=None,
            )
            return results

        from nous.domain.search.calibration import (  # noqa: PLC0415 — 循環回避の遅延 import
            default_calibration_path,
            is_stale,
            load_calibration_cached,
        )
        from nous.domain.search.diagnostics import (  # noqa: PLC0415
            CALIBRATION_MISSING,
            CALIBRATION_STALE,
        )

        raw_path = cfg.semantic_floor_calibration_path
        path = raw_path if raw_path else default_calibration_path(settings)
        artifact = load_calibration_cached(path)
        if artifact is None:
            # 未較正は正常な初期状態（ゲートは opt-in）。degraded には出さず、
            # trace を要求されたときだけ info advisory として見せる。
            if query.diagnostics.trace_enabled:
                query.diagnostics.add_advisory(
                    CALIBRATION_MISSING,
                    f"semantic floor calibration missing ({path}); gate disabled",
                    severity="info",
                )
            query.diagnostics.record(
                "calibration",
                enabled=True,
                mode=None,
                floor=None,
                rejected_count=0,
                kept_count=len(results),
                artifact_model=None,
            )
            return results

        emb = settings.embedding
        if is_stale(artifact, emb.model, emb.dimensions):
            query.diagnostics.add_advisory(
                CALIBRATION_STALE,
                f"calibration artifact stale for model={emb.model} dimensions={emb.dimensions}; gate disabled",
                severity="warn",
            )
            query.diagnostics.record(
                "calibration",
                enabled=True,
                mode=artifact.mode,
                floor=artifact.floor,
                rejected_count=0,
                kept_count=len(results),
                artifact_model=artifact.model,
            )
            return results

        kept = [r for r in results if (r.cosine if r.cosine is not None else r.score) >= artifact.floor]
        query.diagnostics.record(
            "calibration",
            enabled=True,
            mode=artifact.mode,
            floor=artifact.floor,
            rejected_count=len(results) - len(kept),
            kept_count=len(kept),
            artifact_model=artifact.model,
        )
        return kept

    def _apply_time_cue(
        self,
        accepted: list[SearchResult],
        query: SearchQuery,
        *,
        preserve_order: bool = False,
    ) -> list[SearchResult]:
        """時間窓に一致する候補を top_k 内に有界昇格する（非一致の相対順は保持）。"""
        if query.sort == "updated_at":
            # 明示的な updated_at 降順は _post_filter が決めた順序を維持する。
            return accepted[: query.top_k]

        from nous.domain.search.time_cue import extract_time_cue  # noqa: PLC0415

        try:
            from nous.config.settings import get_settings  # noqa: PLC0415 — 呼び出し時読み

            cfg = get_settings().search
            enabled = cfg.time_cue_enabled
            slots_map = {
                "high": cfg.time_cue_slots_high,
                "medium": cfg.time_cue_slots_medium,
                "low": cfg.time_cue_slots_low,
            }
        except Exception:
            enabled = True
            slots_map = {"high": 3, "medium": 2, "low": 1}

        cue = extract_time_cue(query.text) if enabled else None
        slots = slots_map.get(cue.confidence, 0) if cue is not None else 0
        base = (
            list(accepted)
            if preserve_order
            else sorted(
                accepted,
                key=lambda r: final_rank_key(r.score, r.time_weight),
                reverse=True,
            )
        )
        top = base[: query.top_k]
        promoted_keys: list[str] = []
        if cue is not None and enabled and slots > 0 and query.top_k > 0:
            matches = [r for r in base if self._time_in_window(r.memory, cue)]
            selected = matches[:slots]
            match_keys = {r.memory.key for r in matches}
            top_keys = {r.memory.key for r in top}
            to_promote = [r for r in selected if r.memory.key not in top_keys]
            non_matching_positions = [i for i, r in enumerate(top) if r.memory.key not in match_keys]
            evict_count = min(len(to_promote), len(non_matching_positions))
            if evict_count > 0:
                evict_positions = set(non_matching_positions[-evict_count:])
                remaining = [r for i, r in enumerate(top) if i not in evict_positions]
                inserted = to_promote[:evict_count]
                promoted_keys = [r.memory.key for r in inserted]
                top = (
                    [*remaining, *inserted]
                    if preserve_order
                    else sorted(
                        [*remaining, *inserted],
                        key=lambda r: final_rank_key(r.score, r.time_weight),
                        reverse=True,
                    )
                )

        query.diagnostics.record(
            "time_cue",
            matched=cue.matched if cue is not None else None,
            kind=cue.kind if cue is not None else None,
            confidence=cue.confidence if cue is not None else None,
            start=cue.start.isoformat() if cue is not None and cue.start is not None else None,
            end=cue.end.isoformat() if cue is not None and cue.end is not None else None,
            slots=slots,
            promoted=promoted_keys,
            applied=bool(enabled and cue is not None),
        )
        return top

    @staticmethod
    def _time_in_window(memory: Memory, cue: TimeCue) -> bool:
        """memory の timestamp（episodic_time → created_at → updated_at）が窓内か。"""
        from datetime import datetime  # noqa: PLC0415

        raw_values = (
            getattr(memory, "episodic_time", None),
            getattr(memory, "created_at", None),
            getattr(memory, "updated_at", None),
        )
        ts: datetime | None = None
        for raw in raw_values:
            if raw is None:
                continue
            if isinstance(raw, datetime):
                ts = raw
                break
            if isinstance(raw, str) and raw.strip():
                try:
                    ts = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
                    break
                except ValueError:
                    continue
        if ts is None:
            return False
        from nous.domain.shared.time_utils import ensure_aware  # noqa: PLC0415

        ts = ensure_aware(ts)
        if cue.start is None or cue.end is None:
            return False
        return cue.start <= ts < cue.end

    async def _retrieve_candidates(
        self,
        query: SearchQuery,
        mode: str,
        date_from: datetime | None,
        date_to: datetime | None,
    ) -> Result[list[SearchResult], SearchError]:
        """hop 用 retrieval（cache get/put 込み。post-filter/finalize は呼ばない）。"""
        cache_key = self._query_cache_key(query, mode)
        if query.diagnostics.trace_enabled:
            cache_key = None  # trace は毎ステージ記録するためキャッシュをバイパス
        if cache_key is not None:
            cached = _cache_get(cache_key)
            if cached is not None:
                return Success(cached)
        if mode == "keyword":
            result = self._keyword_search(query, date_from, date_to)
        elif mode == "semantic":
            result = await self._semantic_search(query, date_from, date_to)
        elif mode == "smart":
            result = await self._smart_search(query)
        else:
            result = await self._hybrid_search(query, date_from, date_to)
        if isinstance(result, Failure):
            return result
        if cache_key is not None and result.value:
            _cache_put(cache_key, result.value)
        return result

    async def _search_with_hops(self, query: SearchQuery) -> Result[list[SearchResult], SearchError]:
        """decision gate + multi-hop 検索（``decision_enabled and max_hops > 1`` 専用）。

        hop 毎に採用候補を累積し、sufficiency >= threshold / max_hops 到達 /
        新規候補ゼロ（no_progress）/ 候補ゼロで停止する。キー重複は排除。
        RIF は適用しない（新経路のため）。
        hop_start を各 hop 開始時、hop_stop を停止時に reason 付きで emit。
        """
        date_from, date_to = parse_date_range(query.date_range)
        mode = query.mode or "hybrid"
        accumulated: dict[str, SearchResult] = {}
        finalized: list[SearchResult] = []
        sufficiency = 0.0
        reason = "no_candidates"
        current = query
        hop = 1
        while True:
            self._emit_hop("hop_start", hop, query)
            result = await self._retrieve_candidates(current, mode, date_from, date_to)
            if isinstance(result, Failure):
                if hop == 1:
                    return result
                reason = "no_candidates"
                break
            before = len(accumulated)
            before_keys = set(accumulated)
            for r in result.value or []:
                accumulated.setdefault(r.memory.key, r)
            if not accumulated:
                reason = "no_candidates"
                break
            # 新規候補ゼロの hop は judge に同一プロンプトを再課金するだけなので打ち切る。
            if len(accumulated) == before:
                reason = "no_progress"
                break
            # hop 1 の獲得は seed であって波及ではないので emit しない（手がかりが無い）。
            if hop > 1:
                self._emit_propagate(
                    [k for k in accumulated if k not in before_keys], accumulated, finalized, query, hop
                )
            finalized, sufficiency = await self._finalize_with_meta(list(accumulated.values()), query, hop)
            if sufficiency >= query.decision_threshold:
                reason = "sufficiency"
                break
            if hop >= query.max_hops:
                reason = "max_hops"
                break
            if not finalized:
                reason = "no_candidates"
                break
            current = replace(query, text=self._synth_next_query(query, finalized))
            hop += 1
        self._emit_hop("hop_stop", hop, query, reason=reason, weight=sufficiency)
        self._emit_converge(finalized, query, hop=hop, reason=reason)
        return Success(finalized)

    def _active_calibration_artifact(self):
        """Return valid non-stale CalibrationArtifact when semantic floor is enabled."""
        try:
            from nous.config.settings import get_settings  # noqa: PLC0415
            from nous.domain.search.calibration import (  # noqa: PLC0415
                default_calibration_path,
                is_stale,
                load_calibration_cached,
            )

            settings = get_settings()
            cfg = settings.search
            if not cfg.semantic_floor_enabled:
                return None
            path = cfg.semantic_floor_calibration_path or default_calibration_path(settings)
            artifact = load_calibration_cached(path)
            if artifact is None or is_stale(artifact, settings.embedding.model, settings.embedding.dimensions):
                return None
            return artifact
        except Exception:
            return None

    async def _apply_rank_policy(
        self,
        candidates: list[SearchResult],
        query: SearchQuery,
        *,
        vec_cache: dict[str, Any] | None = None,
    ) -> list[SearchResult]:
        """RankPolicy に基づく複合スコアで candidate を再順位付けする。

        composite = recency_weight * recency_decay + importance_weight * importance
                  + relevance_weight * 絶対コサイン（clamp なし）
                  + graph_boost_weight * graph_signal（entity match + PPR/SA）
        reflection タグ & penalty != 1.0 のとき composite *= penalty（全体に global 掛け）。

        relevance は semantic 検索が carry した qdrant cosine を再利用し、cosine を
        持たない候補（keyword/fts 由来）は Qdrant から key 指定で stored vector を
        1 バッチ取得し、query vector との内積で relevance を計算する（候補の
        re-encode は完全排除 — J4125 で数秒/クエリ消費していた箇所）。
        Qdrant に存在しない key（SQLite のみの記憶）は cosine なし
        （relevance=0.0、rec/imp/lexical のみで評価）。encode へのフォールバックは
        レイテンシ再発のため設けない。
        fail-open: embedding provider 無し・取得失敗時は relevance=0.0 で
        rec/imp のみのスコアで継続する。
        """
        policy = query.rank_policy
        assert policy is not None
        from datetime import datetime

        import numpy as np

        from nous.domain.search.calibration import contrast_normalize_cosine

        stored: dict[str, Any] = {}
        active_artifact = self._active_calibration_artifact()

        # 変更B: qdrant semantic 検索の score は cosine そのものなので
        # SearchResult.cosine に carry 済み。それを持つ候補は再 encode を省く。
        rel_by_index: dict[int, float] = {i: float(r.cosine) for i, r in enumerate(candidates) if r.cosine is not None}
        need_vec = [(i, r) for i, r in enumerate(candidates) if r.memory.content and r.cosine is None]
        if need_vec and self._vector_retriever is not None:
            encoder = self._embedding_provider() if self._embedding_provider is not None else None
            qvec = None
            if encoder is None:
                query.diagnostics.add_advisory(EMBEDDING_UNAVAILABLE, "embedding provider unavailable; relevance=0.0")
            else:
                try:
                    # query 側の encode は 1 件のみ（候補側は encode しない）
                    qvec = (await encoder.async_encode_batch([query.text], is_query=True))[0]
                except Exception as e:
                    logger.debug("rank_policy: query embedding failed; relevance=0.0 continues", exc_info=True)
                    query.diagnostics.add_advisory(EMBEDDING_ERROR, f"query embedding failed: {e}")
            if qvec is not None:
                try:
                    stored = await self._vector_retriever([r.memory.key for _, r in need_vec]) or {}
                    if vec_cache is not None and isinstance(stored, dict):
                        vec_cache.update(stored)
                except Exception as e:
                    logger.debug("rank_policy: stored vector retrieve failed; relevance=0.0 continues", exc_info=True)
                    query.diagnostics.add_advisory(QDRANT_UNAVAILABLE, f"stored vector retrieve failed: {e}")
                    stored = {}
                for i, r in need_vec:
                    vec = stored.get(r.memory.key)
                    if vec is None:
                        # Qdrant に無い key（SQLite のみ）→ cosine なし。encode に戻さない
                        continue
                    try:
                        rel_by_index[i] = float(np.dot(qvec, vec))
                    except Exception as e:
                        logger.debug("rank_policy: dot product failed for candidate %s", i, exc_info=True)
                        query.diagnostics.add_advisory(EMBEDDING_ERROR, f"dot product failed: {e}")
                        rel_by_index[i] = 0.0

        # H6 案B: graph 信号（entity match + PPR/SA）を 1 回だけ計算して composite に統合。
        # graph_boost_weight=0 のときは計算自体を skip（現行 composite と完全一致）。
        graph_signal: dict[str, float] = {}
        if policy.graph_boost_weight != 0.0:
            graph_signal = self._compute_graph_signal(query, candidates)
        if query.diagnostics.trace_enabled:
            query.diagnostics.record(
                "graph",
                applied=bool(graph_signal),
                entity_service=self._entity_service is not None,
                link_repo=self._link_repo is not None,
                signal_count=len(graph_signal),
            )
        strength_map: dict[str, dict[str, Any]] = {}
        if (
            policy.strength_weight != 0.0
            and self._memory_repo is not None
            and callable(getattr(self._memory_repo, "get_strengths", None))
        ):
            try:
                sres = self._memory_repo.get_strengths([r.memory.key for r in candidates])
                if isinstance(sres, Success) and isinstance(sres.value, dict):
                    strength_map = sres.value
            except Exception:
                logger.debug("rank_policy: strength fetch failed; strength_boost=0", exc_info=True)
        intent_kind = infer_query_kind_intent(query.text) if policy.kind_boost_weight != 0.0 else None
        now_dt = get_now()

        ranked: list[SearchResult] = []
        # クエリ語の被覆率: 複数のクエリ語を含む記憶を上位に寄せる（精度の実測改善）。
        query_terms = _query_terms(query.text) if policy.coverage_weight != 0.0 else []
        # felt（#40）: felt 語はクエリ本文との部分一致で見るので小文字化は 1 回だけ。
        query_lower = query.text.lower() if policy.felt_boost else ""
        for i, orig in enumerate(candidates):
            rel = rel_by_index.get(i, 0.0)
            base = policy.recency_weight * compute_recency_decay(
                orig.memory.created_at
            ) + policy.importance_weight * float(getattr(orig.memory, "importance", 0.5))
            graph_boost = policy.graph_boost_weight * graph_signal.get(orig.memory.key, 0.0)
            coverage = 0.0
            if query_terms:
                lex_tags = [t for t in (orig.memory.tags or []) if isinstance(t, str) and ":" not in t]
                haystack = f"{orig.memory.content or ''} {' '.join(lex_tags)}".lower()
                coverage = sum(1 for t in query_terms if t in haystack) / len(query_terms)
            # lexical_weight=0 は従来どおり「語一致が順位に無関係」を保証する契約なので、
            # 被覆率による底上げも lexical_weight でゲートする（後方互換維持）。
            lexical_boost = policy.lexical_weight * (
                float(orig.lexical_score or 0.0) + (policy.coverage_weight * coverage if policy.lexical_weight else 0.0)
            )
            # 感情強度は順位付けのみ（永続 strength には反映しない）。
            emotion_boost = policy.emotion_salience_weight * max(
                0.0, min(1.0, float(getattr(orig.memory, "emotion_intensity", 0.0) or 0.0))
            )
            age_days = 0.0
            if isinstance(orig.memory.created_at, datetime):
                age_days = max(0.0, (now_dt - ensure_aware(orig.memory.created_at)).total_seconds() / 86400.0)
            st = strength_map.get(orig.memory.key)
            strength_boost = (
                policy.strength_weight
                * compute_strength_signal(
                    int(st.get("recall_count", 0) or 0),
                    float(st.get("stability", 1.0) or 1.0),
                    age_days,
                    strength=float(st["strength"]) if st.get("strength") is not None else 1.0,
                )
                if st and policy.strength_weight != 0.0
                else 0.0
            )
            kind_boost = (
                policy.kind_boost_weight
                if intent_kind is not None and getattr(orig.memory, "kind", None) == intent_kind
                else 0.0
            )
            eff_rel = contrast_normalize_cosine(rel, active_artifact)
            composite = (
                base
                + policy.relevance_weight * eff_rel
                + graph_boost
                + lexical_boost
                + emotion_boost
                + strength_boost
                + kind_boost
            )
            if policy.felt_boost and felt_match(orig.memory.tags, query_lower):
                composite += policy.felt_boost
            if policy.reflection_penalty != 1.0 and "reflection" in (orig.memory.tags or []):
                composite *= policy.reflection_penalty
            ranked.append(
                SearchResult(
                    memory=orig.memory,
                    score=composite,
                    source=orig.source,
                    similarity_flag=orig.similarity_flag,
                    cosine=rel,
                    graph_boost=graph_boost,
                    # F1 fix: lexical_score も生存させる。落とすと policy 段を
                    # 2 回通る経路（cache hit 後の再適用等）で語一致信号が消える。
                    lexical_score=orig.lexical_score,
                )
            )
        ranked.sort(key=lambda r: r.score, reverse=True)
        use_rerank = query.rerank_override if query.rerank_override is not None else self._resolved_rerank_enabled()
        if use_rerank:
            if self._reranker is None or not self._reranker.enabled:
                if query.diagnostics.trace_enabled:
                    query.diagnostics.record("rerank", applied=False, mode="rank_policy_head", reason="unavailable")
            elif not self._reranker.is_loaded:
                if query.diagnostics.trace_enabled:
                    query.diagnostics.record("rerank", applied=False, mode="rank_policy_head", reason="not_loaded")
            elif len(ranked) <= 1:
                if query.diagnostics.trace_enabled:
                    query.diagnostics.record("rerank", applied=False, mode="rank_policy_head", reason="too_few")
            else:
                head_n = min(len(ranked), max(query.top_k * 2, 8), 12)
                head = ranked[:head_n]
                tail = ranked[head_n:]
                t_rerank = time.perf_counter()
                try:
                    async_score = getattr(self._reranker, "async_score_pairs", None)
                    if callable(async_score) and inspect.iscoroutinefunction(async_score):
                        ce_scores = await async_score(
                            query.text,
                            [r.memory.content or "" for r in head],
                            max_length=256,
                        )
                    else:
                        pairs = [(r.memory.key, 0.0) for r in head]
                        contents = {r.memory.key: r.memory.content or "" for r in head}
                        reranked_pairs = await asyncio.to_thread(
                            self._reranker.rerank, query.text, pairs, contents, top_k=len(pairs)
                        )
                        score_map = dict(reranked_pairs)
                        ce_scores = [float(score_map.get(r.memory.key, 0.0)) / 0.7 for r in head]
                    for r, ce in zip(head, ce_scores, strict=True):
                        r.score = r.score + 0.35 * max(0.0, min(1.0, float(ce)))
                    head.sort(key=lambda r: r.score, reverse=True)
                    # Ensure tail never overtakes head after head-only blending.
                    if tail and head[-1].score <= tail[0].score:
                        offset = tail[0].score - head[-1].score + 1e-4
                        for t_item in tail:
                            t_item.score = max(0.0, t_item.score - offset)
                    ranked = [*head, *tail]
                    if query.diagnostics.trace_enabled:
                        query.diagnostics.record(
                            "rerank",
                            applied=True,
                            mode="rank_policy_head",
                            candidates=head_n,
                            elapsed_ms=round((time.perf_counter() - t_rerank) * 1000.0, 1),
                        )
                except Exception as e:
                    logger.warning("rank_policy: head rerank failed; using pre-rerank order: %s", e)
                    query.diagnostics.add_advisory(RERANKER_FAILED, str(e))
                    if query.diagnostics.trace_enabled:
                        query.diagnostics.record(
                            "rerank",
                            applied=False,
                            mode="rank_policy_head",
                            reason="error",
                            error=str(e),
                        )
        return ranked

    async def _apply_mmr(
        self,
        candidates: list[SearchResult],
        query: SearchQuery,
        *,
        pre_fetched: dict[str, Any] | None = None,
    ) -> list[SearchResult]:
        policy = query.rank_policy
        if policy is None or policy.mmr_lambda <= 0.0 or len(candidates) <= 2 or query.sort == "updated_at":
            return candidates
        vec_map: dict[str, Any] = {}
        keys = [r.memory.key for r in candidates[: min(len(candidates), max(query.top_k * 3, 15))]]
        if pre_fetched:
            for k in keys:
                if k in pre_fetched:
                    vec_map[k] = pre_fetched[k]
        missing_keys = [k for k in keys if k not in vec_map]
        if self._vector_retriever is not None and missing_keys:
            try:
                fetched = await self._vector_retriever(missing_keys) or {}
                if isinstance(fetched, dict):
                    vec_map.update(fetched)
            except Exception:
                logger.debug("rank_policy: MMR vector fetch failed", exc_info=True)
        reordered = mmr_select(candidates, vec_map, top_k=max(1, query.top_k), lambda_param=policy.mmr_lambda)
        if query.diagnostics.trace_enabled:
            query.diagnostics.record(
                "mmr",
                lambda_param=policy.mmr_lambda,
                vectors_used=len(vec_map),
                top=[r.memory.key for r in reordered[: max(1, query.top_k)]],
            )
        return reordered

    @staticmethod
    def _filtered_fetch_limit(query: SearchQuery) -> int:
        """Always over-fetch: post-filters (archived/tombstoned/valid_at/intimate) drop rows."""
        if query.decision_enabled and query.max_hops > 1:
            return min(max(query.top_k * 6, 30), 120)
        return min(max(query.top_k * 3, 15), 60)

    def _keyword_search(
        self, query: SearchQuery, date_from=None, date_to=None
    ) -> Result[list[SearchResult], SearchError]:
        """Execute keyword-only search."""
        # Empty query + tags: plain keyword/FTS return nothing, so fetch by tags directly
        if not query.text.strip() and query.tags and self._memory_repo is not None:
            return self._tag_only_search(query)
        result = self._keyword.search(
            query.text,
            limit=self._filtered_fetch_limit(query),
            date_from=date_from,
            date_to=date_to,
            tags=query.tags,
        )
        self._add_tokenizer_advisory_if_unavailable(query)
        if isinstance(result, Failure):
            return Failure(result.error)
        converted = self._to_search_results(result.value, "keyword")
        if query.diagnostics.trace_enabled:
            query.diagnostics.record(
                "keyword",
                candidates=len(converted),
                top=[{"key": r.memory.key, "score": round(float(r.score), 4)} for r in converted[:20]],
            )
        return Success(converted)

    def _tag_only_search(self, query: SearchQuery) -> Result[list[SearchResult], SearchError]:
        """Fallback for tag-only retrieval (empty text + tags): fetch via get_by_tags."""
        from nous.domain.shared.errors import SearchError

        if self._memory_repo is None:
            return Failure(SearchError("memory repo not configured"))
        result = self._memory_repo.get_by_tags(query.tags)
        if isinstance(result, Failure):
            return Failure(SearchError(str(result.error)))
        results = self._to_search_results([(m, 0.0) for m in result.value], "keyword")
        if query.sort == "updated_at":
            results.sort(key=lambda r: r.memory.updated_at, reverse=True)
        return Success(results[: self._filtered_fetch_limit(query)])

    def _block_search_available(self) -> bool:
        """実際の semantic アダプタが block 検索を実装しているか（mock を除外）。"""
        if self._semantic is None:
            return False
        return getattr(type(self._semantic), "search_blocks", None) is not None

    @staticmethod
    def _block_limit(top_k: int) -> int:
        return max(1, min(max(int(top_k) * 2, 8), BLOCK_EXAMINED_CAP))

    async def _fetch_block_pairs(
        self, query: SearchQuery, limit: int, date_from=None, date_to=None
    ) -> list[tuple[Memory, float]] | None:
        """block 検索を 1 回だけ実行する。失敗は advisory を残して None。"""
        if not self._block_search_available():
            return None
        search_blocks = getattr(self._semantic, "search_blocks", None)
        if search_blocks is None:
            return None
        try:
            result = await search_blocks(query.text, limit=limit, date_from=date_from, date_to=date_to)
        except Exception as exc:  # noqa: BLE001 — block 失敗で通常検索を落とさない
            query.diagnostics.add_advisory(BLOCK_INDEX_PARTIAL, str(exc))
            return None
        if isinstance(result, Failure):
            query.diagnostics.add_advisory(BLOCK_INDEX_PARTIAL, str(result.error))
            return None
        if not isinstance(result, Success) or not isinstance(result.value, list):
            return None
        return sorted(result.value, key=lambda pair: pair[1], reverse=True)

    def _reserve_block_pairs(
        self,
        query: SearchQuery,
        pairs: list[tuple[Memory, float]] | None,
        existing_keys: set[str],
    ) -> list[tuple[Memory, float]]:
        """block 経由でしか見つからない親記憶を最大 BLOCK_RESERVATION 件だけ返す。"""
        if not pairs:
            return []
        reserved: list[tuple[Memory, float]] = []
        picked: set[str] = set()
        for memory, score in pairs:
            key = memory.key
            if key in existing_keys or key in picked:
                continue
            picked.add(key)
            reserved.append((memory, score))
            if len(reserved) >= BLOCK_RESERVATION:
                break
        query.diagnostics.record(
            "block_reach",
            block_hits=len(pairs),
            reserved=len(reserved),
        )
        return reserved

    async def _semantic_search(
        self, query: SearchQuery, date_from=None, date_to=None
    ) -> Result[list[SearchResult], SearchError]:
        """Execute semantic-only search, falling back to keyword on unavailability or error."""
        if self._semantic is None:
            query.diagnostics.add_advisory(SEMANTIC_FALLBACK, "semantic search not configured; using keyword")
            return self._keyword_search(query, date_from, date_to)
        block_task = (
            asyncio.ensure_future(self._fetch_block_pairs(query, self._block_limit(query.top_k), date_from, date_to))
            if self._block_search_available()
            else None
        )
        result = await self._semantic.search(
            query.text, limit=self._filtered_fetch_limit(query), date_from=date_from, date_to=date_to
        )
        block_pairs = await block_task if block_task is not None else None
        if isinstance(result, Failure):
            self._add_semantic_failure_advisory(query)
            return self._keyword_search(query, date_from, date_to)
        existing_keys = {m.key for m, _ in result.value}
        reserved = self._reserve_block_pairs(query, block_pairs, existing_keys)
        converted = self._to_search_results([*result.value, *reserved], "semantic")
        if not converted:
            self._add_embedding_unloaded_advisory(query)
        if query.diagnostics.trace_enabled:
            query.diagnostics.record(
                "semantic",
                available=self._semantic_embedding_loaded() is not False,
                candidates=len(converted),
                top=[{"key": r.memory.key, "score": round(float(r.score), 4)} for r in converted[:20]],
            )
        return Success(self._apply_calibration_gate(converted, query))

    def _alias_extra_terms(self, query: SearchQuery) -> list[str]:
        """クエリに含まれる宣言的 alias から FTS の OR 拡張語を作る（#394）。"""
        repo = self._memory_repo
        if repo is None or getattr(type(repo), "expand_query_aliases", None) is None:
            return []
        try:
            res = repo.expand_query_aliases(query.text)
        except Exception:  # noqa: BLE001 — alias look 失敗で検索を落とさない
            return []
        if not (isinstance(res, tuple) and len(res) == 2):
            return []
        extra_terms, matched = res
        if not isinstance(extra_terms, list):
            return []
        extra_terms = [t for t in extra_terms if isinstance(t, str) and t][:32]
        matched_entities = [str(m) for m in (matched or []) if m]
        if extra_terms or matched_entities:
            query.diagnostics.record(
                "alias_expansion",
                matched_entities=matched_entities,
                extra_terms=extra_terms,
            )
        return extra_terms

    def _keyword_fts_candidates(
        self, query: SearchQuery, fetch_k: int, date_from=None, date_to=None
    ) -> tuple[Result[list[tuple[Memory, float]], SearchError], list[tuple[Memory, float]]]:
        """同期 SQLite を要する 1 (+2b) の LIKE / FTS5 取得をまとめて実行する。

        ``asyncio.to_thread`` から呼ぶ前提（スレッドローカル接続）。セマンティック検索と
        並行に走らせることで、embedding/Qdrant の待ち時間に SQLite の走査を重ねる。
        """
        extra_terms = self._alias_extra_terms(query)
        alias_kwargs: dict = {"extra_terms": extra_terms} if extra_terms else {}
        kw_result = self._keyword.search(
            query.text, limit=fetch_k, date_from=date_from, date_to=date_to, tags=query.tags, **alias_kwargs
        )

        fts_pairs: list[tuple[Memory, float]] = []
        if self._memory_repo is not None and hasattr(self._memory_repo, "search_fts"):
            fts_result = self._memory_repo.search_fts(
                query.text,
                top_k=fetch_k * 2,
                date_from=date_from,
                date_to=date_to,
                tags=query.tags,
                **alias_kwargs,
            )
            if isinstance(fts_result, Success):
                fts_pairs = fts_result.value

            # 2b. OR fallback — AND プールが痩せた場合のみ 1 回追加（設計 §2d）。
            # 全語一致（raw content に全語含む）文書は正規化の上限 1.0 に boost。
            # 助詞を落とした後の語数でゲートする（#260）。1 語なら OR は AND と
            # 同じ集合になり、fallback を走らせても候補は増えない。
            content_terms = (
                self._memory_repo.content_terms(query.text)
                if hasattr(self._memory_repo, "content_terms")
                else [t for t in query.text.split() if t]
            )
            if len(content_terms) > 1 and len(fts_pairs) < FTS_OR_FALLBACK_MIN:
                or_result = self._memory_repo.search_fts(
                    query.text,
                    top_k=fetch_k,
                    date_from=date_from,
                    date_to=date_to,
                    tags=query.tags,
                    match_mode="or",
                    **alias_kwargs,
                )
                if isinstance(or_result, Success):
                    # item 5: OR-fallback 候補のみ bm25 バーで静かに間引く（バー以下は選外）。
                    # AND 経路は対象外（実測: AND の noise は事実上ゼロ）。all-term exact
                    # 一致（raw content に全語）は 1.0 に boost されてからバーを見るので
                    # 実質常に通過する。部分一致は一致語割合で割り引いて単一機能語誤爆を抑える。
                    bar = self._or_fallback_bm25_bar(query.text)
                    from nous.infrastructure.sqlite import fts_tokenize as _fts_tok  # noqa: PLC0415

                    _skip_aux: frozenset[str] = _fts_tok._KEEP_AUX_LEMMAS
                    _raw_terms_low = [t.lower() for t in content_terms]
                    terms_low = [t for t in _raw_terms_low if t not in _skip_aux] or _raw_terms_low
                    boosted: list[tuple[Memory, float]] = []
                    for m, s in or_result.value:
                        content_low = (m.content or "").lower()
                        matched = sum(1 for t in terms_low if t in content_low)
                        if matched >= len(terms_low):
                            cand_score = 1.0
                            if bar is None or passes_bm25_bar(cand_score, bar):
                                boosted.append((m, cand_score))
                        else:
                            if bar is not None and not passes_bm25_bar(s, bar):
                                continue
                            ratio = max(1, matched) / len(terms_low)
                            boosted.append((m, float(s) * (0.35 + 0.65 * ratio)))
                    fts_pairs = _merge_fts_groups(fts_pairs, boosted)
        return kw_result, fts_pairs

    async def _hybrid_search(
        self, query: SearchQuery, date_from=None, date_to=None
    ) -> Result[list[SearchResult], SearchError]:
        """Execute hybrid search combining FTS5, plain keyword, and semantic results with RRF fusion.

        rank_policy 指定時のみ取得プールを拡大する
        （``fetch_k = min(max(top_k * 3, 15), 60)``、keyword/semantic は limit=fetch_k、
        FTS は top_k=2*fetch_k）。truncation は廃止し、deduped された全候補を返す
        （件数は ``_finalize`` の post-filter → top_k で決まる）。
        """
        # Empty query + tags: keyword/FTS return nothing, so fall back to tag-only retrieval
        if not query.text.strip() and query.tags and self._memory_repo is not None:
            return self._keyword_search(query, date_from, date_to)
        if self._semantic is None:
            query.diagnostics.add_advisory(SEMANTIC_FALLBACK, "semantic search not configured; keyword/FTS only")

        if query.decision_enabled and query.max_hops > 1:
            # decision + multi-hop は「広げてから判定」: 除かれる対象も候補に含める。
            fetch_k = min(max(query.top_k * 6, 30), 120)
        else:
            # 後段フィルタで落ちる行があるため常に top_k より広く取る。
            fetch_k = min(max(query.top_k * 3, 15), 60)

        all_results: list[SearchResult] = []

        # 1+2 (同期 SQLite: LIKE + FTS5) と 3 (async: Qdrant + embedding) は独立なので
        # 並行に走らせる。SQLite はスレッドローカル接続（connection.py）なので to_thread 可。
        sem_task = (
            asyncio.ensure_future(
                self._semantic.search(query.text, limit=fetch_k, date_from=date_from, date_to=date_to)
            )
            if self._semantic is not None
            else None
        )
        block_task = (
            asyncio.ensure_future(self._fetch_block_pairs(query, self._block_limit(query.top_k), date_from, date_to))
            if sem_task is not None and self._block_search_available()
            else None
        )
        kw_result, fts_pairs = await asyncio.to_thread(self._keyword_fts_candidates, query, fetch_k, date_from, date_to)
        self._add_tokenizer_advisory_if_unavailable(query)
        if isinstance(kw_result, Success):
            all_results.extend(self._to_search_results(kw_result.value, "keyword"))
        if fts_pairs:
            all_results.extend(self._to_search_results(fts_pairs, "fts"))
        if query.diagnostics.trace_enabled:
            kw_pairs = kw_result.value if isinstance(kw_result, Success) else []
            raw_keyword = [*kw_pairs, *fts_pairs]
            raw_keyword.sort(key=lambda pair: float(pair[1]), reverse=True)
            query.diagnostics.record(
                "keyword",
                candidates=len(raw_keyword),
                top=[{"key": m.key, "score": round(float(s), 4)} for m, s in raw_keyword[:20]],
            )

        # 3. Semantic vector search (Qdrant)
        if sem_task is not None:
            sem_result = await sem_task
            sem_results: list[SearchResult] = []
            if isinstance(sem_result, Success):
                sem_results = self._to_search_results(sem_result.value, "semantic")
                sem_results = self._apply_calibration_gate(sem_results, query)
                # Apply similarity_flag for high-confidence matches
                if query.similarity_threshold > 0:
                    for sr in sem_results:
                        if sr.score >= query.similarity_threshold:
                            sr.similarity_flag = True
                all_results.extend(sem_results)
                if not sem_results:
                    self._add_embedding_unloaded_advisory(query)
            else:
                self._add_semantic_failure_advisory(query)
            if query.diagnostics.trace_enabled:
                query.diagnostics.record(
                    "semantic",
                    available=isinstance(sem_result, Success),
                    candidates=len(sem_results),
                    top=[{"key": r.memory.key, "score": round(float(r.score), 4)} for r in sem_results[:20]],
                )
        elif query.diagnostics.trace_enabled:
            query.diagnostics.record("semantic", available=False, candidates=0, top=[])

        # 3b. Block reach (#395): block 経由のみの親記憶を予約枠で足す。
        if block_task is not None:
            block_pairs = await block_task
            known_keys = {r.memory.key for r in all_results}
            reserved = self._reserve_block_pairs(query, block_pairs, known_keys)
            if reserved:
                all_results.extend(self._to_search_results(reserved, "semantic"))

        if not all_results:
            return Success([])

        # 4. RRF ranking with source weights
        if self._ranker is not None:
            all_results = self._ranker.rank(all_results, query)
        else:
            all_results.sort(key=lambda x: x.score, reverse=True)
        if query.diagnostics.trace_enabled:
            query.diagnostics.record(
                "fusion",
                mode=type(self._ranker).__name__ if self._ranker is not None else "score_sort",
                vector_weight=query.vector_weight,
                keyword_weight=query.keyword_weight,
                top=[{"key": r.memory.key, "score": round(float(r.score), 4)} for r in all_results[:20]],
            )

        # Deduplicate by memory key, keeping highest score (lexical_score は max 統合)
        deduped = _dedupe_keep_best(all_results)

        # 5.5 Entity matching boost — H6: rank_policy 経路では score 加算しない。
        # entity 信号は _apply_rank_policy が graph_signal として composite に統合する。
        entity_boosted = 0
        sa_boosted = 0
        if query.rank_policy is None:
            entity_boosted = self._apply_entity_boost(query, deduped)

        # 5. Rerank step: cross-encoder refinement (if available and loaded) —
        # H6: rank_policy 経路では skip 継続（score 置換型で composite と競合するため）。
        if query.rank_policy is None:
            self._apply_reranker(query, deduped)
        elif query.diagnostics.trace_enabled and not (
            query.rerank_override if query.rerank_override is not None else self._resolved_rerank_enabled()
        ):
            query.diagnostics.record("rerank", applied=False, reason="rank_policy")

        # 6. Spreading Activation through memory links — H6: rank_policy 経路では
        # score 加算しない（_apply_rank_policy が graph_signal に統合、計算は 1 回）。
        if query.rank_policy is None:
            sa_boosted = self._apply_spreading_activation(deduped, query.request_id)
            if query.diagnostics.trace_enabled:
                query.diagnostics.record(
                    "graph",
                    applied=bool(entity_boosted or sa_boosted),
                    entity_service=self._entity_service is not None,
                    link_repo=self._link_repo is not None,
                    entity_boosted=entity_boosted,
                    link_boosted=sa_boosted,
                )

        # truncation しない: 件数は _finalize（post-filter → top_k）で決まる
        return Success(deduped)

    def set_persona(self, persona: str) -> None:
        """Set the persona for semantic search."""
        if self._semantic is not None:
            self._semantic.persona = persona

    def fetch_mot_thoughts(self, query_text: str, limit: int | None = None) -> list[MotThought]:
        """Fetch MoT high-confidence thoughts in a separate slot (F5).

        Never touches fact-recall scores — callers render these as their
        own prompt block. Corrosion + TTL are applied inside.
        limit=None は Settings.mot_top_k に従う（既定 3）。
        """
        try:
            db = getattr(self._memory_repo, "_db", None)
            if db is None:
                return []
            from nous.infrastructure.sqlite.mot_thoughts import fetch_thoughts

            return fetch_thoughts(db, query_text, limit=limit)
        except Exception:
            logger.warning("MoT thought fetch failed", exc_info=True)
            return []

    async def _smart_search(self, query: SearchQuery) -> Result[list[SearchResult], SearchError]:
        """Smart search: hybrid search with simple query expansion.

        Runs the original query plus extracted sub-queries, then merges
        results using RRF to surface the most relevant memories.
        """
        all_results: list[SearchResult] = []

        # 1. Run the original hybrid search
        original = await self._hybrid_search(query)
        if isinstance(original, Success):
            all_results.extend(original.value)

        # 2. Generate expanded sub-queries and run additional searches
        sub_queries = _expand_query(query.text)
        for sub_q in sub_queries:
            if sub_q == query.text:
                continue
            sub = SearchQuery(
                text=sub_q,
                top_k=query.top_k,
                mode="hybrid",
                tags=query.tags,
                date_range=query.date_range,
                min_importance=query.min_importance,
                importance_weight=query.importance_weight,
                recency_weight=query.recency_weight,
                vector_weight=query.vector_weight,
                keyword_weight=query.keyword_weight,
                kind=query.kind,
                rank_policy=query.rank_policy,
            )
            result = await self._hybrid_search(sub)
            if isinstance(result, Success):
                all_results.extend(result.value)

        if not all_results:
            return Success([])

        # 3. Re-rank merged results with RRF
        if self._ranker is not None:
            all_results = self._ranker.rank(all_results, query)
        else:
            all_results.sort(key=lambda x: x.score, reverse=True)

        # Deduplicate by memory key, keeping highest score (lexical_score は max 統合)
        deduped = _dedupe_keep_best(all_results)
        if query.diagnostics.trace_enabled:
            query.diagnostics.record(
                "fusion",
                mode="smart_rrf" if self._ranker is not None else "smart_score_sort",
                vector_weight=query.vector_weight,
                keyword_weight=query.keyword_weight,
                top=[{"key": r.memory.key, "score": round(float(r.score), 4)} for r in deduped[:20]],
            )
        # truncation しない: 件数は _finalize（post-filter → top_k）で決まる
        return Success(deduped)


def _expand_query(text: str) -> list[str]:
    """Extract sub-queries from text for smart search expansion.

    Splits on Japanese punctuation and whitespace, keeping segments longer
    than 2 characters as additional search queries alongside the original.
    """
    # Split on spaces, Japanese commas/periods, brackets, and common separators
    # \\s = regex whitespace; \uXXXX = actual Unicode chars resolved by Python
    segments = re.split("[\\s\u3000\u3001\u3002\uff0c\uff0e\u300c\u300d\u3010\u3011()\uff08\uff09\uff3b\uff3d]+", text)
    expanded = [text]  # always include original
    for seg in segments:
        seg = seg.strip()
        if len(seg) >= 2 and seg != text:
            expanded.append(seg)
    return expanded[:4]  # limit to 4 queries max
