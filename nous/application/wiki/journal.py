"""日記（journal）編纂 — WikiWorker から移設した日記担当の mixin。

計画書: ``docs/archive/superpowers/plans/2026-11-07-wiki-dreaming.md`` §4.2 の日記パート。

``WikiWorker`` が継承する。``_cfg`` / ``_settings`` / ``vector_enabled`` / ``_last_llm`` と
``_record_event`` / ``_ask_text`` はホスト（``WikiWorker``）側が提供する。
移設のみでロジックは変えていない。

定数とプロンプト雛形は :mod:`nous.application.wiki.journal_prompts`、補助関数は
:mod:`nous.application.wiki.journal_helpers` へ分割した。本モジュールは既存の import 経路を
保つ互換の再輸出シムも兼ねる（``__all__`` 参照）。
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, time, timedelta, tzinfo
from typing import TYPE_CHECKING

from nous.application.wiki import vector_index
from nous.application.wiki.journal_helpers import (
    _activity_line,
    _apply_quiet_hours,
    _aware,
    _clip,
    _create_carry,
    _create_scheduled,
    _frontmatter_bytes,
    _hash_of,
    _is_pending_task,
    _journal_day,
    _merge_activity,
    _normalize_task,
    _parse_journal_decision,
    _parse_json_object,
    _parse_life,
    _parse_sleep_window,
    _plan_tomorrow,
    _section_lines,
    _strip_code_fence,
)
from nous.application.wiki.journal_prompts import (
    _CARRY_MAX,
    _CARRY_SECTION,
    _CARRY_TAG,
    _CARRY_TTL_DAYS,
    _CHARACTER_CHARS,
    _CONTENT_PREVIEW_CHARS,
    _DECISION_ACTIVITY_CHARS,
    _DECISION_EVENTS,
    _DECISION_MEMORY_LINES,
    _DECISION_REASON_CHARS,
    _DONE_TAG,
    _EXISTING_LIST_LIMIT,
    _JOURNAL_DECISION_PROMPT,
    _JOURNAL_DECISIONS,
    _JOURNAL_PROMPT,
    _JOURNAL_SLUG_PREFIX,
    _LIFE_LINE_CHARS,
    _LIFE_PROMPT,
    _STATE_PROMPT,
    _TASK_PROMPT_MAX,
    _TODO_TAG,
    _TOMORROW_BODY_CHARS,
    _TOMORROW_PROMPT,
)
from nous.application.wiki.questions import find_open_questions
from nous.domain.config.agent_yaml import load_agent_yaml
from nous.domain.memory.cue import time_cue_tag
from nous.domain.shared.result import Failure, Success
from nous.domain.value_objects import normalize_emotion, normalize_importance
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from nous.config.settings import Settings, WikiConfig
    from nous.domain.memory.entities import Memory
    from nous.infrastructure.wiki.store import WikiPage, WikiStore

logger = get_logger(__name__)

__all__ = [
    "JournalMixin",
    # 定数・プロンプト雛形（journal_prompts）
    "_CARRY_MAX",
    "_CARRY_SECTION",
    "_CARRY_TAG",
    "_CARRY_TTL_DAYS",
    "_CHARACTER_CHARS",
    "_CONTENT_PREVIEW_CHARS",
    "_DECISION_ACTIVITY_CHARS",
    "_DECISION_EVENTS",
    "_DECISION_MEMORY_LINES",
    "_DECISION_REASON_CHARS",
    "_DONE_TAG",
    "_EXISTING_LIST_LIMIT",
    "_JOURNAL_DECISION_PROMPT",
    "_JOURNAL_DECISIONS",
    "_JOURNAL_PROMPT",
    "_JOURNAL_SLUG_PREFIX",
    "_LIFE_LINE_CHARS",
    "_LIFE_PROMPT",
    "_STATE_PROMPT",
    "_TASK_PROMPT_MAX",
    "_TODO_TAG",
    "_TOMORROW_BODY_CHARS",
    "_TOMORROW_PROMPT",
    # 補助関数（journal_helpers）
    "_activity_line",
    "_apply_quiet_hours",
    "_aware",
    "_clip",
    "_create_carry",
    "_create_scheduled",
    "_frontmatter_bytes",
    "_hash_of",
    "_is_pending_task",
    "_journal_day",
    "_merge_activity",
    "_normalize_task",
    "_parse_json_object",
    "_parse_journal_decision",
    "_parse_life",
    "_parse_sleep_window",
    "_plan_tomorrow",
    "_section_lines",
    "_strip_code_fence",
]


async def _run_with_drain(coro):
    """Run a memory-creation coroutine and wait for its background tasks before loop close."""
    from nous.domain.memory.service import drain_background_tasks

    try:
        return await coro
    finally:
        await drain_background_tasks(timeout=10.0)


class JournalMixin:
    """日記の編纂と日記からの状態反映（``WikiWorker`` の mixin）。"""

    if TYPE_CHECKING:
        # ホスト（WikiWorker）が提供する属性・メソッドの型宣言（mixin 公式パターン）。
        _cfg: WikiConfig
        _settings: Settings
        _last_llm: dict | None
        _chat_config: object | None
        _llm_attempts: int
        vector_enabled: bool

        def _record_event(
            self, ctx, persona: str, summary: str, detail: dict | None, *, event_type: str = ...
        ) -> None: ...

        def _ask_text(self, prompt: str, boost: int = 0) -> str | None: ...

    def _compile_journal(self, ctx, persona: str, store: WikiStore, now: datetime) -> list[str]:
        """当日（JST）の記憶を 1 ページの日記にまとめる。取り込んだ sources を返す。

        同じ日に 2 回走っても ``journal-YYYY-MM-DD`` の上書きで 1 ページのまま。
        失敗は監査に残してサイクルは続ける（日記は編纂の前提条件ではない）。
        """
        if not self._cfg.journal_enabled:
            return []
        day = _journal_day(now, self._cfg.run_at_hour)
        start, end = self._journal_window(day, now.tzinfo, now)
        try:
            memories = self._journal_memories(ctx, start, end, now.tzinfo)
            activity = self._journal_activity(ctx, persona, start, end, now.tzinfo)
            questions = find_open_questions(ctx)[: self._cfg.max_open_questions]
            # 記憶が 0 件でも、その日の営みが読めれば日記は作る（活動だけの日がある）。
            if not memories and not activity:
                return []
            slug = f"{_JOURNAL_SLUG_PREFIX}{day.isoformat()}"
            title = f"{day.isoformat()} の記録"
            existed = store.read_page(slug).is_ok
            # 源記憶は物理削除されるので、2 回目サイクルでは材料が 0 件になる。
            # その状態で書き直すと痩せた日記で上書きするので、既存ページを残す。
            # 未実行の予定は消化されずに残るので usable で数える（予定だけの 2 回目で
            # 本文を痩せさせない・状態を 2 度適用しない）。
            usable = [m for m in memories if not _is_pending_task(m)]
            if existed and not usable:
                return []
            # 本文を作る前に 1 回だけ「書くか」を本人に聞く（skip/defer の日は本文の LLM を
            # 回さない・翌日ぶんも積まない）。判断が壊れていれば write に倒れる。
            decision, reason = self._journal_decision(persona, day, now, memories, activity)
            if decision in _DECISION_EVENTS:
                self._record_event(
                    ctx,
                    persona,
                    f"{decision} {slug}" + (f": {reason}" if reason else ""),
                    {"slug": slug, "day": day.isoformat(), "reason": reason, **(self._last_llm or {})},
                    event_type=_DECISION_EVENTS[decision],
                )
                return []
            # 人物設定から起こした暮らしを実ログに混ぜる（記憶にも sources にも入れない）。
            # 2 回目サイクルの判定より後に置くのは、暮らしの再生成で日記を書き換えないため。
            life = self._journal_life(ctx, persona, day, activity)
            activity = _merge_activity(activity, life)
            if not memories and not activity:
                return []
            # sources は候補（その日の記憶）からだけ作る。LLM に選ばせない。
            # 営み（session_events）は記憶ではないので sources には入れない。
            # 未実行の予定は source にしない（消化されて物理削除されると発火前に消える）。
            sources = tuple(m.key for m in usable)
            tag = day.strftime("%Y-%m")
            # 本文予算は「frontmatter を引いた残り」。write_page は frontmatter 込みで
            # max_page_bytes を見るので、sources が多い日は本文を減らさないと必ず落ちる。
            budget = self._cfg.max_page_bytes - _frontmatter_bytes(slug, title, sources, tag)
            definition = load_agent_yaml(self._settings.data_root, persona)
            persona_name = (definition.name if definition is not None else "") or persona
            prompt = self._build_journal_prompt(
                day,
                memories,
                store.list_pages(),
                now,
                persona=persona,
                persona_name=persona_name,
                activity=activity,
                max_bytes=budget,
                questions=questions,
            )
            raw: str | None = None
            truncated = False
            attempt = 0
            for attempt in range(self._llm_attempts):
                raw = self._ask_text(prompt, boost=attempt)
                truncated = bool((self._last_llm or {}).get("truncated"))
                if not truncated:
                    break
                if attempt + 1 < self._llm_attempts:
                    logger.warning(
                        "WikiWorker: journal %s truncated (finish_reason=%s, attempt %d) — retrying",
                        slug,
                        (self._last_llm or {}).get("finish_reason", ""),
                        attempt + 1,
                    )
            if truncated:
                last = self._last_llm or {}
                reason = last.get("finish_reason", "")
                self._record_event(
                    ctx,
                    persona,
                    f"error: journal truncated {slug}: finish_reason={reason} (attempt {attempt + 1})",
                    {
                        "slug": slug,
                        "day": day.isoformat(),
                        "attempt": attempt,
                        "finish_reason": reason,
                        **last,
                    },
                )
                return []
            body = _strip_code_fence(raw or "")
            if not body:
                raise ValueError("llm returned no journal body")
            # 副作用は「本文ができた」時点で即座に走らせる。ページの保存より前に置くのは、
            # 保存が失敗（予算超過・disk・write_page の拒否）しても状態反映と翌日予定を
            # 落とさないため。両方とも内部で try/except を持つので、ここで落ちても
            # 本文の保存は妨げない（計画書 12.5.5 の副作用の分離）。
            self._apply_journal_state(ctx, persona, slug, memories, body)
            self._schedule_tomorrow(ctx, persona, body, now)
            written = store.write_page(
                slug, title, body, sources=sources, tags=("journal", tag), max_bytes=self._cfg.max_page_bytes
            )
            if isinstance(written, Failure):
                raise RuntimeError(f"write_page failed: {written.error}")
            self._save_carry(ctx, persona, body, now)
            if self.vector_enabled:
                vector_index.sync_page(self._settings, persona, slug, title, body)
            action = "updated" if existed else "created"
            self._record_event(
                ctx,
                persona,
                f"{action} {slug} from {len(sources)} memories",
                {
                    "slug": slug,
                    "action": action,
                    "day": day.isoformat(),
                    "sources": list(sources),
                    "activity_lines": activity.count("\n") + 1 if activity else 0,
                    "life_lines": life.count("\n") + 1 if life else 0,
                    "open_questions": len(questions),
                    "page_hash": _hash_of(title, body),
                    **(self._last_llm or {}),
                },
            )
        except Exception as e:
            logger.warning("WikiWorker: journal %s failed: %s", day, e)
            self._record_event(ctx, persona, f"error: journal {day}: {e}", None)
            return []
        return list(sources)

    def _save_carry(self, ctx, persona: str, body: str, now: datetime) -> None:
        """日記の「伝えたいこと」を次の対話まで有効な記憶にする（#147）。

        3 日で失効させる（valid_until）。topic 編纂には食わさない — 編纂されると
        _delete_sources で物理削除され、対話に届く前に消える。
        """
        lines = _section_lines(body, _CARRY_SECTION)[:_CARRY_MAX]
        if not lines:
            return
        service = getattr(ctx, "memory_service", None)
        if service is None:
            self._record_event(ctx, persona, "skipped: journal carry (no memory_service)", None)
            return
        existing = service.get_by_tags([_CARRY_TAG])
        if not isinstance(existing, Success):
            return
        # 失効した伝言は以後読まれない。タグを外して溜めず、重複判定にも数えない（kanban #88 と同じ病巣）。
        live: list[Memory] = []
        expired: list[Memory] = []
        for m in existing.value:
            until = getattr(m, "valid_until", None)
            (expired if until is not None and _aware(until, now.tzinfo) <= now else live).append(m)
        for m in expired:
            service.update_memory(m.key, tags=[t for t in m.tags if t != _CARRY_TAG])
        seen = {_normalize_task(m.content) for m in live}
        fresh = [line for line in lines if _normalize_task(line) not in seen]
        if not fresh:
            return
        created = asyncio.run(_run_with_drain(_create_carry(service, fresh, now + timedelta(days=_CARRY_TTL_DAYS))))
        if created:
            self._record_event(
                ctx,
                persona,
                f"carry {created} items (ttl {_CARRY_TTL_DAYS}d)",
                {"items": fresh},
                event_type="journal.carry",
            )

    def _apply_journal_state(self, ctx, persona: str, slug: str, memories: list[Memory], body: str) -> None:
        """日記から感情・体調を 1 回だけ推定して persona 状態へ反映する。

        値が取れない（JSON でない・空）なら何もしない。失敗は 1 行残して続行（日記自体は正）。
        """
        if not self._cfg.journal_apply_state:
            return
        service = getattr(ctx, "persona_service", None)
        if service is None:
            self._record_event(ctx, persona, "skipped: journal state (no persona_service)", {"slug": slug})
            return
        if self._state_already_applied(ctx, persona, slug):
            # バックデートが材料を補ったり並走が重なると、同じ日記に対して
            # 感情・体調が二度更新される（kanban #88 B7）。
            logger.info("WikiWorker: journal state already applied (%s) — skipped", slug)
            return
        try:
            raw = self._ask_text(self._build_state_prompt(memories, body)) or ""
            try:
                state = _parse_json_object(raw)
            except ValueError:
                logger.warning("WikiWorker: journal state is not JSON (%s)", slug)
                return

            applied: dict[str, object] = {}
            emotion = state.get("emotion")
            intensity = state.get("emotion_intensity")
            if (
                isinstance(emotion, str)
                and emotion
                and isinstance(intensity, (int, float))
                and not isinstance(intensity, bool)
            ):
                result = service.update_emotion(persona, emotion, float(intensity), context=f"journal:{slug}")
                if isinstance(result, Failure):
                    raise RuntimeError(f"update_emotion failed: {result.error}")
                # 保存された値を残す（正規化・クランプ後に何が入ったかが監査の事実）。
                applied["emotion"] = normalize_emotion(emotion)
                applied["emotion_intensity"] = normalize_importance(float(intensity))

            physical = state.get("physical_state")
            mental = state.get("mental_state")
            body_state = state.get("body_state")
            states: dict[str, object] = {}
            if isinstance(physical, str) and physical:
                states["physical_state"] = physical
            if isinstance(mental, str) and mental:
                states["mental_state"] = mental
            if (
                isinstance(body_state, dict)
                and isinstance(body_state.get("fatigue"), (int, float))
                and not isinstance(body_state.get("fatigue"), bool)
            ):
                states["fatigue"] = float(body_state["fatigue"])
            if states:
                result = service.update_physical_state(persona, **states)
                if isinstance(result, Failure):
                    raise RuntimeError(f"update_physical_state failed: {result.error}")
                applied.update(states)

            if not applied:
                return
            self._record_event(
                ctx,
                persona,
                f"applied state emotion={applied.get('emotion', '-')}"
                f" intensity={applied.get('emotion_intensity', '-')}",
                {"slug": slug, **applied},
            )
        except Exception as e:
            # "error:" を付けると cycle 失敗として数えられ 30 分後の再挑戦を誘発する。
            # 日記本体は書けているので、状態反映の失敗は warning 扱いにする。
            logger.warning("WikiWorker: journal state %s failed: %s", slug, e)
            self._record_event(ctx, persona, f"warning: journal state {slug}: {e}", None)

    def _state_already_applied(self, ctx, persona: str, slug: str) -> bool:
        """この slug の状態反映が済んでいるか（監査イベントを冪等マーカーにする）。

        照会できないときは False（従来どおり適用）に倒す。取りこぼすより二重適用を許す方が
        日記の本文が痩せるよりマシだが、失敗しても例外は上げない。
        """
        try:
            from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

            events = SessionEventRepository(ctx.connection).get_by_persona(
                persona, event_type="wiki.compiled", limit=200
            )
        except Exception:
            logger.debug("WikiWorker: journal state marker lookup failed (%s)", slug, exc_info=True)
            return False
        for event in events:
            if not str(event.summary or "").startswith("applied state"):
                continue
            try:
                detail = json.loads(event.detail or "{}")
            except ValueError:
                continue
            if isinstance(detail, dict) and detail.get("slug") == slug:
                return True
        return False

    def _build_state_prompt(self, memories: list[Memory], body: str) -> str:
        material = "\n".join(m.content[:_CONTENT_PREVIEW_CHARS] for m in memories)
        return _STATE_PROMPT.format(body=body, memories=material)

    def _journal_decision(
        self, persona: str, day: date, now: datetime, memories: list[Memory], activity: str
    ) -> tuple[str, str]:
        """日記を書くかを 1 回だけ本人に聞き、``(decision, reason)`` を返す。

        既存の ``_ask_text`` をそのまま使う（新しい呼び出し経路は作らない）。
        設定が False・設定が読めない・LLM が落ちる・応答が読めない — すべて write に倒す
        （書かなかった日は戻らないが、要らない 1 枚は消せる）。
        """
        # 設定が読めない時は聞かない。判断は日記の設定（WikiConfig）で決まるものなので、
        # 読めないまま LLM をもう 1 回叩くより旧挙動（書く）に倒す。
        cfg = self._cfg
        if cfg is None or not getattr(cfg, "journal_decision_enabled", True):
            return "write", ""
        try:
            raw = self._ask_text(self._build_decision_prompt(day, now, memories, activity)) or ""
        except Exception as e:
            # 判断の失敗で cycle を落とさない（日記本体はまだ書ける）。
            logger.warning("WikiWorker: journal decision failed: %s", e)
            return "write", ""
        return _parse_journal_decision(raw)

    def _build_decision_prompt(self, day: date, now: datetime, memories: list[Memory], activity: str) -> str:
        material = "\n".join(f"- {_clip(m.content, _CONTENT_PREVIEW_CHARS)}" for m in memories[:_DECISION_MEMORY_LINES])
        return _JOURNAL_DECISION_PROMPT.format(
            day=day.isoformat(),
            now=now.isoformat(),
            memories=material or "(なし)",
            activity=activity[:_DECISION_ACTIVITY_CHARS] or "(なし)",
        )

    def _schedule_tomorrow(self, ctx, persona: str, body: str, now: datetime) -> None:
        """日記から「明日やること」を起こし、時刻付きの ``agent:task`` として登録する（#63）。

        実行は ``ProspectiveWorker`` の毎時照合（新しい仕組みは作らない）。日記本体は
        書けているので、失敗は warning 扱いにして cycle エラー（30 分後の再試行）にしない。
        """
        if not self._cfg.journal_tomorrow_tasks:
            return
        try:
            # schedule.py の親パッケージ __init__ が builtin/sandbox/mcp を引き込むため遅延 import。
            from nous.domain.memory.tags import AGENT_TASK_TAG

            service = getattr(ctx, "memory_service", None)
            if service is None:
                self._record_event(ctx, persona, "skipped: tomorrow tasks (no memory_service)", None)
                return
            # 既存予定が読めないまま登録すると重複を作るので、読めなければ何もしない。
            result = service.get_by_tags([AGENT_TASK_TAG])
            if not isinstance(result, Success):
                self._record_event(
                    ctx, persona, f"warning: tomorrow tasks skipped (lookup failed): {result.error}", None
                )
                return
            existing = {_normalize_task(m.content) for m in result.value}
            # 実行済みは _finish が agent:task と一緒に journal:todo も外す（#267）ので、
            # agent:task の照合では拾えない。未了の印（journal:todo）と完了の印
            # （journal:done）の直近 2 日（30 分後のリトライでも窓が閉じる幅）を重複として扱う。
            todo = service.get_by_tags([_TODO_TAG])
            done = service.get_by_tags([_DONE_TAG])
            for name, found in (("todo", todo), ("done", done)):
                if not isinstance(found, Success):
                    self._record_event(
                        ctx,
                        persona,
                        f"warning: tomorrow tasks skipped ({name} lookup failed): {found.error}",
                        None,
                    )
                    return
            recent = now - timedelta(days=2)
            stamped = [*todo.value, *done.value]
            existing |= {_normalize_task(m.content) for m in stamped if _aware(m.created_at, now.tzinfo) >= recent}
            # 窓の外の印は以後使わないのでタグを外す。古いのが溜まっても発言は変わらないが、
            # 毎晩の照会が線形に伸びる（kanban #88）。
            for stale in stamped:
                if _aware(stale.created_at, now.tzinfo) < recent:
                    service.update_memory(stale.key, tags=[t for t in stale.tags if t not in (_TODO_TAG, _DONE_TAG)])
            listing = "\n".join(f"- {c}" for c in sorted(existing)[:_EXISTING_LIST_LIMIT]) or "(なし)"
            raw = (
                self._ask_text(
                    _TOMORROW_PROMPT.format(
                        n=self._cfg.journal_tomorrow_max,
                        body=body[:_TOMORROW_BODY_CHARS],
                        existing=listing,
                    )
                )
                or ""
            )
            try:
                parsed = _parse_json_object(raw)
            except ValueError:
                logger.warning("WikiWorker: tomorrow tasks is not JSON")
                self._record_event(ctx, persona, f"warning: tomorrow tasks is not JSON ({now.date()})", None)
                return
            self._apply_sleep(ctx, parsed.get("sleep"), persona)
            items = parsed.get("tasks")
            if not isinstance(items, list):
                self._record_event(ctx, persona, f"warning: tomorrow tasks has no list ({now.date()})", None)
                return
            planned = _plan_tomorrow(items, existing, now, self._cfg.journal_tomorrow_max)
            if not planned:
                return
            tagged = [(d, t, [AGENT_TASK_TAG, time_cue_tag(d), _TODO_TAG]) for d, t in planned]
            # loop を閉じると create_memory 内の背景 evolution はキャンセルされる（予定本体は残る）。
            created = asyncio.run(_run_with_drain(_create_scheduled(service, tagged)))
            if not created:
                return
            created.sort(key=lambda c: c[0])
            self._record_event(
                ctx,
                persona,
                f"scheduled {len(created)} tasks (due {created[0][0].isoformat(timespec='minutes')}"
                f"..{created[-1][0].isoformat(timespec='minutes')})",
                {"tasks": [{"when": d.isoformat(timespec="minutes"), "prompt": p} for d, p in created]},
                event_type="journal.tomorrow",
            )
        except Exception as e:
            # "error:" を付けると cycle 失敗扱いで 30 分後の再試行を誘発する（日記は書けている）。
            logger.warning("WikiWorker: tomorrow tasks failed: %s", e)
            self._record_event(ctx, persona, f"warning: tomorrow {now.date()}: {e}", None)

    def _apply_sleep(self, ctx, raw: object, persona: str) -> None:
        """日記から決めた就寝/起床の帯を config.json に書き戻す（kanban #157）。

        失敗しても日記・予定の登録は続ける（同じ LLM 応答の副産物でしかない）。
        """
        try:
            window = _parse_sleep_window(raw)
            if window is None:
                return
            from nous.config.settings import get_settings

            value = _apply_quiet_hours(persona, window, get_settings().data_root)
            if value is None:
                return
            logger.info("WikiWorker: quiet hours → %s (%s)", value, persona)
            self._record_event(ctx, persona, f"quiet hours {value}", None)
        except Exception as e:
            logger.warning("WikiWorker: quiet hours update failed: %s", e)

    def _journal_window(self, day: date, tz: tzinfo | None, now: datetime) -> tuple[datetime, datetime]:
        """日記 1 日分の窓 ``[start, end)``。当日 00:00 から実行時刻まで（既定 23:00）。

        日記は当日の終わり際に走るので、カレンダー日 ``[day 00:00, now)`` で
        その日の記憶を漏れなく拾える（slug・ラベルも当日）。``end`` を now で
        切るのは、遅れて回ったサイクルが翌日分を混ぜないため。
        """
        start = datetime.combine(day, time(0), tzinfo=tz)
        return start, min(start + timedelta(days=1), now)

    def _journal_memories(self, ctx, start: datetime, end: datetime, tz: tzinfo | None) -> list[Memory]:
        """``[start, end)``（日記の 1 日）に作られた記憶を created_at 昇順で上限まで。

        tombstoned 以外は拾う。同日 2 回目のサイクルでは 1 回目が源記憶を物理削除して
        いるので、材料が空での上書きを呼び出し側が避ける（``existed and not usable``）。
        未実行の予定（``agent:task``）は材料には入るが消化はされない。
        """
        result = ctx.memory_repo.find_all()
        memories: list[Memory] = list(result.value) if isinstance(result, Success) else []
        picked = []
        for memory in memories:
            if memory.lifecycle_status == "tombstoned":
                continue
            at = _aware(memory.created_at, tz)
            if start <= at < end:
                picked.append(memory)
        picked.sort(key=lambda m: _aware(m.created_at, tz))
        return picked[: self._cfg.journal_max_sources]

    def _journal_life(self, ctx, persona: str, day: date, activity: str) -> str:
        """その日の「暮らし」を人物設定から起こす（記憶には残さず、日記の材料だけ）。

        設定が読めない人物の暮らしをでっち上げないため、character が空なら何もしない。
        失敗しても日記は通常どおり書けるよう、例外は warning と監査に閉じる。
        """
        if not self._cfg.life_enabled:
            return ""
        character = self._persona_character(ctx, persona)
        if not character:
            return ""
        try:
            raw = self._ask_text(self._build_life_prompt(persona, day, character, activity)) or ""
            lines = _parse_life(raw, self._cfg.life_events_per_day)
            if not lines:
                return ""
            self._record_event(
                ctx,
                persona,
                f"generated {len(lines)} life lines",
                {"day": day.isoformat(), "lines": lines},
                event_type="wiki.life",
            )
            return "\n".join(lines)
        except Exception as e:
            logger.warning("WikiWorker: life %s failed: %s", day, e)
            self._record_event(ctx, persona, f"warning: life {day}: {e}", None)
            return ""

    def _persona_character(self, ctx, persona: str) -> str:
        """人物設定 = chat config の system_prompt のみ（仕様変更: 記憶ブロックは廃止）。"""
        try:
            from nous.domain.config.chat_config import ChatConfigFileRepository

            prompt = ChatConfigFileRepository(self._settings.data_root).get(persona).system_prompt
            if isinstance(prompt, str) and prompt.strip():
                return prompt.strip()[:_CHARACTER_CHARS]
        except Exception:
            logger.debug("WikiWorker: persona system_prompt load failed", exc_info=True)
        return ""

    def _build_life_prompt(self, persona: str, day: date, character: str, activity: str) -> str:
        return _LIFE_PROMPT.format(
            persona=persona,
            day=day.isoformat(),
            n=self._cfg.life_events_per_day,
            character=character,
            activity=activity or "(なし)",
        )

    def _journal_activity(self, ctx, persona: str, start: datetime, end: datetime, tz: tzinfo | None) -> str:
        """``day``（JST）の営みをプロンプト用の 1 行/件の文字列にする。

        材料は pi hook が残した ``session_events``（``turn.completed`` の発話、
        ``session.started`` のプロジェクト名、``place.moved`` の移動）。記憶は要点抽出後なので、
        「何をしていたか」が落ちる。日記に暮らしの営みを残すには生ログを読むしかない。

        ``timestamp`` は offset 混在の ISO 文字列（hook は UTC の ``Z``、worker は JST）
        なので文字列比較では日を切れない。``julianday()`` で引数側も同じ形式に変換して
        範囲にする。失敗は空文字で返し、日記は記憶だけで書く。
        """
        if not self._cfg.journal_include_activity:
            return ""
        try:
            from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

            repo = SessionEventRepository(ctx.connection)
            limit = self._cfg.journal_activity_max_events
            window = {"since": start.isoformat(), "until": end.isoformat()}
            events = list(repo.get_by_persona(persona, event_type="turn.completed", limit=limit, **window))
            events += list(repo.get_by_persona(persona, event_type="session.started", limit=limit, **window))
            # 移動は行数が読みにくいので独立の小さい上限（会話行の予算を食い潰さない）
            events += list(repo.get_by_persona(persona, event_type="place.moved", limit=min(limit, 50), **window))
            # 自発活動（#47）: 自分で選んだ行動。日記に残して後から振り返れるようにする。
            events += list(repo.get_by_persona(persona, event_type="activity.acted", limit=min(limit, 20), **window))
            picked = sorted((e for e in events if e.timestamp is not None), key=lambda e: _aware(e.timestamp, tz))
            lines = [line for line in (_activity_line(e, tz) for e in picked) if line]
        except Exception:
            logger.warning("WikiWorker: journal activity query failed", exc_info=True)
            return ""
        if not lines:
            return ""
        # 1 件あたりの予算は件数で割る。それでも溢れる日は**等間隔に抜く**
        # （先頭から詰めて末尾を切ると、朝の「起きていた」だけ残って夜が消える）。
        cap = self._cfg.journal_activity_chars
        per_line = max(20, cap // len(lines))
        texts = [_clip(line, per_line) for line in lines]
        total = sum(len(t) + 1 for t in texts)
        if total > cap:
            keep = min(max(1, cap // (per_line + 1)), len(texts))
            if keep == 1:
                texts = [texts[0]]
            else:
                # 両端を必ず含める（朝と夜が抜けないように等間隔で写す）。
                idx = [round(i * (len(texts) - 1) / (keep - 1)) for i in range(keep)]
                texts = [texts[i] for i in idx]
        return "\n".join(texts)

    def _build_journal_prompt(
        self,
        day: date,
        memories: list[Memory],
        pages: list[WikiPage],
        now: datetime,
        *,
        persona: str = "",
        persona_name: str = "",
        activity: str = "",
        max_bytes: int | None = None,
        questions: list[Memory] | None = None,
    ) -> str:
        """日記本文のプロンプトを組む。

        「本人」は表示名（``agent.yaml`` の ``name``）で名指しする。材料の記憶は
        表示名で三人称（「ヘルタは〜した」）に書かれているので、ID では結び付かない。
        """
        page_lines = [
            json.dumps({"slug": p.slug, "title": p.title}, ensure_ascii=False)
            for p in pages
            if p.slug != "index" and not p.slug.startswith(_JOURNAL_SLUG_PREFIX)
        ]
        memory_lines = [
            json.dumps(
                {
                    "key": m.key,
                    "created_at": m.created_at.isoformat(),
                    "content": m.content[:_CONTENT_PREVIEW_CHARS],
                },
                ensure_ascii=False,
            )
            for m in memories
        ]
        activity_rows = len([line for line in activity.splitlines() if line.strip()])
        # 営みだけの日は「他の見出し最大 3 行」が活動指示と衝突するので、材料数には営みも数える。
        length_hint = (
            "材料が 5 件未満なので短く書く（## 活動 は材料の行を時刻順に洩らさず拾い、他の見出しは最大 3 行（材料が無ければ省略）。水増し禁止）"
            if len(memories) + activity_rows < 5
            else "材料が多い日は他の見出しは列挙せず要点を統合して書く（## 活動 だけは材料の行を時刻順に列挙する）"
        )
        question_lines = [
            line for line in (_clip(m.content, _CONTENT_PREVIEW_CHARS) for m in (questions or [])) if line
        ]
        return _JOURNAL_PROMPT.format(
            persona=persona,
            persona_name=persona_name or persona or "この人物",
            day=day.isoformat(),
            now=now.isoformat(),
            length_hint=length_hint,
            question_count=len(question_lines),
            questions="\n".join(f"- {q}" for q in question_lines) or "(なし)",
            max_bytes=self._cfg.max_page_bytes if max_bytes is None else max_bytes,
            pages="\n".join(page_lines) or "(なし)",
            memories="\n".join(memory_lines) or "(なし)",
            activity=activity or "(なし)",
        )
