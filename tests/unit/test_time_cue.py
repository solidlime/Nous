"""Tests for time cue extraction (#390)."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from nous.domain.search.time_cue import TimeCue, extract_time_cue

TZ = ZoneInfo("Asia/Tokyo")
NOW = datetime(2025, 6, 15, 14, 30, 0, tzinfo=TZ)  # Sunday


def _cue(text: str, now: datetime = NOW) -> TimeCue:
    cue = extract_time_cue(text, now=now)
    assert cue is not None, text
    return cue


def test_no_match_returns_none() -> None:
    assert extract_time_cue("hello world", now=NOW) is None
    assert extract_time_cue("", now=NOW) is None
    assert extract_time_cue("明日の会議について", now=NOW) is None
    assert extract_time_cue("3日後の予定", now=NOW) is None


def test_all_windows_are_tz_aware() -> None:
    for text in ("今日", "昨日", "先週", "最近", "3日前"):
        cue = _cue(text)
        assert cue.start is not None and cue.end is not None
        assert cue.start.tzinfo is not None
        assert cue.end.tzinfo is not None
        assert cue.start < cue.end
        assert cue.start.utcoffset() == timedelta(hours=9)


@pytest.mark.parametrize(
    ("text", "kind", "confidence", "start", "end"),
    [
        ("今日の話", "today", "high", datetime(2025, 6, 15, 0, 0, tzinfo=TZ), datetime(2025, 6, 16, 0, 0, tzinfo=TZ)),
        (
            "今朝の話",
            "this_morning",
            "high",
            datetime(2025, 6, 15, 0, 0, tzinfo=TZ),
            datetime(2025, 6, 15, 12, 0, tzinfo=TZ),
        ),
        (
            "今晩の話",
            "tonight",
            "high",
            datetime(2025, 6, 15, 18, 0, tzinfo=TZ),
            datetime(2025, 6, 16, 0, 0, tzinfo=TZ),
        ),
        (
            "今夜の話",
            "tonight",
            "high",
            datetime(2025, 6, 15, 18, 0, tzinfo=TZ),
            datetime(2025, 6, 16, 0, 0, tzinfo=TZ),
        ),
        (
            "昨日の話",
            "yesterday",
            "high",
            datetime(2025, 6, 14, 0, 0, tzinfo=TZ),
            datetime(2025, 6, 15, 0, 0, tzinfo=TZ),
        ),
        (
            "一昨日の話",
            "day_before_yesterday",
            "high",
            datetime(2025, 6, 13, 0, 0, tzinfo=TZ),
            datetime(2025, 6, 14, 0, 0, tzinfo=TZ),
        ),
        (
            "おとといの話",
            "day_before_yesterday",
            "high",
            datetime(2025, 6, 13, 0, 0, tzinfo=TZ),
            datetime(2025, 6, 14, 0, 0, tzinfo=TZ),
        ),
        ("先週の話", "last_week", "high", datetime(2025, 6, 2, 0, 0, tzinfo=TZ), datetime(2025, 6, 9, 0, 0, tzinfo=TZ)),
        (
            "先月の話",
            "last_month",
            "high",
            datetime(2025, 5, 1, 0, 0, tzinfo=TZ),
            datetime(2025, 6, 1, 0, 0, tzinfo=TZ),
        ),
        ("去年の話", "last_year", "high", datetime(2024, 1, 1, 0, 0, tzinfo=TZ), datetime(2025, 1, 1, 0, 0, tzinfo=TZ)),
        (
            "3日前の話",
            "days_ago",
            "high",
            datetime(2025, 6, 12, 0, 0, tzinfo=TZ),
            datetime(2025, 6, 13, 0, 0, tzinfo=TZ),
        ),
        (
            "三日前の話",
            "days_ago",
            "high",
            datetime(2025, 6, 12, 0, 0, tzinfo=TZ),
            datetime(2025, 6, 13, 0, 0, tzinfo=TZ),
        ),
        (
            "2時間前の話",
            "hours_ago",
            "high",
            datetime(2025, 6, 15, 12, 0, tzinfo=TZ),
            datetime(2025, 6, 15, 13, 0, tzinfo=TZ),
        ),
        (
            "30分前の話",
            "minutes_ago",
            "high",
            datetime(2025, 6, 15, 14, 0, tzinfo=TZ),
            datetime(2025, 6, 15, 14, 1, tzinfo=TZ),
        ),
        (
            "2週間前の話",
            "weeks_ago",
            "high",
            datetime(2025, 5, 26, 0, 0, tzinfo=TZ),
            datetime(2025, 6, 2, 0, 0, tzinfo=TZ),
        ),
        (
            "1ヶ月前の話",
            "months_ago",
            "high",
            datetime(2025, 5, 1, 0, 0, tzinfo=TZ),
            datetime(2025, 6, 1, 0, 0, tzinfo=TZ),
        ),
        (
            "1か月前の話",
            "months_ago",
            "high",
            datetime(2025, 5, 1, 0, 0, tzinfo=TZ),
            datetime(2025, 6, 1, 0, 0, tzinfo=TZ),
        ),
    ],
)
def test_explicit_expressions(text, kind, confidence, start, end) -> None:
    cue = _cue(text)
    assert cue.kind == kind
    assert cue.confidence == confidence
    assert cue.start == start
    assert cue.end == end
    assert cue.matched in text


@pytest.mark.parametrize(
    ("text", "confidence", "kind"),
    [
        ("最近の話", "medium", "recent"),
        ("先日の話", "medium", "the_other_day"),
        ("先ほどの話", "medium", "this_moment"),
        ("さっきの話", "medium", "just_now"),
        ("この前の話", "low", "before"),
    ],
)
def test_fuzzy_expressions_confidence(text, confidence, kind) -> None:
    cue = _cue(text)
    assert cue.confidence == confidence
    assert cue.kind == kind
    assert cue.start is not None
    assert cue.end is not None
    assert cue.start < cue.end
    assert cue.end <= NOW


def test_highest_confidence_wins_over_position() -> None:
    cue = _cue("この前と昨日の話")
    assert cue.confidence == "high"
    assert cue.kind == "yesterday"


def test_same_confidence_takes_first_match() -> None:
    cue = _cue("昨日と一昨日の話")
    assert cue.kind == "yesterday"
    assert cue.matched == "昨日"


def test_naive_now_is_completed_as_tokyo() -> None:
    naive = datetime(2025, 6, 15, 14, 30, 0)
    cue = extract_time_cue("昨日", now=naive)
    assert cue is not None
    assert cue.start is not None and cue.start.tzinfo is not None
    assert cue.start == datetime(2025, 6, 14, 0, 0, tzinfo=TZ)


def test_zero_count_relative_expression() -> None:
    cue = _cue("0日前")
    assert cue.kind == "days_ago"
    assert cue.start == datetime(2025, 6, 15, 0, 0, tzinfo=TZ)
    assert cue.end == datetime(2025, 6, 16, 0, 0, tzinfo=TZ)
