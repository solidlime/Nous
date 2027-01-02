from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nous.domain.shared.result import Result, Success
from nous.domain.shared.time_utils import ensure_aware, format_iso
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.sqlite import fts_tokenize

if TYPE_CHECKING:
    from datetime import datetime

    from nous.domain.memory.entities import Memory
    from nous.domain.shared.errors import RepositoryError

logger = get_logger(__name__)


def _quote_fts_term(term: str) -> str:
    """Quote one FTS5 term; doubling embedded quotes keeps operators inert."""
    return f'"{term.replace(chr(34), chr(34) * 2)}"'


class MemorySearchMixin:
    """Mixin providing FTS and keyword search for SQLiteMemoryRepository."""

    # 合成先 (SQLiteRepository / MemoryCrudMixin) が提供する属性・メソッドの宣言。
    _db: Any

    if TYPE_CHECKING:

        def _row_to_memory(self, row: Any) -> Memory: ...

    def search_fts(
        self,
        query: str,
        top_k: int = 10,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        valid_at: datetime | None = None,
        tags: list[str] | None = None,
        match_mode: str = "and",
        extra_terms: list[str] | None = None,
    ) -> Result[list[tuple[Memory, float]], RepositoryError]:
        """FTS5 full-text search using BM25 ranking.

        ``match_mode`` selects how the query terms are joined: ``"and"``
        (default, all terms required) or ``"or"`` (any term).

        Returns [(Memory, normalized_bm25_score), ...] sorted by relevance.
        Score normalized to 0-1 range via ``|bm25| / (1 + |bm25|)`` —
        monotonically increasing with relevance, so that a plain
        score-descending sort (e.g. RRFRanker) keeps the BM25 order.

        When ``valid_at`` is specified, only memories whose validity window
        covers that timestamp are returned (bi-temporal filtering).
        """
        fts_query = self._sanitize_fts_query(query, match_mode, extra_terms)
        if not fts_query:
            return Success([])

        conditions: list[str] = ["memories_fts MATCH ?"]
        params: list = [fts_query]

        # Exclude tombstoned
        conditions.append("m.lifecycle_status != 'tombstoned'")

        # Date range filter
        if date_from is not None or date_to is not None:
            if date_from is not None and date_to is not None:
                conditions.append("m.created_at BETWEEN ? AND ?")
                params.extend([format_iso(ensure_aware(date_from)), format_iso(ensure_aware(date_to))])
            elif date_from is not None:
                conditions.append("m.created_at >= ?")
                params.append(format_iso(ensure_aware(date_from)))
            elif date_to is not None:
                conditions.append("m.created_at <= ?")
                params.append(format_iso(ensure_aware(date_to)))

        # Temporal validity filter
        if valid_at is not None:
            iso = format_iso(ensure_aware(valid_at))
            conditions.append("(m.valid_from IS NULL OR m.valid_from <= ?)")
            params.append(iso)
            conditions.append("(m.valid_until IS NULL OR m.valid_until > ?)")
            params.append(iso)

        # Tag filter: memories.tags is stored as JSON array string (e.g. '["a", "b"]')
        if tags:
            for t in tags:
                conditions.append("m.tags LIKE ?")
                params.append(f'%"{t}"%')

        where_clause = " AND ".join(conditions)
        rows = self._db.execute(
            f"""
            SELECT m.*, rank
            FROM memories_fts
            JOIN memories m ON m.key = memories_fts.memories_key
            WHERE {where_clause}
            ORDER BY rank
            LIMIT ?
            """,  # noqa: S608  # nosec B608 — variables are placeholder-protected, safe against SQL injection
            [*params, top_k],
        ).fetchall()

        scored: list[tuple[Memory, float]] = []
        for row in rows:
            memory = self._row_to_memory(row)
            bm25 = row["rank"]
            # BM25: more relevant = larger |bm25| (FTS5 rank is negative).
            # Normalize to 0-1 without inverting the relevance order:
            # |bm25| / (1 + |bm25|)
            score = abs(bm25) / (1.0 + abs(bm25))
            scored.append((memory, score))
        return Success(scored)

    @staticmethod
    def content_terms(query: str) -> list[str]:
        """Content-bearing query terms (particles/symbols dropped, #260).

        Mirrors ``_sanitize_fts_query`` so the engine's OR-fallback gate counts
        the same terms the MATCH will actually use.
        """
        return fts_tokenize.query_terms_for_fts(query) or [t for t in query.split() if t]

    @staticmethod
    def _sanitize_fts_query(query: str, match_mode: str = "and", extra_terms: list[str] | None = None) -> str:
        """Convert a plain-text query to safe FTS5 MATCH syntax (AND/OR join).

        Each whitespace term is first segmented into Sudachi morphemes so that
        CJK-concatenated queries (e.g. ``量子テレポーテーション実験``) match the
        morpheme-segmented index (see ``fts_tokenize``). Falls back to the raw
        term when tokenization is unavailable. Terms are quoted and joined with
        ``match_mode == "or"`` → ``OR``, otherwise ``AND`` — quoting also
        protects against FTS5 special characters (``OR``, ``NOT``, ``*``,
        ``(...)``), so a raw ``'OR'`` term can never be injected as an operator.

        ``extra_terms`` (#394) は OR 側にだけ足す（AND 条件に混ぜない）。
        元クエリの一致は消さず、recall を広げる追加分として ``(base) OR (extra)``
        の形にする。
        """
        terms = query.strip().split()
        escaped: list[str] = []
        # 助詞・記号を落としてから AND/OR を組む（#260）。全部落ちたら生の語で組む。
        for term in terms:
            for t in fts_tokenize.query_terms_for_fts(term):
                escaped.append(_quote_fts_term(t))
        if not escaped:
            escaped = [_quote_fts_term(term) for term in terms]
        base = (" OR " if match_mode == "or" else " AND ").join(escaped)
        extra_quoted: list[str] = []
        seen: set[str] = set()
        for term in extra_terms or []:
            toks = fts_tokenize.query_terms_for_fts(term) or [term]
            for tok in toks:
                if not tok or tok in seen:
                    continue
                seen.add(tok)
                extra_quoted.append(_quote_fts_term(tok))
        if not extra_quoted:
            return base
        extra = " OR ".join(extra_quoted)
        if not base:
            return extra
        return f"({base}) OR ({extra})" if match_mode == "and" else f"{base} OR {extra}"

    def search_keyword(
        self,
        query: str,
        limit: int = 10,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        valid_at: datetime | None = None,
        tags: list[str] | None = None,
        extra_terms: list[str] | None = None,
    ) -> Result[list[tuple[Memory, float]], RepositoryError]:
        """Search memories by keyword with relevance scoring.

        Multi-word queries use AND logic: all terms must appear in the content.
        Optionally filter by date range (created_at BETWEEN date_from AND date_to).
        When ``valid_at`` is specified, only memories whose validity window
        covers that timestamp are returned (bi-temporal filtering).
        """
        terms = [t for t in query.split() if t]
        if not terms:
            return Success([])
        # Each term must match independently (AND logic). extra_terms (#394) は
        # OR 側に足し、元クエリの一致を消さずに recall を広げるだけにする。
        base_conditions: list[str] = ["content LIKE ?" for _ in terms]  # noqa: UP028
        params: list[str] = list(f"%{t}%" for t in terms)
        if extra_terms:
            extra_conditions = []
            for t in extra_terms:
                if t and t not in terms:
                    extra_conditions.append("content LIKE ?")
                    params.append(f"%{t}%")
            query_condition = (
                "((" + " AND ".join(base_conditions) + ") OR (" + " OR ".join(extra_conditions) + "))"
                if extra_conditions
                else " AND ".join(base_conditions)
            )
        else:
            query_condition = " AND ".join(base_conditions)
        conditions: list[str] = [query_condition]

        # Exclude tombstoned memories
        conditions.append("lifecycle_status != 'tombstoned'")

        # Date range filter
        if date_from is not None or date_to is not None:
            if date_from is not None and date_to is not None:
                conditions.append("created_at BETWEEN ? AND ?")
                params.extend([format_iso(ensure_aware(date_from)), format_iso(ensure_aware(date_to))])
            elif date_from is not None:
                conditions.append("created_at >= ?")
                params.append(format_iso(ensure_aware(date_from)))
            elif date_to is not None:
                conditions.append("created_at <= ?")
                params.append(format_iso(ensure_aware(date_to)))

        # Temporal validity filter
        if valid_at is not None:
            iso = format_iso(ensure_aware(valid_at))
            conditions.append("(valid_from IS NULL OR valid_from <= ?)")
            params.append(iso)
            conditions.append("(valid_until IS NULL OR valid_until > ?)")
            params.append(iso)

        # Tag filter: memories.tags is stored as JSON array string (e.g. '["a", "b"]')
        if tags:
            for t in tags:
                conditions.append("tags LIKE ?")
                params.append(f'%"{t}"%')

        # 条件は固定文字列のみで組み立て、値は全て ? で束縛する。
        where_clause = " AND ".join(conditions)
        pool_limit = max(limit * 4, 40)
        # pi-lens-ignore: python-sql-injection -- 動くのは WHERE 句の定数断片だけで、値は tuple(params) で束縛済み
        rows = self._db.execute(
            f"SELECT * FROM memories WHERE {where_clause} ORDER BY updated_at DESC LIMIT ?",  # noqa: S608  # nosec B608
            (*params, pool_limit),
        ).fetchall()
        score_query = " ".join([query, *(extra_terms or [])]) if extra_terms else query
        scored: list[tuple[Memory, float]] = []
        for row in rows:
            score = self._simple_relevance_score(row["content"], score_query)
            scored.append((self._row_to_memory(row), score))
        scored.sort(key=lambda x: x[1], reverse=True)
        return Success(scored[:limit])

    @staticmethod
    def _simple_relevance_score(content: str, query: str) -> float:
        """Simple relevance: count query term occurrences."""
        query_lower = query.lower()
        content_lower = content.lower()
        terms = query_lower.split()
        if not terms:
            return 0.0
        matches = sum(1 for t in terms if t in content_lower)
        return matches / len(terms)
