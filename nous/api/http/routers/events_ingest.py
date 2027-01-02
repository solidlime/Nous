from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import TYPE_CHECKING, Any

from starlette.responses import JSONResponse

from nous.api.http.deps import _safe_get_context
from nous.api.http.errors import api_error
from nous.api.http.plugin_auth import plugin_key_gate
from nous.application.event_bus import EVENT_EVENTS_INGESTED
from nous.domain.memory.session_event import SessionEvent
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import ensure_aware, get_now
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

if TYPE_CHECKING:
    from starlette.requests import Request

logger = get_logger(__name__)

#: session_events の DDL を実行済みの DB キー（data_dir, persona）。
_SCHEMA_READY: set[tuple[str, str]] = set()
_SCHEMA_LOCK = threading.Lock()


def register_events_ingest_routes(mcp) -> None:
    """Register POST /api/events/ingest."""
    mcp.custom_route("/api/events/ingest", methods=["POST"])(events_ingest)


# ------------------------------------------------------------------
# POST /api/events/ingest — Plugin用HTTP取り込みAPI
# ------------------------------------------------------------------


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
        body: Any = await request.json()
    except (json.JSONDecodeError, TypeError):
        return api_error(400, "Invalid JSON")
    if not isinstance(body, dict):
        return api_error(400, "Expected JSON object")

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

    # 3. Ensure database schema exists (session_events table) — 一度だけ実行する。
    conn_mgr = ctx.connection
    db = conn_mgr.get_memory_db()
    schema_key = (str(getattr(conn_mgr, "data_dir", "")), str(getattr(conn_mgr, "persona", persona)))
    if schema_key not in _SCHEMA_READY:
        with _SCHEMA_LOCK:
            if schema_key not in _SCHEMA_READY:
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
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_session_events_session ON session_events(session_id, timestamp)"
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_session_events_persona ON session_events(persona, timestamp)"
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_session_events_type ON session_events(event_type, timestamp)"
                )
                db.commit()
                _SCHEMA_READY.add(schema_key)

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
    post_decay_state = None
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
                drifted = _apply_circadian_drift(ctx, persona, state)
                if drifted is not None and hasattr(drifted, "fatigue"):
                    state = drifted
                post_decay_state = state
        except Exception as e:
            logger.warning("events_ingest: decay pass failed: %s", e)

    # 4. Process events
    repo = SessionEventRepository(ctx.connection)
    inserted = 0
    skipped = 0
    inserted_events: list[dict[str, Any]] = []
    tool_count = 0
    text_chars = 0
    has_detail_content = False
    inserted_turns: list[tuple[str, str, str]] = []
    for ev in raw_events:
        if not isinstance(ev, dict):
            skipped += 1
            logger.warning("Skipping non-dict event entry in ingest for persona '%s'", persona)
            continue

        raw_type = ev.get("type")
        raw_summary = ev.get("summary")
        event_type = raw_type.strip() if isinstance(raw_type, str) else ""
        # 内部ターンは保存しない（kanban #252）。ここの1行で最終発言時刻・記憶抽出・
        # recall の文脈（injection は session_events を読む）からも同時に外れる。
        # 拡張は内部ターンを知らない（pi 側のセッション ID は独自）ので、nous が
        # ターンに付けた印を拡張がそのまま載せてくる。
        if event_type == "turn.completed" and ev.get("internal") is True:
            skipped += 1
            continue
        summary = raw_summary.strip() if isinstance(raw_summary, str) else ""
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
            if event.event_type == "turn.completed" and isinstance(event.detail, str):
                try:
                    parsed_detail = json.loads(event.detail)
                except (json.JSONDecodeError, TypeError):
                    parsed_detail = None
                if isinstance(parsed_detail, dict):
                    user_text = parsed_detail.get("user_text")
                    assistant_text = parsed_detail.get("assistant_text")
                    tool_log = parsed_detail.get("tool_calls_log")
                    uc = len(user_text) if isinstance(user_text, str) else 0
                    ac = len(assistant_text) if isinstance(assistant_text, str) else 0
                    tc = len(tool_log) if isinstance(tool_log, list) else 0
                    inserted_turns.append(
                        (
                            str(parsed_detail.get("turn_id") or ""),
                            user_text if isinstance(user_text, str) else "",
                            assistant_text if isinstance(assistant_text, str) else "",
                        )
                    )
                    if uc or ac or tc:
                        has_detail_content = True
                    text_chars += uc + ac
                    tool_count += tc
        # イベント単位のエラーはスキップして継続
        except Exception:
            logger.exception("Failed to insert session event for persona '%s'", persona)
            skipped += 1

    if post_decay_state is not None and has_detail_content:
        try:
            from nous.domain.persona.body_decay import compute_turn_body_load

            load = compute_turn_body_load(post_decay_state, tool_count=tool_count, text_chars=text_chars)
            if load:
                load_kwargs: dict[str, Any] = load
                ctx.persona_service.update_physical_state(persona, **load_kwargs)
        except Exception as e:
            logger.warning("events_ingest: body load failed: %s", e)

    from nous.application.memory.recall.feedback import (
        clear_pending_injection,
        find_addressed_carry_keys,
        is_memory_referenced,
        peek_pending_injection,
    )

    for ev_turn_id, _ev_user, ev_asst in inserted_turns:
        if len(ev_asst.strip()) < 20:
            clear_pending_injection(persona, turn_id=ev_turn_id)
            continue

        try:
            mem_svc = getattr(ctx, "memory_service", None)
            mem_repo = getattr(ctx, "memory_repo", None)
            if (
                mem_svc is not None
                and callable(getattr(mem_svc, "get_by_tags", None))
                and mem_repo is not None
                and callable(getattr(mem_repo, "mark_consumed", None))
            ):
                carry_res = mem_svc.get_by_tags(["journal:carry"])
                if isinstance(carry_res, Success) and carry_res.value:
                    now_carry = get_now()
                    live_carries = []
                    for m in carry_res.value:
                        valid_until = getattr(m, "valid_until", None)
                        if valid_until is None or (
                            isinstance(valid_until, datetime) and ensure_aware(valid_until) > ensure_aware(now_carry)
                        ):
                            live_carries.append(m)
                    addressed = find_addressed_carry_keys(live_carries, ev_asst)
                    if addressed:
                        mem_repo.mark_consumed(addressed)
        except Exception as e:
            logger.warning("events_ingest: carry consume failed: %s", e)

        try:
            mem_repo = getattr(ctx, "memory_repo", None)
            pending_keys = peek_pending_injection(persona, turn_id=ev_turn_id)
            if pending_keys and mem_repo is not None and callable(getattr(mem_repo, "find_by_keys", None)):
                found_res = mem_repo.find_by_keys(pending_keys)
                if isinstance(found_res, Success) and isinstance(found_res.value, dict):
                    used_keys: list[str] = []
                    unused_keys: list[str] = []
                    for k in pending_keys:
                        mem = found_res.value.get(k)
                        if mem is None:
                            continue
                        if is_memory_referenced(
                            str(getattr(mem, "content", "") or ""),
                            ev_asst,
                            str(getattr(mem, "key", k) or k),
                        ):
                            used_keys.append(k)
                        else:
                            unused_keys.append(k)
                    if used_keys and callable(getattr(mem_repo, "record_recall", None)):
                        mem_repo.record_recall(used_keys)
                    if unused_keys and callable(getattr(mem_repo, "record_unused_injection", None)):
                        mem_repo.record_unused_injection(unused_keys)
                    clear_pending_injection(persona, turn_id=ev_turn_id)
        except Exception as e:
            logger.warning("events_ingest: injection feedback failed: %s", e)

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
