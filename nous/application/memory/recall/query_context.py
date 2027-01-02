"""Query context helpers for multi-turn recall (Track 4)."""

from __future__ import annotations

import re

_PUNCT_RE = re.compile(r"[\s\u3000、。，．,.!?！？「」『』（）()\[\]【】…・~〜!?\"]+")
_TRIVIAL_UTTERANCES = {
    "うん",
    "はい",
    "了解",
    "りょうかい",
    "おけ",
    "ok",
    "okay",
    "わかった",
    "分かった",
    "ありがとう",
    "ありがと",
    "確認して",
    "お願い",
    "よろしく",
    "そう",
    "そうだね",
    "なるほど",
    "へえ",
    "おお",
    "よし",
    "おつ",
    "おつかれ",
    "おはよう",
    "おやすみ",
    "こんにちは",
    "こんばんは",
    "またね",
    "bye",
    "thanks",
    "thx",
    "yes",
    "no",
    "yep",
    "nope",
}
_JP_TURN_CONTEXT_CUES = (
    "それ",
    "これ",
    "あれ",
    "さっき",
    "続き",
    "進めて",
    "やって",
    "直して",
    "確認",
    "どうなった",
    "どう",
    "そっち",
    "同じ",
    "もっと",
    "あと",
    "他に",
    "ほかに",
    "それも",
    "これも",
    "いける",
    "上げられ",
    "あげられ",
    "できる",
    "いいね",
)
_EN_TURN_CONTEXT_RE = re.compile(r"\b(?:it|that|this|continue|next)\b", re.IGNORECASE)
_STOPWORDS = {
    "これ",
    "それ",
    "あれ",
    "して",
    "した",
    "する",
    "です",
    "ます",
    "から",
    "まで",
    "こと",
    "もの",
    "よう",
    "さん",
    "ちゃん",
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
}


def is_trivial_utterance(query: str) -> bool:
    """Return True for pure acknowledgements, greetings, or 1-2 char fillers."""
    cleaned = _PUNCT_RE.sub("", query or "")
    lowered = cleaned.lower()
    if not lowered:
        return True
    if lowered in _TRIVIAL_UTTERANCES:
        return True
    return len(cleaned) == 1 and not ("一" <= cleaned <= "鿿") and not cleaned.isdigit()


def needs_turn_context(query: str) -> bool:
    """Return True when the query is trivial or short with an anaphoric cue."""
    if is_trivial_utterance(query):
        return True
    cleaned = _PUNCT_RE.sub("", query or "")
    return len(cleaned) <= 18 and (
        any(cue in cleaned for cue in _JP_TURN_CONTEXT_CUES) or bool(_EN_TURN_CONTEXT_RE.search(query or ""))
    )


def expand_query_with_recent_turns(query: str, recent_events: list, *, max_terms: int = 4) -> str:
    """Append salient terms from the last 2 non-trivial user turns (plus assistant fallback)."""
    from nous.application.memory.recall.injection import _utterances

    utterances = _utterances(recent_events)
    user_turns = [text for role, text in utterances if role == "user" and not is_trivial_utterance(text)]
    query_lower = (query or "").lower()
    seen: set[str] = set()
    terms: list[str] = []

    def _collect_terms(text: str) -> None:
        candidates: list[str] | None = None
        try:
            from nous.infrastructure.sqlite import fts_tokenize  # noqa: PLC0415 — lazy Sudachi

            if fts_tokenize._get_tokenizer() is not None:
                candidates = fts_tokenize.query_terms_for_fts(text)
        except Exception:  # noqa: BLE001 — Sudachi 異常時は句読点分割へフォールバック
            candidates = None
        if not candidates:
            candidates = _PUNCT_RE.split(text)
        for raw in candidates:
            token = raw.strip()
            if len(token) < 2:
                continue
            lowered = token.lower()
            if lowered in _STOPWORDS or lowered in query_lower or lowered in seen:
                continue
            seen.add(lowered)
            terms.append(lowered)
            if len(terms) >= max_terms:
                break

    for text in user_turns[-2:]:
        _collect_terms(text)
        if len(terms) >= max_terms:
            break
    if len(terms) < max_terms:
        assistant_turns = [
            text
            for role, text in utterances
            if role == "assistant" and not text.lstrip().startswith("⚠ ") and not is_trivial_utterance(text)
        ]
        if assistant_turns:
            _collect_terms(assistant_turns[-1][:300])
    if not terms:
        return query
    result = query
    for term in terms:
        addition = f" {term}" if result else term
        if len(result) + len(addition) > 120:
            break
        result += addition
    return result[:120]
