from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import datetime

from nous.domain.shared.time_utils import get_now
from typing import TYPE_CHECKING, Any

from starlette.responses import JSONResponse, StreamingResponse

from nous.api.http.deps import _resolve_persona_from_request, _safe_get_context
from nous.api.http.errors import api_error
from nous.api.http.plugin_auth import plugin_key_gate
from nous.application.event_bus import (
    EVENT_BODY_STATE_CHANGED,
    EVENT_CONTEXT_UPDATED,
    EVENT_EMOTION_CHANGED,
    EVENT_EVENTS_INGESTED,
    EVENT_MEMORY_CREATED,
    EVENT_MEMORY_DELETED,
    EVENT_MEMORY_UPDATED,
    SESSION_ROLLBACK,
)
from nous.domain.memory.session_event import SessionEvent
from nous.domain.shared.result import Success
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)


_ALL_EVENT_TYPES = frozenset(
    {
        EVENT_MEMORY_CREATED,
        EVENT_MEMORY_UPDATED,
        EVENT_MEMORY_DELETED,
        EVENT_CONTEXT_UPDATED,
        EVENT_EMOTION_CHANGED,
        EVENT_BODY_STATE_CHANGED,
        SESSION_ROLLBACK,
        "config.updated",
    }
)


async def _summarize_session_end(ctx, persona: str, session_id: str) -> None:
    """session.stopped 受信時の終了サマリ生成（R1/R2）。fire-and-forget で実行される。

    ウィンドウ内（evict されていない未サマリ分）を SessionSummarizer で要約し、
    memory_create(tags=["session_summary"]) に保存する。失敗は非致命（suppress）。
    """
    # 循環 import 回避のため関数内 import（chat_stream.py:89 と同パターン）
    from nous.application.chat.service import _session_manager
    from nous.application.chat.summarizer import summarize_and_store
    from nous.config.settings import get_settings
    from nous.domain.config.chat_config import ChatConfigFileRepository

    with contextlib.suppress(Exception):
        db = ctx.connection.get_memory_db()
        window = _session_manager.get_or_create(persona, session_id, db=db)
        turns = [{"role": n["role"], "content": n["content"]} for n in window.get_active_path()]
        if not turns:
            logger.debug("session stop hook: empty window, skip (persona=%s session=%s)", persona, session_id)
            return
        config = ChatConfigFileRepository(get_settings().data_root).get(persona)
        await summarize_and_store(ctx, config, turns)


def _on_session_summary_done(task: asyncio.Task) -> None:
    """バックグラウンドタスクの例外をログに残す（非致命）。"""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.warning("session stop hook task failed: %s", exc)


def register_events_routes(mcp) -> None:
    """Register SSE events endpoint."""

    @mcp.custom_route("/api/events/{persona}", methods=["GET"])
    async def events_sse(request: Request) -> StreamingResponse:
        """SSE streaming endpoint for real-time event delivery.

        Query params:
            topics: comma-separated event type prefixes (e.g. "memory,context")
                    If omitted, all event types are delivered.
        """
        persona = _resolve_persona_from_request(request)
        ctx = _safe_get_context(persona)
        if not ctx:

            async def not_found():
                yield f"event: error\ndata: {json.dumps({'message': 'Persona not found'})}\n\n"

            return StreamingResponse(not_found(), media_type="text/event-stream")

        # Parse topic filter
        topics_param = request.query_params.get("topics", "")
        topic_prefixes = [t.strip() for t in topics_param.split(",") if t.strip()] if topics_param else []

        # Determine which event types to subscribe to
        if topic_prefixes:
            subscribed_events = {
                et for et in _ALL_EVENT_TYPES if any(et.startswith(tp) or et == tp for tp in topic_prefixes)
            }
        else:
            subscribed_events = set(_ALL_EVENT_TYPES)

        queue: asyncio.Queue = asyncio.Queue()

        # Create subscriber handler
        async def on_event(event_type: str, data: dict):
            if event_type in subscribed_events:
                await queue.put((event_type, data))

        # Subscribe to EventBus
        for et in subscribed_events:
            ctx.event_bus.subscribe(et, on_event)

        async def event_stream():
            try:
                # Initial connection confirmation
                yield "event: connected\ndata: {}\n\n"

                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event_type, data = await asyncio.wait_for(queue.get(), timeout=15.0)
                        payload = json.dumps(data, ensure_ascii=False, default=str)
                        yield f"event: {event_type}\ndata: {payload}\n\n"
                    except TimeoutError:
                        # Keepalive comment (SSE spec: lines starting with : are comments)
                        yield ": keepalive\n\n"
            except asyncio.CancelledError:
                raise  # キャンセルは飲み込まない（外側 wait_for が StopAsyncIteration に化ける事故防止）
            # SSEストリーミング中の非致命的エラー
            except Exception as e:
                logger.debug("SSE stream error for persona '%s': %s", persona, e)
            finally:
                # Unsubscribe on disconnect
                for et in subscribed_events:
                    ctx.event_bus.unsubscribe(et, on_event)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    # ------------------------------------------------------------------
    # POST /api/events/ingest — Plugin用HTTP取り込みAPI
    # ------------------------------------------------------------------

    @mcp.custom_route("/api/events/ingest", methods=["POST"])
    async def events_ingest(request: Request) -> JSONResponse:
        """Ingest session events from external plugins via HTTP POST.

        Accepts JSON body with:
        {
            \"session_id\": \"sess_abc\",
            \"persona\": \"herta\",
            \"events\": [
                {
                    \"type\": \"tool_call\",
                    \"timestamp\": \"2026-06-12T22:30:00+09:00\",
                    \"summary\": \"memory_create: remembered something\",
                    \"detail\": null,
                    \"metadata\": {\"tool_name\": \"memory_create\"}
                }
            ]
        }
        """
        # 0. Plugin API authentication — 何よりも先に通す。body をパースする前に
        #    弾くことで、無認証の呼び出しに (a) 任意サイズの JSON を読ませず、
        #    (b) persona の存在やホット状態を応答時間・ログから読ませない。
        rejected = plugin_key_gate(request)
        if rejected is not None:
            return rejected

        # 1. Parse JSON body
        try:
            body: dict[str, Any] = await request.json()
        except (json.JSONDecodeError, TypeError):
            return api_error(400, "Invalid JSON")

        # 2. Extract required fields
        session_id = body.get("session_id")
        persona = body.get("persona")
        raw_events: list[dict[str, Any]] | None = body.get("events")

        if not persona or not isinstance(persona, str):
            return api_error(400, "Missing or invalid 'persona'")
        if not session_id or not isinstance(session_id, str):
            return api_error(400, "Missing or invalid 'session_id'")
        if not isinstance(raw_events, list):
            return api_error(400, "Missing or invalid 'events' (expected list)")

        # 2. Get AppContext for the persona（認証済みの呼び出しだけがここに来る）
        ctx = _safe_get_context(persona)
        if not ctx:
            return api_error(404, "Persona not found")

        # 3. Ensure database schema exists (session_events table)
        db = ctx.connection.get_memory_db()
        db.execute("""
            CREATE TABLE IF NOT EXISTS session_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                persona TEXT NOT NULL,
                event_type TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                summary TEXT NOT NULL,
                detail TEXT,
                metadata_json TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_session_events_session ON session_events(session_id, timestamp)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_session_events_persona ON session_events(persona, timestamp)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_session_events_type ON session_events(event_type, timestamp)")
        db.commit()

        # 5.9 turn.completed の ingest は Web チャットのターン開始と対称に減衰を回す。
        #     insert より前に行う: circadian drift は session_events の last_activity_at を
        #     基準にするため、insert 後だと elapsed が 0 になり必ず発火しない。
        #     relationship 減衰はノート生成のみで永続化しないため呼ばない（pi 側に消費先が無い）。
        # 内部ターン（自発ターンの判断プロンプト）は「ユーザーが喋った」ではない（kanban #252）。
        # pi 拡張が internal: true を載せてくるので、それは対話として数えない。
        has_turn_completed = any(
            isinstance(ev, dict) and ev.get("type") == "turn.completed" and ev.get("internal") is not True
            for ev in raw_events
        )
        if has_turn_completed:
            try:
                state_result = ctx.persona_service.get_context(persona)
                if isinstance(state_result, Success):
                    # 循環 import 回避のため関数内 import（8.5 の memory_extraction と同じ規約）
                    from nous.api.mcp._tools_helpers import (
                        _apply_body_decay,
                        _apply_circadian_drift,
                        _apply_emotion_decay,
                    )

                    state, _ = await _apply_emotion_decay(ctx, persona, state_result.value)
                    state = await _apply_body_decay(ctx, persona, state)
                    _apply_circadian_drift(ctx, persona, state)
            except Exception as e:
                logger.warning("events_ingest: decay pass failed: %s", e)

        # 4. Process events
        repo = SessionEventRepository(ctx.connection)
        inserted = 0
        skipped = 0
        inserted_events: list[dict[str, Any]] = []
        for ev in raw_events:
            if not isinstance(ev, dict):
                skipped += 1
                logger.warning("Skipping non-dict event entry in ingest for persona '%s'", persona)
                continue

            event_type = ev.get("type", "").strip()
            # 内部ターンは保存しない（kanban #252）。ここの1行で最終発言時刻・記憶抽出・
            # recall の文脈（injection は session_events を読む）からも同時に外れる。
            # 拡張は内部ターンを知らない（pi 側のセッション ID は独自）ので、nous が
            # ターンに付けた印を拡張がそのまま載せてくる。
            if event_type == "turn.completed" and ev.get("internal") is True:
                skipped += 1
                continue
            summary = ev.get("summary", "").strip()
            if not event_type or not summary:
                skipped += 1
                logger.warning("Skipping event with missing type/summary for session '%s'", session_id)
                continue

            # Parse timestamp (optional — defaults to now)
            raw_ts = ev.get("timestamp")
            if raw_ts:
                try:
                    timestamp = datetime.fromisoformat(raw_ts)
                except (ValueError, TypeError):
                    skipped += 1
                    logger.warning("Skipping event with invalid timestamp '%s'", raw_ts)
                    continue
            else:
                timestamp = get_now()

            detail = ev.get("detail")
            metadata = ev.get("metadata")
            # 境界の正規化: SessionEvent 契約は detail: str | None。外部 Plugin (pi nous-events) は
            # dict を送り得るため JSON 文字列に落とし込む (sqlite binding error 対策)。
            if detail is not None and not isinstance(detail, str):
                detail = json.dumps(detail, ensure_ascii=False) if isinstance(detail, (dict, list)) else str(detail)

            event = SessionEvent(
                session_id=session_id,
                persona=persona,
                event_type=event_type,
                timestamp=timestamp,
                summary=summary,
                detail=detail,
                metadata=metadata,
            )
            try:
                # 同じイベントが既にあれば挿入しない。再送（クライアントの retry・
                # 二重 POST）で inventory の add_items が二重に効くのを防ぐ
                # （計画書 12.5.6 の dedupe。二重適用が無いこと）。
                if repo.exists_identical(event):
                    skipped += 1
                    continue
                repo.insert(event)
                inserted += 1
                inserted_events.append(ev)
            # イベント単位のエラーはスキップして継続
            except Exception:
                logger.exception("Failed to insert session event for persona '%s'", persona)
                skipped += 1

        # 5. Publish event via EventBus
        try:
            await ctx.event_bus.publish(
                EVENT_EVENTS_INGESTED,
                {
                    "persona": persona,
                    "session_id": session_id,
                    "count": inserted,
                    "skipped": skipped,
                },
            )
        # 公開失敗は非致命的
        except Exception:
            logger.exception("Failed to publish events.ingested event for persona '%s'", persona)

        # 5.5 turn.completed は「対話」なので最終会話時刻を更新する（pi 経由の対話が
        #     proactive の idle 判定に「放置」と誤認されないように）。
        if has_turn_completed:
            try:
                ctx.persona_service.record_conversation_time(persona)
            except Exception as e:
                logger.warning("events_ingest: record_conversation_time failed: %s", e)

        # 6. Session stop hook（R1/R2）: session.stopped 受信時のみ
        #    fire-and-forget で終了サマリを生成（evict 未発生の短いセッション対策）
        if any(isinstance(ev, dict) and ev.get("type") == "session.stopped" for ev in raw_events):
            task = asyncio.create_task(_summarize_session_end(ctx, persona, session_id))
            task.add_done_callback(_on_session_summary_done)

        # 6.5 turn.completed hook extraction（Task B）: pi 対話ターンの記憶化。
        #     認証ガードを通過した後段でのみ発火する。session.stopped は既存 path 専用（二重保存防止）。
        #     循環 import を避けるため関数内 import（_summarize_session_end と同パターン）
        from nous.application.hooks.memory_extraction import (
            HOOK_EXTRACTION_EVENT_TYPES,
            run_hook_extraction,
        )
        from nous.domain.memory.service import _track_background_task

        for ev in inserted_events:
            if ev.get("type") in HOOK_EXTRACTION_EVENT_TYPES:
                _track_background_task(run_hook_extraction(ctx, persona, ev, session_id))

        # 7. Return success response
        return JSONResponse({"status": "ok", "count": inserted, "skipped": skipped})
