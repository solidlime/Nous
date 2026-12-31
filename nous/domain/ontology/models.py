"""型付き関係オントロジーのドメインモデルと正規化（#402/#403）.

stdlib のみ。クライアント宣言の関係型と関係事実を表す値オブジェクト、
および入力の正規化関数を提供する。
"""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from nous.domain.shared.time_utils import format_iso

MAX_RELATION_TYPES = 100
MAX_RELATION_FACTS = 2000
MAX_QUERY_ROWS = 200
MAX_QUERY_DEPTH = 5
DEFAULT_QUERY_DEPTH = 1
MAX_DERIVATION_WORK = 20000
MAX_ENTITY_LEN = 200
MAX_EVIDENCE_ITEMS = 20
MAX_EVIDENCE_LEN = 300

_JST = ZoneInfo("Asia/Tokyo")
_PREDICATE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def normalize_predicate(value: str) -> str:
    """関係型名・entity_type 名を正規化する。不正なら ValueError。"""
    if not isinstance(value, str):
        msg = "predicate must be a string"
        raise ValueError(msg)
    norm = value.strip().lower()
    if not _PREDICATE_RE.match(norm):
        msg = f"invalid predicate: {value!r}"
        raise ValueError(msg)
    return norm


def normalize_entity_id(value: str) -> str:
    """エンティティ id を正規化する（既存 graph.py と同じ lowercase/strip）。"""
    if not isinstance(value, str):
        msg = "entity id must be a string"
        raise ValueError(msg)
    norm = value.strip().lower()
    if not norm:
        msg = "entity id must not be empty"
        raise ValueError(msg)
    if len(norm) > MAX_ENTITY_LEN:
        msg = f"entity id too long (max {MAX_ENTITY_LEN} chars)"
        raise ValueError(msg)
    return norm


def normalize_timestamp(value: str) -> str:
    """ISO 8601 時刻を Asia/Tokyo の形式済み文字列へ正規化する。

    naive は Asia/Tokyo とみなし、aware は Asia/Tokyo へ変換する。
    日付のみ（YYYY-MM-DD）はその日の 00:00 JST になる。
    """
    if not isinstance(value, str):
        msg = "timestamp must be a string"
        raise ValueError(msg)
    try:
        dt = datetime.fromisoformat(value.strip())
    except (ValueError, TypeError) as exc:
        msg = f"invalid timestamp: {value!r}"
        raise ValueError(msg) from exc
    dt = dt.replace(tzinfo=_JST) if dt.tzinfo is None else dt.astimezone(_JST)
    return format_iso(dt)


def normalize_evidence(values: list[str] | None) -> list[str]:
    """evidence を正規化する（strip・空除去・順序維持で重複除去・件数/長さ上限）。"""
    if values is None:
        return []
    out: list[str] = []
    for value in values:
        if not isinstance(value, str):
            msg = "evidence entries must be strings"
            raise ValueError(msg)
        item = value.strip()[:MAX_EVIDENCE_LEN]
        if not item or item in out:
            continue
        out.append(item)
        if len(out) >= MAX_EVIDENCE_ITEMS:
            break
    return out
