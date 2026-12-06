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
import re
import threading
from collections import OrderedDict
from dataclasses import replace
from typing import TYPE_CHECKING

from nous.domain.memory.felt import felt_match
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
    final_rank_key,
)
from nous.domain.search.token_kind_gate import (
    passes_bm25_bar,
)
from nous.domain.shared.result import Failure, Result, Success
from nous.domain.shared.time_utils import (
    compute_recency_decay,
    get_now,
    parse_date_range,
)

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
        effective_valid_at = query.valid_at if query.valid_at is not None else get_now()
        filtered = self._filter_by_valid_at(filtered, effective_valid_at)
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
        # decision gate + multi-hop (#011): max_hops>1 の decision 経路のみ別ルート。
        # max_hops==1 / decision_enabled=False は現行経路と完全一致（hop ループなし）。
        if query.decision_enabled and query.max_hops > 1:
            return await self._search_with_hops(query)

        # Parse date_range once for all strategies
        date_from, date_to = parse_date_range(query.date_range)

        mode = query.mode or "hybrid"
        cache_key = self._query_cache_key(query, mode)
        if cache_key is not None:
            cached = _cache_get(cache_key)
            if cached is not None:
                # cache は strategy 出力（finalize 前）と admission の来歴を保持し、
                # policy / post-filter はリクエスト毎に適用（policy は cache key に含まれる）。
                return Success(await self._finalize(cached[0], query, cached[1]))

        admission_keys: set[str] | None = None
        if mode == "keyword":
            result = self._keyword_search(query, date_from, date_to)
        elif mode == "semantic":
            result = await self._semantic_search(query, date_from, date_to)
        elif mode == "smart":
            # smart は展開サブクエリの結果を 1 回の RRF に混ぜる。cosine / lexical は
            # 当たった問いに対する実測値なので、根拠にできるのは元の問いの取得分だけ。
            admission_keys = set()
            result = await self._smart_search(query, admission_keys)
        else:
            result = await self._hybrid_search(query, date_from, date_to)

        if isinstance(result, Failure):
            return result
        # Never cache empty results: cold-start fallbacks (e.g. embedding not
        # loaded yet) would otherwise poison the cache for the full TTL.
        if cache_key is not None and result.value:
            _cache_put(cache_key, result.value, admission_keys)
        recalled = await self._finalize(result.value, query, admission_keys)
        return Success(recalled)

    async def _finalize(
        self,
        candidates: list[SearchResult],
        query: SearchQuery,
        admission_keys: set[str] | None = None,
    ) -> list[SearchResult]:
        """Post-filter →（rank_policy 指定時）複合スコア段 → top_k で切る。

        「フィルタ後に切る」を唯一の切り口とする。cache hit / fresh 双方で
        同一の最終加工を保証する。
        """
        final, _ = await self._finalize_with_meta(candidates, query, admission_keys=admission_keys)
        # 単発経路は hop ループに入らないので、終端理由は hop 上限と同義。
        self._emit_converge(final, query, hop=1, reason="max_hops")
        return final

    async def _finalize_with_meta(
        self,
        candidates: list[SearchResult],
        query: SearchQuery,
        hop: int = 1,
        admission_keys: set[str] | None = None,
    ) -> tuple[list[SearchResult], float]:
        """Post-filter → rank_policy → decision gate → top_k。

        戻り値は ``(kept, sufficiency)``。``decision_enabled=False`` のとき
        gate は no-op で sufficiency は常に 1.0（現行と完全一致）。
        """
        filtered = self._post_filter(candidates, query)
        if query.rank_policy is not None:
            filtered = await self._apply_rank_policy(filtered, query, hop=hop, admission_keys=admission_keys)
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
        return filtered[: query.top_k], sufficiency

    async def _retrieve_candidates(
        self,
        query: SearchQuery,
        mode: str,
        date_from: datetime | None,
        date_to: datetime | None,
        admission_keys: set[str] | None = None,
    ) -> Result[list[SearchResult], SearchError]:
        """hop 用 retrieval（cache get/put 込み。post-filter/finalize は呼ばない）。"""
        cache_key = self._query_cache_key(query, mode)
        if cache_key is not None:
            cached = _cache_get(cache_key)
            if cached is not None:
                # smart の根拠の来歴は cache から復元する（無いと展開由来の行に
                # 根拠が付く）。
                if admission_keys is not None and cached[1] is not None:
                    admission_keys.update(cached[1])
                return Success(cached[0])
        if mode == "keyword":
            result = self._keyword_search(query, date_from, date_to)
        elif mode == "semantic":
            result = await self._semantic_search(query, date_from, date_to)
        elif mode == "smart":
            result = await self._smart_search(query, admission_keys)
        else:
            result = await self._hybrid_search(query, date_from, date_to)
        if isinstance(result, Failure):
            return result
        if cache_key is not None and result.value:
            _cache_put(cache_key, result.value, admission_keys)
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
        # smart の admission 対象（元の問いで得た key）。hop 1 だけが書き込み、hop>1 は
        # 使い捨ての集合を渡す（共有すると hop 2 の取得結果が _cache_put で hop 2 の
        # cache に刻まれ、後で同じテキストを単発で引いた時に根拠として復元される）。
        admission_keys: set[str] | None = set() if mode == "smart" else None
        accumulated: dict[str, SearchResult] = {}
        finalized: list[SearchResult] = []
        sufficiency = 0.0
        reason = "no_candidates"
        current = query
        hop = 1
        while True:
            self._emit_hop("hop_start", hop, query)
            scratch = set() if mode == "smart" and hop > 1 else admission_keys
            result = await self._retrieve_candidates(current, mode, date_from, date_to, scratch)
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
            finalized, sufficiency = await self._finalize_with_meta(
                list(accumulated.values()), query, hop, admission_keys=scratch
            )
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

    async def _apply_rank_policy(
        self,
        candidates: list[SearchResult],
        query: SearchQuery,
        *,
        hop: int = 1,
        admission_keys: set[str] | None = None,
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
        （relevance 0.0 扱い、rec/imp/lexical のみで評価。cosine は None のまま
        「未計測」を保つ）。encode へのフォールバックはレイテンシ再発のため設けない。
        fail-open: embedding provider 無し・取得失敗時は relevance 0.0 扱いで
        rec/imp のみのスコアで継続する。
        """
        policy = query.rank_policy
        assert policy is not None
        import numpy as np

        # 変更B: qdrant semantic 検索の score は cosine そのものなので
        # SearchResult.cosine に carry 済み。それを持つ候補は再 encode を省く。
        rel_by_index: dict[int, float] = {i: float(r.cosine) for i, r in enumerate(candidates) if r.cosine is not None}
        need_vec = [(i, r) for i, r in enumerate(candidates) if r.memory.content and r.cosine is None]
        if need_vec and self._vector_retriever is not None:
            encoder = self._embedding_provider() if self._embedding_provider is not None else None
            qvec = None
            if encoder is not None:
                try:
                    # query 側の encode は 1 件のみ（候補側は encode しない）
                    qvec = (await encoder.async_encode_batch([query.text], is_query=True))[0]
                except Exception:
                    logger.debug("rank_policy: query embedding failed; relevance=0.0 continues", exc_info=True)
            if qvec is not None:
                try:
                    stored = await self._vector_retriever([r.memory.key for _, r in need_vec]) or {}
                except Exception:
                    logger.debug("rank_policy: stored vector retrieve failed; relevance=0.0 continues", exc_info=True)
                    stored = {}
                for i, r in need_vec:
                    vec = stored.get(r.memory.key)
                    if vec is None:
                        # Qdrant に無い key（SQLite のみ）→ cosine なし。encode に戻さない
                        continue
                    try:
                        rel_by_index[i] = float(np.dot(qvec, vec))
                    except Exception:
                        logger.debug("rank_policy: dot product failed for candidate %s", i, exc_info=True)
                        rel_by_index[i] = 0.0

        # H6 案B: graph 信号（entity match + PPR/SA）を 1 回だけ計算して composite に統合。
        # graph_boost_weight=0 のときは計算自体を skip（現行 composite と完全一致）。
        graph_signal: dict[str, float] = {}
        if policy.graph_boost_weight != 0.0:
            graph_signal = self._compute_graph_signal(query, candidates)

        ranked: list[SearchResult] = []
        # クエリ語の被覆率: 複数のクエリ語を含む記憶を上位に寄せる（精度の実測改善）。
        query_terms = _query_terms(query.text) if policy.coverage_weight != 0.0 else []
        # felt（#40）: felt 語はクエリ本文との部分一致で見るので小文字化は 1 回だけ。
        query_lower = query.text.lower() if policy.felt_boost else ""
        for i, orig in enumerate(candidates):
            rel = rel_by_index.get(i)
            base = policy.recency_weight * compute_recency_decay(
                orig.memory.created_at
            ) + policy.importance_weight * float(getattr(orig.memory, "importance", 0.5))
            graph_boost = policy.graph_boost_weight * graph_signal.get(orig.memory.key, 0.0)
            coverage = 0.0
            if query_terms:
                haystack = f"{orig.memory.content or ''} {' '.join(orig.memory.tags or [])}".lower()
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
            composite = base + policy.relevance_weight * (rel or 0.0) + graph_boost + lexical_boost + emotion_boost
            if policy.felt_boost and felt_match(orig.memory.tags, query_lower):
                composite += policy.felt_boost
            if policy.reflection_penalty != 1.0 and "reflection" in (orig.memory.tags or []):
                composite *= policy.reflection_penalty
            # admission_keys は「元の問いの取得に当たった key」（smart の展開結果を除く）。
            # None は単一の問いだけを通る経路で、全候補が元の問いの実測値。
            if hop == 1 and (admission_keys is None or orig.memory.key in admission_keys):
                # 根拠の来歴（#256）: rel は元の問い（hop 1）に対する実測値なので、
                # ここでだけ admission_* に写す。hop > 1 は問いが書き換わっているため
                # 初出候補の rel は根拠にならない（orig の None をそのまま残す）。
                # orig を汚すのは hop ループが accumulated（raw 候補）を再 finalize する
                # ため — コピーにだけ載せると hop 2 で根拠が消える。
                orig.admission_cosine = rel
                orig.admission_lexical = orig.lexical_score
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
                    admission_cosine=orig.admission_cosine,
                    admission_lexical=orig.admission_lexical,
                )
            )
        ranked.sort(key=lambda r: r.score, reverse=True)
        return ranked

    def _keyword_search(
        self, query: SearchQuery, date_from=None, date_to=None
    ) -> Result[list[SearchResult], SearchError]:
        """Execute keyword-only search."""
        # Empty query + tags: plain keyword/FTS return nothing, so fetch by tags directly
        if not query.text.strip() and query.tags and self._memory_repo is not None:
            return self._tag_only_search(query)
        result = self._keyword.search(
            query.text, limit=query.top_k, date_from=date_from, date_to=date_to, tags=query.tags
        )
        if isinstance(result, Failure):
            return Failure(result.error)
        return Success(self._to_search_results(result.value, "keyword"))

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
        return Success(results[: query.top_k])

    async def _semantic_search(
        self, query: SearchQuery, date_from=None, date_to=None
    ) -> Result[list[SearchResult], SearchError]:
        """Execute semantic-only search, falling back to keyword on unavailability or error."""
        if self._semantic is None:
            return self._keyword_search(query, date_from, date_to)
        result = await self._semantic.search(query.text, limit=query.top_k, date_from=date_from, date_to=date_to)
        if isinstance(result, Failure):
            return self._keyword_search(query, date_from, date_to)
        return Success(self._to_search_results(result.value, "semantic"))

    def _keyword_fts_candidates(
        self, query: SearchQuery, fetch_k: int, date_from=None, date_to=None
    ) -> tuple[Result[list[tuple[Memory, float]], SearchError], list[tuple[Memory, float]]]:
        """同期 SQLite を要する 1 (+2b) の LIKE / FTS5 取得をまとめて実行する。

        ``asyncio.to_thread`` から呼ぶ前提（スレッドローカル接続）。セマンティック検索と
        並行に走らせることで、embedding/Qdrant の待ち時間に SQLite の走査を重ねる。
        """
        kw_result = self._keyword.search(
            query.text, limit=fetch_k, date_from=date_from, date_to=date_to, tags=query.tags
        )

        fts_pairs: list[tuple[Memory, float]] = []
        if self._memory_repo is not None and hasattr(self._memory_repo, "search_fts"):
            fts_result = self._memory_repo.search_fts(
                query.text, top_k=fetch_k * 2, date_from=date_from, date_to=date_to, tags=query.tags
            )
            if isinstance(fts_result, Success):
                fts_pairs = fts_result.value

            # 2b. OR fallback — AND プールが痩せた場合のみ 1 回追加（設計 §2d）。
            # 全語一致（raw content に全語含む）文書は正規化の上限 1.0 に boost。
            raw_terms = [t for t in query.text.split() if t]
            if len(raw_terms) > 1 and len(fts_pairs) < FTS_OR_FALLBACK_MIN:
                or_result = self._memory_repo.search_fts(
                    query.text,
                    top_k=fetch_k,
                    date_from=date_from,
                    date_to=date_to,
                    tags=query.tags,
                    match_mode="or",
                )
                if isinstance(or_result, Success):
                    # item 5: OR-fallback 候補のみ bm25 バーで静かに間引く（バー以下は選外）。
                    # AND 経路は対象外（実測: AND の noise は事実上ゼロ）。all-term exact
                    # 一致（raw content に全語）は 1.0 に boost されてからバーを見るので
                    # 実質常に通過する。
                    boosted = [(m, 1.0 if all(t in m.content for t in raw_terms) else s) for (m, s) in or_result.value]
                    bar = self._or_fallback_bm25_bar(query.text)
                    if bar is not None:
                        boosted = [(m, s) for (m, s) in boosted if passes_bm25_bar(s, bar)]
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

        if query.decision_enabled and query.max_hops > 1:
            # decision + multi-hop は「広げてから判定」: 除かれる対象も候補に含める。
            fetch_k = min(max(query.top_k * 6, 30), 120)
        elif query.rank_policy is not None:
            fetch_k = min(max(query.top_k * 3, 15), 60)
        else:
            fetch_k = query.top_k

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
        kw_result, fts_pairs = await asyncio.to_thread(self._keyword_fts_candidates, query, fetch_k, date_from, date_to)
        if isinstance(kw_result, Success):
            all_results.extend(self._to_search_results(kw_result.value, "keyword"))
        if fts_pairs:
            all_results.extend(self._to_search_results(fts_pairs, "fts"))

        # 3. Semantic vector search (Qdrant)
        if sem_task is not None:
            sem_result = await sem_task
            if isinstance(sem_result, Success):
                sem_results = self._to_search_results(sem_result.value, "semantic")
                # Apply similarity_flag for high-confidence matches
                if query.similarity_threshold > 0:
                    for sr in sem_results:
                        if sr.score >= query.similarity_threshold:
                            sr.similarity_flag = True
                all_results.extend(sem_results)

        if not all_results:
            return Success([])

        # 4. RRF ranking with source weights
        if self._ranker is not None:
            all_results = self._ranker.rank(all_results, query)
        else:
            all_results.sort(key=lambda x: x.score, reverse=True)

        # Deduplicate by memory key, keeping highest score (lexical_score は max 統合)
        deduped = _dedupe_keep_best(all_results)

        # 5.5 Entity matching boost — H6: rank_policy 経路では score 加算しない。
        # entity 信号は _apply_rank_policy が graph_signal として composite に統合する。
        if query.rank_policy is None:
            self._apply_entity_boost(query, deduped)

        # 5. Rerank step: cross-encoder refinement (if available and loaded) —
        # H6: rank_policy 経路では skip 継続（score 置換型で composite と競合するため）。
        if query.rank_policy is None:
            self._apply_reranker(query, deduped)

        # 6. Spreading Activation through memory links — H6: rank_policy 経路では
        # score 加算しない（_apply_rank_policy が graph_signal に統合、計算は 1 回）。
        if query.rank_policy is None:
            self._apply_spreading_activation(deduped, query.request_id)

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

    async def _smart_search(
        self, query: SearchQuery, admission_keys: set[str] | None = None
    ) -> Result[list[SearchResult], SearchError]:
        """Smart search: hybrid search with simple query expansion.

        Runs the original query plus extracted sub-queries, then merges
        results using RRF to surface the most relevant memories.

        admission_keys: 元の問いの取得結果の key を書き込む集合（呼び出し元が用意する）。
        展開サブクエリの cosine / lexical は別の問いの実測値なので根拠にしない。
        """
        all_results: list[SearchResult] = []

        # 1. Run the original hybrid search
        original = await self._hybrid_search(query)
        if isinstance(original, Success):
            all_results.extend(original.value)
            if admission_keys is not None:
                admission_keys.update(r.memory.key for r in original.value)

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
