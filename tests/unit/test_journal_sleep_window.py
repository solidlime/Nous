"""日記から起こす静穏時間（autonomy_quiet_hours）の検証（kanban #157）。"""

from __future__ import annotations

import json

from nous.application.wiki.journal import (
    _TOMORROW_PROMPT,
    JournalMixin,
    _apply_quiet_hours,
    _parse_sleep_window,
)
from nous.domain.config.chat_config import ChatConfig, ChatConfigFileRepository


class TestParseSleepWindow:
    """LLM の sleep 候補の検証。"""

    def test_normalizes_single_digit_hour(self):
        assert _parse_sleep_window({"from": "2:00", "to": "08:30"}) == ("02:00", "08:30")

    def test_allows_crossing_midnight(self):
        assert _parse_sleep_window({"from": "23:30", "to": "06:00"}) == ("23:30", "06:00")

    def test_rejects_same_from_and_to(self):
        assert _parse_sleep_window({"from": "02:00", "to": "02:00"}) is None

    def test_rejects_invalid_hour(self):
        assert _parse_sleep_window({"from": "24:00", "to": "08:00"}) is None

    def test_rejects_invalid_minute(self):
        assert _parse_sleep_window({"from": "02:60", "to": "08:00"}) is None

    def test_rejects_missing_key(self):
        assert _parse_sleep_window({"from": "02:00"}) is None

    def test_rejects_none(self):
        assert _parse_sleep_window(None) is None

    def test_rejects_string(self):
        assert _parse_sleep_window("02:00-08:30") is None


class TestApplyQuietHours:
    """config.json への書き戻し。"""

    def _repo(self, tmp_path) -> ChatConfigFileRepository:
        repo = ChatConfigFileRepository(str(tmp_path))
        repo.save(ChatConfig(persona="p1"))
        return repo

    def _content(self, tmp_path) -> dict:
        with open(tmp_path / "persona" / "p1" / "config.json", encoding="utf-8") as f:
            return json.load(f)

    def test_writes_window(self, tmp_path):
        repo = self._repo(tmp_path)
        assert _apply_quiet_hours("p1", ("02:00", "08:30"), str(tmp_path)) == "02:00-08:30"
        assert repo.get("p1").autonomy_quiet_hours == "02:00-08:30"

    def test_idempotent_second_call_writes_nothing(self, tmp_path):
        self._repo(tmp_path)
        _apply_quiet_hours("p1", ("02:00", "08:30"), str(tmp_path))
        before = self._content(tmp_path)
        assert _apply_quiet_hours("p1", ("02:00", "08:30"), str(tmp_path)) is None
        assert self._content(tmp_path) == before

    def test_keeps_other_keys(self, tmp_path):
        repo = self._repo(tmp_path)
        cfg = repo.get("p1")
        cfg.autonomy_enabled = False
        repo.save(cfg)
        _apply_quiet_hours("p1", ("23:30", "06:00"), str(tmp_path))
        cfg = repo.get("p1")
        assert cfg.autonomy_quiet_hours == "23:30-06:00"
        assert cfg.autonomy_enabled is False


def test_tomorrow_prompt_asks_for_sleep():
    assert "sleep" in _TOMORROW_PROMPT


class _Stub(JournalMixin):
    """_apply_sleep が使うホスト側の最小実装。"""

    def __init__(self):
        self.events: list[str] = []

    def _record_event(self, ctx, persona, summary, detail, *, event_type="default"):
        self.events.append(summary)


def test_apply_sleep_ignores_invalid_candidate_without_raising():
    stub = _Stub()
    stub._apply_sleep(None, {"from": "02:00"}, "p1")
    assert stub.events == []
