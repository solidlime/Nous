"""宣言的エイリアスの正規化・検証・クエリ展開（純関数）。

サーバーは抽出も推論もしない。クライアントが宣言した canonical/alias だけを
使い、検索クエリに含まれる語から FTS の OR 拡張語を作る。
"""

from __future__ import annotations

import unicodedata
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

MAX_ITEMS = 64  # 1 宣言あたりの alias 数上限
MAX_ALIASES = 32  # 1 canonical あたりの alias 数上限
MAX_TEXT = 256  # canonical / alias 1 語の文字数上限
MAX_EXPANSION_TERMS = 32  # 検索時に追加する extra_terms の上限


def normalize_alias_text(text: str) -> str:
    """NFKC + casefold + 前後/連続空白の圧縮。"""
    normalized = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return " ".join(normalized.split())


def validate_alias_text(text: str, *, field: str = "alias") -> str:
    """正規化して返す。空・MAX_TEXT 超は ValueError。"""
    norm = normalize_alias_text(text)
    if not norm:
        msg = f"{field} must not be empty"
        raise ValueError(msg)
    if len(norm) > MAX_TEXT:
        msg = f"{field} too long (max {MAX_TEXT} chars)"
        raise ValueError(msg)
    return norm


def normalize_declaration(canonical: str, aliases: Iterable[str]) -> tuple[str, list[str]]:
    """canonical と aliases を正規化・検証して返す（重複は除去）。"""
    canon = validate_alias_text(canonical, field="entity")
    alias_list = list(aliases)
    if not alias_list:
        msg = "aliases is required"
        raise ValueError(msg)
    if len(alias_list) > MAX_ITEMS:
        msg = f"too many aliases in one declaration (max {MAX_ITEMS})"
        raise ValueError(msg)
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in alias_list:
        if not isinstance(raw, str):
            msg = "aliases must be strings"
            raise ValueError(msg)
        norm = validate_alias_text(raw, field="alias")
        if norm == canon or norm in seen:
            continue
        seen.add(norm)
        normalized.append(norm)
    if not normalized:
        msg = "no usable aliases"
        raise ValueError(msg)
    return canon, normalized


def expand_alias_terms(
    rows: Iterable[tuple[str, str]],
    query: str,
    *,
    max_terms: int = MAX_EXPANSION_TERMS,
) -> tuple[list[str], list[str]]:
    """(canonical, alias) 行からクエリに効く extra_terms と matched_entities を返す。

    クエリ文字列（正規化後）に canonical または alias が部分一致したら、
    その canonical の canonical+aliases のうちクエリに無い語を OR 用の追加語にする。
    元クエリに含まれる語は追加しない（重複・構文肥大を避ける）。
    """
    norm_query = normalize_alias_text(query)
    if not norm_query:
        return [], []
    grouped: dict[str, set[str]] = {}
    for canonical, alias in rows:
        c = normalize_alias_text(canonical)
        a = normalize_alias_text(alias)
        if not c or not a:
            continue
        grouped.setdefault(c, set()).add(a)
    matched = sorted(
        canonical
        for canonical, aliases in grouped.items()
        if canonical in norm_query or any(alias in norm_query for alias in aliases)
    )
    extras: list[str] = []
    seen: set[str] = set()
    for canonical in matched:
        for term in [canonical, *sorted(grouped[canonical])]:
            if not term or term in norm_query or term in seen:
                continue
            seen.add(term)
            extras.append(term)
            if len(extras) >= max_terms:
                return extras, matched
    return extras, matched
