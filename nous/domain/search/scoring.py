"""順位付けの純関数（語分割・時間重み・最終順位キー・dedup）。

``engine.py`` から切り出した純粋な移動。``final_rank_key`` は公開 API
（``api/http/routers/memory/search.py`` が使う）なので ``engine`` で再輸出する（S4 #206）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from nous.domain.shared.time_utils import compute_decision_time_decay

if TYPE_CHECKING:
    from datetime import datetime

    from nous.domain.search.models import SearchResult

# 判定ゲート**通過後**の時間減衰に持たせる下限。
_DECISION_TIME_FLOOR = 0.5


def _query_terms(text: str, limit: int = 8) -> list[str]:
    """クエリの実質語（2 文字以上、重複除去、最大 limit 件）を返す。

    rank_policy の被覆率項用。日本語は空白区切りが無いので、記号区切りで
    分割できた語だけで評価する（無理な分解はしない）。
    """
    raw: list[str] = []
    buf: list[str] = []
    for ch in text:
        if ch.isalnum():
            buf.append(ch)
        else:
            if buf:
                raw.append("".join(buf))
                buf = []
    if buf:
        raw.append("".join(buf))
    terms: list[str] = []
    for word in raw:
        lowered = word.lower()
        if len(lowered) >= 2 and lowered not in terms:
            terms.append(lowered)
        if len(terms) >= limit:
            break
    return terms


def _effective_time_weight(created_at: datetime | None) -> float:
    """表示と順位付けで同じ実効値を返す（floor の二重管理を避ける）。"""
    return max(_DECISION_TIME_FLOOR, compute_decision_time_decay(created_at))


def final_rank_key(score: float, time_weight: float | None) -> float:
    """engine の最終順位キー（``score * time_weight``）。

    順位式をここ一箇所に置く。呼び手（engine のソート、``/api/search`` の
    project ブースト後の並べ替え）が式を写すと、片方だけ直して無言で乖離する。
    """
    return score * (time_weight or 1.0)


def _dedupe_keep_best(results: list[SearchResult]) -> list[SearchResult]:
    """key で dedup し高スコアを残す（スコア降順）。

    keyword と fts が同一 key を別 SearchResult として持ち得るため、
    生き残り（高スコア側）の ``lexical_score`` は両者の最大値を統合して保持する。
    """
    seen: dict[str, SearchResult] = {}
    for r in results:
        prev = seen.get(r.memory.key)
        if prev is None:
            seen[r.memory.key] = r
            continue
        keep = r if r.score > prev.score else prev
        if prev.lexical_score is not None or r.lexical_score is not None:
            keep.lexical_score = max(prev.lexical_score or 0.0, r.lexical_score or 0.0)
        seen[keep.memory.key] = keep
    return sorted(seen.values(), key=lambda x: x.score, reverse=True)
