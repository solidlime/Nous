"""ChatService: パイプライン型チャットオーケストレーター。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from typing import TYPE_CHECKING

from nous.application.chat.pipeline.compress import CompressStep
from nous.application.chat.pipeline.context import ChatTurnContext
from nous.application.chat.pipeline.inference import InferenceStep
from nous.application.chat.pipeline.post import PostProcessStep
from nous.application.chat.pipeline.prepare import PrepareStep
from nous.application.chat.pipeline.prompt import PromptBuildStep
from nous.application.chat.session_store import SessionManager
from nous.application.chat.tools.definitions import get_filtered_tools
from nous.application.chat.tools.registry import ToolRegistry
from nous.application.chat.turn_hub import TurnHub
from nous.application.event_bus import CHAT_LLM_RESPONSE, CHAT_MESSAGE, SESSION_COMPACT
from nous.domain.shared.time_utils import get_now
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.mcp_client import MCPClientPool

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from nous.application.chat.tree_session import TreeSessionWindow
    from nous.application.use_cases import AppContext
    from nous.domain.config.chat_config import ChatConfig
    from nous.infrastructure.llm.base import ToolDefinition
    from nous.infrastructure.tools import ToolSearchEngine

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


def _chat_backend() -> str:
    """チャットのバックエンド。`pi` なら Pi RPC、それ以外はレガシーパイプライン。"""
    return os.environ.get("NOUS_CHAT_BACKEND", "legacy").strip().lower()


class TurnBusyError(Exception):
    """同一 persona のターン実行中に新規ターン要求（router は 409 を返す）。"""


#: 実行中ターンの task 強参照。``create_task`` の戻り値を捨てると GC が回収し得て、
#: ``finally`` の ``end_turn`` が走らないまま persona が 409 で固まる。
_background_tasks: set[asyncio.Task] = set()


def _spawn_turn(coro) -> asyncio.Task:
    """ターン task を起動し、完了まで強参照を保持する。"""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


async def _run_post_process(ctx: AppContext, config: ChatConfig, session, turn_ctx, debug: bool = False) -> None:
    """done 送出後の後処理（MemoryLLM・記憶保存・SSE）をターン枠の外で走らせる。

    ``chat()`` の done 後に直列で await していたため、後処理の 7〜24 秒の間
    次の送信が 409 で待たされていた。SSE は TurnHub へ直接配信する
    （``response_replaced`` と同じ経路）。
    """
    try:
        async for ev in PostProcessStep().run(ctx, config, session, turn_ctx, debug=debug, emit_done=False):
            _turn_hub.publish(ctx.persona, ev.to_sse())
    except Exception:
        logger.exception("PostProcessStep failed")
        _turn_hub.publish_synthetic(ctx.persona, {"type": "error", "message": "internal error"})
    finally:
        # クライアント切断時も記憶の書き込みを落とさない
        session.flush()


# ── Tool search engine (search_tools) ─────────────────────────────────────────

#: ツール定義の指紋 → 検索エンジン。定義が変わらない限り再構築しない
#: （毎ターン Qdrant 接続と埋め込みモデルロードを支払わないため）。
_tool_index_cache: tuple[str, ToolSearchEngine] | None = None


def _tool_fingerprint(tools: list[ToolDefinition]) -> str:
    """deferred ツール定義の指紋。名前・説明・スキーマが同じなら同じ値。"""
    body = "\n".join(
        f"{t.name}\x00{t.description}\x00{json.dumps(t.input_schema, sort_keys=True, ensure_ascii=False)}"
        for t in tools
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


async def _ensure_tool_index(registry: ToolRegistry) -> ToolSearchEngine | None:
    """ツール検索エンジンを初期化し、deferred ツールを Qdrant にインデックスする。

    同じツール定義なら前回のエンジンを再利用する。
    失敗時は None を返し、search_tools は無効化される。
    """
    global _tool_index_cache
    deferred_tools = [t for t in registry.get_all_tools() if t.defer_loading]
    fingerprint = _tool_fingerprint(deferred_tools)
    if _tool_index_cache is not None and _tool_index_cache[0] == fingerprint:
        return _tool_index_cache[1]

    try:
        from qdrant_client import AsyncQdrantClient

        from nous.config.settings import get_settings
        from nous.infrastructure.embedding.model import EmbeddingModel
        from nous.infrastructure.tools import ToolSearchEngine, ToolVectorStore

        settings = get_settings()
        client = AsyncQdrantClient(url=settings.qdrant.url, api_key=settings.qdrant.api_key, timeout=10)
        embed = EmbeddingModel()
        vector_store = ToolVectorStore(client, embed)
        await vector_store.ensure_collection()

        if deferred_tools:
            await vector_store.index_tools(deferred_tools)

        engine = ToolSearchEngine(vector_store)
        _tool_index_cache = (fingerprint, engine)
        logger.info("Tool search engine initialized (%d deferred tools indexed)", len(deferred_tools))
        return engine
    except Exception as exc:
        logger.warning("Tool search engine initialization failed (search_tools disabled): %s", exc)
        return None


async def _execute_search_tools(
    engine: ToolSearchEngine,
    registry: ToolRegistry,
    config: ChatConfig,  # noqa: ARG001
    tool_input: dict,
) -> dict:
    """search_tools 実行ハンドラ。deferred ツールを検索し、発見したツールを登録する。"""
    query = tool_input.get("query", "")
    top_k = int(tool_input.get("top_k", 5))
    results = await engine.search(query, top_k)
    for r in results:
        registry.mark_discovered(r.tool_name)
    items = [f"- {r.tool_name}: {r.description[:100]}..." for r in results]
    return {
        "status": "ok",
        "tools": "\n".join(items),
        "count": len(results),
    }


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
    ) -> AsyncIterator[str]:
        """バックエンドを選んで1ターン分の SSE を返す。**選択はここだけ**。

        ``chat_turn``（画面）と inbox の配達（``main._answer_consult``）の両方が
        ここを通る。以前は配達側が ``chat()`` を直に呼んでいたため、``pi`` 環境でも
        旧パイプラインが走り、人格の ``api_key`` が空で全件落ちていた（実測）。
        """
        if _chat_backend() == "pi":
            return self._pi_turn_events(ctx, config, session_id, user_message, turn_id or "", images or [])
        return self.chat(ctx, config, session_id, user_message, debug=debug, images=images or [], turn_id=turn_id)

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

    async def _pi_turn_events(
        self,
        ctx: AppContext,
        config: ChatConfig,
        session_id: str,
        user_message: str,
        turn_id: str,
        images: list[dict],
    ) -> AsyncIterator[str]:
        """Pi RPC バックエンドの1ターン。SSE 文字列を yield する。

        永続化は既存の SessionManager 経路のまま（Pi の JSONL を正本にするのは S6 以降）。
        後処理（MemoryLLM）は旧パイプライン専用なので回さない。
        """
        from nous.application.chat.events import DoneSSE, TextDeltaSSE
        from nous.application.chat.pi_rpc_bridge import get_bridge

        persona = ctx.persona
        if images:
            logger.warning("pi backend ignores %d attachment(s) persona=%s turn=%s", len(images), persona, turn_id)

        session = _session_manager.get_or_create(
            persona, session_id, max_messages=config.max_stored_messages, db=ctx.connection.get_memory_db()
        )
        ctx.session_id = session_id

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

        user_msg_id = session.add("user", user_message, get_now())
        session.flush()

        bridge = get_bridge()
        text: list[str] = []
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

        async for sse in bridge.stream_turn(persona, user_message, on_dialog=on_dialog, text_sink=text):
            yield sse

        full_response = "".join(text)
        if not full_response:
            full_response = _empty_turn_text("")
            yield TextDeltaSSE(content=full_response).to_sse()

        assistant_msg_id = session.add("assistant", full_response, get_now())
        session.flush()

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
        yield DoneSSE(usage=None, user_msg_id=user_msg_id, assistant_msg_id=assistant_msg_id).to_sse()

    async def chat(
        self,
        ctx: AppContext,
        config: ChatConfig,
        session_id: str,
        user_message: str,
        debug: bool = False,
        images: list[dict] | None = None,
        turn_id: str | None = None,
    ) -> AsyncIterator[str]:
        session: TreeSessionWindow | None = None
        turn_ctx: ChatTurnContext | None = None
        full_response = ""
        try:
            persona = ctx.persona
            db = ctx.connection.get_memory_db()
            session = _session_manager.get_or_create(
                persona, session_id, max_messages=config.max_stored_messages, db=db
            )

            # Propagate session_id to AppContext so MCP tools can use it for
            # Hebbian co-activation linking via MemoryLinkService.
            ctx.session_id = session_id

            turn_ctx = ChatTurnContext(
                session_id=session_id,
                user_message=user_message,
                images=images or [],
                turn_id=turn_id or uuid.uuid4().hex,
            )

            # Publish chat.message event for server-side history
            await ctx.event_bus.publish(
                CHAT_MESSAGE,
                {
                    "persona": persona,
                    "session_id": session_id,
                    "content": user_message,
                    "timestamp": get_now().isoformat(),
                },
            )

            # Send SSE heartbeat immediately so the frontend stream reader doesn't time out
            # during the potentially heavy PrepareStep (memory retrieval, context building).
            yield ": heartbeat\n\n"

            # PrepareStep: pending_memory_task 待機 + EmotionDecay + コンテキスト取得
            await PrepareStep().run(ctx, session, turn_ctx, config=config)

            # PromptBuildStep: system プロンプト組み立て
            PromptBuildStep().run(ctx, config, turn_ctx)

            # InferenceStep + PostProcessStep: MCPプール共有
            async with MCPClientPool(config.mcp_servers) as mcp_pool:
                builtin = get_filtered_tools(config) if config.enable_memory_tools else []
                _tool_names = [t.name for t in builtin]
                has_img = "image_generate" in _tool_names
                logger.debug(
                    "Chat tools assembled: image_gen_enabled=%s, tools=%d, has_image_generate=%s, names=%s",
                    getattr(config, "image_gen_enabled", "MISSING"),
                    len(builtin),
                    has_img,
                    _tool_names,
                )
                registry = ToolRegistry(builtin, mcp_pool)

                # ツール検索エンジンの初期化（search_tools 機能）
                _search_engine = await _ensure_tool_index(registry)
                if _search_engine:
                    _reg_ref = registry  # closure capture
                    registry.set_search_handler(
                        lambda ctx, config, ti: _execute_search_tools(_search_engine, _reg_ref, config, ti)
                    )
                    logger.info("search_tools handler registered (%d tools visible)", len(registry.get_visible_tools()))

                session_messages = session.get_labeled_messages()

                # CompressStep: トークン予算超過時に window から永続 evict して圧縮する
                messages = await CompressStep().run(ctx, config, turn_ctx, session_messages, session)

                # Notify frontend if compression occurred
                comp_info = getattr(turn_ctx, "_compression_info", None)
                if comp_info:
                    # Publish compaction event
                    await ctx.event_bus.publish(
                        SESSION_COMPACT,
                        {
                            "persona": persona,
                            "session_id": session_id,
                            "before_tokens": comp_info["before_tokens"],
                            "after_tokens": comp_info["after_tokens"],
                            "timestamp": get_now().isoformat(),
                        },
                    )
                    from nous.application.chat.events import ContextCompressedSSE

                    yield ContextCompressedSSE(
                        before_tokens=comp_info["before_tokens"],
                        after_tokens=comp_info["after_tokens"],
                        budget=comp_info["budget"],
                        mode=config.context_compression_mode,
                    ).to_sse()

                # Save user message BEFORE inference (so it's persisted even if client disconnects)
                now = get_now()
                user_msg_id = session.add("user", turn_ctx.user_message, now)
                turn_ctx.user_msg_id = user_msg_id

                # Collect and stream LLM response
                full_response = ""
                llm_error = ""
                async for event in InferenceStep().run(ctx, config, messages, turn_ctx, registry):
                    yield event.to_sse()
                    # Collect text deltas for chat.llm_response event
                    from nous.application.chat.events import ErrorSSE, TextDeltaSSE

                    if isinstance(event, ErrorSSE):
                        # 落ちた原因はここでしか手に入らない（後段は空文字しか見えない）
                        llm_error = str(event.message or "")
                    elif isinstance(event, TextDeltaSSE):
                        full_response += event.content

                # 何も残らずに終わったターンは「送信が無視された」ように見える（#31）。
                # 失敗を1行だけ吹き出しに残す（保存されるのでリロードにも耐える）。
                if not full_response and not turn_ctx.tool_calls_log:
                    from nous.application.chat.events import TextDeltaSSE

                    full_response = _empty_turn_text(llm_error)
                    turn_ctx.full_response = full_response
                    turn_ctx.segments.append({"type": "text", "content": full_response})
                    yield TextDeltaSSE(content=full_response).to_sse()

                # Save assistant response BEFORE PostProcessStep
                if full_response or turn_ctx.tool_calls_log:
                    if not full_response and turn_ctx.tool_calls_log:
                        full_response = _build_tool_only_fallback(turn_ctx.tool_calls_log)
                    assistant_msg_id = session.add(
                        "assistant",
                        full_response,
                        get_now(),
                        tool_calls=turn_ctx.tool_calls_log if turn_ctx.tool_calls_log else None,
                        segments=turn_ctx.segments if turn_ctx.segments else None,
                        usage=turn_ctx.usage or None,
                    )
                    turn_ctx.assistant_msg_id = assistant_msg_id
                    turn_ctx.full_response = full_response

                # Force-persist to SQLite BEFORE done
                # so reload-after-response doesn't lose messages
                session.flush()

            if full_response:
                await ctx.event_bus.publish(
                    CHAT_LLM_RESPONSE,
                    {
                        "persona": persona,
                        "session_id": session_id,
                        "content": full_response,
                        "timestamp": get_now().isoformat(),
                    },
                )

            from nous.application.chat.events import DoneSSE

            yield DoneSSE(
                truncated=turn_ctx.was_truncated,
                usage=_usage_with_cost(config, turn_ctx.usage),
                user_msg_id=turn_ctx.user_msg_id,
                assistant_msg_id=turn_ctx.assistant_msg_id,
            ).to_sse()

            # done が体感の終端。後処理（MemoryLLM）はターン枠の外へ逃がす。
            # ここから戻ると chat_turn の finally が end_turn するので、
            # 後処理の 7〜24 秒を次の送信が 409 で待たされることがなくなる。
            _spawn_turn(_run_post_process(ctx, config, session, turn_ctx, debug=debug))
        except Exception:
            logger.exception("Chat pipeline crashed")
            # 途中まで生成できていた本文は捨てない
            if session is not None and turn_ctx is not None:
                _persist_partial(session, turn_ctx, full_response)
            from nous.application.chat.events import ErrorSSE

            yield ErrorSSE(message="（ごめん、今のうまく処理できなかった）").to_sse()
