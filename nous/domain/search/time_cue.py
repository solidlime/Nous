"""時間表現の自動抽出（time cue）と有界昇格の窓計算。

クエリ文字列から「昨日」「先週」「N日前」などの過去方向の時間表現を正規表現だけで
抽出し、``[start, end)`` のタイムゾーン付き窓を返す。モデル・外部依存なし。
未来表現（明日/来週/N日後 など）は対象外。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from nous.domain.shared.time_utils import _kanji_to_int, get_now

_CONFIDENCE_RANK = {"high": 3, "medium": 2, "low": 1}

# 長い語を先に置く（一昨日→昨日、おととい など部分一致の取り違え防止）。
_CUE_RE = re.compile(
    r"(?P<day_before_yesterday>一昨日|おととい)"
    r"|(?P<yesterday>昨日)"
    r"|(?P<this_morning>今朝)"
    r"|(?P<tonight>今晩|今夜)"
    r"|(?P<today>今日)"
    r"|(?P<last_week>先週)"
    r"|(?P<last_month>先月)"
    r"|(?P<last_year>去年)"
    r"|(?P<recent>最近)"
    r"|(?P<the_other_day>先日)"
    r"|(?P<this_moment>先ほど)"
    r"|(?P<just_now>さっき)"
    r"|(?P<before>この前)"
    r"|(?P<days_ago>(?P<days_n>[一二三四五六七八九十百\d]+)日前)"
    r"|(?P<hours_ago>(?P<hours_n>[一二三四五六七八九十百\d]+)時間前)"
    r"|(?P<minutes_ago>(?P<minutes_n>[一二三四五六七八九十百\d]+)分前)"
    r"|(?P<weeks_ago>(?P<weeks_n>[一二三四五六七八九十百\d]+)週間前)"
    r"|(?P<months_ago>(?P<months_n>[一二三四五六七八九十百\d]+)[ヶか]月前)"
)

_CONFIDENCE = {
    "day_before_yesterday": "high",
    "yesterday": "high",
    "this_morning": "high",
    "tonight": "high",
    "today": "high",
    "last_week": "high",
    "last_month": "high",
    "last_year": "high",
    "recent": "medium",
    "the_other_day": "medium",
    "this_moment": "medium",
    "just_now": "medium",
    "before": "low",
    "days_ago": "high",
    "hours_ago": "high",
    "minutes_ago": "high",
    "weeks_ago": "high",
    "months_ago": "high",
}


@dataclass(frozen=True)
class TimeCue:
    """抽出された時間表現。start/end は常に tz-aware（[start, end) の窓）。"""

    start: datetime | None
    end: datetime | None
    matched: str
    kind: str
    confidence: str  # "high" | "medium" | "low"


def _subtract_months(year: int, month: int, n: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) - n
    return total // 12, total % 12 + 1


def _month_start(year: int, month: int, tz) -> datetime:
    return datetime(year, month, 1, tzinfo=tz)


def _build_cue(match: re.Match[str], now: datetime) -> TimeCue:
    kind = match.lastgroup or ""
    # lastgroup は外側の名前になるよう named group を並べているが、内側の lastgroup に
    # なる実装差異を避けるため confidence キーから逆引きする。
    for name in _CONFIDENCE:
        if match.group(name) is not None:
            kind = name
            break
    matched = match.group(0)
    tz = now.tzinfo
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow = today_start + timedelta(days=1)
    confidence = _CONFIDENCE[kind]

    if kind == "today":
        return TimeCue(today_start, tomorrow, matched, kind, confidence)
    if kind == "this_morning":
        return TimeCue(today_start, today_start.replace(hour=12), matched, kind, confidence)
    if kind == "tonight":
        return TimeCue(today_start.replace(hour=18), tomorrow, matched, kind, confidence)
    if kind == "yesterday":
        start = today_start - timedelta(days=1)
        return TimeCue(start, today_start, matched, kind, confidence)
    if kind == "day_before_yesterday":
        start = today_start - timedelta(days=2)
        return TimeCue(start, today_start - timedelta(days=1), matched, kind, confidence)
    if kind == "last_week":
        days_since_monday = now.weekday()
        this_monday = today_start - timedelta(days=days_since_monday)
        return TimeCue(this_monday - timedelta(weeks=1), this_monday, matched, kind, confidence)
    if kind == "last_month":
        first_of_this_month = today_start.replace(day=1)
        first_of_prev_month = _month_start(
            *_subtract_months(first_of_this_month.year, first_of_this_month.month, 1), tz
        )
        return TimeCue(first_of_prev_month, first_of_this_month, matched, kind, confidence)
    if kind == "last_year":
        start = datetime(today_start.year - 1, 1, 1, tzinfo=tz)
        end = datetime(today_start.year, 1, 1, tzinfo=tz)
        return TimeCue(start, end, matched, kind, confidence)
    if kind == "the_other_day":
        return TimeCue(today_start - timedelta(days=7), now, matched, kind, confidence)
    if kind == "recent":
        return TimeCue(today_start - timedelta(days=30), now, matched, kind, confidence)
    if kind == "before":
        return TimeCue(today_start - timedelta(days=30), now, matched, kind, confidence)
    if kind == "this_moment":
        return TimeCue(now - timedelta(hours=6), now, matched, kind, confidence)
    if kind == "just_now":
        return TimeCue(now - timedelta(hours=2), now, matched, kind, confidence)

    # 数値付き相対表現。
    group_name, unit = {
        "days_ago": ("days_n", "days"),
        "hours_ago": ("hours_n", "hours"),
        "minutes_ago": ("minutes_n", "minutes"),
        "weeks_ago": ("weeks_n", "weeks"),
        "months_ago": ("months_n", "months"),
    }[kind]
    n = _kanji_to_int(match.group(group_name))
    if n is None:
        return TimeCue(None, None, matched, kind, confidence)

    if unit == "days":
        start = today_start - timedelta(days=n)
        return TimeCue(start, start + timedelta(days=1), matched, kind, confidence)
    if unit == "hours":
        anchor = now - timedelta(hours=n)
        start = anchor.replace(minute=0, second=0, microsecond=0)
        return TimeCue(start, start + timedelta(hours=1), matched, kind, confidence)
    if unit == "minutes":
        anchor = now - timedelta(minutes=n)
        start = anchor.replace(second=0, microsecond=0)
        return TimeCue(start, start + timedelta(minutes=1), matched, kind, confidence)
    if unit == "weeks":
        this_monday = today_start - timedelta(days=now.weekday())
        start = this_monday - timedelta(weeks=n)
        return TimeCue(start, start + timedelta(weeks=1), matched, kind, confidence)
    # months: 暦月 N ヶ月前の窓。
    year, month = _subtract_months(now.year, now.month, n)
    start = _month_start(year, month, tz)
    end_year, end_month = _subtract_months(now.year, now.month, n - 1)
    end = _month_start(end_year, end_month, tz)
    return TimeCue(start, end, matched, kind, confidence)


def extract_time_cue(text: str, *, now: datetime | None = None) -> TimeCue | None:
    """テキストから過去方向の時間表現を 1 つ抽出する。

    複数マッチ時は信頼度が高いもの、同順位なら最初のマッチを返す。
    ``now`` 未指定は ``get_now()``（Asia/Tokyo）。naive な ``now`` は
    time_utils の流儀に合わせて Asia/Tokyo として補完する。
    """
    if not text:
        return None
    if now is None:
        now = get_now()
    elif now.tzinfo is None:
        from zoneinfo import ZoneInfo

        now = now.replace(tzinfo=ZoneInfo("Asia/Tokyo"))

    best: tuple[int, int, TimeCue] | None = None
    for match in _CUE_RE.finditer(text):
        cue = _build_cue(match, now)
        if cue.start is None or cue.end is None:
            continue
        rank = _CONFIDENCE_RANK.get(cue.confidence, 0)
        key = (-rank, match.start())
        if best is None or key < (best[0], best[1]):
            best = (key[0], key[1], cue)
    return best[2] if best else None
