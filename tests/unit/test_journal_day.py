"""日記の対象日の決め方（kanban #158）。

定刻 23:00 方式で日付を跨いだ再試行が「翌日の空っぽい日記」を作る事故を固定する。
2026-11-29 01:37 JST に journal-2026-11-29 が作られたのが実例。
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from nous.application.wiki.journal import _journal_day

JST = ZoneInfo("Asia/Tokyo")


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=JST)


def test_scheduled_run_maps_to_that_calendar_day() -> None:
    """23:00 定刻の実行は当日。"""
    assert _journal_day(_at("2026-11-28T23:00:05"), 23).isoformat() == "2026-11-28"


def test_retry_after_midnight_maps_to_the_previous_day() -> None:
    """日付を跨いだ再試行は、閉じた側の日（前日）に行き着く。"""
    assert _journal_day(_at("2026-11-29T01:37:38"), 23).isoformat() == "2026-11-28"
    assert _journal_day(_at("2026-11-29T00:14:00"), 23).isoformat() == "2026-11-28"


def test_midnight_schedule_uses_calendar_day() -> None:
    assert _journal_day(_at("2026-11-29T00:00:10"), 0).isoformat() == "2026-11-29"


def test_interval_mode_uses_calendar_day() -> None:
    """run_at_hour < 0（interval 方式）は従来どおり暦日。"""
    assert _journal_day(_at("2026-11-29T01:37:38"), -1).isoformat() == "2026-11-29"
