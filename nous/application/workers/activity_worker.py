"""ActivityWorker — 予定が無い時に自分で 1 アクション選んで実行する（kanban #47）。

``ProspectiveWorker`` は ``schedule_task`` で登録済みの ``agent:task`` を走らせるだけで、
「予定が無いときに何をするか」を決める主体が居なかった。こちらは idle な persona に
ついて状態（場所・感情・体調・時間帯）と直近の記憶を読み、LLM に **1 アクションだけ**
選ばせて実行する。

選択肢: ``move`` / ``research`` / ``write_file`` / ``memory_update`` / ``chat`` / ``nothing``。
``chat`` は InboxService で同格 1 人に雑談の声かけを 1 通だけ送る（kanban #212）。
（``ProactiveWorker`` が「話す」担当、こちらは「行動する」担当。同じ idle を
別々に数えるが、**ユーザーの履歴・フィードに出るのは ProactiveWorker の本文だけ**。
こちらの判断プロンプトは内部ターン扱いで、chat.message にも chat_sessions にも書かない
（kanban #248。以前は両方のプロンプトが履歴に延々と並んだ）。）

判定は 4 段。すべて満たす時だけ判断に進む:

1. ``session_config.autonomy_enabled``（既定 False・自発発言と共通）
   - 続けて ``autonomy.quiet_reason`` で深夜・疲労・痛み・覚醒を確認（止めるなら LLM を呼ばない）
2. 最後の ``chat.message`` から ``activity_idle_minutes`` 以上経過
3. 当日の ``activity.acted`` が ``activity_daily_limit`` 未満
4. 前回の判断から tick 間隔以上経過

結果は ``memory_create`` と ``activity.acted`` イベントに還す。感情・身体の更新経路は
触らない（状態は読むだけ。``move`` が疲労を動かすのは行動の結果）。

注意: 巡回対象は ``AppContextRegistry.personas()``、すなわち **一度でも HTTP/チャットで
アクセスされた persona だけ**（AppContext は遅延生成）。
"""

from __future__ import annotations

import json
import threading
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from nous.application.chat.service import ChatService, get_turn_hub
from nous.application.workers.proactive_worker import last_idle_minutes
from nous.config.settings import get_settings
from nous.domain.memory.session_event import SessionEvent
from nous.domain.memory.session_ids import ACTIVITY_SESSION_PREFIX
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import get_now
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

if TYPE_CHECKING:
    from datetime import datetime

    from nous.application.use_cases import AppContext
    from nous.domain.config.chat_config import ChatConfig

logger = get_logger(__name__)

ACTED_EVENT = "activity.acted"
#: 同じ (action, subject) の自発活動を記憶に積む間隔（時間）。実測で 1 時間違いの
#: 近重複（cosine 0.79）が出たので畳む。
ACTIVITY_DEDUPE_HOURS = 3
#: 保存文の頭。復元（`ActivityWorker._action_key`）と必ず同じ形にする。
_ACTIVITY_PREFIX = "自発活動: "
#: LLM が選べる行動。増やす時は :meth:`ActivityWorker._act` の分岐も足す。
CHOICES = ("move", "research", "write_file", "memory_update", "chat", "nothing")


class ActivityWorker:
    """idle な persona に、1 tick 1 アクションだけ実行させる。"""

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        #: persona → 直前に判断した時刻。
        #: shortcut: 判断間隔は tick と同じ。設定で tick より短くしても詰まらない。
        self._last_check: dict[str, datetime] = {}
        #: (persona, YYYY-MM-DD) → 当日の実行数（イベントを書けなかった分の代替、kanban #82 B3）。
        self._acted_fallback: dict[tuple[str, str], int] = {}

    def _interval(self) -> float:
        """1 tick の間隔（秒）。設定を毎サイクル読み直す（hot reload を次サイクルに効かせる）。"""
        return float(get_settings().workers.activity_interval_seconds)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="activity-worker")
        self._thread.start()
        logger.info("ActivityWorker started (interval=%ss)", self._interval())

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        logger.info("ActivityWorker stopped")

    def _run(self) -> None:
        while not self._stop_event.wait(self._interval()):
            try:
                self.run_cycle()
            except Exception:
                logger.exception("ActivityWorker cycle failed")

    def run_cycle(self) -> None:
        """1 サイクル（手動運転・検証用に public）。"""
        from nous.application.use_cases import AppContextRegistry

        for persona in AppContextRegistry.all_personas():
            try:
                ctx = AppContextRegistry.get(persona)
            except Exception:
                # 削除中の PersonaNotFoundError もここで拾う（他ペルソナを止めない）
                logger.exception("ActivityWorker: persona=%s failed", persona)
                continue
            try:
                from nous.application.chat.pi_rpc_bridge import run_tick

                run_tick(self.run_persona(ctx))
            except Exception:
                logger.exception("ActivityWorker: persona=%s action failed", persona)

    async def run_persona(self, ctx: AppContext) -> dict[str, Any] | None:
        """1 persona 分の判断と実行。動いたら結果 dict、動かなければ None。"""
        config = ctx.config
        if config is None:
            return None
        session_config = config.session_config
        if not session_config.autonomy_enabled:
            return None

        now = get_now()
        last_check = self._last_check.get(ctx.persona)
        if last_check is not None:
            if last_check.tzinfo is None:
                last_check = last_check.replace(tzinfo=now.tzinfo)
            if (now - last_check).total_seconds() < self._interval():
                return None

        raw_idle = last_idle_minutes(ctx, now)
        threshold = session_config.activity_idle_minutes
        if raw_idle is None or raw_idle < threshold:
            # 黙る理由も残す。ここが無言だと「tick が来ていない」と区別できない。
            logger.info(
                "activity: skip — idle %.0f分 < %.0f分 (persona=%s)",
                raw_idle if raw_idle is not None else -1.0,
                threshold,
                ctx.persona,
            )
            return None
        idle = raw_idle
        if self._acted_today(ctx, now) >= session_config.activity_daily_limit:
            logger.info(
                "activity: skip — 今日の回数上限 %s (persona=%s)", session_config.activity_daily_limit, ctx.persona
            )
            return None

        from nous.application.workers.autonomy import quiet_reason

        quiet = quiet_reason(ctx, now)
        if quiet is not None:
            logger.info("activity: skip — %s (persona=%s)", quiet, ctx.persona)
            return None

        choice = await self._choose(ctx, config, idle, now)
        if choice is None:
            # 判断できなかったので間隔を進めない (kanban #82 B6)。_choose が理由を warning で残す。
            return None
        self._last_check[ctx.persona] = now
        # usage は nothing でも消費されている。分岐より先に抜き出す
        # （後ろで pop すると "nothing" の分が台帳から消える）。
        usage = choice.pop("usage", None) if isinstance(choice, dict) else None
        action = str(choice.get("action") or "")
        if action not in CHOICES:
            logger.info("ActivityWorker: persona=%s unknown action %r", ctx.persona, action)
            return None
        if action == "nothing":
            logger.info("activity: nothing (%s) (persona=%s)", choice.get("reason") or "-", ctx.persona)
            return None

        result = await self._act(ctx, config, action, choice)
        await self._record(ctx, action, choice, result)
        # LLM の JSON は信頼境界。文字列 "false" / "no" / 1 が真になると問いを消してしまう。
        if action == "research" and result.get("status") == "ok" and choice.get("resolves") is True:
            await self._close_question(ctx, choice.get("question"))
        logger.info("ActivityWorker: persona=%s did %s (%s)", ctx.persona, action, choice.get("reason") or "")
        return {
            "action": action,
            "result": result,
            "reason": choice.get("reason") or "",
            "usage": usage,
        }

    def _acted_today(self, ctx: AppContext, now: datetime) -> int:
        """当日に実行したアクション数（イベントを正とする。再起動で消えない）。"""
        start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        events = SessionEventRepository(ctx.connection).get_by_persona(
            ctx.persona, event_type=ACTED_EVENT, since=start, limit=100
        )
        # イベントを書けなかった回はここで数える（書けないと上限が効かなくなる、kanban #82 B3）。
        return len(events) + self._acted_fallback.get((ctx.persona, now.date().isoformat()), 0)

    def _questions_text(self, ctx: AppContext) -> str:
        """未解決の問いを最大3件、1 行ずつ（各 200 字）。取れなければ空文字。

        答えを書く主体は判断ターンなので、ここでは材料を渡すだけ。
        """
        try:
            from nous.application.wiki.questions import find_open_questions

            found = find_open_questions(ctx)[:3]
        except Exception:
            logger.debug("ActivityWorker: open questions unavailable", exc_info=True)
            return ""
        return "\n".join(f"- {str(m.content)[:200]}" for m in found)

    async def _close_question(self, ctx: AppContext, question: object) -> None:
        """``resolves`` 付きで調査が成功した時だけ、一致する未解決の問いを閉じる。

        一致しなければ何もしない（閉じ間違いより閉じ残しの方が安い）。
        """
        text = str(question or "").strip()
        if not text:
            return
        try:
            from nous.application.wiki.questions import close_open_questions, find_open_questions, question_key_of

            for memory in find_open_questions(ctx):
                content = str(getattr(memory, "content", "") or "")
                if content and (text in content or content in text):
                    await close_open_questions(ctx, ctx.persona, question_key_of(memory))
                    logger.info("ActivityWorker: closed open question (persona=%s)", ctx.persona)
                    return
        except Exception:
            logger.debug("ActivityWorker: closing question failed", exc_info=True)

    def _state_text(self, ctx: AppContext) -> str:
        """場所・感情・体調を 1 行に。取れなければ空文字。"""
        try:
            result = ctx.persona_service.get_context(ctx.persona)
            if not isinstance(result, Success):
                return ""
            state = result.value
        except Exception:
            logger.debug("ActivityWorker: state unavailable", exc_info=True)
            return ""

        bits: list[str] = []
        if getattr(state, "environment", ""):
            bits.append(f"場所={state.environment}")
        if getattr(state, "emotion", ""):
            intensity = getattr(state, "emotion_intensity", 0.0) or 0.0
            bits.append(f"感情={state.emotion}({intensity:.1f})")
        for name, label in (("fatigue", "疲労"), ("warmth", "温かさ"), ("arousal", "緊張")):
            value = getattr(state, name, None)
            if isinstance(value, (int, float)):
                bits.append(f"{label}={value:.1f}")
        for name, label in (("physical_state", "体調"), ("mental_state", "気分")):
            text = getattr(state, name, "")
            if text:
                bits.append(f"{label}={text}")
        return " / ".join(bits)

    def _recent_text(self, ctx: AppContext) -> str:
        """直近の記憶を数件、1 行ずつ。取れなければ空文字。"""
        try:
            result = ctx.memory_service.get_recent(limit=5)
            if not isinstance(result, Success):
                return ""
            return "\n".join(f"- {m.content[:80]}" for m in result.value)
        except Exception:
            logger.debug("ActivityWorker: recent memories unavailable", exc_info=True)
            return ""

    async def _choose(self, ctx: AppContext, config: ChatConfig, idle: float, now: datetime) -> dict[str, Any] | None:
        """判断用のターンを回して 1 アクションを JSON で受け取る（SSE は捨てる）。"""
        session_config = config.session_config
        questions_text = self._questions_text(ctx)
        # 同格の名前をプロンプトに渡す。渡さないとモデルは実在名を書けず、_peer の
        # fallback で同格が2人以上いても常に先頭へ偏る。
        from nous.application.use_cases import AppContextRegistry

        peers = [p for p in AppContextRegistry.all_personas() if p != ctx.persona]
        peer_hint = f"宛先は次の誰か1人: {', '.join(peers)}。" if peers else ""
        prompt = (
            f"今 {now.strftime('%Y-%m-%d %H:%M')}、{int(idle)}分ひとりでいる。\n"
            f"今の自分: {self._state_text(ctx) or '不明'}\n"
            f"直近の記憶:\n{self._recent_text(ctx) or 'なし'}\n"
            + (f"\n## 気になっていること\n{questions_text}\n" if questions_text else "")
            + "\nこの時間に自分からやることを1つだけ選べ。次の形の JSON だけを返せ。\n"
            '{"action": "move|research|write_file|memory_update|chat|nothing", '
            '"target": "移動先", "question": "調べる問い", "resolves": false, '
            '"content": "書く内容", "memory_key": "更新する記憶", "reason": "理由"}\n'
            "- move: 移動先を target に書く。\n"
            "- research: question に書いたことをwebで調べる。気になっていることを調べるなら\n"
            "  その問いをそのまま question に写し、答えが出て問いが片付くなら resolves を true にする。\n"
            "- write_file: target にパス、content に中身を書く。\n"
            "- memory_update: memory_key と content を書く。\n"
            f"- chat: 同格に雑談を振る。{peer_hint}target に相手の名前、content に話しかける文を書く。\n"
            "- nothing: 何もしない。reason だけ書く。\n"
            "迷ったら nothing。用もないのに動くな。"
        )
        if session_config.activity_prompt.strip():
            prompt = f"{prompt}\n{session_config.activity_prompt.strip()}"

        hub = get_turn_hub()
        if not hub.begin_background_turn(ctx.persona):
            # ユーザーターン中は自発ターンを重ねない（ブロック待ちしない。kanban #67）。
            logger.info("activity: skip — a turn is running (persona=%s)", ctx.persona)
            return None
        try:
            parts: list[str] = []
            usage: dict[str, Any] | None = None
            # internal=True: 判断プロンプトはユーザーの発話ではない（kanban #252）。
            async for sse in ChatService().turn_events(
                ctx, config, f"{ACTIVITY_SESSION_PREFIX}{now.strftime('%Y-%m-%d')}", prompt, internal=True
            ):
                if not sse.startswith("data: "):
                    continue
                try:
                    payload = json.loads(sse.removeprefix("data: "))
                except ValueError:
                    continue
                kind = payload.get("type")
                if kind == "error":
                    # 無音で None を返すと原因がログに残らない（kanban #156）。
                    logger.warning(
                        "activity: choose failed — llm error: %s (persona=%s)",
                        payload.get("message") or payload.get("error") or payload,
                        ctx.persona,
                    )
                    return None
                if kind == "text_delta":
                    parts.append(str(payload.get("content") or ""))
                elif kind == "done":
                    # usage は done に載る（events.DoneSSE）。ここを拾わないと予算が常に0。
                    raw_usage = payload.get("usage")
                    if isinstance(raw_usage, dict):
                        usage = raw_usage
            text = "".join(parts)
            if not text.strip():
                logger.warning("activity: choose failed — empty reply (persona=%s)", ctx.persona)
                return None
            parsed = self._parse(text)
            if parsed is None:
                logger.warning("activity: choose failed — unparsable json (persona=%s): %r", ctx.persona, text[:300])
            elif usage is not None:
                parsed["usage"] = usage
            return parsed
        finally:
            hub.end_background_turn(ctx.persona)

    @staticmethod
    def _parse(text: str) -> dict[str, Any] | None:
        """本文から最初の JSON オブジェクトを拾う。前置きやコードフェンスを許す。"""
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            parsed = json.loads(text[start : end + 1])
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None

    async def _act(self, ctx: AppContext, config: ChatConfig, action: str, choice: dict[str, Any]) -> dict[str, Any]:
        """選ばれたアクションを実行する。tool 側の検証・失敗整形は既存のまま使う。"""
        from nous.application.chat.tools.builtin import execute_tool

        if action == "move":
            return await execute_tool(ctx, config, "move", {"place": str(choice.get("target") or "")})
        if action == "research":
            from nous.application.wiki.research import research as research_web

            question = str(choice.get("question") or choice.get("command") or "")
            found = await research_web(ctx, ctx.persona, question, max_calls=get_settings().explorer.max_tool_calls)
            hits = found.get("hits") or []
            if not hits:
                return {"status": "failed", "reason": str(found.get("reason") or "no_url")}
            return {
                "status": "ok",
                "answer": str(found.get("answer") or ""),
                "hits": [str(hit.get("url") or "") for hit in hits],
            }
        if action == "chat":
            return self._chat(ctx, choice)
        if action == "write_file":
            return await execute_tool(
                ctx,
                config,
                "write_file",
                {"path": str(choice.get("target") or ""), "content": str(choice.get("content") or "")},
            )
        return await execute_tool(
            ctx,
            config,
            "memory_update",
            {"memory_key": str(choice.get("memory_key") or ""), "content": str(choice.get("content") or "")},
        )

    @staticmethod
    def _peer(ctx: AppContext, choice: dict[str, Any]) -> str:
        """雑談の宛先を 1 人だけ選ぶ。target が実在の同格なら優先し、無ければ先頭。"""
        from nous.application.use_cases import AppContextRegistry

        peers = [p for p in AppContextRegistry.all_personas() if p != ctx.persona]
        target = str(choice.get("target") or "")
        if target in peers:
            return target
        return peers[0] if peers else ""

    def _chat(self, ctx: AppContext, choice: dict[str, Any]) -> dict[str, Any]:
        """雑談の声かけを 1 通だけ送る。1 通で駄目なら黙る（再送しない）。

        予算切れ・宛先不明は InboxRejected で返る。握り潰さずに failed として
        呼び元の活動ログに載せる（worker は止めない）。
        """
        peer = self._peer(ctx, choice)
        text = str(choice.get("content") or "").strip()
        if not peer:
            return {"status": "failed", "reason": "no_peer"}
        if not text:
            # 空文字は畳み込みで既存の pending 行に吸われ、送ったつもりで届かない。
            return {"status": "failed", "reason": "no_content"}
        from nous.services.inbox import InboxService

        try:
            InboxService().send(ctx.persona, [peer], "chat", {"text": text})
        except Exception as exc:
            logger.warning("ActivityWorker: chat to %s failed (persona=%s): %s", peer, ctx.persona, exc)
            return {"status": "failed", "reason": str(exc)}
        return {"status": "ok", "peer": peer}

    @staticmethod
    def _action_key(content: str) -> tuple[str, str]:
        """保存文から (action, subject) を戻す。形が違えば空文字（畳まない）。"""
        if not content.startswith(_ACTIVITY_PREFIX):
            return "", ""
        body = content[len(_ACTIVITY_PREFIX) :].split(" → ")[0]
        action, _, rest = body.partition(" (")
        return action.strip(), rest.partition(") ")[2].strip()

    def _is_duplicate(self, ctx: AppContext, action: str, subject: str) -> bool:
        """直近 ``ACTIVITY_DEDUPE_HOURS`` 時間に同じ (action, subject) の記憶があるか。

        取れなければ False（重複を許す方が、書き漏らしより安い）。
        """
        try:
            found = ctx.memory_service.get_by_tags(["self_activity"])
            if not isinstance(found, Success):
                return False
            cutoff = get_now() - timedelta(hours=ACTIVITY_DEDUPE_HOURS)
            for memory in found.value:
                created = getattr(memory, "created_at", None)
                if created is None:
                    continue
                if created.tzinfo is None:
                    created = created.replace(tzinfo=cutoff.tzinfo)
                if created >= cutoff and self._action_key(str(memory.content)) == (action, subject):
                    return True
        except Exception:
            logger.debug("ActivityWorker: dedupe lookup failed", exc_info=True)
        return False

    async def _record(self, ctx: AppContext, action: str, choice: dict[str, Any], result: dict[str, Any]) -> bool:
        """やったことを記憶とイベントに還す。失敗しても本体は止めない。"""
        outcome = str(result.get("status") or "")
        subject = str(choice.get("target") or choice.get("question") or "")
        # reason は独り言。注入されても情報密度を下げるだけなので保存しない（kanban #266）。
        line = f"{_ACTIVITY_PREFIX}{action} ({outcome}) {subject}".strip()
        answer = str(result.get("answer") or "")[:120]
        if answer:
            line = f"{line} → {answer}"
        try:
            if self._is_duplicate(ctx, action, subject):
                logger.info("activity: skip duplicate %s %s (persona=%s)", action, subject, ctx.persona)
            else:
                await ctx.memory_service.create_memory(
                    content=line[:400],
                    importance=0.3,
                    tags=["self_activity"],
                    persona=ctx.persona,
                    kind="episodic",
                    source_type="llm_inferred",
                )
        except Exception:
            logger.debug("ActivityWorker: memory_create failed", exc_info=True)
        recorded = True
        try:
            SessionEventRepository(ctx.connection).insert(
                SessionEvent(
                    session_id="main",
                    persona=ctx.persona,
                    event_type=ACTED_EVENT,
                    timestamp=get_now(),
                    summary=line[:200],
                )
            )
        except Exception:
            # 日次上限はイベント件数で数えるので、書けないと上限が消える (kanban #82 B3)。
            recorded = False
            key = (ctx.persona, get_now().date().isoformat())
            self._acted_fallback[key] = self._acted_fallback.get(key, 0) + 1
            logger.warning("ActivityWorker: failed to record %s", ACTED_EVENT, exc_info=True)
        return recorded
