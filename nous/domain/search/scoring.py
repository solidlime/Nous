"""順位付けの純関数（語分割・時間重み・最終順位キー・dedup）。

``engine.py`` から切り出した純粋な移動。``final_rank_key`` は公開 API
（``api/http/routers/memory/search.py`` が使う）なので ``engine`` で再輸出する（S4 #206）。
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Any

from nous.domain.shared.time_utils import compute_decision_time_decay

if TYPE_CHECKING:
    from datetime import datetime

    from nous.domain.search.models import SearchResult

# 判定ゲート**通過後**の時間減衰に持たせる下限。
_DECISION_TIME_FLOOR = 0.5


def _is_kanji_char(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff"


def _query_terms(text: str, limit: int = 8) -> list[str]:
    """クエリの実質語（2 文字以上または漢字1文字、重複除去、最大 limit 件）を返す。

    Sudachi が使える環境では ``query_terms_for_fts`` で形態素分割した実質語を返す。
    未導入・空結果時は記号区切りで分割する従来のフォールバックへ落とす。
    """
    try:
        from nous.infrastructure.sqlite import fts_tokenize  # noqa: PLC0415 — lazy Sudachi

        if fts_tokenize._get_tokenizer() is not None:
            sudachi_terms = fts_tokenize.query_terms_for_fts(text)
            skip_aux: frozenset[str] = fts_tokenize._KEEP_AUX_LEMMAS
            if sudachi_terms:
                out: list[str] = []
                for word in sudachi_terms:
                    lowered = word.strip().lower()
                    if not lowered or lowered in out or lowered in skip_aux:
                        continue
                    if len(lowered) >= 2 or (len(lowered) == 1 and _is_kanji_char(lowered)):
                        out.append(lowered)
                    if len(out) >= limit:
                        break
                if out:
                    return out
    except Exception:  # noqa: BLE001 — Sudachi 異常時は記号分割にフォールバック
        pass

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


def compute_strength_signal(recall_count: int, stability: float, age_days: float, *, strength: float = 1.0) -> float:
    """Recall-frequency familiarity decayed by age, stability, and utility strength."""
    utility = max(0.0, min(1.0, float(strength if strength is not None else 1.0)))
    if recall_count > 0:
        safe_stab = max(1.0, float(stability or 1.0))
        retention = 1.0 / (1.0 + max(0.0, float(age_days)) / max(1.0, safe_stab * 14.0))
        familiarity = min(1.0, math.log1p(recall_count) / math.log1p(10))
        pos = familiarity * (0.4 + 0.6 * retention)
    else:
        pos = 0.0
    if utility >= 1.0:
        return round(pos, 6)
    penalty = 1.0 - utility
    return round(pos * utility - 0.5 * penalty, 6)


_KIND_INTENT_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "procedural",
        (
            "手順",
            "やり方",
            "方法",
            "どうやって",
            "コマンド",
            "設定方法",
            "ルール",
            "ガイド",
            "how to",
            "steps",
            "workflow",
            "command",
        ),
    ),
    (
        "episodic",
        (
            "昨日",
            "さっき",
            "この前",
            "あの時",
            "いつ",
            "思い出",
            "話した",
            "言った",
            "やった",
            "出来事",
            "yesterday",
            "last time",
            "remember when",
        ),
    ),
    ("prospective", ("予定", "これから", "明日", "タスク", "やること", "約束", "todo", "plan", "next")),
    (
        "semantic",
        ("とは", "って何", "仕様", "設計", "定義", "好み", "好き", "プロフィール", "what is", "spec", "architecture"),
    ),
)


def infer_query_kind_intent(query_text: str) -> str | None:
    """Infer the memory kind an utterance is asking about, or None."""
    lowered = (query_text or "").strip().lower()
    for kind, cues in _KIND_INTENT_PATTERNS:
        if any(cue in lowered for cue in cues):
            return kind
    return None


def _char_bigrams(text: str) -> set[str]:
    stripped = re.sub(r"\s+", "", text or "")
    return {stripped[i : i + 2] for i in range(len(stripped) - 1)}


def _cosine(a: Any, b: Any) -> float:
    try:
        dot = 0.0
        na = 0.0
        nb = 0.0
        for x, y in zip(a, b, strict=False):
            fx = float(x)
            fy = float(y)
            dot += fx * fy
            na += fx * fx
            nb += fy * fy
        if na <= 0.0 or nb <= 0.0:
            return 0.0
        return max(0.0, min(1.0, dot / math.sqrt(na * nb)))
    except Exception:
        return 0.0


def mmr_select(
    results: list[SearchResult],
    vectors: dict[str, Any],
    *,
    top_k: int,
    lambda_param: float = 0.75,
) -> list[SearchResult]:
    """Greedy Maximal Marginal Relevance reorder; preserves full tail."""
    if len(results) <= 1 or top_k <= 1 or lambda_param >= 1.0:
        return list(results)
    scores = [float(r.score) for r in results]
    lo, hi = min(scores), max(scores)
    norm = [1.0] * len(results) if hi == lo else [(s - lo) / (hi - lo) for s in scores]

    bigram_cache = [_char_bigrams(r.memory.content) for r in results]

    def sim(i: int, j: int) -> float:
        va = vectors.get(results[i].memory.key)
        vb = vectors.get(results[j].memory.key)
        if va is not None and vb is not None:
            return _cosine(va, vb)
        a, b = bigram_cache[i], bigram_cache[j]
        union = a | b
        return len(a & b) / len(union) if union else 0.0

    selected = [0]
    remaining = list(range(1, len(results)))
    limit = min(top_k, len(results))
    while len(selected) < limit and remaining:
        best_idx = remaining[0]
        best_score = float("-inf")
        for i in remaining:
            max_sim = max(sim(i, j) for j in selected)
            score = lambda_param * norm[i] - (1.0 - lambda_param) * max_sim
            if score > best_score:
                best_score = score
                best_idx = i
        selected.append(best_idx)
        remaining.remove(best_idx)
    selected_set = set(selected)
    tail = [results[i] for i in range(len(results)) if i not in selected_set]
    return [results[i] for i in selected] + tail
