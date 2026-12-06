from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from nous.domain.search.engine import SearchQuery, SearchResult


@runtime_checkable
class ResultRanker(Protocol):
    """Protocol for result ranking strategies."""

    def rank(self, results: list[SearchResult], query: SearchQuery) -> list[SearchResult]: ...


def _max_opt(a: float | None, b: float | None) -> float | None:
    """None を無視した max（根拠が片側にしか無い場合に None を伝播させない）。"""
    if a is None:
        return b
    if b is None:
        return a
    return max(a, b)


class RRFRanker:
    """Reciprocal Rank Fusion ranker.

    ``SearchQuery.vector_weight`` applies to ``source="semantic"``.
    ``SearchQuery.keyword_weight`` applies to ``source="keyword"`` and ``source="fts"``.
    """

    def __init__(self, k: int = 60) -> None:
        self.k = k

    @staticmethod
    def _source_weight(source: str, query: SearchQuery) -> float:
        """Return RRF weight for a given source name."""
        if source == "semantic":
            return query.vector_weight if hasattr(query, "vector_weight") else 1.0
        # "keyword" or "fts" → keyword_weight
        return query.keyword_weight if hasattr(query, "keyword_weight") else 1.0

    def rank(self, results: list[SearchResult], query: SearchQuery) -> list[SearchResult]:
        """Rank results using weighted RRF formula: score = sum(weight / (k + rank_i))."""
        if not results:
            return []

        # Group by memory key, accumulating RRF scores
        scores: dict[str, float] = {}
        result_map: dict[str, SearchResult] = {}
        # #256: 根拠（hop 1 の実測値）は勝者以外のソースに載っていることがある。
        # 併合は key ごとの max を取り、勝者に載せ替える。
        admission: dict[str, tuple[float | None, float | None]] = {}
        # 計測値（cosine / lexical）も同じく group 内 max で勝者に載せる。engine は
        # RRF の後に rank_policy で admission を書くので、admission の max だけでは
        # 勝者の cosine / lexical が None のまま落ちる（実測: 2 hop 結合テスト）。
        measured: dict[str, tuple[float | None, float | None]] = {}

        # Sort each source group by original score to get ranks
        by_source: dict[str, list[SearchResult]] = {}
        for r in results:
            by_source.setdefault(r.source, []).append(r)

        for source, group in by_source.items():
            weight = self._source_weight(source, query)
            group.sort(key=lambda x: x.score, reverse=True)
            for rank, r in enumerate(group):
                key = r.memory.key
                rrf_score = weight / (self.k + rank + 1)
                scores[key] = scores.get(key, 0.0) + rrf_score
                if key not in result_map or r.score > result_map[key].score:
                    result_map[key] = r
                prev_cosine, prev_lexical = admission.get(key, (None, None))
                admission[key] = (
                    _max_opt(prev_cosine, r.admission_cosine),
                    _max_opt(prev_lexical, r.admission_lexical),
                )
                prev_cos, prev_lex = measured.get(key, (None, None))
                measured[key] = (_max_opt(prev_cos, r.cosine), _max_opt(prev_lex, r.lexical_score))

        # Apply importance and recency as a RELATIVE (multiplicative) tiebreak.
        # RRF relevance dominates; the multiplier starts at 1.0 and only *scales*
        # each candidate's own RRF score in 1.0..(1.0+weight). Candidates with
        # near-equal relevance (small RRF gap) are thus reordered by recency/
        # importance, while a clearly more relevant candidate keeps its lead
        # (absolute add of ~0.016-scale RRF scores used to let recency dominate;
        # see ja_or_005 “VRM 照明” gold regression).
        merged: list[SearchResult] = []
        for key, rrf_score in scores.items():
            original = result_map[key]
            multiplier = 1.0

            if query.importance_weight > 0:
                multiplier += query.importance_weight * original.memory.importance

            if query.recency_weight > 0 and original.memory.created_at:
                now = datetime.now(UTC)
                created = original.memory.created_at
                if created.tzinfo is None:
                    created = created.replace(tzinfo=UTC)
                age_days = (now - created).total_seconds() / 86400
                recency_bonus = 1.0 / (1.0 + age_days)
                multiplier += query.recency_weight * recency_bonus

            adjusted_score = rrf_score * multiplier
            # F1 fix: 勝者候補の付加フィールド（cosine / lexical_score /
            # similarity_flag）を引き継ぐ。これを落とすと rank_policy 段の
            # relevance（semantic cosine の re-encode 省略）と lexical（語一致）
            # 項が構造的に 0 になり、engine 側 composite がデッドコード化する
            # （oracle BLOCK F1）。
            merged.append(
                SearchResult(
                    memory=original.memory,
                    score=adjusted_score,
                    source="hybrid",
                    similarity_flag=original.similarity_flag,
                    cosine=measured[key][0],
                    lexical_score=measured[key][1],
                    admission_cosine=admission.get(key, (None, None))[0],
                    admission_lexical=admission.get(key, (None, None))[1],
                )
            )

        merged.sort(key=lambda x: x.score, reverse=True)
        return merged


class ChainedRanker:
    """Applies multiple rankers in sequence."""

    def __init__(self, *rankers: ResultRanker) -> None:
        self._rankers = rankers

    def rank(self, results: list[SearchResult], query: SearchQuery) -> list[SearchResult]:
        for ranker in self._rankers:
            results = ranker.rank(results, query)
        return results


class TopicAffinityRanker:
    """Boosts results whose memory type tag matches the inferred query topic.

    Uses ``type_classifier.classify()`` to detect the query type (decision /
    preference / milestone / problem / emotional) and adds a small bonus to
    memories already tagged with that type.  The bonus is intentionally small
    so it nudges ordering without overpowering RRF or importance signals.
    """

    def __init__(self, bonus: float = 0.025, min_confidence: float = 0.2) -> None:
        self._bonus = bonus
        self._min_confidence = min_confidence

    def rank(self, results: list[SearchResult], query: SearchQuery) -> list[SearchResult]:
        from nous.domain.memory.type_classifier import classify  # lazy import

        query_type = classify(query.text, min_confidence=self._min_confidence)
        if query_type is None:
            return results

        adjusted: list[SearchResult] = []
        for r in results:
            bonus = self._bonus if query_type in (r.memory.tags or []) else 0.0
            adjusted.append(
                SearchResult(
                    memory=r.memory,
                    score=r.score + bonus,
                    source=r.source,
                    similarity_flag=r.similarity_flag,
                    cosine=r.cosine,
                    lexical_score=r.lexical_score,
                    # 採否の根拠（#256）。作り直しで落とすと admission が None に戻り、
                    # 注入側がこの行を棄却する。
                    admission_cosine=r.admission_cosine,
                    admission_lexical=r.admission_lexical,
                )
            )
        adjusted.sort(key=lambda x: x.score, reverse=True)
        return adjusted


class EmotionRecallBiasRanker:
    """Bower 1981: current mood boosts same-valence memories.

    Stores the current persona state (or emotion intensity proxy) and
    applies a small score boost to memories whose stored valence matches
    the current mood valence.

    The ranker is passive when no persona_state has been set — it simply
    passes results through unchanged.
    """

    def __init__(self, valence_bonus: float = 0.2) -> None:
        self._persona_state: Any = None
        self._valence_bonus = valence_bonus

    @property
    def persona_state(self) -> Any:
        return self._persona_state

    @persona_state.setter
    def persona_state(self, state: Any) -> None:
        self._persona_state = state

    def rank(self, results: list[SearchResult], query: SearchQuery) -> list[SearchResult]:
        """Boost scores for memories whose valence matches the current mood."""
        if self._persona_state is None:
            return results

        mood_valence = getattr(self._persona_state, "valence", 0.0)
        if mood_valence == 0.0:
            return results

        adjusted: list[SearchResult] = []
        for r in results:
            memory_valence = getattr(r.memory, "valence", 0.0)
            # Normalize match: 1.0 when identical, 0.0 when opposite
            valence_match = 1.0 - abs(memory_valence - mood_valence) / 2.0
            boost = 1.0 + self._valence_bonus * valence_match
            adjusted.append(
                SearchResult(
                    memory=r.memory,
                    score=r.score * boost,
                    source=r.source,
                    similarity_flag=r.similarity_flag,
                    cosine=r.cosine,
                    lexical_score=r.lexical_score,
                    # 採否の根拠（#256）。作り直しで落とすと admission が None に戻り、
                    # 注入側がこの行を棄却する。
                    admission_cosine=r.admission_cosine,
                    admission_lexical=r.admission_lexical,
                )
            )
        adjusted.sort(key=lambda x: x.score, reverse=True)
        return adjusted
