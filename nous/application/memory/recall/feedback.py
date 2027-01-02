"""記憶参照フィードバック — 会話本文が記憶に言及したか判定する葉モジュール。"""

from __future__ import annotations

import re
import threading
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable

_ASCII_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{2,}")
_KATAKANA_RE = re.compile(r"[\u30a0-\u30ffー]{2,}")
_KANJI_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_NUM_UNIT_RE = re.compile(r"\d+[\u4e00-\u9fff]{1,2}")

_EN_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "this",
        "that",
        "from",
        "have",
        "been",
        "what",
        "when",
        "where",
        "are",
        "not",
        "but",
        "can",
        "will",
        "use",
        "all",
        "one",
        "two",
        "you",
        "your",
        "was",
        "were",
        "has",
        "had",
        "into",
        "out",
        "about",
        "more",
        "only",
        "also",
    }
)
_JP_GENERIC_KANJI = frozenset(
    {
        "確認",
        "対応",
        "問題",
        "状態",
        "現在",
        "場合",
        "理由",
        "必要",
        "可能",
        "実施",
        "実行",
        "完了",
        "未確認",
        "変更",
        "修正",
        "追加",
        "削除",
        "更新",
        "作成",
        "内容",
        "結果",
        "情報",
    }
)


def _salient_terms(text: str) -> list[str]:
    """記憶本文から特徴語を抽出する（汎用語・英語ストップワードを除き、出現順で重複排除）。"""
    if not isinstance(text, str) or not text:
        return []
    terms: list[str] = []
    seen: set[str] = set()

    def _add(token: str) -> None:
        if token in seen or token in _JP_GENERIC_KANJI:
            return
        seen.add(token)
        terms.append(token)

    for token in _ASCII_TOKEN_RE.findall(text):
        low = token.lower()
        if low not in _EN_STOPWORDS:
            _add(low)
    for token in _KATAKANA_RE.findall(text):
        _add(token)
    for token in _KANJI_RE.findall(text):
        _add(token)
    for token in _NUM_UNIT_RE.findall(text):
        _add(token)
    return terms


def is_memory_referenced(content: str, assistant_text: str, memory_key: str = "") -> bool:
    """アシスタントの発話が記憶の内容（または key）に言及したか。"""
    if len((assistant_text or "").strip()) < 20:
        return False
    if memory_key and memory_key in assistant_text:
        return True
    terms = _salient_terms(content)
    if not terms:
        return False
    hay = assistant_text.lower()
    hits = sum(1 for t in terms if t in hay)
    return hits >= 2 or (len(terms) == 1 and hits == 1)


def find_addressed_carry_keys(carries: Iterable[Any], assistant_text: str, user_text: str = "") -> list[str]:
    """会話で実際に言及された journal:carry 記憶の key を返す。

    user_text は署名互換のためだけに残す（アシスタントの発話のみで判定する）。
    """
    if len((assistant_text or "").strip()) < 20:
        return []
    asst_low = assistant_text.lower()
    keys: list[str] = []
    seen: set[str] = set()
    for m in carries:
        key = getattr(m, "key", "")
        content = getattr(m, "content", "")
        if not (isinstance(key, str) and key and isinstance(content, str) and content):
            continue
        terms = _salient_terms(content)
        if not terms:
            continue
        if not any(t in asst_low for t in terms):
            continue
        hits = sum(1 for t in terms if t in asst_low)
        if (hits >= 2 or (len(terms) == 1 and hits == 1)) and key not in seen:
            seen.add(key)
            keys.append(key)
    return keys


_pending_lock = threading.Lock()
_pending_injections: dict[str, tuple[str, float, list[str]]] = {}
_pending_by_turn: dict[tuple[str, str], tuple[float, list[str]]] = {}
_PENDING_BY_TURN_MAX = 256


def record_injected_turn(persona: str, keys: Iterable[str], *, turn_id: str = "") -> None:
    """Record the memory keys injected into a persona's pending turn."""
    unique_keys = list(dict.fromkeys(k for k in keys if isinstance(k, str) and k))
    if not persona:
        return
    with _pending_lock:
        if not unique_keys:
            _pending_injections.pop(persona, None)
            if turn_id:
                _pending_by_turn.pop((persona, turn_id), None)
            return
        now_mono = time.monotonic()
        _pending_injections[persona] = (turn_id, now_mono, unique_keys)
        if turn_id:
            _pending_by_turn[(persona, turn_id)] = (now_mono, unique_keys)
            while len(_pending_by_turn) > _PENDING_BY_TURN_MAX:
                oldest = min(_pending_by_turn, key=lambda k: _pending_by_turn[k][0])
                _pending_by_turn.pop(oldest, None)


def peek_pending_injection(persona: str, *, turn_id: str = "", max_age_seconds: float = 600.0) -> list[str]:
    """Read pending injected keys without clearing them; empty if absent or stale."""
    with _pending_lock:
        if turn_id:
            entry = _pending_by_turn.get((persona, turn_id))
            if entry is None:
                return []
            ts, keys = entry
        else:
            latest = _pending_injections.get(persona)
            if latest is None:
                return []
            _, ts, keys = latest
    if time.monotonic() - ts > max_age_seconds:
        return []
    return list(keys)


def clear_pending_injection(persona: str, *, turn_id: str = "") -> None:
    """Clear pending injected keys for a persona (or one turn of it)."""
    with _pending_lock:
        if turn_id:
            _pending_by_turn.pop((persona, turn_id), None)
            entry = _pending_injections.get(persona)
            if entry is not None and entry[0] in ("", turn_id):
                _pending_injections.pop(persona, None)
        else:
            _pending_injections.pop(persona, None)


def pop_pending_injection(persona: str, *, turn_id: str = "", max_age_seconds: float = 600.0) -> list[str]:
    """Pop pending injected keys for a persona; empty if absent or stale."""
    keys = peek_pending_injection(persona, turn_id=turn_id, max_age_seconds=max_age_seconds)
    clear_pending_injection(persona, turn_id=turn_id)
    return keys


def clear_pending_injections() -> None:
    """Clear all pending injected turn state (for tests)."""
    with _pending_lock:
        _pending_injections.clear()
        _pending_by_turn.clear()
