"""ProspectiveWorker — 期限の来た ``agent:task`` を拾って自分で1ターン走らせる。

``agent:task``（kanban #36）: 期限が来たら自分で1ターン走らせ、走らせた後に
タグを外す（recur は次回を入れ直す）。この worker がその巡回の入口で、
``run_agent_tasks()`` が本体（``run_cycle`` からもテストからも呼べる）。

発火の精度（kanban #64/#68）:

- ``agent:task`` は ``_next_wait()`` が最短の未来期限まで眠るので、期限の
  ``prospective_min_wait_seconds``（既定 30 秒）以降に走る。未来の期限が
  1つも無い時だけ ``prospective_interval_seconds``（既定 1 時間）で起きる。
  期限を過ぎたタスクは ``OVERDUE_GRACE_HOURS``(=72h) 内なら次の巡回で拾い直す。

注意: 巡回対象は ``AppContextRegistry.personas()`` が持つ、すなわち
**一度でも HTTP/チャットでアクセスされた persona だけ**（AppContext は遅延生成）。
起動後に一度も触られない persona の期限はここでは拾わない。
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from nous.application.chat.tools.schedule import (
    AGENT_TASK_TAG,
    done_tags,
    due_agent_tasks,
    fail_count,
    fail_limit,
    next_task_wait_seconds,
    recur_of,
    retry_tags,
    run_self_turn,
)
from nous.application.workers.announce import speak_to_main
from nous.config.settings import get_settings
from nous.domain.shared.time_utils import get_now
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext
    from nous.domain.memory.entities import Memory

logger = get_logger(__name__)

TASK_DONE_EVENT = "agent.task.ran"
TASK_FAILED_EVENT = "agent.task.failed"
TASK_SPOKE_EVENT = "agent.task.spoke"
SELF_TURN_PREFIX = "[自分で決めた予定] "

# 走っている worker。``schedule_task`` が新しい期限を置いた直後に``wake``するため
# だけに持つ（worker が居なければ何もしない = テストや CLI からは無害）。
_live: ProspectiveWorker | None = None


def get_live_worker() -> ProspectiveWorker | None:
    return _live


def wake_if_running() -> bool:
    """期限が変わったことを走っている worker に伝える。走っていれば True。"""
    worker = _live
    if worker is None:
        return False
    worker.wake()
    return True


class ProspectiveWorker:
    """Sweep over due ``agent:task`` reservations."""

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        # 待機を途中で切るためだけの合図。``schedule_task`` が新しい期限を
        # 置いた直後に ``wake()`` する。これが無いと、``_next_wait()`` は
        # 眠りに入る前に一度しか計算されないので、**あとから入れた予定**は
        # 次の周期（既定 60 分）まで拾われない（実測: +1m の予定が 35 分遅れた）。
        self._poked = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        global _live
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._poked.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="prospective-worker")
        self._thread.start()
        _live = self
        logger.info("ProspectiveWorker started (interval=%ss)", self._interval())

    def wake(self) -> None:
        """次の期限が変わったことを知らせ、待機を切って計算し直させる。"""
        self._poked.set()

    def stop(self, timeout: float = 5.0) -> None:
        global _live
        self._stop_event.set()
        self._poked.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        if _live is self:
            _live = None
        logger.info("ProspectiveWorker stopped")

    def _run(self) -> None:
        while not self._stop_event.is_set():
            self._poked.wait(self._next_wait())
            self._poked.clear()
            if self._stop_event.is_set():
                break
            try:
                self.run_cycle()
            except Exception:
                logger.exception("ProspectiveWorker cycle failed")

    def _next_wait(self) -> float:
        """次の ``agent:task`` 期限までの待ち秒数（kanban #64）。

        毎時固定だと 09:00 の予定が最大 60 分遅れるので、最短の期限まで眠る。
        期限が無い・計算できない時は従来の ``interval``。``MIN_WAIT`` で下限を敷く。
        """
        from nous.application.use_cases import AppContextRegistry

        now = get_now()
        waits: list[float] = []
        for persona in AppContextRegistry.all_personas():
            try:
                ctx = AppContextRegistry.get(persona)
                result = ctx.memory_service.get_by_tags([AGENT_TASK_TAG])
            except Exception:
                continue
            if not result.is_ok:
                continue
            wait = next_task_wait_seconds(getattr(result, "value", None) or [], now)
            if wait is not None:
                waits.append(wait)
        if not waits:
            return self._interval()
        return min(self._interval(), max(self._min_wait(), min(waits)))

    @staticmethod
    def _interval() -> float:
        """期限が無い時の巡回間隔（秒）。設定を毎サイクル読み直す。"""
        return float(get_settings().workers.prospective_interval_seconds)

    @staticmethod
    def _min_wait() -> float:
        """期限ぴったりに起きるための下限（秒）。設定を毎サイクル読み直す。"""
        return float(get_settings().workers.prospective_min_wait_seconds)

    def run_cycle(self) -> None:
        """1 サイクル（手動運転・検証用に public）。"""
        self.run_agent_tasks()

    def run_agent_tasks(self) -> None:
        """期限が来た ``agent:task`` を全部拾って1ターンずつ走らせる（kanban #36）。

        ``run_cycle`` からもテストからも呼べるよう public。同期版はここで
        ``run_tick`` する（worker は素のスレッドでループを持たない。橋は
        ループと共に畳まれる）。
        """
        from nous.application.use_cases import AppContextRegistry
        from nous.application.workers.autonomy import restrict_wakeup_owners

        for persona in restrict_wakeup_owners(
            AppContextRegistry.all_personas(), get_settings().workers.wakeup_personas
        ):
            try:
                ctx = AppContextRegistry.get(persona)
                result = ctx.memory_service.get_by_tags([AGENT_TASK_TAG])
                tasks = due_agent_tasks(getattr(result, "value", None) or []) if result.is_ok else []
                if not tasks:
                    continue
                from nous.application.chat.pi_rpc_bridge import run_tick

                run_tick(self._execute_tasks(ctx, persona, tasks))
            except Exception:
                logger.exception("ProspectiveWorker: agent task sweep failed persona=%s", persona)

    async def _execute_tasks(self, ctx: AppContext, persona: str, tasks: list[Memory]) -> None:
        for task in tasks:
            try:
                text = await run_self_turn(ctx, f"{SELF_TURN_PREFIX}{task.content}")
            except Exception as e:
                self._fail(ctx, persona, task, e)
                continue
            if text is None:
                # 他のターンが走っていて実行できなかった。タグは外さず次の巡回に回す
                # （kanban #69: 空文字を成功扱いにすると予定が痩せていく）。
                logger.info("ProspectiveWorker: skipped, turn busy persona=%s key=%s", persona, task.key)
                continue
            self._speak(ctx, text, f"task={task.key}")
            try:
                self._finish(ctx, persona, task)
            except Exception as e:  # 1件の後始末失敗でそのサイクルの残タスクを落とさない
                logger.warning("ProspectiveWorker: finish failed persona=%s", persona, exc_info=True)
                self._fail(ctx, persona, task, e)

    @staticmethod
    def _speak(ctx: AppContext, text: str, ref: str = "") -> None:
        """実行結果を main チャットへ届ける（kanban #65）。失敗しても実行自体は続ける。"""
        if not text.strip() or ctx.config is None:
            return
        try:
            speak_to_main(ctx, text.strip(), ctx.config.max_stored_messages, TASK_SPOKE_EVENT, ref)
        except Exception:
            logger.warning("ProspectiveWorker: speak failed persona=%s", ctx.persona, exc_info=True)

    def _rewrite_tags(self, ctx: AppContext, persona: str, task: Memory, tags: list[str], what: str) -> bool:
        """タグを書き換える。失敗を握り潰すと、同じタスクが毎サイクル再実行される (kanban #82 B1)。"""
        result = ctx.memory_service.update_memory(task.key, tags=tags)
        if result.is_ok:
            return True
        # Success には error が無いので getattr 経由で拾う（実行時は常に Failure）
        logger.warning(
            "ProspectiveWorker: %s failed to rewrite tags persona=%s key=%s: %s",
            what,
            persona,
            task.key,
            getattr(result, "error", None),
        )
        return False

    def _finish(self, ctx: AppContext, persona: str, task: Memory) -> None:
        recur = recur_of(task)
        tags = done_tags(task, recur)
        if not self._rewrite_tags(ctx, persona, task, tags, "finish"):
            # タグが消せないまま成功扱いにすると、次サイクルで同じ発言を繰り返す。
            raise RuntimeError(f"failed to clear task tags: {task.key}")
        self._event(ctx, persona, TASK_DONE_EVENT, f"task={task.key} {task.content[:80]} (recur={recur or '-'})")

    def _fail(self, ctx: AppContext, persona: str, task: Memory, error: Exception) -> None:
        fails = fail_count(task) + 1
        limit = fail_limit(ctx.config)
        give_up = fails >= limit
        tags = done_tags(task, None) if give_up else retry_tags(task, fails)
        # 失敗カウンタが書けないと上限に永久に届かないので、少なくとも警告は残す。
        self._rewrite_tags(ctx, persona, task, tags, f"fail ({fails}/{limit})")
        summary = f"task={task.key} {task.content[:60]} ({fails}/{limit}) {type(error).__name__}: {error}"
        self._event(ctx, persona, TASK_FAILED_EVENT, summary)
        logger.warning("ProspectiveWorker: task failed persona=%s %s", persona, summary)

    @staticmethod
    def _event(ctx: AppContext, persona: str, event_type: str, summary: str) -> None:
        from nous.domain.memory.session_event import SessionEvent
        from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

        try:
            SessionEventRepository(ctx.connection).insert(
                SessionEvent(
                    session_id="prospective_worker",
                    persona=persona,
                    event_type=event_type,
                    timestamp=get_now(),
                    summary=summary[:200],
                )
            )
        except Exception:
            logger.debug("ProspectiveWorker: failed to record %s", event_type, exc_info=True)
