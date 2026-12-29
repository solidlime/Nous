"""記憶検索・チャンク作成 — related memory retrieval and formatting for chat context."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from nous.application.chat.pipeline.injection import (  # noqa: F401  (再輸出: prepare.py:24 のチェーン維持)
    _format_memory_hint,
    format_memory_lines,
)
from nous.domain.memory.entities import is_state_marker as _is_state_marker
from nous.domain.memory.query_service import resolve_decision_config
from nous.domain.search.engine import SearchQuery, SearchResult
from nous.domain.search.policy import RankPolicy
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import get_now
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext
    from nous.domain.config.chat_config import ChatConfig

logger = get_logger(__name__)

# 構造スコアの時刻信号: 2h 以内は満点、12h 差で 0（その間は線形）。
_TIME_SIGNAL_FULL_HOURS = 2.0
_TIME_SIGNAL_ZERO_HOURS = 12.0


def _time_signal(memory, now: datetime) -> float:
    """episodic_time と now の近さ（±2h で 1.0、12h 差で 0.0）。読めなければ 0.0。"""
    raw = getattr(memory, "episodic_time", None)
    if raw is None:
        return 0.0
    try:
        ts = datetime.fromisoformat(str(raw))
        # tz 有無が食い違うと引き算が落ちるので now 側に合わせる（生文字列はローカル時刻扱い）。
        ts = ts.replace(tzinfo=None) if now.tzinfo is None else ts.replace(tzinfo=now.tzinfo)
        delta_h = abs((now - ts).total_seconds()) / 3600.0
    except Exception:
        return 0.0
    if delta_h <= _TIME_SIGNAL_FULL_HOURS:
        return 1.0
    if delta_h >= _TIME_SIGNAL_ZERO_HOURS:
        return 0.0
    return (_TIME_SIGNAL_ZERO_HOURS - delta_h) / (_TIME_SIGNAL_ZERO_HOURS - _TIME_SIGNAL_FULL_HOURS)


def _people_signal(memory, peer: str | None) -> float:
    """episodic_people（JSON 配列）に現在の相手が居るか。"""
    if not peer:
        return 0.0
    raw = getattr(memory, "episodic_people", None)
    if not raw:
        return 0.0
    try:
        people = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return 0.0
    return 1.0 if isinstance(people, (list, tuple, set)) and peer in people else 0.0


def _topic_signal(memory, project_tags: set[str]) -> float:
    """記憶のタグが現在のタスク（project slug 等）と重なるか。"""
    if not project_tags:
        return 0.0
    tags = getattr(memory, "tags", None) or []
    return 1.0 if project_tags.intersection(tags) else 0.0


def _structural_score(memory, *, peer: str | None, project_tags: set[str], now: datetime) -> float:
    """記憶が元々持つ構造（topic / 人物 / 時刻）の一致度。0.0〜1.0（3信号の平均）。"""
    signals = (
        _topic_signal(memory, project_tags),
        _people_signal(memory, peer),
        _time_signal(memory, now),
    )
    return sum(signals) / len(signals)


def _task_project_tags(ctx: AppContext) -> set[str]:
    """active task_state 記憶のタグ（project slug 等）。失敗しても検索を落とさない。"""
    try:
        res = ctx.memory_service.get_by_tags(["task_state"])
        if not isinstance(res, Success):
            return set()
        return {t for m in res.value for t in (getattr(m, "tags", None) or []) if t != "task_state"}
    except Exception as e:
        logger.debug("task project tags failed: %s", e)
        return set()


# 想起に混ぜると邪魔になる「その瞬間の状態」は domain 側の 1 箇所で判定する。
# 保存側（memory_extractor）と共有しないと、片方だけ直して再発する（#215）。


def _passes_min_score(item, min_score: float | None) -> bool:
    """スコアが閾値以上か。スコアを持たない記憶（None / 欠損）は後方互換のため残す。"""
    if not min_score:
        return True
    score = item.get("score") if isinstance(item, dict) else getattr(item, "score", None)
    return score is None or float(score) >= min_score


async def _search_memories(
    ctx: AppContext,
    user_message: str,
    last_assistant: str | None,
    config: ChatConfig,
    top_k: int = 8,
    injected_keys: set[str] | None = None,
    turn_id: str | None = None,
    min_score: float | None = None,
    debug: bool = False,
) -> tuple[str, dict, list]:
    """2クエリ並行検索 + engine 側 RankPolicy 複合スコアリングのマージ。

    injected_keys: 同一セッションで既に注入した memory key の集合（ASIST memoryIds 方式）。
        指定時は dedupe 後・top_k 切り詰め前に除外し、注入が決まった key を追記する。
        順位は変えずに上位から未注入のみを選ぶので MRR は悪化しない。
        None（既存呼び出し）なら従来通り全件を返す。

    Returns:
        (formatted_str, debug_info, memories_list)
    """
    recency_w: float = getattr(config, "retrieval_recency_weight", 0.3)
    importance_w: float = getattr(config, "retrieval_importance_weight", 0.3)
    relevance_w: float = getattr(config, "retrieval_relevance_weight", 0.4)
    # リフレクション記憶の降格係数 (主題不定の抽象文が通常検索に混入するのを防ぐ)。
    # 1.0 で無効。
    reflection_penalty = float(getattr(config, "reflection_retrieval_penalty", 0.5))
    # graph 信号（entity match + PPR/SA）の composite 加算重み。0 で H6 修正を無効化。
    graph_boost_w: float = float(getattr(config, "retrieval_graph_boost_weight", 0.1))
    # 複合スコアは SearchEngine の最終段（rank_policy）で適用する。
    policy = RankPolicy(
        recency_weight=recency_w,
        importance_weight=importance_w,
        relevance_weight=relevance_w,
        reflection_penalty=reflection_penalty,
        graph_boost_weight=graph_boost_w,
    )

    # Jev 判定ゲート（Phase 14）: brain_decision_* を per-persona ChatConfig から
    # 既存の解決経路（resolve_decision_config → resolve_persona_chat_config）で引く。
    # 既定 off のときは SearchQuery に一切載せないため、現行挙動と完全に同一。
    decision_cfg = resolve_decision_config(getattr(ctx, "memory_repo", None))
    decision_kwargs: dict = {}
    if decision_cfg["enabled"]:
        decision_kwargs = {
            "decision_enabled": True,
            # model="" は「会話用モデルを使う」の意味 → None で judge 既定に委ねる。
            "decision_model": decision_cfg["model"] or None,
            "decision_threshold": decision_cfg["threshold"],
            # 既定 1。ユーザーが明示的に上げたときのみ engine の multi-hop 経路に入る。
            "max_hops": decision_cfg["max_hops"],
            "decision_time_weight": decision_cfg["time_weight"],
        }

    queries = [user_message]
    if last_assistant:
        queries.append(last_assistant[:200])

    async def _run(q: str) -> tuple[list[SearchResult], list[dict]]:
        # 検索実行 1 回 = request_id 1 個。turn_id は発話単位（wiring の連鎖境界）。
        request_id = uuid.uuid4().hex
        query = SearchQuery(
            text=q,
            top_k=top_k,
            valid_at=get_now(),
            rank_policy=policy,
            request_id=request_id,
            turn_id=turn_id,
            **decision_kwargs,
        )
        if debug:
            query.diagnostics.trace_enabled = True
        try:
            result = await ctx.search_engine.search(query)
            hits = result.value if isinstance(result, Success) else []
        except Exception as e:
            logger.warning("search_memory failed (query=%s): %s", q[:40], e)
            return [], []
        if query.diagnostics.advisories:
            logger.warning(
                "recall degraded (query=%s): %s",
                q[:40],
                ",".join(a.code for a in query.diagnostics.advisories),
            )
        # チャット経路の実クエリを search_log に残す（MCP memory_search と同じ形）。
        # best-effort — 記録失敗で検索を落とさない。
        try:
            service = getattr(ctx, "memory_service", None)
            if service is not None:
                service.log_search(q, "hybrid", len(hits))
        except Exception as e:
            logger.debug("log_search failed (query=%s): %s", q[:40], e)
        return hits, list(query.diagnostics.trace) if debug else []

    results = await asyncio.gather(*[_run(q) for q in queries])
    trace_entries: list[dict] = []
    for _hits, _trace in results:
        trace_entries.extend(_trace)

    # Merge: memory.key で dedupe し max score を採用 → 降順 → top_k。
    # 複合スコア（recency+importance+relevance+reflection penalty）は engine 側で
    # 計算済み（SearchResult.score / cosine）。
    best: dict[str, SearchResult] = {}
    for result_list, _trace in results:
        for item in result_list:
            if item.memory.key not in best or item.score > best[item.memory.key].score:
                best[item.memory.key] = item
    # 構造シグナル（topic/人物/時刻）を composite に加算し、低 importance の断片を
    # 減点してから並べる。重み 0 で完全に旧挙動（score 順）。
    #
    # 断片の見分けは importance だけで行う（2026-12 の本番データ herta 2,329件で実測:
    # importance<0.35 は 26 件、中身は ``……ねえ、まだ覚えてる？`` のような発話断片と
    # ``last_emotion_abstraction: <timestamp>`` の内部マーカー）。
    # 一時期 ``source_type == "auto_captured"`` を目印にしていたが、それは
    # VALID_SOURCE_TYPES に存在しない値で、実データでは一度も発火しなかった。
    structural_w = float(getattr(config, "retrieval_structural_weight", 0.15))
    fragment_penalty = float(getattr(config, "retrieval_fragment_penalty", 0.1))
    drop_state_markers = bool(getattr(config, "retrieval_drop_state_markers", True))
    peer = getattr(ctx, "user_id", None)
    project_tags = _task_project_tags(ctx)
    now = get_now()
    ranked: list[tuple[float, float, SearchResult]] = []
    for r in best.values():
        if drop_state_markers and _is_state_marker(r.memory.content or ""):
            continue
        structural = _structural_score(r.memory, peer=peer, project_tags=project_tags, now=now)
        adjusted = r.score + structural_w * structural
        if float(getattr(r.memory, "importance", 0.5) or 0.0) < 0.35:
            adjusted -= fragment_penalty
        ranked.append((adjusted, structural, r))
    ranked.sort(key=lambda t: t[0], reverse=True)
    ordered = [t[2] for t in ranked]
    structural_by_key = {t[2].memory.key: t[1] for t in ranked}
    # 注入済み key を除外してから top_k を切る（補充のための2巡検索はしない — 減件でよい）。
    if injected_keys is not None:
        ordered = [r for r in ordered if r.memory.key not in injected_keys]
    # 低スコアの切り捨て（閾値は呼び出し元 prepare.py が ChatConfig から渡す）。
    # 無関係な記憶を LLM に渡さないためのゲート。文字列・debug・memories_list が全て揃う。
    ordered = [r for r in ordered if _passes_min_score(r, min_score)]
    top = ordered[:top_k]

    if not top:
        empty_debug: dict = {"queries": queries, "results": []}
        if debug:
            empty_debug["trace"] = trace_entries
        return "", empty_debug, []

    logger.debug(
        "cosine relevance: top_%d_composite_range=[%.4f, %.4f]",
        len(top),
        top[-1].score,
        top[0].score,
    )

    formatted, memories_list = format_memory_lines(
        top,
        injected_keys=injected_keys,
        query=user_message,
        excerpt_chars=int(getattr(config, "injection_excerpt_chars", 280) or 0),
    )
    debug_results = [
        {
            "content": getattr(r.memory, "content", str(r.memory)),
            "importance": round(float(getattr(r.memory, "importance", 0.5)), 2),
            "score": round(r.score, 4),
            "cosine": round(float(getattr(r, "cosine", 0.0) or 0.0), 4),
            "structural": round(structural_by_key.get(r.memory.key, 0.0), 4),
        }
        for r in top
    ]
    debug_payload: dict = {"queries": queries, "results": debug_results}
    if debug:
        debug_payload["trace"] = trace_entries
    return formatted, debug_payload, memories_list


async def _search_episodes(
    ctx: AppContext,
    query: str,
    top_k: int = 3,
) -> list[dict]:
    """Fallback: search Episode Memory (session_events) when Note Memory is insufficient.

    Returns list of dicts with 'topic', 'summary', 'content' keys.
    """
    session_event_repo = getattr(ctx, "_session_event_repo", None)
    if session_event_repo is None:
        return []

    try:
        from nous.domain.search.engine import SearchQuery

        # Use semantic search via search_engine for relevance if available
        if hasattr(ctx, "search_engine") and ctx.search_engine is not None:
            search_result = await ctx.search_engine.search(SearchQuery(text=query, top_k=top_k, mode="semantic"))
            hits = search_result.value if isinstance(search_result, Success) else []
            if hits:
                episodes = []
                for hit in hits:
                    mem = hit.memory if hasattr(hit, "memory") else hit
                    content = getattr(mem, "content", str(mem))[:200]
                    tags = getattr(mem, "tags", [])
                    source = getattr(mem, "source_context", "")
                    # project:* は純タグなので topic（＝内容タグ先頭）からは除外する
                    topic_tags = [t for t in tags if not str(t).startswith("project:")]
                    episodes.append(
                        {
                            "topic": topic_tags[0] if topic_tags else "episode",
                            "summary": content[:100],
                            "content": content,
                            "episode_id": source,
                        }
                    )
                return episodes

        # Fallback to keyword search on session event summaries
        events = session_event_repo.get_by_persona(ctx.persona, limit=top_k * 5)
        # Simple keyword scoring
        query_lower = query.lower()
        scored = []
        for ev in events:
            summary = (ev.summary or "").lower()
            detail = (ev.detail or "").lower()
            # Count query term occurrences
            score = summary.count(query_lower) * 2 + detail.count(query_lower)
            if score > 0:
                scored.append(
                    (
                        score,
                        {
                            "topic": ev.event_type or "session_event",
                            "summary": (ev.summary or "")[:100],
                            "content": (ev.detail or ev.summary or "")[:200],
                            "episode_id": str(ev.id or ""),
                        },
                    )
                )
        scored.sort(key=lambda x: -x[0])
        return [s[1] for s in scored[:top_k]]
    except Exception:
        logger.debug("_search_episodes failed (best-effort)", exc_info=True)
        return []
