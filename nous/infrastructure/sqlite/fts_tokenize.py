"""Sudachi-based tokenization for the FTS5 index.

The FTS5 table uses the bundled ``unicode61`` tokenizer, which treats a whole
run of CJK characters as ONE token. Morpheme-level Japanese queries (e.g.
``量子テレポーテーション`` against content ``…は量子テレポーテーションの…``)
therefore never match the raw index. Fix: pre-segment BOTH sides — index
content and queries — into Sudachi surface tokens joined by spaces, so
``unicode61`` sees one token per morpheme.

If sudachipy / the dictionary is unavailable, falls back to the raw text
(degraded to the previous behavior, never crashes writes or searches).
"""

from __future__ import annotations

import logging
import os
import threading

from nous.infrastructure import runtime_status

logger = logging.getLogger(__name__)

_dict_lock = threading.Lock()
_dictionary = None
_thread_local = threading.local()
_tokenizer = None
_load_failed = False
_had_runtime_error = False

# Lazy import to avoid a hard dependency at module import time.
SUDACHI_DICT_VERSION = "20260428"
SUDACHI_DICT_TYPE = "core"
SUDACHI_DICT_FILENAME = f"system_{SUDACHI_DICT_TYPE}.dic"


def _get_dict_path() -> str:
    data_root = os.environ.get("NOUS_DATA_ROOT", "./data")
    return os.path.join(data_root, "sudachi", SUDACHI_DICT_FILENAME)


def _get_tokenizer():
    """Lazily build and cache a per-thread Sudachi tokenizer (None on failure)."""
    global _dictionary, _load_failed, _had_runtime_error
    # Preserve unit-test monkeypatches that replace `_tokenizer` directly.
    if _tokenizer is not None:
        return _tokenizer
    if _load_failed:
        return None
    tok = getattr(_thread_local, "tokenizer", None)
    if tok is not None:
        return tok
    dictionary = None
    try:
        with _dict_lock:
            if _load_failed:
                return None
            if _dictionary is None:
                from sudachipy import Dictionary  # noqa: PLC0415 — lazy import

                dict_path = _get_dict_path()
                if not os.path.exists(dict_path):
                    logger.warning("Sudachi dictionary not found at %s; FTS keeps raw text", dict_path)
                    _load_failed = True
                    runtime_status.report("tokenizer", loaded=False, error=f"dictionary not found: {dict_path}")
                    return None
                _dictionary = Dictionary(dict=dict_path)
            dictionary = _dictionary
    except Exception as e:  # noqa: BLE001 — degrade to raw text, never crash callers
        with _dict_lock:
            _load_failed = True
        logger.warning("sudachipy unavailable (%s); FTS keeps raw text", e)
        runtime_status.report("tokenizer", loaded=False, error=str(e))
        return None
    try:
        tok = dictionary.create()
        _thread_local.tokenizer = tok
        with _dict_lock:
            _had_runtime_error = False
            runtime_status.report("tokenizer", loaded=True, error="")
        return tok
    except Exception as e:  # noqa: BLE001 — per-thread creation failure must not kill healthy threads
        logger.warning("sudachipy tokenizer creation failed (%s); falling back for this call", e)
        _record_runtime_error(e)
        return None


def _record_runtime_error(err: Exception) -> None:
    global _had_runtime_error
    with _dict_lock:
        _had_runtime_error = True
        runtime_status.report("tokenizer", loaded=False, error=str(err))


def _clear_runtime_error() -> None:
    global _had_runtime_error
    with _dict_lock:
        if _had_runtime_error:
            _had_runtime_error = False
            runtime_status.report("tokenizer", loaded=True, error="")


def tokenize_for_fts(text: str) -> str:
    """Segment *text* into Sudachi surface tokens joined by single spaces.

    Returns the input unchanged when the tokenizer is unavailable or yields
    nothing usable.
    """
    tok = _get_tokenizer()
    if tok is None:
        return text
    try:
        tokens = [m.surface() for m in tok.tokenize(text) if m.surface().strip()]
    except Exception as e:  # noqa: BLE001 — per-call safety net
        _record_runtime_error(e)
        return text
    _clear_runtime_error()
    return " ".join(tokens) if tokens else text


# 助詞・記号だけのトークンは AND を 0 件にし、OR fallback では砂を掬う（kanban #260）。
# 索引側（tokenize_for_fts）は全トークンを残す。落とすのはクエリ側だけ。
_NON_CONTENT_POS = frozenset({"助詞", "補助記号", "記号", "接続詞", "感動詞"})
# 否定の助動詞だけは意味を反転させるので残す（「死んでないか」等）。
_KEEP_AUX_LEMMAS = frozenset({"ない", "ぬ", "ん", "ず"})
_FUNCTIONAL_NON_INDEP_LEMMAS = frozenset(
    {
        "する",
        "いる",
        "ある",
        "なる",
        "できる",
        "くる",
        "いく",
        "おく",
        "しまう",
        "くれる",
        "もらう",
        "よい",
        "いい",
        "こと",
        "もの",
        "よう",
        "ため",
        "ところ",
        "これ",
        "それ",
        "あれ",
        "ここ",
        "そこ",
        "あそこ",
    }
)


def _is_pure_hiragana(text: str) -> bool:
    return bool(text) and all("\u3040" <= ch <= "\u309f" for ch in text)


def query_terms_for_fts(text: str) -> list[str]:
    """Segment *text* and drop particles/symbols/auxiliaries so AND/OR stay meaningful.

    Returns an empty list when every token is non-content; callers decide the
    fallback (``_sanitize_fts_query`` falls back to the raw whitespace terms).
    """
    tok = _get_tokenizer()
    if tok is None:
        return [t for t in text.split() if t]
    try:
        morphemes = [m for m in tok.tokenize(text) if m.surface().strip()]
    except Exception as e:  # noqa: BLE001
        _record_runtime_error(e)
        return [t for t in text.split() if t]
    _clear_runtime_error()
    terms: list[str] = []
    for m in morphemes:
        pos = m.part_of_speech()
        surf = m.surface()
        lemma = m.dictionary_form()
        pos0 = pos[0] if pos else ""
        pos1 = pos[1] if len(pos) > 1 else ""
        if pos0 in _NON_CONTENT_POS:
            continue
        if pos0 == "助動詞" and lemma not in _KEEP_AUX_LEMMAS:
            continue
        if pos1 == "助動詞語幹":
            continue
        if pos1 == "非自立可能" and (
            lemma in _FUNCTIONAL_NON_INDEP_LEMMAS or (pos0 == "動詞" and len(surf) <= 2 and _is_pure_hiragana(surf))
        ):
            continue
        if len(surf) == 1 and _is_pure_hiragana(surf) and lemma not in _KEEP_AUX_LEMMAS:
            continue
        terms.append(surf)
    return terms
