"""`_build_relationship_context` の検査。

注入先は `context_section` で、組み立ては `injection.build_injection_block` が担う。
旧 `PromptBuildStep` はそれを呼ぶだけの殻だったので #203 で消えた。
"""

from __future__ import annotations

import datetime as dt_module
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest

from nous.application.chat.pipeline.injection import build_injection_block
from nous.application.chat.pipeline.prepare import _build_relationship_context

# Fixed reference "now" for all tests
REF_NOW = dt_module.datetime(2026, 7, 10, 12, 0, 0, tzinfo=dt_module.UTC)


def _sqlite_dt(dt: dt_module.datetime) -> str:
    """Format a datetime as SQLite datetime('now') would return (no tz, space separator)."""
    return dt.strftime("%Y-%m-%d %H:%M:%S")


class FakeDatetime:
    """Stand-in for datetime class: real fromisoformat, controlled now()."""

    def __init__(self, *args, **kwargs):
        # Allow instantiation by delegating to real datetime
        self._real = dt_module.datetime(*args, **kwargs)

    @classmethod
    def now(cls, tz=None):
        return REF_NOW

    @classmethod
    def fromisoformat(cls, date_string):
        return dt_module.datetime.fromisoformat(date_string)

    @classmethod
    def combine(cls, *args, **kwargs):
        return dt_module.datetime.combine(*args, **kwargs)

    @classmethod
    def strptime(cls, *args, **kwargs):
        return dt_module.datetime.strptime(*args, **kwargs)


def _make_ctx(db, persona: str = "test_persona"):
    ctx = MagicMock()
    ctx.persona = persona
    conn = MagicMock()
    conn.get_memory_db.return_value = db
    ctx.connection = conn
    return ctx


@pytest.fixture(autouse=True)
def _patch_datetime():
    # 関係性コンテキストは (persona, 日付) でキャッシュされる（毎ターンの
    # session_events 全走査を避けるため）。テスト間で持ち越さない。
    from nous.application.chat.pipeline import context_loader

    context_loader._relationship_cache.clear()
    with patch("nous.application.chat.pipeline.context_loader.datetime", FakeDatetime):
        yield
    context_loader._relationship_cache.clear()


class MockDb:
    """Mock SQLite connection returning controlled values for prompt queries."""

    def __init__(self, first_at: str | None = None, active_days: int = 0, last_time: str | None = None):
        self._first_at = first_at
        self._active_days = active_days
        self._last_time = last_time

    def execute(self, sql: str, params: tuple = ()) -> MagicMock:
        cursor = MagicMock()
        sql_upper = sql.upper()
        if "MIN(CREATED_AT)" in sql_upper:
            cursor.fetchone.return_value = (self._first_at,)
        elif "COUNT(DISTINCT DATE(CREATED_AT))" in sql_upper:
            cursor.fetchone.return_value = (self._active_days,)
        elif "LAST_CONVERSATION_TIME" in sql_upper and "VALID_UNTIL" in sql_upper:
            cursor.fetchone.return_value = (self._last_time,)
        else:
            cursor.fetchone.return_value = None
        return cursor


class TestBuildRelationshipContext:
    """Tests for _build_relationship_context function."""

    def test_no_history_returns_empty(self):
        """Empty session_events -> empty string returned."""
        db = MockDb(first_at=None)
        result = _build_relationship_context(_make_ctx(db))
        assert result == ""

    def test_first_conversation(self):
        """Single event just created -> '初めて会話する' text."""
        first_at = _sqlite_dt(REF_NOW)
        db = MockDb(first_at=first_at, active_days=1)
        result = _build_relationship_context(_make_ctx(db))
        assert "初めて会話する" in result

    def test_known_for_several_days(self):
        """Events spanning multiple days -> correct days count."""
        first_at = _sqlite_dt(REF_NOW - timedelta(days=5))
        db = MockDb(first_at=first_at, active_days=3)
        result = _build_relationship_context(_make_ctx(db))
        assert "5日前から知り合い" in result
        assert "3 日会話した" in result

    def test_active_days_count(self):
        """DISTINCT dates count works correctly."""
        first_at = _sqlite_dt(REF_NOW - timedelta(days=30))
        db = MockDb(first_at=first_at, active_days=7)
        result = _build_relationship_context(_make_ctx(db))
        assert "7 日会話した" in result

    def test_days_since_last_same_day_skipped(self):
        """days_since_last == 0 (same day) -> no '経過' line."""
        first_at = _sqlite_dt(REF_NOW)
        last_time = _sqlite_dt(REF_NOW)
        db = MockDb(first_at=first_at, active_days=1, last_time=last_time)
        result = _build_relationship_context(_make_ctx(db))
        assert "経過" not in result

    def test_context_appended_to_prompt(self):
        """関係性の行は context_section 経由で注入ブロックに載る。"""
        prompt, _admission = build_injection_block(
            MagicMock(persona="test_persona"),
            time_context="",
            state_raw={},
            context_section=(
                "感情: neutral（弱い）\n関係: 友好的\n3日前から知り合い。これまで 2 日会話した。",
                "",
                set(),
            ),
            recalled_rows=[],
            config=MagicMock(enabled_skills=[]),
        )

        # context_section は揮発側（会話後方の [NOUS CONTEXT]）に載る
        assert "関係性コンテキスト" not in prompt
        assert "3日前から知り合い" in prompt
        assert "2 日会話した" in prompt
