"""memory_min_score（低スコア記憶の切り捨て）の unit test。"""

from __future__ import annotations

from nous.application.memory.recall.policy import _passes_min_score
from nous.domain.config.chat_config import ChatConfig
from nous.domain.memory.entities import Memory
from nous.domain.shared.time_utils import get_now


def _mem(key: str) -> Memory:
    now = get_now()
    return Memory(key=key, content=f"content-{key}", created_at=now, updated_at=now, importance=0.9)


def test_default_is_035():
    assert ChatConfig().memory_min_score == 0.35


def test_below_threshold_dropped():
    assert _passes_min_score({"score": 0.2}, 0.5) is False
    assert _passes_min_score({"score": 0.8}, 0.5) is True


def test_exactly_at_threshold_kept():
    assert _passes_min_score({"score": 0.5}, 0.5) is True


def test_missing_score_kept():
    """スコアを持たない記憶（None / 欠損）は後方互換のため残す。"""
    assert _passes_min_score(_mem("k"), 0.9) is True
    assert _passes_min_score({"content": "x"}, 0.9) is True
    assert _passes_min_score({"content": "x", "score": None}, 0.9) is True
