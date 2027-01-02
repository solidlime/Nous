"""検索結果の後段フィルタ（``SearchEngine`` の mixin）。

``engine.py`` から切り出した純粋な移動。**mixin** にしたのは ``self`` をそのまま
使うため——メソッドを関数へ出して状態を引数で回すと、それ自体が挙動差分になる
（S4 #206 の完了条件「差分 0」に反する）。``SearchEngine`` がこの mixin を継承する。

``SearchEngine._filter_by_*`` を直接呼ぶテストがあるので、名前は engine 側でも
そのまま解決する（MRO 経由）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from nous.domain.search.models import SearchResult  # 実行時に構築する（型注釈だけではない）
from nous.domain.value_objects import normalize_emotion

if TYPE_CHECKING:
    from datetime import datetime

    from nous.domain.memory.entities import Memory


class FilterMixin:
    """post-filter 群と ``_to_search_results``。"""

    @staticmethod
    def _filter_by_lifecycle(results: list[SearchResult], lifecycle_status: str) -> list[SearchResult]:
        """lifecycle の完全一致で絞る（既定の検索は ``active`` のみ）。

        archived は decay の忘却や wiki 編纂による吸収で「意図的に沈めた」状態なので、
        既定（``SearchQuery.lifecycle_status="active"``）からは落とす。内部 API から
        明示的に ``archived`` を渡せば従来どおり引ける（MCP / REST には導線が無い）。
        ``"tombstoned"`` は ``_filter_out_tombstoned`` が先に全滅させるため到達しない。
        """
        return [r for r in results if getattr(r.memory, "lifecycle_status", "active") == lifecycle_status]

    @staticmethod
    def _filter_out_tombstoned(results: list[SearchResult]) -> list[SearchResult]:
        """Drop logically deleted memories (tombstone is user-delete only, never recalled)."""
        return [r for r in results if getattr(r.memory, "lifecycle_status", "active") != "tombstoned"]

    @staticmethod
    def _filter_by_min_importance(
        results: list[SearchResult],
        min_importance: float | None,
    ) -> list[SearchResult]:
        """重要度の下限で絞る（未指定なら素通し）。"""
        if min_importance is None:
            return results
        return [r for r in results if r.memory.importance >= min_importance]

    @staticmethod
    def _filter_by_emotion(
        results: list[SearchResult],
        emotion: str | None,
    ) -> list[SearchResult]:
        """Post-filter results by emotion using normalized comparison."""
        if emotion is None:
            return results
        target = normalize_emotion(emotion)
        return [r for r in results if normalize_emotion(r.memory.emotion) == target]

    @staticmethod
    def _filter_by_kind(
        results: list[SearchResult],
        kind: str | None,
    ) -> list[SearchResult]:
        """Post-filter results by memory kind."""
        if kind is None:
            return results
        from nous.domain.memory.entities import VALID_KINDS

        if kind not in VALID_KINDS:
            return []
        return [r for r in results if r.memory.kind == kind]

    @staticmethod
    def _filter_by_tags(
        results: list[SearchResult],
        tags: list[str] | None,
    ) -> list[SearchResult]:
        """Post-filter results to only keep memories containing ALL specified tags."""
        if not tags:
            return results
        required = set(tags)
        return [r for r in results if required.issubset(set(r.memory.tags))]

    @staticmethod
    def _filter_by_valid_at(
        results: list[SearchResult],
        valid_at: datetime,
    ) -> list[SearchResult]:
        """Post-filter results to only include memories valid at the given timestamp.

        A memory is valid at ``valid_at`` if:
        - ``valid_from`` is None OR ``valid_from <= valid_at``
        - ``valid_until`` is None OR ``valid_until > valid_at``

        Non-datetime values (e.g. test doubles) are treated as unconstrained.
        """
        from datetime import UTC, datetime

        from nous.domain.shared.time_utils import ensure_aware

        target = ensure_aware(valid_at).astimezone(UTC)

        def _includes(r: SearchResult) -> bool:
            valid_from = r.memory.valid_from
            valid_until = r.memory.valid_until
            if valid_from is not None and not isinstance(valid_from, datetime):
                valid_from = None
            if valid_until is not None and not isinstance(valid_until, datetime):
                valid_until = None
            if valid_from is not None:
                valid_from = ensure_aware(valid_from).astimezone(UTC)
            if valid_until is not None:
                valid_until = ensure_aware(valid_until).astimezone(UTC)
            return (valid_from is None or valid_from <= target) and (valid_until is None or valid_until > target)

        return [r for r in results if _includes(r)]

    @staticmethod
    def _to_search_results(
        pairs: list[tuple[Memory, float]],
        source: str,
    ) -> list[SearchResult]:
        """Convert (Memory, score) tuples from strategies into SearchResult objects.

        ``semantic`` の score は qdrant の cosine（Distance.COSINE）なので、
        ``cosine`` に carry して rank_policy 段の再 encode を省略する。
        """
        return [
            SearchResult(
                memory=m,
                score=s,
                source=source,
                cosine=s if source == "semantic" else None,
                lexical_score=s if source in ("keyword", "fts") else None,
            )
            for m, s in pairs
        ]
