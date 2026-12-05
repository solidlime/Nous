"""Tests for SessionEvent domain entity and repository."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from nous.domain.memory.session_event import SessionEvent
from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def repo(sqlite_conn):
    return SessionEventRepository(sqlite_conn)


# ---------------------------------------------------------------------------
# Domain entity
# ---------------------------------------------------------------------------


class TestSessionEvent:
    def test_create_with_default_timestamp(self):
        event = SessionEvent(
            session_id="sess_001",
            persona="test_persona",
            event_type="tool_call",
            summary="memory_create: hello world",
        )
        assert event.session_id == "sess_001"
        assert event.persona == "test_persona"
        assert event.event_type == "tool_call"
        assert event.summary == "memory_create: hello world"
        assert isinstance(event.timestamp, datetime)
        assert event.detail is None
        assert event.metadata is None
        assert event.id is None

    def test_create_with_all_fields(self):
        ts = datetime(2026, 6, 13, 12, 0, 0)
        event = SessionEvent(
            session_id="sess_002",
            persona="persona_a",
            event_type="chat_message",
            summary="User said hello",
            timestamp=ts,
            detail="Full message content here",
            metadata={"source": "web", "tokens": 42},
            id=99,
        )
        assert event.id == 99
        assert event.timestamp == ts
        assert event.detail == "Full message content here"
        assert event.metadata == {"source": "web", "tokens": 42}


# ---------------------------------------------------------------------------
# Repository
# ---------------------------------------------------------------------------


class TestSessionEventRepository:
    def test_insert_and_get_by_session(self, repo: SessionEventRepository):
        event = SessionEvent(
            session_id="sess_001",
            persona="test_persona",
            event_type="tool_call",
            summary="memory_create: hello",
        )
        row_id = repo.insert(event)
        assert isinstance(row_id, int)
        assert row_id > 0

        events = repo.get_by_session("sess_001")
        assert len(events) == 1
        found = events[0]
        assert found.session_id == "sess_001"
        assert found.persona == "test_persona"
        assert found.event_type == "tool_call"
        assert found.summary == "memory_create: hello"
        assert found.id == row_id

    def test_get_by_session_orders_by_timestamp_desc(self, repo: SessionEventRepository):
        ts1 = datetime(2026, 1, 1, 10, 0, 0)
        ts2 = datetime(2026, 1, 1, 11, 0, 0)
        repo.insert(SessionEvent("sess_002", "p", "tool_call", "first", timestamp=ts1))
        repo.insert(SessionEvent("sess_002", "p", "tool_call", "second", timestamp=ts2))

        events = repo.get_by_session("sess_002")
        assert len(events) == 2
        assert events[0].summary == "second"  # most recent first
        assert events[1].summary == "first"

    def test_get_by_session_limit(self, repo: SessionEventRepository):
        for i in range(5):
            repo.insert(SessionEvent("sess_003", "p", "generic", f"event {i}"))

        all_events = repo.get_by_session("sess_003", limit=3)
        assert len(all_events) == 3

    def test_get_by_persona(self, repo: SessionEventRepository):
        repo.insert(SessionEvent("sess_a", "persona_x", "tool_call", "tool used"))
        repo.insert(SessionEvent("sess_b", "persona_x", "chat_message", "chat msg"))
        repo.insert(SessionEvent("sess_c", "persona_y", "tool_call", "other tool"))

        events = repo.get_by_persona("persona_x")
        assert len(events) == 2

    def test_get_by_persona_with_event_type_filter(self, repo: SessionEventRepository):
        repo.insert(SessionEvent("sess_a", "p", "tool_call", "tool 1"))
        repo.insert(SessionEvent("sess_b", "p", "chat_message", "msg 1"))
        repo.insert(SessionEvent("sess_c", "p", "tool_call", "tool 2"))

        tools = repo.get_by_persona("p", event_type="tool_call")
        assert len(tools) == 2
        for e in tools:
            assert e.event_type == "tool_call"

        msgs = repo.get_by_persona("p", event_type="chat_message")
        assert len(msgs) == 1
        assert msgs[0].event_type == "chat_message"

    def test_get_by_persona_time_window_handles_mixed_offsets(self, repo: SessionEventRepository):
        """since/until は offset 混在でも正しく切る（hook は Z、worker は +09:00）。"""
        from datetime import UTC, timezone

        jst = timezone(timedelta(hours=9))
        repo.insert(
            SessionEvent(
                "s",
                "p",
                "turn.completed",
                "before",
                timestamp=datetime(2026, 11, 8, 23, 0, tzinfo=jst),
            )
        )
        repo.insert(
            SessionEvent(
                "s",
                "p",
                "turn.completed",
                "inside (UTC Z)",
                timestamp=datetime(2026, 11, 9, 4, 0, tzinfo=UTC),
            )
        )
        repo.insert(
            SessionEvent(
                "s",
                "p",
                "turn.completed",
                "after",
                timestamp=datetime(2026, 11, 10, 0, 10, tzinfo=jst),
            )
        )
        events = repo.get_by_persona(
            "p",
            event_type="turn.completed",
            since=datetime(2026, 11, 9, tzinfo=jst).isoformat(),
            until=datetime(2026, 11, 10, tzinfo=jst).isoformat(),
        )
        assert [e.summary for e in events] == ["inside (UTC Z)"]

    def test_metadata_json_serialization(self, repo: SessionEventRepository):
        metadata = {"key": "value", "nested": {"a": 1}, "list": [1, 2, 3]}
        event = SessionEvent(
            session_id="sess_meta",
            persona="p",
            event_type="tool_call",
            summary="with metadata",
            metadata=metadata,
        )
        _ = repo.insert(event)

        # Read back and verify metadata is preserved
        events = repo.get_by_session("sess_meta")
        assert len(events) == 1
        found = events[0]
        assert found.metadata == metadata

    def test_metadata_none(self, repo: SessionEventRepository):
        event = SessionEvent(
            session_id="sess_nometa",
            persona="p",
            event_type="generic",
            summary="no metadata",
        )
        repo.insert(event)
        events = repo.get_by_session("sess_nometa")
        assert events[0].metadata is None

    def test_detail_field(self, repo: SessionEventRepository):
        event = SessionEvent(
            session_id="sess_detail",
            persona="p",
            event_type="chat_message",
            summary="msg summary",
            detail="This is a longer detail string with more information.",
        )
        repo.insert(event)
        events = repo.get_by_session("sess_detail")
        assert events[0].detail == "This is a longer detail string with more information."

    def test_empty_db_returns_empty_list(self, repo: SessionEventRepository):
        assert repo.get_by_session("nonexistent") == []
        assert repo.get_by_persona("nonexistent") == []

    def test_get_by_persona_paginated_tie_break_stable(self, repo: SessionEventRepository):
        """同一 instant・別 offset 表現の行は id tie-break で決定的に並び、ページングが壊れない。

        15:00+09:00 と 06:00+00:00 は同 instant。julianday 同値のため id で順序が決まる。
        文字列比較 ORDER BY だと offset 表現の辞書順（15: > 06:）に乱され、ページ跨ぎで
        重複・欠落が起きる。
        """
        repo.insert(
            SessionEvent("s", "p", "chat_message", "old", timestamp=datetime.fromisoformat("2026-11-19T05:00:00+00:00"))
        )
        repo.insert(
            SessionEvent(
                "s", "p", "chat_message", "tie-a", timestamp=datetime.fromisoformat("2026-11-19T15:00:00+09:00")
            )
        )
        repo.insert(
            SessionEvent(
                "s", "p", "chat_message", "tie-b", timestamp=datetime.fromisoformat("2026-11-19T06:00:00+00:00")
            )
        )

        page1, total = repo.get_by_persona_paginated("p", limit=2, offset=0)
        page2, _ = repo.get_by_persona_paginated("p", limit=2, offset=2)
        assert total == 3
        assert [e.summary for e in page1] == ["tie-b", "tie-a"]
        assert [e.summary for e in page2] == ["old"]

        asc_page, _ = repo.get_by_persona_paginated("p", limit=3, order="asc")
        assert [e.summary for e in asc_page] == ["old", "tie-a", "tie-b"]


class TestDedupeKeyIsTimestampNotTurn:
    """dedupe のキーに turn を入れると壊れる、という証拠（#229 の判断の根拠）。

    計画書 12.5.6 のキーは (agent, session, turn, event)。だが **turn は
    「同一性」ではない**。1ターンの中で同じ道具を同じ要約で2回呼ぶのは正常
    （`tool_call: read` を2回、など）。turn をキーに足すと2回目が消え、
    inventory の add_items が片方しか効かなくなる。

    現行のキー (persona, session, event_type, timestamp, summary) は
    イベントごとに時刻が違うので、この2回を区別できる。
    """

    def _ev(self, ts: str, summary: str, detail: str | None = None) -> SessionEvent:
        return SessionEvent(
            session_id="sess_turn",
            persona="herta",
            event_type="tool_call",
            timestamp=datetime.fromisoformat(ts),
            summary=summary,
            detail=detail,
            metadata=None,
        )

    def test_same_turn_same_summary_different_time_both_insert(self, repo):
        """同一ターン内の同文イベントは、時刻が違えば別物として残る。"""
        a = self._ev("2026-12-05T01:00:00+00:00", "tool_call: read", '{"path": "a.py"}')
        b = self._ev("2026-12-05T01:00:01+00:00", "tool_call: read", '{"path": "b.py"}')

        assert repo.exists_identical(a) is False
        repo.insert(a)
        # 1秒後（= 同一ターンの中で2回目）は「重複」ではない
        assert repo.exists_identical(b) is False
        repo.insert(b)

        assert len(repo.get_by_session("sess_turn")) == 2

    def test_exact_resend_is_deduped(self, repo):
        """まったく同じイベント（同一時刻・同一要約）の再送は弾く。"""
        a = self._ev("2026-12-05T01:00:00+00:00", "tool_call: read", '{"path": "a.py"}')
        assert repo.exists_identical(a) is False
        repo.insert(a)
        assert repo.exists_identical(a) is True
        assert len(repo.get_by_session("sess_turn")) == 1

    def test_summary_difference_is_not_a_duplicate(self, repo):
        """同じ時刻でも要約が違えば別物（1 flush に複数イベントは普通）。"""
        a = self._ev("2026-12-05T01:00:00+00:00", "tool_call: read")
        b = self._ev("2026-12-05T01:00:00+00:00", "tool_call: edit")
        repo.insert(a)
        assert repo.exists_identical(b) is False
