from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from nous.domain.search.engine import SearchQuery, SearchResult
from nous.domain.value_objects import emotion_to_va, normalize_emotion


@runtime_checkable
class ResultRanker(Protocol):
    """Protocol for result ranking strategies."""

    def rank(self, results: list[SearchResult], query: SearchQuery) -> list[SearchResult]: ...


class RRFRanker:
    """Reciprocal Rank Fusion ranker.

    ``SearchQuery.vector_weight`` applies to ``source="semantic"``.
    ``SearchQuery.keyword_weight`` applies to ``source="keyword"`` and ``source="fts"``.

    ``source`` はマージ後の1件に必ず1値しか入らない。ここでは「実際に寄与した経路」を
    正直に返す（語彙が 0 件なら ``semantic``）——マージしたからという理由で常に
    ``hybrid`` と呼ぶと、注入側が「語彙一致あり」を前提にした判定を作れない（#258）。
    """

    _LEXICAL_SOURCES = frozenset({"keyword", "fts"})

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
        channels: dict[str, set[str]] = {}

        # Sort each source group by original score to get ranks
        by_source: dict[str, list[SearchResult]] = {}
        for r in results:
            by_source.setdefault(r.source, []).append(r)

        for source, group in by_source.items():
            weight = self._source_weight(source, query)
            group.sort(key=lambda x: x.score, reverse=True)
            for rank, r in enumerate(group):
                key = r.memory.key
                channels.setdefault(key, set()).add(source)
                rrf_score = weight / (self.k + rank + 1)
                scores[key] = scores.get(key, 0.0) + rrf_score
                if key not in result_map or r.score > result_map[key].score:
                    result_map[key] = r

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

            if query.recency_weight > 0 and isinstance(original.memory.created_at, datetime):
                now = datetime.now(UTC)
                from nous.domain.shared.time_utils import ensure_aware

                created = ensure_aware(original.memory.created_at)
                age_days = max(0.0, (now - created).total_seconds() / 86400)
                recency_bonus = 1.0 / (1.0 + age_days)
                multiplier += query.recency_weight * recency_bonus

            adjusted_score = rrf_score * multiplier
            # F1 fix: 勝者候補の付加フィールド（cosine / lexical_score /
            # similarity_flag）を引き継ぐ。これを落とすと rank_policy 段の
            # relevance（semantic cosine の re-encode 省略）と lexical（語一致）
            # 項が構造的に 0 になり、engine 側 composite がデッドコード化する
            # （oracle BLOCK F1）。
            # 寄与した経路をそのまま名乗る（語彙が当たっていない行を hybrid と呼ばない）。
            hit = channels.get(key, set())
            lexical = bool(hit & self._LEXICAL_SOURCES)
            source = "hybrid" if lexical and hit - self._LEXICAL_SOURCES else ",".join(sorted(hit)) or "semantic"
            merged.append(
                SearchResult(
                    memory=original.memory,
                    score=adjusted_score,
                    source=source,
                    similarity_flag=original.similarity_flag,
                    cosine=original.cosine,
                    lexical_score=original.lexical_score,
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
        using_query_mood = False
        mood_valence = 0.0
        mood_scale = 0.0
        query_emotion = getattr(query, "mood_emotion", None)
        if isinstance(query_emotion, str) and query_emotion:
            mood_valence, _ = emotion_to_va(normalize_emotion(query_emotion))
            mood_scale = max(0.0, min(1.0, float(getattr(query, "mood_intensity", 0.0) or 0.0)))
            using_query_mood = True
        elif self._persona_state is not None:
            raw_val = getattr(self._persona_state, "valence", None)
            if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool) and raw_val != 0.0:
                mood_valence = float(raw_val)
                mood_scale = 1.0
            else:
                st_emotion = getattr(self._persona_state, "emotion", None)
                if isinstance(st_emotion, str) and st_emotion:
                    mood_valence, _ = emotion_to_va(normalize_emotion(st_emotion))
                    st_intensity = getattr(self._persona_state, "emotion_intensity", 0.0)
                    mood_scale = max(0.0, min(1.0, float(st_intensity or 0.0)))
                else:
                    return results
        else:
            return results

        if mood_valence == 0.0 or mood_scale <= 0.0:
            return results

        adjusted: list[SearchResult] = []
        for r in results:
            raw_memory_valence = getattr(r.memory, "valence", None)
            if (
                isinstance(raw_memory_valence, (int, float))
                and not isinstance(raw_memory_valence, bool)
                and raw_memory_valence != 0.0
            ):
                memory_valence = float(raw_memory_valence)
            else:
                m_emotion = getattr(r.memory, "emotion", None)
                if isinstance(m_emotion, str) and m_emotion and normalize_emotion(m_emotion) != "neutral":
                    memory_valence = emotion_to_va(normalize_emotion(m_emotion))[0]
                else:
                    memory_valence = 0.0
            if using_query_mood and memory_valence == 0.0:
                boost = 1.0
            else:
                # Normalize match: 1.0 when identical, 0.0 when opposite
                valence_match = 1.0 - abs(memory_valence - mood_valence) / 2.0
                boost = 1.0 + self._valence_bonus * mood_scale * valence_match
            adjusted.append(
                SearchResult(
                    memory=r.memory,
                    score=r.score * boost,
                    source=r.source,
                    similarity_flag=r.similarity_flag,
                    cosine=r.cosine,
                    graph_boost=r.graph_boost,
                    lexical_score=r.lexical_score,
                    jev=r.jev,
                    time_weight=r.time_weight,
                )
            )
        adjusted.sort(key=lambda x: x.score, reverse=True)
        return adjusted
