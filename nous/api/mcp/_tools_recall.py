"""Unified cross-source recall tool (#412)."""

from __future__ import annotations

import json
import logging
import re
from typing import TYPE_CHECKING, Any

from nous.api.mcp._envelope import ToolErrorCode, tool_error, tool_ok
from nous.api.mcp._tools_helpers import _truncate_snippet
from nous.api.mcp._tools_memory import _tool_memory_search
from nous.application.wiki.questions import find_open_questions, question_key_of
from nous.application.wiki.search import search_wiki_pages
from nous.domain.memory.entity_extractor import SimpleEntityExtractor
from nous.domain.shared.result import Failure, Success
from nous.domain.shared.time_utils import relative_time_str
from nous.domain.value_objects import normalize_project_slug

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext

logger = logging.getLogger(__name__)

_DEFAULT_SOURCES = ("memory", "wiki", "relation", "question")
_SOURCE_ALIASES = {
    "memory": "memory",
    "memories": "memory",
    "wiki": "wiki",
    "relation": "relation",
    "relations": "relation",
    "facts": "relation",
    "question": "question",
    "questions": "question",
    "open_question": "question",
    "open_questions": "question",
}


def _err(msg: str) -> str:
    return tool_error(ToolErrorCode.VALIDATION_ERROR, msg)


def _item_chars(item: dict[str, Any]) -> int:
    return len(json.dumps(item, ensure_ascii=False, default=str))


def _age(ts: Any) -> str | None:
    if ts is None:
        return None
    from datetime import UTC, datetime

    if isinstance(ts, str):
        try:
            text = ts[:-1] + "+00:00" if ts.endswith(("Z", "z")) else ts
            ts = datetime.fromisoformat(text)
        except ValueError:
            return None
    if isinstance(ts, datetime):
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        try:
            return relative_time_str(ts)
        except Exception:
            return None
    return None


def _tokens(query: str) -> set[str]:
    return {t for t in query.lower().split() if t}


_RELATION_WORD_RE = re.compile(r"[A-Za-z0-9_]{2,}|[\u3040-\u30ff\u4e00-\u9fff]{2,}")
_RELATION_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "this",
        "that",
        "what",
        "who",
        "where",
        "when",
        "why",
        "how",
        "does",
        "did",
        "is",
        "are",
        "was",
        "were",
        "about",
        "works",
        "work",
        "likes",
        "like",
        "knows",
        "know",
        "have",
        "has",
        "can",
        "could",
        "would",
        "should",
        "please",
        "tell",
    }
)


def _relation_candidates(ctx: AppContext, query: str) -> tuple[list[str], bool]:
    """Extract bounded entity id candidates from a natural-language query."""
    extracted: list[tuple[str, str]] = []
    extractor = getattr(getattr(ctx, "entity_service", None), "extractor", None)
    try:
        extracted = extractor.extract(query) if extractor is not None else SimpleEntityExtractor().extract(query)
    except Exception:
        logger.debug("recall relation entity extraction failed", exc_info=True)
    names: list[str] = []
    for name, _ in extracted:
        norm = str(name).strip().lower()
        if norm and norm not in names:
            names.append(norm)
    for token in _RELATION_WORD_RE.findall(query.lower()):
        if token in _RELATION_STOPWORDS or token in names:
            continue
        names.append(token)
    truncated = len(names) > 4
    return names[:4], truncated


async def _tool_recall(
    ctx: AppContext,
    persona: str,
    query: str,
    project: str | None = None,
    budget_chars: int = 2000,
    sources: list[str] | None = None,
    top_k: int = 5,
    offset: int = 0,
) -> str:
    """Unified cross-source retrieval with deterministic item budget pagination."""
    if not isinstance(query, str) or not query.strip():
        return _err("query is required")
    query = query.strip()
    if top_k < 1 or top_k > 50:
        return _err("top_k must be between 1 and 50")
    if offset < 0:
        return _err("offset must be >= 0")
    if budget_chars < 1:
        return _err("budget_chars must be >= 1")
    budget_chars = min(int(budget_chars), 200000)
    slug = None
    if project:
        slug = normalize_project_slug(project)
        if not slug:
            return _err("invalid project")

    raw_sources = list(sources) if sources is not None else list(_DEFAULT_SOURCES)
    if not raw_sources:
        return _err("sources must not be empty")
    resolved: list[str] = []
    for src in raw_sources:
        canon = _SOURCE_ALIASES.get(str(src).strip().lower())
        if canon is None:
            return _err(f"unknown source: {src}; allowed: {sorted(set(_SOURCE_ALIASES.values()))}")
        if canon not in resolved:
            resolved.append(canon)

    degraded: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    memory_keys: set[str] = set()

    if "memory" in resolved:
        mem_raw = await _tool_memory_search(
            ctx,
            persona,
            query=query,
            top_k=top_k,
            tags=[f"project:{slug}"] if slug else None,
            snippet_chars=400,
            why=True,
        )
        try:
            payload = json.loads(mem_raw)
        except ValueError:
            payload = {"ok": False, "error": {"message": "memory search returned invalid JSON"}}
        if payload.get("ok"):
            data = payload.get("data") or {}
            degraded = list(data.get("degraded") or [])
            for m in (data.get("memories") or [])[:top_k]:
                key = m.get("key")
                if key in memory_keys:
                    continue
                memory_keys.add(key or "")
                items.append(
                    {
                        "source": "memory",
                        "key": key,
                        "title": _truncate_snippet(m.get("content") or "", 80, key or ""),
                        "age": m.get("age"),
                        "score": m.get("score"),
                        "snippet": m.get("content") or "",
                        "importance": m.get("importance"),
                        "tags": m.get("tags") or [],
                        "why": m.get("why") or {"signals": ["keyword"]},
                    }
                )
        else:
            err = payload.get("error") or {}
            degraded.append(
                {"code": "memory_search_failed", "message": str(err.get("message", "memory search failed"))}
            )

    if "wiki" in resolved:
        try:
            pages = await search_wiki_pages(ctx, persona, query, limit=top_k, project=slug)
        except Exception as exc:
            logger.debug("recall wiki search failed: %s", exc)
            pages = []
            degraded.append({"code": "wiki_search_failed", "message": str(exc)})
        tokens = _tokens(query)
        for page in pages[:top_k]:
            title = page.get("title") or ""
            excerpt = page.get("excerpt") or ""
            why_signals: list[str] = []
            if any(t in title.lower() for t in tokens):
                why_signals.append("title")
            if any(t in excerpt.lower() for t in tokens) or not why_signals:
                why_signals.append("body")
            items.append(
                {
                    "source": "wiki",
                    "slug": page.get("slug"),
                    "title": title,
                    "age": _age(page.get("updated")),
                    "score": page.get("score"),
                    "snippet": excerpt,
                    "project": page.get("project"),
                    "why": {"signals": why_signals},
                }
            )

    if "relation" in resolved:
        repo = getattr(ctx, "relation_repo", None)
        if repo is not None and hasattr(repo, "query_relations"):
            candidates, candidates_truncated = _relation_candidates(ctx, query)
            if candidates_truncated:
                degraded.append({"code": "relation_query_failed", "message": "relation entity candidates truncated"})
            facts_by_key: dict[str, dict[str, Any]] = {}
            relation_failed = False
            max_pool = max(top_k * 4, 20)
            for candidate in candidates:
                if len(facts_by_key) >= max_pool:
                    degraded.append({"code": "relation_query_failed", "message": "relation results truncated"})
                    break
                try:
                    result = repo.query_relations(entity=candidate, depth=1)
                except Exception as exc:
                    logger.debug("recall relation query failed: %s", exc)
                    degraded.append({"code": "relation_query_failed", "message": str(exc)})
                    relation_failed = True
                    break
                if isinstance(result, Failure):
                    degraded.append({"code": "relation_query_failed", "message": str(result.error)})
                    relation_failed = True
                    break
                if isinstance(result, Success):
                    value = result.value
                    facts = value.get("facts", []) if isinstance(value, dict) else []
                    if isinstance(value, dict) and value.get("truncated"):
                        degraded.append({"code": "relation_query_failed", "message": "relation result truncated"})
                    for fact in facts:
                        fact_id = fact.get("id")
                        subject = fact.get("subject", "")
                        predicate = fact.get("predicate", "")
                        obj = fact.get("object", "")
                        key = str(fact_id) if fact_id is not None else f"{subject}:{predicate}:{obj}"
                        facts_by_key.setdefault(
                            key,
                            {
                                "id": fact_id,
                                "subject": subject,
                                "predicate": predicate,
                                "object": obj,
                                "recorded_at": fact.get("recorded_at"),
                            },
                        )
                        if len(facts_by_key) >= max_pool:
                            break
            if not relation_failed:
                for fact in list(facts_by_key.values())[:top_k]:
                    subject = fact.get("subject", "")
                    predicate = fact.get("predicate", "")
                    obj = fact.get("object", "")
                    items.append(
                        {
                            "source": "relation",
                            "key": str(fact.get("id"))
                            if fact.get("id") is not None
                            else f"{subject}:{predicate}:{obj}",
                            "title": f"{subject} {predicate} {obj}".strip(),
                            "age": _age(fact.get("recorded_at")),
                            "score": None,
                            "snippet": f"{subject} {predicate} {obj}".strip(),
                            "why": {"signals": ["relation"]},
                        }
                    )

    if "question" in resolved:
        try:
            repo = getattr(ctx, "memory_repo", None)
            if repo is not None and hasattr(repo, "find_open_questions"):
                qres = repo.find_open_questions(project=slug, limit=max(top_k * 10, 50))
                if isinstance(qres, Failure):
                    raise RuntimeError(str(qres.error))
                questions = qres.value if isinstance(qres, Success) else []
            else:
                questions = find_open_questions(ctx)
        except Exception as exc:
            logger.debug("recall open questions failed: %s", exc)
            questions = []
            degraded.append({"code": "question_query_failed", "message": str(exc)})
        tokens = _tokens(query)
        added = 0
        for m in questions:
            if added >= top_k:
                break
            if slug and f"project:{slug}" not in (m.tags or []):
                continue
            content = m.content or ""
            if tokens and not any(t in content.lower() for t in tokens):
                continue
            if m.key in memory_keys:
                for item in items:
                    if item.get("key") == m.key:
                        item["open_question"] = True
                        item["question_key"] = question_key_of(m)
                        break
                continue
            memory_keys.add(m.key)
            items.append(
                {
                    "source": "question",
                    "key": m.key,
                    "title": _truncate_snippet(content, 80, m.key),
                    "age": relative_time_str(m.created_at) if getattr(m, "created_at", None) else None,
                    "score": None,
                    "snippet": _truncate_snippet(content, 300, m.key),
                    "why": {"signals": ["open_question"]},
                    "open_question": True,
                    "question_key": question_key_of(m),
                }
            )
            added += 1

    total_candidates = len(items)
    page_items = items[offset:]
    returned: list[dict[str, Any]] = []
    used = 0
    for item in page_items:
        cost = _item_chars(item)
        # Always make progress: the first item on a page is returned even if it alone exceeds the budget.
        if returned and used + cost > budget_chars:
            break
        returned.append(item)
        used += cost
    has_more = offset + len(returned) < total_candidates
    next_offset = offset + len(returned) if has_more else None
    return tool_ok(
        {
            "items": returned,
            "total_candidates": total_candidates,
            "returned": len(returned),
            "has_more": has_more,
            "next_offset": next_offset,
            "budget_chars": budget_chars,
            "degraded": degraded,
        }
    )
