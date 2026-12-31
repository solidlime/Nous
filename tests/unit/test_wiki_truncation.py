"""wiki/journal 生成の max_tokens 途切れ対策。

finish_reason を収集し、既定の max_tokens（80000）で生成する。途切れたら同じ予算で再試行し、
再試行後も途切れたら日記は書かず副作用も走らせず、監査イベントに truncated を残す。
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from nous.application.workers.wiki_worker import WikiWorker
from nous.domain.memory.entities import Memory
from nous.infrastructure.llm.base import DoneEvent, TextDeltaEvent
from nous.infrastructure.llm.text_utils import CollectedText, collect_text_with_usage
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository
from nous.infrastructure.wiki.store import WikiStore

JST = ZoneInfo("Asia/Tokyo")
PERSONA = "test_trunc"
NOW = datetime(2026, 11, 9, 23, 0, tzinfo=JST)
SLUG = "journal-2026-11-09"
BODY = "## やったこと\n\n- 日記を書いた"


class FakeProvider:
    def __init__(self, text: str, finish_reason: str) -> None:
        self.text = text
        self.finish_reason = finish_reason

    async def stream(self, **_kwargs):
        yield TextDeltaEvent(content=self.text)
        yield DoneEvent(full_content=self.text, finish_reason=self.finish_reason, usage={"total_tokens": 10})


def test_collect_text_with_usage_keeps_finish_reason() -> None:
    result = asyncio.run(
        collect_text_with_usage(
            FakeProvider("cut off", "length"),
            messages=[],
            max_tokens=100,
        )
    )
    assert result.text == "cut off"
    assert result.finish_reason == "length"


def _settings(tmp_path) -> MagicMock:
    from nous.config.settings import WikiConfig

    s = MagicMock()
    s.wiki = WikiConfig(enabled=True)
    s.data_root = str(tmp_path)
    return s


def _mem(key: str, ts: datetime) -> Memory:
    return Memory(
        key=key,
        content=f"{key} の記憶内容。日記の材料になる本文。",
        created_at=ts,
        updated_at=ts,
        importance=0.6,
        kind="semantic",
        source_type="user_stated",
        lifecycle_status="active",
        tags=[],
    )


def _setup(tmp_path, monkeypatch=None):
    conn = SQLiteConnection(data_dir=str(tmp_path), persona=PERSONA)
    conn.initialize_schema()
    repo = SQLiteMemoryRepository(conn)
    repo.save(_mem("a", datetime(2026, 11, 9, 10, 0, tzinfo=JST)))
    ctx = SimpleNamespace(memory_repo=repo, connection=conn)
    worker = WikiWorker(_settings(tmp_path))
    worker._cfg = worker._cfg.model_copy(
        update={
            "api_key": "test-key",
            "journal_enabled": True,
            "journal_decision_enabled": False,
            "journal_apply_state": False,
            "journal_tomorrow_tasks": False,
            "life_enabled": False,
        }
    )
    worker.vector_enabled = False
    if monkeypatch is not None:
        monkeypatch.setattr(
            "nous.infrastructure.llm.factory.get_provider",
            lambda *a, **k: object(),
        )
    return conn, repo, worker, ctx


def _events(conn) -> list[tuple[str, str, dict]]:
    rows = conn.get_memory_db().execute("SELECT event_type, summary, detail FROM session_events ORDER BY id").fetchall()
    return [(r["event_type"], r["summary"], json.loads(r["detail"]) if r["detail"] else {}) for r in rows]


def test_journal_retries_truncated_with_default_max_tokens(tmp_path, monkeypatch) -> None:
    conn, _repo, worker, ctx = _setup(tmp_path, monkeypatch)
    budgets: list[int] = []
    responses = [
        CollectedText("## やったこと\n\n- 途中で", {"total_tokens": 1}, 0, "length"),
        CollectedText(BODY, {"total_tokens": 2}, 0, "stop"),
    ]

    async def fake_collect(_provider, **kwargs):
        budgets.append(kwargs["max_tokens"])
        return responses[len(budgets) - 1]

    monkeypatch.setattr("nous.infrastructure.llm.text_utils.collect_text_with_usage", fake_collect)
    store = WikiStore(tmp_path, PERSONA)
    writes: list[str] = []
    orig_write = store.write_page

    def spy_write(*args, **kwargs):
        writes.append(args[0])
        return orig_write(*args, **kwargs)

    store.write_page = spy_write
    try:
        result = worker._compile_journal(ctx, PERSONA, store, NOW)
        assert result == ["a"]
        assert budgets == [80000, 80000]
        assert writes == [SLUG]
        page = store.read_page(SLUG)
        assert page.is_ok
        assert page.value.body.startswith("## やったこと")
        assert worker._last_llm["finish_reason"] == "stop"
        assert worker._last_llm["truncated"] is False
    finally:
        conn.close()


def test_journal_double_truncation_writes_nothing(tmp_path, monkeypatch) -> None:
    conn, repo, worker, ctx = _setup(tmp_path, monkeypatch)
    budgets: list[int] = []

    async def fake_collect(_provider, **kwargs):
        budgets.append(kwargs["max_tokens"])
        return CollectedText("## 途中", {"total_tokens": 1}, 0, "length")

    monkeypatch.setattr("nous.infrastructure.llm.text_utils.collect_text_with_usage", fake_collect)
    side_effects: list[str] = []
    worker._apply_journal_state = lambda *a, **k: side_effects.append("state")
    worker._schedule_tomorrow = lambda *a, **k: side_effects.append("tomorrow")
    worker._save_carry = lambda *a, **k: side_effects.append("carry")
    store = WikiStore(tmp_path, PERSONA)
    writes: list[str] = []
    orig_write = store.write_page

    def spy_write(*args, **kwargs):
        writes.append(args[0])
        return orig_write(*args, **kwargs)

    store.write_page = spy_write
    try:
        result = worker._compile_journal(ctx, PERSONA, store, NOW)
        assert result == []
        assert budgets == [80000, 80000]
        assert writes == []
        assert store.list_slugs() == []
        assert side_effects == []
        assert repo.find_all().value  # 源記憶は消さない
        events = _events(conn)
        truncated = [(s, d) for _t, s, d in events if "truncated" in s]
        assert len(truncated) == 1
        summary, detail = truncated[0]
        assert summary.startswith("error: journal truncated")
        assert detail["finish_reason"] == "length"
        assert detail["truncated"] is True
        assert detail["attempt"] == 1
        assert detail["max_tokens"] == 80000
    finally:
        conn.close()


def test_topic_ask_and_parse_retries_length_even_if_json_parses(tmp_path, monkeypatch) -> None:
    conn, repo, worker, ctx = _setup(tmp_path, monkeypatch)
    worker._cfg = worker._cfg.model_copy(update={"journal_enabled": False})
    for key in ("a0", "a1", "a2"):
        tagged = _mem(key, datetime(2026, 11, 9, 10, 0, tzinfo=JST))
        tagged.tags = ["project:nous"]
        repo.save(tagged)
    page_json = json.dumps(
        {
            "pages": [
                {
                    "slug": "project-nous-memory",
                    "title": "NOUS の記憶設計",
                    "body": "## 概要 記憶は SQLite が正。",
                    "sources": ["a0", "a1"],
                }
            ]
        },
        ensure_ascii=False,
    )
    budgets: list[int] = []
    responses = [
        CollectedText(page_json, {"total_tokens": 1}, 0, "length"),
        CollectedText(page_json, {"total_tokens": 2}, 0, "stop"),
    ]

    async def fake_collect(_provider, **kwargs):
        budgets.append(kwargs["max_tokens"])
        return responses[len(budgets) - 1]

    monkeypatch.setattr("nous.infrastructure.llm.text_utils.collect_text_with_usage", fake_collect)
    try:
        worker._compile_persona(ctx, PERSONA)
        assert budgets == [80000, 80000]
        assert WikiStore(tmp_path, PERSONA).read_page("project-nous-memory").is_ok
        recovered = [(s, d) for _t, s, d in _events(conn) if s.startswith("recovered:")]
        assert len(recovered) == 1
        assert recovered[0][1]["max_tokens"] == 80000
        assert recovered[0][1]["finish_reason"] == "stop"
    finally:
        conn.close()


def test_journal_uses_configured_max_tokens(tmp_path, monkeypatch) -> None:
    conn, _repo, worker, ctx = _setup(tmp_path, monkeypatch)
    worker._cfg = worker._cfg.model_copy(update={"max_tokens": 12345})
    budgets: list[int] = []

    async def fake_collect(_provider, **kwargs):
        budgets.append(kwargs["max_tokens"])
        return CollectedText(BODY, {"total_tokens": 1}, 0, "stop")

    monkeypatch.setattr("nous.infrastructure.llm.text_utils.collect_text_with_usage", fake_collect)
    try:
        result = worker._compile_journal(ctx, PERSONA, WikiStore(tmp_path, PERSONA), NOW)
        assert result == ["a"]
        assert budgets == [12345]
    finally:
        conn.close()
