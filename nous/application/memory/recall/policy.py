"""想起結果のフィルタ方針。"""

from __future__ import annotations

# 想起に混ぜると邪魔になる「その瞬間の状態」は domain 側の 1 箇所で判定する。
# 保存側（memory_extractor）と共有しないと、片方だけ直して再発する（#215）。


def _passes_min_score(item, min_score: float | None) -> bool:
    """スコアが閾値以上か。スコアを持たない記憶（None / 欠損）は後方互換のため残す。"""
    if not min_score:
        return True
    score = item.get("score") if isinstance(item, dict) else getattr(item, "score", None)
    return score is None or float(score) >= min_score
