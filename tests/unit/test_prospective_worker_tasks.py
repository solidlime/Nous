"""ProspectiveWorker の agent:task 実行（kanban #36）のテスト。"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from nous.application.chat.tools import schedule
from nous.application.workers import prospective_worker
from nous.domain.config.chat_config import ChatConfig
from nous.domain.memory.cue import time_cue_tag
from nous.domain.memory.entities import Memory
from nous.domain.shared.result import Failure, Success
from nous.domain.shared.time_utils import get_now
from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

PERSONA = "test"


def _memory(tags: list[str], content: str = "日記を書く") -> Memory:
    now = get_now()
    return Memory(key="mem_1", content=content, created_at=now, updated_at=now, tags=list(tags))


@pytest.fixture
def ctx(sqlite_conn):
    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx.connection = sqlite_conn
    ctx.config = ChatConfig()
    ctx.memory_service.update_memory = MagicMock(return_value=Success(_memory([])))
    return ctx


@pytest.fixture
def worker(monkeypatch, ctx):
    from nous.application.use_cases import AppContextRegistry

    monkeypatch.setattr(AppContextRegistry, "all_personas", classmethod(lambda cls: [PERSONA]))
    monkeypatch.setattr(AppContextRegistry, "get", classmethod(lambda cls, persona: ctx))
    turn = AsyncMock(return_value="")
    monkeypatch.setattr(prospective_worker, "run_self_turn", turn)
    return prospective_worker.ProspectiveWorker(), turn


def _due_tags() -> list[str]:
    return [schedule.AGENT_TASK_TAG, time_cue_tag(get_now() - timedelta(minutes=1))]


def _events(ctx) -> list[str]:
    return [e.event_type for e in SessionEventRepository(ctx.connection).get_by_persona(PERSONA, limit=20)]


class TestRunAgentTasks:
    def test_one_shot_runs_once_and_drops_tag(self, worker, ctx) -> None:
        w, turn = worker
        task = _memory(_due_tags(), "日記を書く")
        ctx.memory_service.get_by_tags.return_value = Success([task])

        w.run_agent_tasks()

        turn.assert_awaited_once()
        assert turn.await_args.args[1] == "[自分で決めた予定] 日記を書く"
        ctx.memory_service.update_memory.assert_called_once_with("mem_1", tags=[])
        assert "agent.task.ran" in _events(ctx)

    def test_future_task_is_not_run(self, worker, ctx) -> None:
        w, turn = worker
        future = _memory([schedule.AGENT_TASK_TAG, time_cue_tag(get_now() + timedelta(hours=2))])
        ctx.memory_service.get_by_tags.return_value = Success([future])

        w.run_agent_tasks()

        turn.assert_not_awaited()
        ctx.memory_service.update_memory.assert_not_called()

    def test_recur_reinserts_next_cue(self, worker, ctx) -> None:
        w, _turn = worker
        tomorrow = get_now() + timedelta(days=1)
        task = _memory([*_due_tags(), "cue:recur:daily"])
        ctx.memory_service.get_by_tags.return_value = Success([task])

        w.run_agent_tasks()

        tags = ctx.memory_service.update_memory.call_args.kwargs["tags"]
        assert tags[0] == schedule.AGENT_TASK_TAG
        assert tags[1].startswith("cue:time:")
        deadline = schedule.parse_deadline(tags[1][len("cue:time:") :])
        assert deadline is not None
        assert deadline > tomorrow - timedelta(minutes=5)
        assert "cue:recur:daily" in tags

    def test_failure_keeps_task_and_counts(self, worker, ctx) -> None:
        w, turn = worker
        turn.side_effect = RuntimeError("llm down")
        ctx.memory_service.get_by_tags.return_value = Success([_memory(_due_tags())])

        w.run_agent_tasks()

        tags = ctx.memory_service.update_memory.call_args.kwargs["tags"]
        assert schedule.AGENT_TASK_TAG in tags
        assert "agent:task:fail:1" in tags
        assert "agent.task.failed" in _events(ctx)

    def test_third_failure_gives_up(self, worker, ctx) -> None:
        w, turn = worker
        turn.side_effect = RuntimeError("llm down")
        task = _memory([*_due_tags(), "agent:task:fail:2"])
        ctx.memory_service.get_by_tags.return_value = Success([task])

        w.run_agent_tasks()

        assert ctx.memory_service.update_memory.call_args.kwargs["tags"] == []
        summary = SessionEventRepository(ctx.connection).get_by_persona(PERSONA, limit=5)[0].summary
        assert "(3/3)" in summary

    def test_no_due_tasks_does_nothing(self, worker, ctx) -> None:
        w, turn = worker
        ctx.memory_service.get_by_tags.return_value = Success([])

        w.run_agent_tasks()

        turn.assert_not_awaited()
        ctx.memory_service.update_memory.assert_not_called()


class TestSpeakResult:
    """kanban #65: 実行結果を main チャットへ流す。"""

    def test_result_is_spoken_to_main(self, worker, ctx, monkeypatch) -> None:
        w, turn = worker
        turn.return_value = "日記を書いたよ。"
        spoken: list[tuple[str, str]] = []
        monkeypatch.setattr(
            prospective_worker, "speak_to_main", lambda _ctx, text, _n, _t, ref="": spoken.append((text, ref))
        )
        ctx.memory_service.get_by_tags.return_value = Success([_memory(_due_tags())])

        w.run_agent_tasks()

        assert spoken == [("日記を書いたよ。", "task=mem_1")]
        assert "agent.task.ran" in _events(ctx)
        # 実行ログ側にも同じ相関子が入る（突き合わせられる。kanban #69）
        ran = next(
            e
            for e in SessionEventRepository(ctx.connection).get_by_persona(PERSONA, limit=20)
            if e.event_type == "agent.task.ran"
        )
        assert ran.summary.startswith("task=mem_1")

    def test_empty_result_does_not_speak(self, worker, ctx, monkeypatch) -> None:
        w, _turn = worker
        spoken: list[tuple[str, str]] = []
        monkeypatch.setattr(
            prospective_worker, "speak_to_main", lambda _ctx, text, _n, _t, ref="": spoken.append((text, ref))
        )
        ctx.memory_service.get_by_tags.return_value = Success([_memory(_due_tags())])

        w.run_agent_tasks()

        assert spoken == []

    def test_speak_failure_does_not_block_finish(self, worker, ctx, monkeypatch) -> None:
        w, turn = worker
        turn.return_value = "やった。"

        def boom(*_args, **_kwargs):
            raise RuntimeError("hub down")

        monkeypatch.setattr(prospective_worker, "speak_to_main", boom)
        ctx.memory_service.get_by_tags.return_value = Success([_memory(_due_tags())])

        w.run_agent_tasks()

        assert ctx.memory_service.update_memory.call_args.kwargs["tags"] == []


class TestSkippedTurn:
    """kanban #69: 実行できなかった予定を消費しない。"""

    def test_busy_turn_leaves_task_untouched(self, worker, ctx, monkeypatch) -> None:
        w, turn = worker
        turn.return_value = None
        spoken: list[tuple[str, str]] = []
        monkeypatch.setattr(
            prospective_worker, "speak_to_main", lambda _ctx, text, _n, _t, ref="": spoken.append((text, ref))
        )
        ctx.memory_service.get_by_tags.return_value = Success([_memory(_due_tags())])

        w.run_agent_tasks()

        ctx.memory_service.update_memory.assert_not_called()
        assert spoken == []
        assert "agent.task.ran" not in _events(ctx)


class TestNextWait:
    """kanban #64: 毎時巡回をやめ、次の期限まで眠る。"""

    def test_nearest_future_deadline_wins(self) -> None:
        now = get_now()
        near = _memory([schedule.AGENT_TASK_TAG, time_cue_tag(now + timedelta(minutes=5))])
        far = _memory([schedule.AGENT_TASK_TAG, time_cue_tag(now + timedelta(hours=3))])

        wait = schedule.next_task_wait_seconds([far, near], now)

        assert wait is not None
        assert 240 <= wait <= 300

    def test_overdue_or_missing_deadline_returns_none(self) -> None:
        now = get_now()
        past = _memory([schedule.AGENT_TASK_TAG, time_cue_tag(now - timedelta(minutes=1))])
        no_cue = _memory([schedule.AGENT_TASK_TAG])
        other = _memory([time_cue_tag(now + timedelta(minutes=5))])

        assert schedule.next_task_wait_seconds([past, no_cue, other], now) is None

    def test_worker_wait_is_clamped_to_interval_and_minimum(self, worker, ctx, monkeypatch) -> None:
        w, _turn = worker
        ctx.memory_service.get_by_tags.return_value = Success([_memory([schedule.AGENT_TASK_TAG])])

        monkeypatch.setattr(prospective_worker, "next_task_wait_seconds", lambda *_a: 5.0)
        assert w._next_wait() == w._min_wait()

        monkeypatch.setattr(prospective_worker, "next_task_wait_seconds", lambda *_a: 7200.0)
        assert w._next_wait() == 3600.0

        monkeypatch.setattr(prospective_worker, "next_task_wait_seconds", lambda *_a: None)
        assert w._next_wait() == 3600.0

    def test_worker_wakes_before_the_hour_for_near_deadline(self, worker, ctx) -> None:
        w, _turn = worker
        soon = _memory([schedule.AGENT_TASK_TAG, time_cue_tag(get_now() + timedelta(minutes=5))])
        ctx.memory_service.get_by_tags.return_value = Success([soon])

        assert 200 <= w._next_wait() <= 301


class TestTagRewriteFailure:
    """タグ書き換えの失敗を成功扱いにしない（kanban #82 B1）。

    タグが消えないまま done を記録すると、同じ予定が次サイクルも due として拾われ、
    同じ発言を main に繰り返す（LLM 課金も無限に回る）。
    """

    def test_finish_raises_when_tag_rewrite_fails(self, worker, ctx) -> None:
        w, _turn = worker
        ctx.memory_service.update_memory = MagicMock(return_value=Failure(RuntimeError("db down")))

        with pytest.raises(RuntimeError):
            w._finish(ctx, PERSONA, _memory([]))

    def test_sweep_records_failure_instead_of_done(self, worker, ctx) -> None:
        w, turn = worker
        turn.return_value = "散歩してきた"
        ctx.memory_service.get_by_tags.return_value = Success([_memory(_due_tags())])
        ctx.memory_service.update_memory = MagicMock(return_value=Failure(RuntimeError("db down")))

        w.run_agent_tasks()

        events = _events(ctx)
        assert prospective_worker.TASK_DONE_EVENT not in events
        assert prospective_worker.TASK_FAILED_EVENT in events


class TestWakeOnNewDeadline:
    """眠りに入った後に置かれた期限を拾えること。

    `_next_wait()` は待機の**前**に一度だけ計算される。`schedule_task` が
    あとから期限を置いても待機は切られないので、次の周期（既定 60 分）まで
    拾われなかった。実測では `+1m` の予定が 35 分遅れた（2026-12-04）。
    """

    def test_wake_interrupts_wait(self, worker) -> None:
        w, _turn = worker
        woke = w._poked.wait(0.3)  # 合図が無いので 0.3 秒で False
        assert woke is False

        w.wake()
        assert w._poked.wait(0.1) is True

    def test_stop_also_releases_the_wait(self, worker) -> None:
        w, _turn = worker
        w.stop(timeout=0.2)
        # stop が `_poked` を立てないと、待機中の thread が join に応じない
        assert w._poked.is_set()

    def test_schedule_task_wakes_running_worker(self, ctx, monkeypatch) -> None:
        """`schedule_task` が走っている worker を起こすこと（配線の検査）。"""
        w = prospective_worker.ProspectiveWorker()
        monkeypatch.setattr(prospective_worker, "_live", w)
        w._poked.clear()

        ctx.memory_service.create_memory = AsyncMock(
            return_value=Success(_memory(_due_tags()))
        )
        asyncio.run(schedule.schedule_task(ctx, "+1m", "猫の絵を描く"))
        assert w._poked.is_set(), "worker の待機が切られていない（次の周期まで拾われない）"

    def test_schedule_task_is_harmless_without_worker(self, monkeypatch) -> None:
        monkeypatch.setattr(prospective_worker, "_live", None)
        assert prospective_worker.wake_if_running() is False
