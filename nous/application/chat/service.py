"""ChatService: パイプライン型チャットオーケストレーター。"""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import TYPE_CHECKING

from nous.application.chat.session_store import SessionManager
from nous.application.chat.summarizer import summarize_and_store
from nous.application.chat.turn_hub import TurnHub
from nous.application.event_bus import CHAT_LLM_RESPONSE, CHAT_MESSAGE
from nous.application.memory.extraction.patterns import maybe_run_mental_model
from nous.application.memory.extraction.validator import validate_response
from nous.domain.shared.time_utils import get_now
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from nous.application.chat.pipeline.context import ChatTurnContext
    from nous.application.chat.tree_session import TreeSessionWindow
    from nous.application.use_cases import AppContext
    from nous.domain.config.chat_config import ChatConfig

logger = get_logger(__name__)

_session_manager = SessionManager()

# E3 チャット分離: persona 毎のターンイベント配信ハブ（プロセス内シングルトン）
_turn_hub = TurnHub()


def get_turn_hub() -> TurnHub:
    """TurnHub シングルトンを返す（router の SSE エンドポイントから使用）。"""
    return _turn_hub


def get_session_manager() -> SessionManager:
    """共有 SessionManager を返す（自発発言など別モジュールの書き手も同じ窓を使う）。

    別インスタンスを作ると同一 ``(persona, session_id)`` に別の
    ``TreeSessionWindow`` が生まれ、``INSERT OR REPLACE`` の last-write-wins で
    片方の履歴が消える（kanban #66）。
    """
    return _session_manager


class TurnBusyError(Exception):
    """同一 persona のターン実行中に新規ターン要求（router は 409 を返す）。"""


#: 実行中ターンの task 強参照。``create_task`` の戻り値を捨てると GC が回収し得て、
#: ``finally`` の ``end_turn`` が走らないまま persona が 409 で固まる。
_background_tasks: set[asyncio.Task] = set()

#: 中断を頼まれたターン id。``chat_turn`` が turn_id を発行する前に
#: 中止要求が来ることはないので、id だけで足りる（persona 単位にしないのは、
#: 次のターンが始まった後に古い要求が当たらないようにするため）。
_cancelled_turns: set[str] = set()


def _spawn_turn(coro) -> asyncio.Task:
    """ターン task を起動し、完了まで強参照を保持する。"""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


async def _do_summarize(ctx: AppContext, config: ChatConfig, turns: list[dict]) -> None:
    """evict されたターンを要約して保存する。失敗は非致命（旧 _do_summarize と同じ）。"""
    with contextlib.suppress(Exception):
        await summarize_and_store(ctx, config, turns)


async def _safe_mental_model(ctx: AppContext, config: ChatConfig) -> None:
    """mental model を背景で回す。失敗は非致命。"""
    with contextlib.suppress(Exception):
        await maybe_run_mental_model(ctx, config, min_samples=config.mental_model_min_samples)


async def _pi_post_turn(
    ctx: AppContext,
    config: ChatConfig,
    summary_tasks: list[asyncio.Task],
    full_response: str,
) -> None:
    """Pi 経路の後処理（旧パイプラインの後処理のうち SSE を出さないもの）。

    3つとも、旧パイプラインを消したときに静かに失われるものだった（#203）:
    evict 時の要約 / 応答の検証 / mental model。
    """
    for task in summary_tasks:
        with contextlib.suppress(Exception):
            await task
    for warning in validate_response(full_response):
        logger.warning("Response validation: %s", warning)
    if config.mental_model_enabled:
        task = asyncio.create_task(_safe_mental_model(ctx, config))
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)


# ── Tool search engine (search_tools) ─────────────────────────────────────────


def _build_tool_only_fallback(tool_calls_log: list[dict]) -> str:
    """空テキスト＋ツール有りターンの保存用フォールバック文を合成する。"""
    import json

    for entry in tool_calls_log or []:
        if not isinstance(entry, dict):
            continue
        for key in ("result_raw", "result"):
            src = entry.get(key)
            if not isinstance(src, dict):
                continue
            if src.get("images") and isinstance(src.get("message"), str) and src["message"].strip():
                return str(src["message"]).strip()
            if isinstance(src.get("images_summary"), str) and src["images_summary"].strip():
                return str(src["images_summary"]).strip()
            content = src.get("content")
            if isinstance(content, str) and content.strip().startswith("{"):
                try:
                    data = json.loads(content)
                except Exception:
                    data = None
                if isinstance(data, dict):
                    if isinstance(data.get("images_summary"), str) and data["images_summary"].strip():
                        if isinstance(data.get("message"), str) and data["message"].strip():
                            return str(data["message"]).strip()
                        return str(data["images_summary"]).strip()
                    msg = data.get("message")
                    if isinstance(msg, str) and ("Generated" in msg or "image" in msg.lower()):
                        return msg.strip()
    return "（ツールは使ったけど、うまく言葉にできなかった…もう一度言って？）"


def _persist_partial(session: TreeSessionWindow, turn_ctx: ChatTurnContext, full_response: str) -> None:
    """例外でターンが落ちたとき、生成済みの本文とツール結果を残す（黙って消さない）。

    既に assistant を add 済みなら何もしない（二重保存防止）。
    """
    try:
        if turn_ctx.assistant_msg_id or not (full_response or turn_ctx.tool_calls_log):
            return
        text = full_response or _build_tool_only_fallback(turn_ctx.tool_calls_log)
        turn_ctx.assistant_msg_id = session.add(
            "assistant",
            text,
            get_now(),
            tool_calls=turn_ctx.tool_calls_log or None,
            segments=turn_ctx.segments or None,
            usage=turn_ctx.usage or None,
        )
        turn_ctx.full_response = text
        session.flush()
    except Exception:
        logger.exception("_persist_partial failed")


def _usage_with_cost(config: ChatConfig, usage: dict | None) -> dict | None:
    """``done`` に載せる usage。単価が設定されていれば ``cost_usd`` を添える。

    単価未設定なら ``cost_usd`` を**入れない**——0 を入れると「無料で走った」と
    読めるが、実際は「分からない」（#213 A）。
    """
    cost = config.provider_config.estimate_cost(usage)
    # usage が None なら estimate_cost も None。ここで両方落とし。
    if cost is None or not usage:
        return usage
    return {**usage, "cost_usd": cost}


async def _absorb_images(config: ChatConfig, message: str, images: list[dict], persona: str) -> str:
    """添付画像を本文へ溶かす。Pi の RPC は画像を運べないため。

    旧経路は vision 対応モデルなら `image_url` パーツで送るが、Pi の `prompt`
    は文字列だけなのでその道が無い。画像を見せられないことを利用者に隠さず、
    説明文として本文に足す（`inference.py` の視覚非対応モデルと同じ扱い）。
    説明の生成に失敗してもターンは止めない——画像が読めなかったことを1行残す。
    """
    try:
        from nous.infrastructure.llm.image_caption import ImageCaptioner

        captioner = ImageCaptioner(config=config.tool_config)
        captions = await captioner.caption_batch(images)
        lines = [f"[Image {i + 1}]: {c}" for i, c in enumerate(captions) if c]
        if lines:
            return f"{message}\n\n---\n添付画像の説明:\n" + "\n".join(lines)
    except Exception:
        logger.warning("pi backend: image captioning failed persona=%s", persona, exc_info=True)
    return f"[画像が{len(images)}枚添付されたけど、この経路では画像を直接見られないの]\n{message}"


def _collect_segment(segments: list[dict], sse: str) -> None:
    """SSE 1 本を履歴用の segment に写す（道具の呼び出しと結果だけ）。

    履歴の描画（`chatmsg.js:280`）は `segments` を読む。Pi 経路の通しでは
    本文を `content` に入れるので、ここでは tool_call / tool_result だけ拾う。
    他のイベント（text_delta など）は無視する。
    """
    line = sse.split("\n", 1)[0]
    if not line.startswith("data: "):
        return
    try:
        evt = json.loads(line[len("data: ") :])
    except json.JSONDecodeError:
        return
    etype = evt.get("type")
    if etype == "tool_call":
        segments.append(
            {"type": "tool_call", "name": evt.get("name"), "input": evt.get("input") or {}, "id": evt.get("id")}
        )
    elif etype == "tool_result":
        segments.append(
            {"type": "tool_result", "name": evt.get("name"), "result": evt.get("result"), "id": evt.get("id")}
        )


def _sum_usage(parts: list[dict]) -> dict | None:
    """ターン中の複数 assistant メッセージの usage を合算する。

    Pi 経路では 1 ターンに assistant メッセージが何度も来る（ツールの前後）。
    最後の 1 つだけ採ると、ツールを 3 回使ったターンの費用が最後の 1 回分に
    なる。旧経路の `_usage_with_cost` は単価からの概算だが、こちらは Pi の
    実額（`cost.total`）なので計算し直さない。
    """
    if not parts:
        return None

    def _num(key: str) -> float:
        # 値は `_usage_from_pi` が正規化して渡すが、ここは SSE の境界でもある。
        # 数値でない値でターンを落とさない（金額表示は従）。
        acc = 0.0
        for p in parts:
            value = p.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                acc += float(value)
        return acc

    prompt = int(_num("prompt_tokens"))
    completion = int(_num("completion_tokens"))
    total = int(_num("total_tokens"))
    cost = _num("cost_usd")
    # 中身に int（トークン）と float（USD）が混ざる。注釈無しだと int と推論され、
    # `cost_usd` の代入で落ちる。
    summed: dict[str, int | float] = {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
    }
    cache_read = int(_num("cache_read_tokens"))
    cache_write = int(_num("cache_write_tokens"))
    if cache_read > 0:
        summed["cache_read_tokens"] = cache_read
    if cache_write > 0:
        summed["cache_write_tokens"] = cache_write
    if cost > 0:
        summed["cost_usd"] = round(cost, 6)
    return summed


def _empty_turn_text(error: str) -> str:
    """応答が空で終わったターンに残す1行。原因が分かれば添える。"""
    reason = error.strip()[:200]
    suffix = f"（{reason}）" if reason else ""
    return f"⚠ 応答を作れなかった{suffix}。送信は届いているから、もう一度送ってちょうだい。"


class ChatService:
    def turn_events(
        self,
        ctx: AppContext,
        config: ChatConfig,
        session_id: str,
        user_message: str,
        *,
        debug: bool = False,
        images: list[dict] | None = None,
        turn_id: str | None = None,
        internal: bool = False,
    ) -> AsyncIterator[str]:
        """バックエンドを選んで1ターン分の SSE を返す。**選択はここだけ**。

        ``chat_turn``（画面）と inbox の配達（``main._answer_consult``）の両方が
        ここを通る。以前は配達側が ``chat()`` を直に呼んでいたため、``pi`` 環境でも
        旧パイプラインが走り、人格の ``api_key`` が空で全件落ちていた（実測）。

        internal=True は「ユーザーの発話ではないターン」（worker の判断プロンプト・
        inbox 起床）。呼び出し元だけが知っているので、セッション ID の接頭辞では
        判定しない（旧内部窓へユーザーが投稿したら普通に保存する）。
        """
        return self._pi_turn_events(
            ctx, config, session_id, user_message, turn_id or "", images or [], internal=internal
        )

    async def chat_turn(
        self,
        ctx: AppContext,
        config: ChatConfig,
        message: str,
        session_id: str = "main",
        debug: bool = False,
        images: list[dict] | None = None,
    ) -> str:
        """ターンをサーバー内タスクで完遂し、全SSEイベントをハブへ配信する（E3 チャット分離）。

        戻り値は turn_id。実行中なら TurnBusyError（router は 409）。
        """
        turn_id = _turn_hub.begin_turn(ctx.persona)
        if turn_id is None:
            raise TurnBusyError(ctx.persona)
        _turn_hub.publish_synthetic(
            ctx.persona, {"type": "turn_started", "user_message": message, "session_id": session_id}
        )

        async def _consume() -> None:
            try:
                events = self.turn_events(
                    ctx, config, session_id, message, debug=debug, images=images or [], turn_id=turn_id
                )
                async for evt in events:
                    _turn_hub.publish(ctx.persona, evt)
            except Exception:
                _turn_hub.publish_synthetic(ctx.persona, {"type": "error", "message": "internal error"})
                logger.exception("chat_turn failed persona=%s", ctx.persona)
            finally:
                _turn_hub.end_turn(ctx.persona)

        try:
            _spawn_turn(_consume())
        except BaseException:
            # 起動に失敗したらターン枠を返さないと、カードが殺そうとした永久 409 になる。
            _turn_hub.end_turn(ctx.persona)
            raise
        return turn_id

    async def cancel_turn(self, ctx: AppContext, turn_id: str) -> str:
        """走っているターンを止める。

        戻り値: ``"cancelled"`` / ``"not_running"``（走っていない）/ ``"mismatch"``
        （別のターンの id を指定された）。

        止めるのは Pi のプロセス側（``PiRpcBridge.abort_turn``: abort → settle しなければ
        SIGTERM/SIGKILL）。部分応答は ``_pi_turn_events`` の通常の終端として履歴に残る。
        止めたことは SSE の ``turn_cancelled`` で流す（画面はターンの終了を待たない）。
        """
        hub = get_turn_hub()
        current = hub.turn_id_for(ctx.persona)
        if current is None:
            return "not_running"
        if turn_id not in ("", "current", current):
            return "mismatch"
        _cancelled_turns.add(current)
        # 先に「止めた」を流す。abort を先に送ると、Pi が即座に settle した回で
        # ``done`` が ``turn_cancelled`` より先に届き、画面の状態が「中断」で
        # 止まったままになる（done が先に「待機」へ戻すため）。
        hub.publish_synthetic(ctx.persona, {"type": "turn_cancelled", "turn_id": current})
        from nous.application.chat.pi_rpc_bridge import get_bridge

        moved = await get_bridge().abort_turn(ctx.persona)
        if not moved:
            # プロセスが無い＝旧経路や既に死んでいるセッション。画面には止めたと
            # 伝えたが、実際のターンはサーバー内でまだ走っている（止められない）。
            logger.warning("cancel_turn: no live pi process persona=%s", ctx.persona)
        return "cancelled"

    async def _pi_turn_events(
        self,
        ctx: AppContext,
        config: ChatConfig,
        session_id: str,
        user_message: str,
        turn_id: str,
        images: list[dict],
        internal: bool = False,
    ) -> AsyncIterator[str]:
        """Pi RPC バックエンドの1ターン。SSE 文字列を yield する。

        永続化は既存の SessionManager 経路のまま（Pi の JSONL を正本にするのは S6 以降）。
        後処理（MemoryLLM）は旧パイプライン専用なので回さない。
        """
        from nous.application.chat.events import DoneSSE, TextDeltaSSE
        from nous.application.chat.pi_rpc_bridge import INTERNAL_TURN_MARK, get_bridge

        persona = ctx.persona
        if images:
            # Pi の RPC には画像を渡す口が無い（`prompt` は文字列だけ。実測）。
            # 黙って捨てると「添付したのに無視された」になるので、旧経路と同じ
            # キャプション経路で本文に溶かす（inference.py:294-310 と同じ発想）。
            user_message = await _absorb_images(config, user_message, images, persona)

        # 内部ターンの引数は worker が組み立てた判断プロンプトで、ユーザーの発話ではない。
        # 表示（feed の chat.message・chat_sessions のユーザー発言とセッション名）に出すと、
        # 判断プロンプトが履歴に延々と並ぶ（kanban #248）。内部かどうかは呼び出し元が
        # internal=True で渡す（接頭辞で判定すると旧内部窓への投稿が消える）。
        # pi 側は nous のセッションを知らないので、渡すターンに印を付ける（kanban #252）。
        pi_message = f"{INTERNAL_TURN_MARK}\n{user_message}" if internal else user_message
        # 内部ターンの窓は永続化しない（db=None）。
        session = _session_manager.get_or_create(
            persona,
            session_id,
            max_messages=config.max_stored_messages,
            db=None if internal else ctx.connection.get_memory_db(),
        )
        ctx.session_id = session_id

        # evict 時の要約（#203）: 旧経路は evict_callback を張って
        # あふれたターンを要約していた。ここに無いと、止めない長いセッションで
        # 要約が一度も走らない（session.stopped は終了時しか来ない）。
        _summary_tasks: list[asyncio.Task] = []
        # 内部窓はあふれても要約しない（判断プロンプトを要約する LLM 呼び出しは純粋な無駄）。
        if config.session_summarize and not internal:

            def _evict_cb(evicted: list[dict]) -> None:
                _summary_tasks.append(asyncio.create_task(_do_summarize(ctx, config, evicted)))

            session.evict_callback = _evict_cb

        if not internal:
            await ctx.event_bus.publish(
                CHAT_MESSAGE,
                {
                    "persona": persona,
                    "session_id": session_id,
                    "content": user_message,
                    "timestamp": get_now().isoformat(),
                },
            )

        yield ": heartbeat\n\n"

        # 内部ターンは表示用の履歴に user 発言として残さない（本文はモデルにだけ渡す）。
        user_msg_id = "" if internal else session.add("user", user_message, get_now())
        session.flush()

        bridge = get_bridge()
        text: list[str] = []
        # １ターンに assistant メッセージは複数来る（ツールの前後）ので、
        # 橋はそのままのリストを渡し、合算はここで行う。
        usage_parts: list[dict] = []
        # 履歴の形（segments）も同時に組む。これが無いと再読込でツールカードが
        # 消えて本文だけになり、旧経路の履歴と見た目が揃わない。
        segments: list[dict] = []
        dialog_timeout = bridge.dialog_timeout

        def on_dialog(owner: str, evt: dict) -> None:
            """UI へ通知するだけ。応答は POST /api/chat/{persona}/dialog -> submit_dialog。"""
            _turn_hub.publish_synthetic(
                owner,
                {
                    "type": "dialog_request",
                    "id": evt.get("id") or "",
                    "method": evt.get("method") or "",
                    "title": evt.get("title") or "",
                    "message": evt.get("message") or "",
                    "options": evt.get("options") or [],
                    "placeholder": evt.get("placeholder") or "",
                    "prefill": evt.get("prefill") or "",
                    "timeout": dialog_timeout,
                },
            )
            return None

        async for sse in bridge.stream_turn(
            persona,
            pi_message,
            on_dialog=on_dialog,
            text_sink=text,
            usage_sink=usage_parts,
            # 旧経路（`inference.py:503`）と同じ上限。切らないと大きな道具出力が
            # そのまま `segments` に残り、再読込のたびに全量が返る（#203）。
            tool_result_max_chars=config.tool_result_max_chars,
            # 旧経路（`inference.py:218`）の道具予算。Pi には上限が無いので
            # 数えて打ち切る（#203）。ラウンド上限も同じ理由で渡す
            # （`inference.py:102`。道具 1 回ずつを延々と回す型を止める）。
            max_tool_calls=config.max_tool_calls,
            max_tool_rounds=config.max_tool_rounds,
        ):
            _collect_segment(segments, sse)
            yield sse

        cancelled = turn_id in _cancelled_turns
        _cancelled_turns.discard(turn_id)
        full_response = "".join(text)
        if not full_response:
            # 止めた回は空のバブルを残さない。何も出ていないなら「中断」だけ履歴に書く。
            full_response = "（中断）" if cancelled else _empty_turn_text("")
            yield TextDeltaSSE(content=full_response).to_sse()

        total_usage = _sum_usage(usage_parts)
        # 本文は `content` に、道具の呼び出しと結果は `segments` に入れる。
        # 両方入れると履歴で本文が二重になるので text セグメントは除く。
        assistant_msg_id = session.add(
            "assistant",
            full_response,
            get_now(),
            segments=[s for s in segments if s["type"] != "text"] or None,
            usage=total_usage,
        )
        session.flush()

        # 内部応答（activity の判断 JSON・proactive の <silent>）はフィードに出さない。
        if not internal:
            await ctx.event_bus.publish(
                CHAT_LLM_RESPONSE,
                {
                    "persona": persona,
                    "session_id": session_id,
                    "content": full_response,
                    "timestamp": get_now().isoformat(),
                },
            )

        # 終端 done は id を持つここが出す（ブリッジは出さない）。
        # usage は Pi の `cost.total`（実額）をそのまま使うので、旧経路の
        # `_usage_with_cost`（単価からの概算）は通さない。
        yield DoneSSE(usage=total_usage, user_msg_id=user_msg_id, assistant_msg_id=assistant_msg_id).to_sse()

        # done の後に回す（旧パイプラインの後処理の相当分。#203）。
        # 中断したターンの後処理は回さない（途中の文を要約・記憶化すると、
        # 切れた文がそのまま「彼女の見解」として残る）。
        if not cancelled:
            await _pi_post_turn(ctx, config, _summary_tasks, full_response)
