"""内部ターン（pi 拡張が ``internal: true`` を載せた turn.completed）は記録しない。

kanban #248/#252: pi 拡張は nous の内部ターン（activity/proactive/self）を知らない
（pi 側のセッション ID は独自）。本体は印を付けて渡し、拡張が ``internal: true`` を
載せる。ingest はその ``user_text`` を保存せず、最終発言時刻も記憶抽出も動かさない。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from tests.unit.test_events_ingest_body import _make_env, _post_events, _post_with_event

pytestmark = pytest.mark.unit

INTERNAL_PROMPT = "今 2026-12-06 10:55、7443分ひとりでいる。"


def _internal_turn() -> dict:
    return {
        "type": "turn.completed",
        "summary": "turn: 7443分ひとりでいる",
        "detail": {"user_text": INTERNAL_PROMPT, "assistant_text": "<silent>"},
        "metadata": None,
        "internal": True,
    }


class TestInternalTurnIsIgnored:
    def test_internal_turn_is_not_inserted(self) -> None:
        env = _make_env()
        status, j, ev = _post_with_event(env, _internal_turn())

        assert status == 200, j
        assert j.get("count") == 0
        assert ev is None, "内部ターンの user_text が session_events に残っている"

    def test_internal_turn_does_not_record_conversation_time(self) -> None:
        env = _make_env()
        _post_with_event(env, _internal_turn())

        env.ctx.persona_service.record_conversation_time.assert_not_called()

    def test_internal_turn_does_not_run_memory_extraction(self) -> None:
        env = _make_env()
        with patch(
            "nous.application.hooks.memory_extraction.run_hook_extraction", new=AsyncMock()
        ) as extraction:
            status, j, _ = _post_with_event(env, _internal_turn())

        assert status == 200, j
        extraction.assert_not_called()

    def test_mixed_batch_records_only_the_user_turn(self) -> None:
        """内部ターンと本物の対話が混ざっても、対話だけが記録される。"""
        env = _make_env()
        status, j, _ = _post_events(
            env,
            [
                _internal_turn(),
                {
                    "type": "turn.completed",
                    "summary": "turn: おはよう",
                    "detail": {"user_text": "おはよう", "assistant_text": "おはよう"},
                },
            ],
        )

        assert status == 200, j
        assert j.get("count") == 1
        env.ctx.persona_service.record_conversation_time.assert_called_once_with("herta-test")


class TestNonInternalTurnIsStillRecorded:
    def test_missing_flag_means_user_turn(self) -> None:
        """``internal`` が無い（旧拡張）は従来どおり記録する。"""
        env = _make_env()
        status, j, ev = _post_with_event(
            env, {"type": "turn.completed", "summary": "turn: a", "detail": {"user_text": "a"}}
        )

        assert status == 200, j
        assert j.get("count") == 1
        assert ev is not None
