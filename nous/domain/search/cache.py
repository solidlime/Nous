"""検索結果のクエリキャッシュ（TTL のみ）。

``engine.py`` から切り出した純粋な移動。``_query_cache`` は**同一オブジェクト**を
``engine`` 側で再輸出する——テストは ``engine._query_cache.clear()`` で触るので、
新しい dict を作ると黙って効かなくなる（S4 #206）。
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nous.domain.search.models import SearchResult

# Query result cache: key -> (monotonic timestamp, results). TTL-only invalidation.
_CACHE_TTL_S = 30.0
_CACHE_MAX = 256

_query_cache: dict[tuple, tuple[float, list[SearchResult]]] = {}
_query_lock = threading.Lock()


def _cache_get(key: tuple) -> list[SearchResult] | None:
    """Return a shallow copy of cached results if fresh, else None."""
    with _query_lock:
        entry = _query_cache.get(key)
        if entry is None:
            return None
        ts, results = entry
        if time.monotonic() - ts > _CACHE_TTL_S:
            _query_cache.pop(key, None)
            return None
    return [r for r in results]


def _cache_put(key: tuple, results: list[SearchResult]) -> None:
    """Store results under key, dropping all entries when at capacity."""
    with _query_lock:
        if len(_query_cache) >= _CACHE_MAX:
            _query_cache.clear()
        _query_cache[key] = (time.monotonic(), list(results))


def invalidate_query_cache() -> None:
    """Drop all cached query results (called on memory writes via event bus)."""
    with _query_lock:
        _query_cache.clear()
