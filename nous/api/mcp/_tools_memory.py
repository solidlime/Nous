"""Auto-generated from tools.py split — _tools_memory.py."""

from __future__ import annotations

import base64
import json
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from nous.api.mcp._envelope import ToolErrorCode, tool_error, tool_ok
from nous.api.mcp._tools_helpers import _truncate_snippet, tool_called_audited
from nous.application.wiki.questions import (
    close_open_questions,
    delete_memories,
    find_open_questions,
    is_open_question,
    question_key_of,
)
from nous.domain.search.diagnostics import SearchDiagnostics
from nous.domain.search.engine import SearchQuery, SearchResult
from nous.domain.search.policy import RankPolicy
from nous.domain.shared.errors import DuplicateMemoryError
from nous.domain.shared.result import Failure, Success
from nous.domain.shared.time_utils import format_iso, relative_time_str
from nous.domain.value_objects import _VALID_EMOTIONS, ensure_project_tag, normalize_importance, normalize_project_slug

# Default recency boost for memory_search (RRF recency bonus multiplier).
# Single source of truth — tools.py schema default references this.
# 0.05 は ranker の**相対乗数**（タイブレーク方式）の重み。RRFRanker は関連度が
# 近い候補間でのみ順位を決める（multiplier ∈ 1.0..1.0+weight, 最大 +5%）ので、
# recency_weight=0.05 でも関連度上位の古い記憶を押し負けさせない（ja_or_005
# 「VRM 照明」で gold が top1 を維持）。旧・絶対加算方式では 0.05 が RRF スコア
# （~0.016）を支配していたため 0.0 に落としていた回帰を、乗数化で 0.05 に復帰。
# SearchQuery.recency_weight の既定と同一値に統一する。
MEMORY_SEARCH_RECENCY_WEIGHT_DEFAULT = 0.05
MEMORY_SEARCH_IMPORTANCE_WEIGHT_DEFAULT = 0.1

# Minimum similarity for query-based destructive resolution (memory_delete /
# memory_update by query). Single source — audit:M6:
# an unrelated query must never resolve to a delete/update target.
QUERY_RESOLVE_MIN_SCORE = 0.3

logger = logging.getLogger(__name__)


def _err(msg: str) -> str:
    """Error wrapper: message → common envelope JSON, VALIDATION_ERROR (audit C1)."""
    return tool_error(ToolErrorCode.VALIDATION_ERROR, msg)


if TYPE_CHECKING:
    from nous.application.use_cases import AppContext


@tool_called_audited("memory_create")
async def _tool_memory_create(
    ctx: AppContext,
    persona: str,
    content: str = "",
    importance: float | None = None,
    tags: list[str] | None = None,
    privacy_level: str = "internal",
    source_context: str | None = None,
    kind: str = "semantic",
    defer_vector: bool = False,
    skip_duplicate_check: bool = False,
    project: str | None = None,
) -> str:
    """Create a memory. Current persona state (emotion, body_state) is automatically
    snapshotted at creation time. Always call context_update/update_context *before*
    memory_create if your emotional/physical state has changed, so the snapshot
    captures your latest state.
    project: セッションの project:<slug> タグ（AGENTS.md の project: 行）。指定時は
    tags に project:<slug> を必ず含める（既存 project:* があれば尊重）。"""
    if not content:
        return _err("content is required")
    if importance is not None and not (0.0 <= importance <= 1.0):
        return _err("importance must be between 0.0 and 1.0")
    importance = importance if importance is not None else 0.5

    # Auto-snapshot current persona state
    emotion_snap, intensity_snap, body_snap, snapped_at = ctx.persona_service.get_state_snapshot(persona)

    if project:
        tags = ensure_project_tag(tags, project)

    result = await ctx.memory_service.create_memory(
        content=content,
        importance=importance,
        tags=tags,
        privacy_level=privacy_level or "internal",
        source_context=source_context,
        kind=kind,
        emotion=emotion_snap,
        emotion_intensity=intensity_snap,
        body_state=body_snap,
        state_snapped_at=snapped_at,
        skip_duplicate_check=skip_duplicate_check,
        session_id=getattr(ctx, "session_id", None),
    )
    if isinstance(result, Success):
        m = result.value
        ctx.record_memory_access(m.key)
        await ctx.event_bus.publish(
            "memory.created",
            {
                "key": m.key,
                "persona": persona,
                "content_preview": content[:100],
                "tags": tags or [],
                "importance": importance,
            },
        )
        return tool_ok({"key": m.key, "auto_emotion": True})

    # Handle duplicate errors with the same response format as before
    if isinstance(result.error, DuplicateMemoryError):
        dup = result.error
        response: dict = {"status": "duplicate", "message": str(dup)}
        if dup.similar_to:
            response["similar_to"] = dup.similar_to
        if dup.duplicate_key:
            response["duplicate_of"] = dup.duplicate_key
        return tool_ok(response)

    return _err(str(result.error))


async def _tool_memory_read(
    ctx: AppContext,
    persona: str,
    memory_key: str | None = None,
    limit: int = 10,
    offset: int = 0,
) -> str:
    """Read a memory by key, or list most recent if key omitted. Use limit/offset for pagination."""
    if memory_key:
        result = ctx.memory_service.get_memory(memory_key)
        if isinstance(result, Success):
            m = result.value
            ctx.record_memory_access(m.key)
            try:
                repo = getattr(ctx, "memory_repo", None)
                record_recall = getattr(repo, "record_recall", None)
                if callable(record_recall):
                    record_recall([m.key])
            except Exception:
                logger.debug("memory_read record_recall failed", exc_info=True)
            emotion_line = f"Emotion: {m.emotion}"
            if m.emotion_intensity:
                emotion_line += f" (intensity: {m.emotion_intensity})"
            result_text = (
                f"Key: {m.key}\nContent: {m.content}\n"
                f"Importance: {m.importance}\n{emotion_line}\n"
                f"Tags: {m.tags}\nCreated: {m.created_at}"
            )
            await ctx.event_bus.publish(
                "tool.called",
                {
                    "persona": persona,
                    "session_id": getattr(ctx, "session_id", None),
                    "tool_name": "memory_read",
                    "params_summary": f"memory_key={memory_key}",
                    "result_summary": f"Read memory: {m.key}",
                    "success": True,
                },
            )
            return result_text
        await ctx.event_bus.publish(
            "tool.called",
            {
                "persona": persona,
                "session_id": getattr(ctx, "session_id", None),
                "tool_name": "memory_read",
                "params_summary": f"memory_key={memory_key}",
                "result_summary": str(result.error),
                "success": False,
            },
        )
        return tool_error(
            ToolErrorCode.INTERNAL,
            str(result.error),
        )
    else:
        memories_result = ctx.memory_service.get_recent(limit=limit + offset)
        if isinstance(memories_result, Success):
            items = memories_result.value[offset : offset + limit]
            count_result = ctx.memory_service.count_memories()
            total_count = count_result.value if isinstance(count_result, Success) else len(items)
            return tool_ok(
                {
                    "memories": [
                        {
                            "key": m.key,
                            "content": m.content,
                            "importance": m.importance,
                            "emotion": m.emotion,
                            "tags": m.tags,
                            "created_at": str(m.created_at) if m.created_at else None,
                        }
                        for m in items
                    ],
                    "total_count": total_count,
                }
            )
        await ctx.event_bus.publish(
            "tool.called",
            {
                "persona": persona,
                "session_id": getattr(ctx, "session_id", None),
                "tool_name": "memory_read",
                "params_summary": f"limit={limit}, offset={offset}",
                "result_summary": str(memories_result.error),
                "success": False,
            },
        )
        return _err(str(memories_result.error))


@tool_called_audited("memory_update")
async def _tool_memory_update(
    ctx: AppContext,
    persona: str,
    memory_key: str = "",
    query: str = "",
    content: str | None = None,
    importance: float | None = None,
    emotion: str | None = None,
    emotion_intensity: float | None = None,
    tags: list[str] | None = None,
    privacy_level: str | None = None,
    new_content: str | None = None,
    resolved: bool = False,
) -> str:
    """Update a memory. Only provided fields are changed.
    importance must be 0.0-1.0. Invalid emotion returns error.
    query: search query to resolve memory_key (alternative to direct memory_key).
    resolved: その記憶が未解決の問い（open-question）なら「解消済み」として閉じる
    （同じ問いの重複も一緒に消す）。閉じる = 削除なので内容は戻らない。"""
    # query から key を解決（builtin互換・audit:M6: threshold-guarded）
    if query and not memory_key:
        search_result = await ctx.search_engine.search(SearchQuery(text=query, top_k=1))
        if isinstance(search_result, Failure) or not search_result.value:
            return _err(f"No memory found for query: {query}")
        item = search_result.value[0]
        mem = item[0] if isinstance(item, tuple) else item
        score = getattr(item, "score", None) if not isinstance(item, tuple) else None
        if not isinstance(score, (int, float)) or score < QUERY_RESOLVE_MIN_SCORE:
            return _err(
                f"Ambiguous match: top score {score} is below {QUERY_RESOLVE_MIN_SCORE}. "
                "Nothing updated. Use the exact memory_key."
            )
        target = getattr(mem, "memory", mem)
        memory_key = getattr(target, "key", "")
        if not memory_key:
            return _err("memory key not found")

    # builtin からの new_content フォールバック
    if content is None and new_content is not None:
        content = new_content

    if not memory_key:
        return _err("memory_key is required for update")

    # ── 解消（#55）: 未解決の問いは「更新」ではなく閉じる。Zero Inbox なので閉じる = 消す ──
    if resolved:
        target = ctx.memory_service.get_memory(memory_key)
        if isinstance(target, Failure):
            return _err(f"memory not found: {memory_key}")
        memory = target.value
        if not is_open_question(memory):
            return _err(f"not an open question: {memory_key}")
        key = question_key_of(memory)
        closed = await close_open_questions(ctx, persona, key) if key else await delete_memories(ctx, persona, [memory])
        await ctx.event_bus.publish(
            "memory.updated",
            {"key": memory_key, "persona": persona, "changes": ["resolved"], "closed": closed},
        )
        return tool_ok({"key": memory_key, "resolved": True, "closed": closed})

    # ── Input validation ──
    if content is not None and len(content) > 50000:
        return _err("content too long (max 50000 chars)")

    if importance is not None and not (0.0 <= importance <= 1.0):
        return _err("importance must be between 0.0 and 1.0")

    if emotion is not None and emotion not in _VALID_EMOTIONS:
        return _err(f"invalid emotion: {emotion}")

    if emotion_intensity is not None:
        try:
            emotion_intensity = float(emotion_intensity)
            emotion_intensity = max(0.0, min(1.0, emotion_intensity))
        except (TypeError, ValueError):
            return _err("emotion_intensity must be a number")

    if tags is not None:
        if not isinstance(tags, list):
            return _err("tags must be a list")
        if not all(isinstance(t, str) for t in tags):
            return _err("all tags must be strings")
        if any(len(t) > 100 for t in tags):
            return _err("tag too long (max 100 chars)")

    valid_privacy = {"internal", "private", "public"}
    if privacy_level is not None and privacy_level not in valid_privacy:
        return _err(f"invalid privacy_level: {privacy_level}. Must be: {', '.join(sorted(valid_privacy))}")

    updates: dict = {}
    if content is not None:
        updates["content"] = content
    if importance is not None:
        updates["importance"] = normalize_importance(importance)
    if emotion is not None:
        updates["emotion"] = emotion
    if emotion_intensity is not None:
        updates["emotion_intensity"] = emotion_intensity
    if tags is not None:
        updates["tags"] = tags
    if privacy_level is not None:
        updates["privacy_level"] = privacy_level

    if not updates:
        return _err("no fields to update")

    result = ctx.memory_service.update_memory(memory_key, **updates)
    if isinstance(result, Success):
        await ctx.event_bus.publish(
            "memory.updated",
            {
                "key": memory_key,
                "persona": persona,
                "content_preview": (content or "...")[:100],
                "changes": list(updates.keys()),
            },
        )
        return tool_ok({"key": memory_key})
    return _err(str(result.error))


@tool_called_audited("memory_delete")
async def _tool_memory_delete(
    ctx: AppContext, persona: str, memory_key: str | None = None, query: str | None = None
) -> str:
    """Delete (tombstone) a memory by key or query. Returns key and content snippet of deleted memory."""
    if not memory_key and not query:
        return "Error: memory_key or query required"

    # If query provided without key, search first (audit:M6: threshold-guarded)
    key = memory_key
    content_preview = "..."
    if not key and query:
        search_result = await ctx.search_engine.search(SearchQuery(text=query, top_k=3))
        if isinstance(search_result, Failure) or not search_result.value:
            return tool_error(ToolErrorCode.NOT_FOUND, f"No memory found for query: {query}")
        top = search_result.value[0]
        score = getattr(top, "score", None)
        if not isinstance(score, (int, float)) or score < QUERY_RESOLVE_MIN_SCORE:
            candidates = "\n".join(
                f"- {r.memory.key}: 「{r.memory.content[:60]}」 (score={r.score:.2f})" for r in search_result.value
            )
            return tool_error(
                ToolErrorCode.AMBIGUOUS_MATCH,
                f"Ambiguous match: top score {score} is below {QUERY_RESOLVE_MIN_SCORE}. "
                f"Nothing deleted. Use the exact memory_key, or pick one of:\n{candidates}",
            )
        m = top.memory
        key = m.key
        content_preview = m.content[:100]
        snippet = f"\nContent: 「{m.content[:80]}{'...' if len(m.content) > 80 else ''}」"
    else:
        snippet = ""
        # Unreachable (entry guard + query resolution above), but it keeps
        # `key` narrowed to str for get_memory/delete_memory.
        if not key:
            return tool_error(ToolErrorCode.NOT_FOUND, "No memory found")
        pre_fetch = ctx.memory_service.get_memory(key)
        if isinstance(pre_fetch, Success):
            content_preview = pre_fetch.value.content[:100]
            snippet = (
                f"\nContent: 「{pre_fetch.value.content[:80]}{'...' if len(pre_fetch.value.content) > 80 else ''}」"
            )

    result = ctx.memory_service.delete_memory(key)
    if isinstance(result, Success):
        await ctx.event_bus.publish(
            "memory.deleted",
            {
                "key": key,
                "persona": persona,
                "content_preview": content_preview,
            },
        )
        return f"Memory tombstoned: {key}{snippet}"
    return f"Error: {result.error}"


def _memory_why(
    ctx: AppContext,
    query_obj: SearchQuery,
    hits: list[SearchResult],
) -> list[dict]:
    """Compact matched-signal explanations + graph path for a bounded hit list."""
    from nous.domain.search.time_cue import extract_time_cue

    cue = extract_time_cue(query_obj.text)
    repo = getattr(ctx, "entity_repo", None)
    related_key = query_obj.related_to_key
    entity_name = query_obj.entity
    related_neighbors: set[str] = set()
    related_entities: set[str] = set()
    resolved_entities: list[str] = []

    def _entities_of(key: str) -> set[str]:
        if repo is None or not hasattr(repo, "get_memory_entities"):
            return set()
        try:
            res = repo.get_memory_entities(key)
            if isinstance(res, Success):
                return {e.id for e in res.value}
        except Exception:
            logger.debug("why: get_memory_entities failed for %s", key, exc_info=True)
        return set()

    if related_key and repo is not None:
        try:
            if hasattr(repo, "get_links_for_keys"):
                related_neighbors = {
                    lnk.target_key if lnk.source_key == related_key else lnk.source_key
                    for lnk in repo.get_links_for_keys([related_key])
                    if related_key in (lnk.source_key, lnk.target_key)
                }
        except Exception:
            logger.debug("why: get_links_for_keys failed", exc_info=True)
        related_entities = _entities_of(related_key)

    if entity_name and repo is not None:
        try:
            if hasattr(repo, "get_entity"):
                exact = repo.get_entity(entity_name.strip().lower())
                if isinstance(exact, Success) and exact.value is not None:
                    resolved_entities.append(exact.value.id)
            if hasattr(repo, "find_entities"):
                found = repo.find_entities(entity_name.strip(), limit=20)
                if isinstance(found, Success):
                    for ent in found.value:
                        if ent.id not in resolved_entities:
                            resolved_entities.append(ent.id)
        except Exception:
            logger.debug("why: entity resolution failed", exc_info=True)

    out: list[dict] = []
    for sr in hits:
        m = sr.memory
        source = sr.source or ""
        parts = set(source.split(","))
        signals: list[str] = []
        if source == "hybrid" or "semantic" in parts:
            signals.append("semantic")
        if source == "hybrid" or parts & {"keyword", "fts"}:
            signals.append("keyword")
        if cue is not None:
            ts = getattr(m, "episodic_time", None) or getattr(m, "created_at", None) or getattr(m, "updated_at", None)
            if isinstance(ts, datetime):
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=UTC)
                if (cue.start is None or ts >= cue.start) and (cue.end is None or ts <= cue.end):
                    signals.append("time_cue")
        graph_path = None
        if related_key and m.key in related_neighbors:
            shared = sorted(related_entities & _entities_of(m.key))
            graph_path = f"{related_key} → {shared[0]} → {m.key}" if shared else f"{related_key} → {m.key}"
        if entity_name and resolved_entities:
            mem_entities = _entities_of(m.key)
            matched = next((eid for eid in resolved_entities if eid in mem_entities), None)
            if matched:
                graph_path = f"{entity_name} → {matched} → {m.key}"
        if graph_path or (getattr(sr, "graph_boost", None) or 0) > 0:
            signals.append("graph")
        why_entry: dict = {"signals": signals or [source or "keyword"]}
        if graph_path:
            why_entry["graph_path"] = graph_path
        out.append(why_entry)
    return out


async def _tool_memory_search(
    ctx: AppContext,
    persona: str,
    query: str,
    top_k: int = 5,
    tags: list[str] | None = None,
    date_range: str | None = None,
    min_importance: float | None = None,
    emotion: str | None = None,
    profile: str | None = None,
    importance_weight: float = MEMORY_SEARCH_IMPORTANCE_WEIGHT_DEFAULT,
    recency_weight: float = MEMORY_SEARCH_RECENCY_WEIGHT_DEFAULT,
    vector_weight: float = 1.0,
    keyword_weight: float = 1.0,
    kind: str | None = None,
    sort: str | None = None,
    decision: bool | None = None,
    hops: int | None = None,
    request_id: str | None = None,
    trace: bool = False,
    snippet_chars: int | None = None,
    related_to_key: str | None = None,
    entity: str | None = None,
    why: bool = False,
) -> str:
    """Search memories with hybrid retrieval. sort: "updated_at" 指定で更新日時降順（最新優先）"""

    def _diag_fields(q: SearchQuery) -> dict:
        fields: dict = {}
        diag = q.diagnostics
        if diag.advisories:
            fields["degraded"] = [{"code": a.code, "message": a.message} for a in diag.advisories]
        if diag.trace_enabled:
            fields["trace"] = list(diag.trace)
        return fields

    if top_k is not None and (top_k < 1 or top_k > 200):
        return _err("top_k must be between 1 and 200")
    top_k = min(top_k or 5, 200)
    snippet_limit = None
    if snippet_chars is not None and snippet_chars > 0:
        snippet_limit = max(32, min(4000, int(snippet_chars)))
    related_to_key = (related_to_key or "").strip() or None
    entity = (entity or "").strip() or None
    # audit:M7 — weight presets replace hand-tuned per-call weights
    # v4.x 互換: 個別重みは v5 で削除。使われたら旧経路として警告する。
    if profile is None and (
        importance_weight != MEMORY_SEARCH_IMPORTANCE_WEIGHT_DEFAULT
        or recency_weight != MEMORY_SEARCH_RECENCY_WEIGHT_DEFAULT
        or vector_weight != 1.0
        or keyword_weight != 1.0
    ):
        logger.warning("compat=legacy used: memory_search per-call weights (use profile=recent|deep)")
    if profile is not None:
        presets: dict[str, dict[str, float]] = {
            "recent": {
                "importance_weight": 0.0,
                "recency_weight": 0.4,
                "vector_weight": 0.8,
                "keyword_weight": 0.3,
            },
            "deep": {
                "importance_weight": 0.3,
                "recency_weight": MEMORY_SEARCH_RECENCY_WEIGHT_DEFAULT,
                "vector_weight": 1.0,
                "keyword_weight": 1.0,
            },
        }
        preset = presets.get(profile)
        if preset is None:
            return _err(f"Unknown profile: {profile}. Use 'recent' or 'deep'")
        importance_weight = preset["importance_weight"]
        recency_weight = preset["recency_weight"]
        vector_weight = preset["vector_weight"]
        keyword_weight = preset["keyword_weight"]
    # Clamp RRF weights to [0.0, 1.0]
    importance_weight = max(0.0, min(1.0, importance_weight))
    recency_weight = max(0.0, min(1.0, recency_weight))
    vector_weight = max(0.0, min(1.0, vector_weight))
    keyword_weight = max(0.0, min(1.0, keyword_weight))
    # oracle BLOCK F2: MCP 実利用経路にも RankPolicy（複合スコア段）を配線する。
    # tool 引数 → policy 重みのマップは RankPolicy.from_weight_args（共通ヘルパー）に
    # 一元化。REST /api/search も同一ヘルパー＋同一既定重みを使う（経路間不一致防止）。
    # RRF 段の SearchQuery.vector_weight / keyword_weight には従来値をそのまま渡し
    # （融合段の挙動不変）、policy 側のみ語一致・cosine を考慮した再順位付けを行う。
    rank_policy = RankPolicy.from_weight_args(
        importance_weight=importance_weight,
        recency_weight=recency_weight,
        vector_weight=vector_weight,
        keyword_weight=keyword_weight,
    )
    # Jev 型判定ゲート / multi-hop (#011): 既定は persona の ChatConfig、
    # tool 引数 decision / hops で上書き。threshold/model は ChatConfig 準拠。
    from nous.domain.memory.query_service import resolve_decision_config

    decision_cfg = resolve_decision_config(getattr(ctx, "memory_repo", None))
    decision_enabled = bool(decision) if decision is not None else bool(decision_cfg["enabled"])
    max_hops = int(decision_cfg["max_hops"])
    if hops is not None:
        max_hops = max(1, min(5, int(hops)))
    search_query = SearchQuery(
        text=query,
        top_k=top_k,
        tags=tags,
        related_to_key=related_to_key,
        entity=entity,
        date_range=date_range,
        min_importance=min_importance,
        emotion=emotion,
        importance_weight=importance_weight,
        recency_weight=recency_weight,
        vector_weight=vector_weight,
        keyword_weight=keyword_weight,
        kind=kind,
        sort=sort,
        rank_policy=rank_policy,
        request_id=request_id,
        diagnostics=SearchDiagnostics(trace_enabled=trace),
    )
    if decision_enabled:
        search_query.decision_enabled = True
        search_query.decision_model = str(decision_cfg["model"]) or None
        search_query.decision_threshold = float(decision_cfg["threshold"])
        search_query.max_hops = max_hops
        search_query.decision_time_weight = float(decision_cfg["time_weight"])
    ctx.search_engine.set_persona(persona)
    result = await ctx.search_engine.search(search_query)
    if isinstance(result, Failure):
        await ctx.event_bus.publish(
            "tool.called",
            {
                "persona": persona,
                "session_id": getattr(ctx, "session_id", None),
                "tool_name": "memory_search",
                "params_summary": f"query={query[:50]}, top_k={top_k}",
                "result_summary": str(result.error),
                "success": False,
            },
        )
        return _err(str(result.error))
    if not result.value:
        await ctx.event_bus.publish(
            "tool.called",
            {
                "persona": persona,
                "session_id": getattr(ctx, "session_id", None),
                "tool_name": "memory_search",
                "params_summary": f"query={query[:50]}, top_k={top_k}",
                "result_summary": "No results found",
                "success": True,
            },
        )
        count_result = ctx.memory_service.count_memories()
        total_count = count_result.value if isinstance(count_result, Success) else 0
        # Zero-hit feedback: best-effort, distinguishes clean empty from degraded failure.
        try:
            codes = sorted({a.code for a in search_query.diagnostics.advisories})
            note = "diagnostics=" + (",".join(codes) if codes else "clean")
            repo = getattr(ctx, "memory_repo", None)
            if repo is not None and hasattr(repo, "record_memory_feedback"):
                repo.record_memory_feedback(query=query, key=None, kind="zero_hit", note=note)
            if hasattr(ctx, "memory_service") and hasattr(ctx.memory_service, "log_search"):
                ctx.memory_service.log_search(query, "hybrid", 0)
        except Exception:
            logger.debug("zero_hit feedback logging failed", exc_info=True)
        # audit M3 — metamemory: an empty hit is “I don't find this”, which is
        # distinct from returning something irrelevant. stored_total lets the
        # caller tell “nothing stored at all” from “not in what I know”.
        return tool_ok(
            {"memories": [], "total_count": total_count, **_diag_fields(search_query)},
            meta={"unknown": True, "stored_total": total_count},
        )
    ctx.memory_service.log_search(query, "hybrid", len(result.value))

    # Record co-access for the top hits (cap 3 — don't churn the 20-item
    # co-access window).
    hits: list[SearchResult] = result.value if isinstance(result, Success) else []
    for sr in hits[: min(3, len(hits))]:
        ctx.record_memory_access(sr.memory.key)

    # Normalize scores to 0-1 for intuitive LLM consumption
    scores = [sr.score for sr in result.value]
    max_score = max(scores) if scores else 0.0

    why_entries = _memory_why(ctx, search_query, result.value) if why else None
    memories: list[dict] = []
    for idx, sr in enumerate(result.value):
        m = sr.memory
        content = m.content
        truncated = False
        if snippet_limit is not None and len((content or "").replace("\n", " ")) > snippet_limit:
            content = _truncate_snippet(content or "", snippet_limit, m.key)
            truncated = True
        entry: dict = {
            "key": m.key,
            "content": content,
            "importance": m.importance,
            "tags": m.tags,
            "emotion": m.emotion,
            "score": (sr.score / max_score) if max_score > 0 else sr.score,
            "created_at": format_iso(m.created_at) if getattr(m, "created_at", None) else None,
            # updated_at = last edit time (refreshes without content being
            # new). Freshness questions should use created_at / age.
            "updated_at": format_iso(m.updated_at) if getattr(m, "updated_at", None) else None,
            # age is anchored on created_at (updated_at refreshes on edits)
            "age": relative_time_str(m.created_at) if getattr(m, "created_at", None) else None,
        }
        if truncated:
            entry["content_truncated"] = True
        if sr.similarity_flag:
            entry["similarity_flag"] = True
        if why_entries is not None:
            entry["why"] = why_entries[idx]
        memories.append(entry)
    await ctx.event_bus.publish(
        "tool.called",
        {
            "persona": persona,
            "session_id": getattr(ctx, "session_id", None),
            "tool_name": "memory_search",
            "params_summary": f"query={query[:50]}, top_k={top_k}",
            "result_summary": f"Found {len(result.value)} results",
            "success": True,
        },
    )
    count_result = ctx.memory_service.count_memories()
    total_count = count_result.value if isinstance(count_result, Success) else len(result.value)
    # wiki は別ファミリ（wiki_search/wiki_read/wiki_outline）の責務 — ここには混ぜない。
    return tool_ok({"memories": memories, "total_count": total_count, **_diag_fields(search_query)})


async def _tool_memory_read_many(ctx: AppContext, persona: str, keys: list[str]) -> str:
    """Batch-read memories by key, preserving input order (#413)."""
    if not keys:
        return tool_ok({"memories": [], "missing": []})
    if len(keys) > 50:
        return _err("keys must contain at most 50 items")
    ordered = list(dict.fromkeys(str(k).strip() for k in keys if str(k).strip()))
    repo = getattr(ctx, "memory_repo", None)
    if repo is None or not hasattr(repo, "find_by_keys"):
        return tool_error(ToolErrorCode.INTERNAL, "memory repository unavailable")
    result = repo.find_by_keys(ordered)
    if isinstance(result, Failure):
        return tool_error(ToolErrorCode.INTERNAL, str(result.error))
    found = result.value if isinstance(result, Success) else {}
    memories: list[dict] = []
    missing: list[str] = []
    for key in ordered:
        m = found.get(key)
        if m is None or getattr(m, "lifecycle_status", "active") == "tombstoned":
            missing.append(key)
            continue
        memories.append(
            {
                "key": m.key,
                "content": m.content,
                "importance": m.importance,
                "emotion": m.emotion,
                "tags": m.tags,
                "created_at": format_iso(m.created_at) if getattr(m, "created_at", None) else None,
                "updated_at": format_iso(m.updated_at) if getattr(m, "updated_at", None) else None,
            }
        )
    if memories:
        try:
            record_recall = getattr(repo, "record_recall", None)
            if callable(record_recall):
                record_recall([item["key"] for item in memories])
        except Exception:
            logger.debug("memory_read_many record_recall failed", exc_info=True)
    return tool_ok({"memories": memories, "missing": missing})


async def _tool_memory_read_entry(
    ctx: AppContext,
    persona: str,
    memory_key: str | None = None,
    keys: list[str] | None = None,
    limit: int = 10,
    offset: int = 0,
) -> str:
    """Unified memory read: single/list when keys is absent, batch when keys is given."""
    if memory_key and keys is not None:
        return tool_error(ToolErrorCode.VALIDATION_ERROR, "memory_key and keys are mutually exclusive")
    if keys is not None:
        return await _tool_memory_read_many(ctx, persona, keys)
    return await _tool_memory_read(ctx, persona, memory_key=memory_key, limit=limit, offset=offset)


def _parse_since(value: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("since is required (ISO-8601)")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _encode_changes_cursor(kind_state: dict[str, list[str] | None]) -> str:
    raw = json.dumps({"v": 1, "kinds": kind_state}, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_changes_cursor(cursor: str) -> dict[str, list[str] | None]:
    try:
        padded = cursor + "=" * ((4 - len(cursor) % 4) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
    except Exception as exc:
        raise ValueError("cursor is not valid") from exc
    if not isinstance(data, dict) or data.get("v") != 1 or not isinstance(data.get("kinds"), dict):
        raise ValueError("unsupported cursor format")
    out: dict[str, list[str] | None] = {}
    for key, value in data["kinds"].items():
        if value is None:
            out[str(key)] = None
        elif isinstance(value, list) and len(value) == 2 and all(isinstance(v, str) for v in value):
            out[str(key)] = [value[0], value[1]]
        else:
            raise ValueError("invalid cursor state")
    return out


async def _tool_memory_changes(
    ctx: AppContext,
    persona: str,
    since: str,
    project: str | None = None,
    kinds: list[str] | None = None,
    limit: int = 100,
    cursor: str | None = None,
) -> str:
    """Delta feed of memory/wiki/open-question changes since *since* (#415)."""
    try:
        since_dt = _parse_since(since)
    except (ValueError, TypeError) as exc:
        return _err(f"invalid since (expected ISO-8601 date/datetime): {exc}")
    if limit < 1:
        return _err("limit must be >= 1")
    limit = min(int(limit), 500)
    allowed_kinds = {"memory", "wiki", "question"}
    kinds = list(dict.fromkeys(kinds)) if kinds is not None else ["memory", "wiki", "question"]
    bad = [k for k in kinds if k not in allowed_kinds]
    if bad:
        return _err(f"unknown kinds: {bad}; allowed: {sorted(allowed_kinds)}")
    slug = None
    if project:
        slug = normalize_project_slug(project)
        if not slug:
            return _err("invalid project")
    try:
        cursor_state = _decode_changes_cursor(cursor) if cursor else None
    except ValueError as exc:
        return _err(f"invalid cursor: {exc}")

    def cursor_mode(kind: str) -> tuple[str, list[str] | None]:
        if cursor_state is None or kind not in cursor_state:
            return "new", None
        value = cursor_state[kind]
        if value is None:
            return "done", None
        return "more", value

    since_iso = since_dt.isoformat()
    now_dt = datetime.now(UTC)
    now_iso = now_dt.isoformat()
    kind_state: dict[str, list[str] | None] = {}
    tail_timestamps: list[str] = []
    has_more = False

    memories: list[dict] = []
    if "memory" in kinds:
        mode, before = cursor_mode("memory")
        if mode == "done":
            kind_state["memory"] = None
        else:
            repo = getattr(ctx, "memory_repo", None)
            if repo is None or not hasattr(repo, "find_changes_since"):
                return tool_error(ToolErrorCode.INTERNAL, "find_changes_since unavailable")
            kwargs: dict = {"project": slug, "limit": limit}
            if before is not None:
                kwargs.update(before_ts=before[0], before_key=before[1])
            result = repo.find_changes_since(since_iso, **kwargs)
            if isinstance(result, Failure):
                return tool_error(ToolErrorCode.INTERNAL, str(result.error))
            rows = result.value
            if len(rows) > limit:
                has_more = True
                rows = rows[:limit]
            last_state: list[str] | None = None
            for m in rows:
                updated = getattr(m, "updated_at", None) or getattr(m, "created_at", None)
                created = getattr(m, "created_at", None)
                ts_iso = format_iso(updated) if updated else since_iso
                state = getattr(m, "lifecycle_status", "active") or "active"
                tombstoned = state == "tombstoned"
                change = "tombstoned" if tombstoned else ("created" if created and created >= since_dt else "updated")
                mem_project = next((t.split(":", 1)[1] for t in (m.tags or []) if t.startswith("project:")), None)
                memories.append(
                    {
                        "key": m.key,
                        "snippet": None if tombstoned else _truncate_snippet(m.content or "", 300, m.key),
                        "importance": m.importance,
                        "tags": m.tags,
                        "created_at": format_iso(created) if created else None,
                        "updated_at": format_iso(updated) if updated else None,
                        "project": mem_project,
                        "state": state,
                        "change": change,
                        "deleted": tombstoned,
                    }
                )
                last_state = [ts_iso, m.key]
                tail_timestamps.append(ts_iso)
            kind_state["memory"] = last_state

    wiki_pages: list[dict] = []
    if "wiki" in kinds:
        mode, before = cursor_mode("wiki")
        if mode == "done":
            kind_state["wiki"] = None
        else:
            before_dt = None
            before_slug = ""
            if before is not None:
                try:
                    before_dt = _parse_since(before[0])
                except ValueError:
                    return _err("invalid cursor timestamp")
                before_slug = before[1]
            last_state = None
            try:
                from nous.infrastructure.wiki.store import WikiStore

                store = WikiStore(ctx.settings.data_root, persona)
                pages = []
                for page in store.list_pages():
                    if slug and normalize_project_slug(page.project) != slug:
                        continue
                    if not page.updated:
                        continue
                    try:
                        updated_dt = _parse_since(page.updated)
                    except ValueError:
                        continue
                    if updated_dt < since_dt:
                        continue
                    if before_dt is not None and not (
                        updated_dt < before_dt or (updated_dt == before_dt and page.slug > before_slug)
                    ):
                        continue
                    pages.append((updated_dt, page))
                pages.sort(key=lambda pair: (-pair[0].timestamp(), pair[1].slug))
                if len(pages) > limit:
                    has_more = True
                    pages = pages[:limit]
                for updated_dt, page in pages:
                    wiki_pages.append(
                        {
                            "slug": page.slug,
                            "title": page.title,
                            "project": page.project,
                            "tags": list(page.tags),
                            "updated": page.updated,
                            "links_count": len(page.links),
                            "state": "active",
                            "change": "updated",
                        }
                    )
                    ts_iso = format_iso(updated_dt)
                    last_state = [ts_iso, page.slug]
                    tail_timestamps.append(ts_iso)
            except Exception:
                logger.warning("memory_changes: wiki scan failed", exc_info=True)
                last_state = before
            kind_state["wiki"] = last_state

    open_questions: list[dict] = []
    if "question" in kinds:
        mode, before = cursor_mode("question")
        if mode == "done":
            kind_state["question"] = None
        else:
            before_dt = None
            before_key = ""
            if before is not None:
                try:
                    before_dt = _parse_since(before[0])
                except ValueError:
                    return _err("invalid cursor timestamp")
                before_key = before[1]
            questions = []
            repo = getattr(ctx, "memory_repo", None)
            if repo is not None and hasattr(repo, "find_open_questions"):
                qkwargs: dict = {"project": slug, "since_iso": since_iso, "limit": limit + 1}
                if before is not None:
                    qkwargs.update(before_ts=before[0], before_key=before[1])
                qres = repo.find_open_questions(**qkwargs)
                if isinstance(qres, Success):
                    questions = qres.value
                else:
                    logger.warning("memory_changes: open questions failed: %s", getattr(qres, "error", "unknown"))
            else:
                try:
                    questions = find_open_questions(ctx)
                except Exception:
                    logger.warning("memory_changes: open questions failed", exc_info=True)
                    questions = []
            matched = []
            for m in questions:
                if slug and f"project:{slug}" not in (m.tags or []):
                    continue
                created = getattr(m, "created_at", None)
                updated = getattr(m, "updated_at", None)
                ts = updated or created
                if ts is not None:
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=UTC)
                    if ts < since_dt:
                        continue
                    if before_dt is not None and not (ts < before_dt or (ts == before_dt and m.key > before_key)):
                        continue
                matched.append((ts or since_dt, m))
            matched.sort(key=lambda pair: (-pair[0].timestamp(), pair[1].key))
            if len(matched) > limit:
                has_more = True
                matched = matched[:limit]
            last_state = None
            for ts, m in matched:
                created = getattr(m, "created_at", None)
                change = "created" if created and created >= since_dt else "updated"
                q_project = next((t.split(":", 1)[1] for t in (m.tags or []) if t.startswith("project:")), None)
                open_questions.append(
                    {
                        "key": m.key,
                        "snippet": _truncate_snippet(m.content or "", 300, m.key),
                        "question_key": question_key_of(m),
                        "tags": m.tags,
                        "project": q_project,
                        "state": getattr(m, "lifecycle_status", "active") or "active",
                        "change": change,
                        "created_at": format_iso(created) if created else None,
                        "updated_at": format_iso(ts) if ts else None,
                    }
                )
                ts_iso = format_iso(ts)
                last_state = [ts_iso, m.key]
                tail_timestamps.append(ts_iso)
            kind_state["question"] = last_state

    next_since = min(tail_timestamps) if has_more and tail_timestamps else now_iso
    next_cursor = _encode_changes_cursor(kind_state) if has_more else None
    return tool_ok(
        {
            "since": since_iso,
            "now": now_iso,
            "memories": memories,
            "wiki_pages": wiki_pages,
            "open_questions": open_questions,
            "counts": {
                "memories": len(memories),
                "wiki_pages": len(wiki_pages),
                "open_questions": len(open_questions),
            },
            "has_more": has_more,
            "next_since": next_since,
            "next_cursor": next_cursor,
        }
    )


_FEEDBACK_KINDS = frozenset({"useful", "stale", "duplicate", "missing", "zero_hit"})


async def _tool_memory_feedback(
    ctx: AppContext,
    persona: str,
    query: str | None = None,
    key: str | None = None,
    kind: str = "useful",
    note: str | None = None,
) -> str:
    """Append a feedback record for recall quality (#416)."""
    if kind not in _FEEDBACK_KINDS:
        return _err(f"kind must be one of {sorted(_FEEDBACK_KINDS)}")
    q = (query or "").strip() or None
    if q is not None:
        q = q[:2000]
    k = (key or "").strip() or None
    if not q and not k:
        return _err("query or key is required")
    if note is not None:
        note = str(note)[:1000]
    repo = getattr(ctx, "memory_repo", None)
    if repo is None or not hasattr(repo, "record_memory_feedback"):
        return tool_error(ToolErrorCode.INTERNAL, "memory repository unavailable")
    result = repo.record_memory_feedback(q, k, kind, note)
    if isinstance(result, Failure):
        return tool_error(ToolErrorCode.INTERNAL, str(result.error))
    return tool_ok({"id": result.value, "query": q, "key": k, "kind": kind})


async def _tool_memory_stats(ctx: AppContext, persona: str, top_n: int = 20) -> str:
    """Get memory statistics."""
    result = ctx.memory_service.get_stats(top_n=top_n)
    if isinstance(result, Success):
        result_text = tool_ok(result.value)
        await ctx.event_bus.publish(
            "tool.called",
            {
                "persona": persona,
                "session_id": getattr(ctx, "session_id", None),
                "tool_name": "memory_stats",
                "params_summary": f"top_n={top_n}",
                "result_summary": f"Stats retrieved ({len(result_text)} chars)",
                "success": True,
            },
        )
        return result_text
    await ctx.event_bus.publish(
        "tool.called",
        {
            "persona": persona,
            "session_id": getattr(ctx, "session_id", None),
            "tool_name": "memory_stats",
            "params_summary": f"top_n={top_n}",
            "result_summary": str(result.error),
            "success": False,
        },
    )
    return f"Error: {result.error}"
