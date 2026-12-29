"""宣言的エイリアス（entity_alias）の SQLite リポジトリ mixin（#394）。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nous.domain.search.aliases import (
    MAX_ALIASES,
    MAX_EXPANSION_TERMS,
    expand_alias_terms,
    normalize_alias_text,
    normalize_declaration,
)
from nous.domain.shared.errors import RepositoryError
from nous.domain.shared.result import Failure, Result, Success
from nous.domain.shared.time_utils import format_iso, get_now

if TYPE_CHECKING:
    pass


class AliasMixin:
    """宣言的エイリアスの CRUD と検索時展開。"""

    _db: Any
    _conn: Any

    def declare_aliases(self, persona: str, canonical: str, aliases: list[str]) -> Result[dict, RepositoryError]:
        try:
            canon, normalized = normalize_declaration(canonical, aliases)
        except ValueError as exc:
            return Failure(RepositoryError(str(exc)))
        if not persona:
            return Failure(RepositoryError("persona is required"))
        try:
            rows = self._db.execute(
                "SELECT alias FROM entity_alias WHERE persona = ? AND canonical = ?",
                (persona, canon),
            ).fetchall()
            existing = {row["alias"] for row in rows}
            merged = existing | set(normalized)
            if len(merged) > MAX_ALIASES:
                return Failure(
                    RepositoryError(f"too many aliases for '{canon}' (max {MAX_ALIASES})")
                )
            now = format_iso(get_now())
            for alias in normalized:
                self._db.execute(
                    "INSERT OR IGNORE INTO entity_alias (persona, canonical, alias, created_at) VALUES (?, ?, ?, ?)",
                    (persona, canon, alias, now),
                )
            self._invalidate_search_cache()
            return Success(
                {
                    "persona": persona,
                    "canonical": canon,
                    "aliases": sorted(merged),
                    "declared": len(normalized),
                }
            )
        except Exception as exc:  # noqa: BLE001
            return Failure(RepositoryError(str(exc)))

    def list_aliases(self, persona: str, canonical: str | None = None) -> Result[list[dict], RepositoryError]:
        if not persona:
            return Failure(RepositoryError("persona is required"))
        try:
            if canonical is not None:
                canon = normalize_alias_text(canonical)
                rows = self._db.execute(
                    "SELECT canonical, alias FROM entity_alias WHERE persona = ? AND canonical = ? "
                    "ORDER BY canonical, alias",
                    (persona, canon),
                ).fetchall()
            else:
                rows = self._db.execute(
                    "SELECT canonical, alias FROM entity_alias WHERE persona = ? ORDER BY canonical, alias",
                    (persona,),
                ).fetchall()
            grouped: dict[str, list[str]] = {}
            for row in rows:
                grouped.setdefault(row["canonical"], []).append(row["alias"])
            return Success(
                [{"canonical": c, "aliases": sorted(set(grouped[c]))} for c in sorted(grouped)]
            )
        except Exception as exc:  # noqa: BLE001
            return Failure(RepositoryError(str(exc)))

    def delete_alias(
        self, persona: str, canonical: str, alias: str | None = None
    ) -> Result[int, RepositoryError]:
        if not persona:
            return Failure(RepositoryError("persona is required"))
        canon = normalize_alias_text(canonical)
        if not canon:
            return Failure(RepositoryError("entity is required"))
        try:
            if alias is not None:
                norm_alias = normalize_alias_text(alias)
                if not norm_alias:
                    return Failure(RepositoryError("alias must not be empty"))
                cursor = self._db.execute(
                    "DELETE FROM entity_alias WHERE persona = ? AND canonical = ? AND alias = ?",
                    (persona, canon, norm_alias),
                )
            else:
                cursor = self._db.execute(
                    "DELETE FROM entity_alias WHERE persona = ? AND canonical = ?",
                    (persona, canon),
                )
            self._invalidate_search_cache()
            return Success(cursor.rowcount or 0)
        except Exception as exc:  # noqa: BLE001
            return Failure(RepositoryError(str(exc)))

    @staticmethod
    def _invalidate_search_cache() -> None:
        try:
            from nous.domain.search.engine import invalidate_query_cache

            invalidate_query_cache()
        except Exception:  # noqa: BLE001
            pass

    def expand_query_aliases(
        self, query: str, max_terms: int = MAX_EXPANSION_TERMS
    ) -> tuple[list[str], list[str]]:
        """検索クエリに効く alias 展開を 1 回の SELECT で返す（失敗時は空）。"""
        persona = getattr(self._conn, "persona", "") or ""
        if not persona or not query:
            return [], []
        try:
            rows = self._db.execute(
                "SELECT canonical, alias FROM entity_alias WHERE persona = ?",
                (persona,),
            ).fetchall()
            return expand_alias_terms(
                [(row["canonical"], row["alias"]) for row in rows],
                query,
                max_terms=max_terms,
            )
        except Exception:  # noqa: BLE001 — alias lookup failure must not break search
            return [], []


__all__ = ["AliasMixin"]
