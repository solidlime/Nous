"""entity boost・rerank・spreading activation（``SearchEngine`` の mixin）。

``engine.py`` から切り出した純粋な移動。``self._entity_service`` / ``self._reranker``
などのインスタンス状態に絡むので mixin にして ``self`` を保つ（S4 #206）。

**ロガー名は engine のものを使い続ける**（``caplog`` が ``nous.domain.search.engine``
で絞っているテストがあるため）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from nous.domain.search.diagnostics import (
    GRAPH_FILTER_TRUNCATED,
    GRAPH_FILTER_UNAVAILABLE,
    RERANKER_FAILED,
)
from nous.domain.search.token_kind_gate import DEFAULT_INJECTION_MAX_BM25, bar_for_tokens
from nous.domain.shared.result import Failure, Success
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from typing import Any

    from nous.domain.search.models import Reranker, SearchQuery, SearchResult
    from nous.domain.search.strategies import SemanticSearchStrategy

# 意図的に engine の名前（caplog の絞り込みに使われている）。
logger = get_logger("nous.domain.search.engine")


class GraphMixin:
    """graph 信号と rerank 段。"""

    # SearchEngine.__init__ が設定する（mixin では初期化しない）
    # 既存の ``__init__`` でも型注釈が無い（Anything を受ける）ので Any のまま。
    # object に狭めると getattr 前提の呼び出しが型で落ちる（実態と違う）。
    _entity_service: Any
    _link_repo: Any
    _reranker: Reranker | None
    _rerank_enabled: bool | None
    _reranker_unloaded_warned: bool
    _injection_max_bm25: dict[str, float] | None
    _semantic: SemanticSearchStrategy | None

    def _resolved_rerank_enabled(self) -> bool:
        """rerank 段の有効/無効（構築時上書き優先、既定は Settings の呼び出し時読み）。"""
        if self._rerank_enabled is not None:
            return self._rerank_enabled
        try:
            from nous.config.settings import get_settings  # noqa: PLC0415 — domain→config の遅延 import

            return get_settings().search.rerank_enabled
        except Exception:
            return False

    def _resolved_injection_max_bm25(self) -> dict[str, float]:
        """bm25 バー（構築時上書き優先、既定は Settings の呼び出し時読み）。"""
        if self._injection_max_bm25 is not None:
            return self._injection_max_bm25
        try:
            from nous.config.settings import get_settings  # noqa: PLC0415 — domain→config の遅延 import

            return get_settings().search.injection_max_bm25
        except Exception:
            return DEFAULT_INJECTION_MAX_BM25

    def _or_fallback_bm25_bar(self, query_text: str) -> float | None:
        """OR-fallback に適用する bm25 バー（正の大きさ）。mixed/未設定は None。"""
        bars = self._resolved_injection_max_bm25()
        if not bars:
            return None
        from nous.infrastructure.sqlite import fts_tokenize  # noqa: PLC0415 — Sudachi は lazy

        tokens = [t for t in fts_tokenize.tokenize_for_fts(query_text).split() if t]
        return bar_for_tokens(tokens, bars)

    def _related_memory_keys(self, key: str, query: SearchQuery | None = None) -> set[str]:
        """Directly linked/co-entity neighbor keys for *key* (empty when unavailable)."""
        repo = self._link_repo or (getattr(self._entity_service, "repo", None) if self._entity_service else None)
        if repo is None or not hasattr(repo, "get_links_for_keys"):
            if query is not None:
                query.diagnostics.add_advisory(GRAPH_FILTER_UNAVAILABLE, "link repo unavailable; graph filter empty")
            return set()
        try:
            links = repo.get_links_for_keys([key])
            return {lnk.target_key for lnk in links if lnk.source_key == key} | {
                lnk.source_key for lnk in links if lnk.target_key == key
            }
        except Exception as exc:
            logger.debug("related memory filter failed for %s", key, exc_info=True)
            if query is not None:
                query.diagnostics.add_advisory(GRAPH_FILTER_UNAVAILABLE, f"related memory filter failed: {exc}")
            return set()

    def _entity_memory_keys(self, entity: str, query: SearchQuery | None = None) -> set[str]:
        """Memory keys linked to an entity resolved by exact id first, then partial matches."""
        repo = self._link_repo or (getattr(self._entity_service, "repo", None) if self._entity_service else None)
        if repo is None or not hasattr(repo, "get_entity_memories"):
            if query is not None:
                query.diagnostics.add_advisory(GRAPH_FILTER_UNAVAILABLE, "entity repo unavailable; graph filter empty")
            return set()
        name = entity.strip().lower()
        if not name:
            return set()
        ids: list[str] = []

        def add_id(eid: str) -> None:
            if eid and eid not in ids:
                ids.append(eid)

        try:
            if hasattr(repo, "get_entity"):
                exact = repo.get_entity(name)
                if isinstance(exact, Failure):
                    if query is not None:
                        query.diagnostics.add_advisory(GRAPH_FILTER_UNAVAILABLE, str(exact.error))
                    return set()
                if isinstance(exact, Success) and exact.value is not None:
                    add_id(exact.value.id)
            if hasattr(repo, "find_entities"):
                found = repo.find_entities(entity.strip(), limit=20)
                if isinstance(found, Failure):
                    if query is not None:
                        query.diagnostics.add_advisory(GRAPH_FILTER_UNAVAILABLE, f"entity lookup failed: {found.error}")
                elif isinstance(found, Success):
                    for ent in found.value:
                        add_id(ent.id)
            keys: set[str] = set()
            failures = 0
            for eid in ids:
                mem = repo.get_entity_memories(eid, limit=500)
                if isinstance(mem, Failure):
                    failures += 1
                    continue
                if isinstance(mem, Success):
                    if len(mem.value) >= 500 and query is not None:
                        query.diagnostics.add_advisory(
                            GRAPH_FILTER_TRUNCATED, f"entity {eid} memory list truncated at 500"
                        )
                    keys.update(mem.value)
            if ids and failures == len(ids) and query is not None:
                query.diagnostics.add_advisory(
                    GRAPH_FILTER_UNAVAILABLE, "get_entity_memories failed; graph filter empty"
                )
            return keys
        except Exception as exc:
            logger.debug("entity filter failed for %s", entity, exc_info=True)
            if query is not None:
                query.diagnostics.add_advisory(GRAPH_FILTER_UNAVAILABLE, f"entity filter failed: {exc}")
            return set()

    def _entity_linked_memory_keys(self, query: SearchQuery) -> set[str]:
        """query text の entity に紐づく memory key 集合（entity boost の共有部品）。

        ``_apply_entity_boost``（従来経路）と ``_compute_graph_signal``（rank_policy 経路）
        の双方から使い、挙動を一致させる。
        """
        if self._entity_service is None:
            return set()
        query_entity_ids: set[str] = set()
        try:
            extracted = self._entity_service.extractor.extract(query.text)
            for name, _ in extracted:
                eid = name.lower().strip()
                if eid:
                    query_entity_ids.add(eid)
        except Exception:
            logger.debug("entity extraction failed for query: %s", query.text, exc_info=True)
            return set()
        if not query_entity_ids:
            return set()
        entity_linked_keys: set[str] = set()
        for eid in query_entity_ids:
            mem_keys_result = self._entity_service.find_related_memories(eid, limit=20)
            if isinstance(mem_keys_result, Success):
                entity_linked_keys.update(mem_keys_result.value)
        return entity_linked_keys

    def _apply_entity_boost(self, query: SearchQuery, deduped: list[SearchResult]) -> int:
        """Boost results whose memory keys are linked to entities in the query text."""
        if self._entity_service is None:
            return 0
        entity_linked_keys = self._entity_linked_memory_keys(query)
        boosted = 0
        # Boost results that match entity-linked memories
        if entity_linked_keys:
            for r in deduped:
                if r.memory.key in entity_linked_keys:
                    r.score += 0.1
                    boosted += 1
            deduped.sort(key=lambda x: x.score, reverse=True)
        return boosted

    def _spreading_activation_scores(self, seed_keys: list[str], request_id: str | None = None) -> dict[str, float]:
        """seed から PPR/SA を伝播した activation 分布（spreading activation の共有部品）。

        ``request_id`` は ppr_hit の相関用（無いと発火モードのフィルタで seed 点灯が死ぬ）。
        """
        if not self._link_repo or not seed_keys:
            return {}
        try:
            all_links = self._link_repo.get_links_for_keys(seed_keys)
            if all_links:
                from nous.domain.search.spreading_activation import SpreadingActivation

                # Seeds come from F2-filtered results (tombstone/validity already applied)
                sa = SpreadingActivation(hops=2, reset_prob=0.15)
                return sa.propagate(
                    seed_keys,
                    all_links,
                    persona=getattr(self._semantic, "persona", None),
                    request_id=request_id,
                )
        except Exception:
            logger.warning("Spreading activation step failed, using pre-SA scores")
        return {}

    def _compute_graph_signal(self, query: SearchQuery, candidates: list[SearchResult]) -> dict[str, float]:
        """entity match + PPR/SA を composite 加算用の graph_signal（0..1 scale）へ集約する。

        - entity match: 1.0（現行 entity boost の +0.1 と weight=0.1 でスケール一致）
        - PPR/SA: min(act * 2.0, 1.0)（現行 ``min(act * 0.2, 0.1)`` とスケール一致）
        同一 key は合算する。entity_service / link_repo 不在・例外時は fail-open（空 dict）。
        """
        signal: dict[str, float] = {}
        for key in self._entity_linked_memory_keys(query):
            signal[key] = signal.get(key, 0.0) + 1.0
        if self._link_repo and candidates:
            seed_keys = [r.memory.key for r in candidates[:5]]
            for key, act in self._spreading_activation_scores(seed_keys, query.request_id).items():
                signal[key] = signal.get(key, 0.0) + min(act * 2.0, 1.0)
        return signal

    # Cross-encoder に渡す候補数の上限。deduped は最大 80 件（keyword 20 + FTS 40 +
    # semantic 20）になり得るが、CPU 環境では全件 encode に 9〜12 秒かかる。
    # 上位のみを rerank し（top_k 既定 10 より広めに 20 件）、残りは元スコアを保持する。
    #
    # ponytail: この「部分 rerank」が順位破壊の原因。cross-encoder の rerank スコアは
    # 元の RRF スコアとスケールが全く違う（rerank 後 ~0.9 vs 未 rerank の RRF ~0.03）
    # ため、rerank 済み head と未 rerank の tail を同一キーで sort すると両者が混ざる:
    # head が tail に沈む／tail が head を追い越す（実測 ja_or_005 の top1 転落、
    # all-term MRR 1.0→0.8704）。全件 rerank しない限り順位は保存されないので、本段は
    # 既定で無効。明示的に有効化されたときのみ従来動作する。
    _RERANK_CANDIDATES = 20

    def _apply_reranker(self, query: SearchQuery, deduped: list[SearchResult]) -> None:
        """Cross-encoder rerank refinement.

        既定（unset = ``Settings.search.rerank_enabled`` の呼び出し時読み、既定 False）では
        no-op —— rerank を一切呼ばない。明示有効化（構築時 ``rerank_enabled=True`` /
        ``NOUS_SEARCH__RERANK_ENABLED=true``）のときのみ、上位 ``_RERANK_CANDIDATES``
        件を rerank する（部分 rerank の順位破壊はクラス定数のコメント参照）。
        reranker 未注入 / ``reranker.enabled=False`` も no-op。
        """
        if not self._resolved_rerank_enabled():
            if query.diagnostics.trace_enabled:
                query.diagnostics.record("rerank", applied=False, reason="disabled")
            return
        if self._reranker is None or not self._reranker.enabled:
            if query.diagnostics.trace_enabled:
                query.diagnostics.record("rerank", applied=False, reason="unavailable")
            return
        if self._reranker.is_loaded:
            before = [r.memory.key for r in deduped[:20]] if query.diagnostics.trace_enabled else []
            head = deduped[: self._RERANK_CANDIDATES]
            pairs = [(r.memory.key, r.score) for r in head]
            contents = {r.memory.key: r.memory.content for r in head if r.memory.content}
            if contents:
                try:
                    reranked = self._reranker.rerank(
                        query.text,
                        pairs,
                        contents,
                        top_k=len(pairs),
                    )
                    rerank_error = getattr(self._reranker, "last_error", None)
                    if rerank_error:
                        query.diagnostics.add_advisory(RERANKER_FAILED, str(rerank_error))
                    score_map = dict(reranked)
                    for r in head:
                        new_score = score_map.get(r.memory.key)
                        if new_score is not None:
                            r.score = new_score
                    deduped.sort(key=lambda x: x.score, reverse=True)
                    if query.diagnostics.trace_enabled:
                        query.diagnostics.record(
                            "rerank",
                            applied=not bool(rerank_error),
                            before=before,
                            after=[r.memory.key for r in deduped[:20]],
                        )
                except Exception as e:
                    logger.warning("Reranker step failed, using pre-rerank scores")
                    query.diagnostics.add_advisory(RERANKER_FAILED, str(e))
                    if query.diagnostics.trace_enabled:
                        query.diagnostics.record("rerank", applied=False, reason="error", error=str(e), before=before)
        else:
            if not self._reranker_unloaded_warned:
                self._reranker_unloaded_warned = True
                logger.warning("Reranker not loaded; skipping rerank step")
            query.diagnostics.add_advisory(RERANKER_FAILED, "reranker not loaded; skipped")
            if query.diagnostics.trace_enabled:
                query.diagnostics.record("rerank", applied=False, reason="not_loaded")

    def _apply_spreading_activation(self, deduped: list[SearchResult], request_id: str | None = None) -> int:
        """Propagate activation through memory links; small capped score boost."""
        if not self._link_repo or not deduped:
            return 0
        seed_keys = [r.memory.key for r in deduped[:5]]
        activations = self._spreading_activation_scores(seed_keys, request_id)
        boosted = 0
        if activations:
            for r in deduped:
                if r.memory.key in activations:
                    # Cap absolute boost to prevent accumulation on hub nodes
                    r.score += min(activations[r.memory.key] * 0.2, 0.1)
                    boosted += 1
            deduped.sort(key=lambda x: x.score, reverse=True)
        return boosted
