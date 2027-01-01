"""wiki ツールの中核実装（MCP / builtin 共用）— 計画書 §4.5.

読む・書く・一覧・grep・削除の 5 面。削除は取り消せないので、``index`` を拒む
（store 側で拒否）のと、存在確認を先に行って「消した」と言い切れる時だけ成功を
返すのを守る。索引（Qdrant）も同時に落とす。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nous.api.mcp._envelope import ToolErrorCode, tool_error, tool_ok
from nous.application.wiki.agent import build_outline, extract_section
from nous.application.wiki.categories import categorize
from nous.application.wiki.search import search_wiki_pages
from nous.domain.shared.result import Failure, Success
from nous.infrastructure.wiki.store import WikiStore

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext

#: wiki_ls の既定件数上限。
LS_DEFAULT_LIMIT = 50

#: wiki_grep の既定件数上限（行単位ヒット）。
GREP_DEFAULT_LIMIT = 50
GREP_MAX_LIMIT = 200

#: wiki_search の既定件数。
SEARCH_DEFAULT_LIMIT = 3


def _store(ctx: AppContext, persona: str) -> WikiStore:
    return WikiStore(ctx.settings.data_root, persona)


def _page_dict(page: Any, persona: str | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "slug": page.slug,
        "title": page.title,
        "project": page.project,
        "tags": list(page.tags),
        "sources": list(page.sources),
        "updated": page.updated,
        "links": list(page.links),
    }
    if persona is not None:
        data["category"] = categorize(page, persona)
    return data


def _backlinks(store: WikiStore, slug: str) -> list[str]:
    """slug へ [[link]] を張っているページの slug（一覧走査の既存パターン）。"""
    return sorted(p.slug for p in store.list_pages() if p.slug != slug and slug in p.links)


async def _tool_wiki_read(ctx: AppContext, persona: str, slug: str, section: str | None = None) -> str:
    """wiki ページを slug で読む。section 指定時は見出しセクションだけを返す。"""
    store = _store(ctx, persona)
    result = store.read_page(slug)
    if isinstance(result, Failure):
        return tool_error(ToolErrorCode.NOT_FOUND, f"wiki page not found: {slug}")
    page = result.value
    meta: dict[str, Any] = {k: v for k, v in _page_dict(page).items() if k != "sources"}
    meta["backlinks"] = _backlinks(store, slug)
    if section is None:
        return tool_ok(page.body, **meta)
    found = extract_section(page.body, section)
    if found is None:
        return tool_error(
            ToolErrorCode.NOT_FOUND,
            f"section not found: {section}",
            available=[h["anchor"] for h in build_outline(page.body)],
        )
    meta["section"] = {k: found[k] for k in ("level", "text", "anchor")}
    return tool_ok(found["body"], **meta)


async def _tool_wiki_outline(ctx: AppContext, persona: str, slug: str) -> str:
    """wiki ページの見出しアウトライン（level/text/anchor/chars）を返す。"""
    result = _store(ctx, persona).read_page(slug)
    if isinstance(result, Failure):
        return tool_error(ToolErrorCode.NOT_FOUND, f"wiki page not found: {slug}")
    page = result.value
    return tool_ok(
        {
            "slug": page.slug,
            "title": page.title,
            "headings": build_outline(page.body),
            "total_chars": len(page.body),
        }
    )


async def _tool_wiki_search(
    ctx: AppContext,
    persona: str,
    query: str,
    project: str | None = None,
    limit: int = SEARCH_DEFAULT_LIMIT,
) -> str:
    """wiki ページを検索する（search_wiki_pages の Qdrant + ファイル TF フォールバック）。"""
    if not query.strip():
        return tool_error(ToolErrorCode.VALIDATION_ERROR, "query must not be empty")
    hits = await search_wiki_pages(ctx, persona, query, limit=max(1, limit), project=project)
    return tool_ok(hits, total=len(hits), query=query)


async def _tool_wiki_ls(
    ctx: AppContext,
    persona: str,
    project: str | None = None,
    tag: str | None = None,
    category: str | None = None,
    limit: int = LS_DEFAULT_LIMIT,
) -> str:
    """wiki ページの一覧（slug / title / project / tags / category / 更新日時）。

    ``tag`` はそのタグを持つページ、``category`` は導出カテゴリ
    （``journal`` / ``project`` / ``persona`` / ``other``）で絞る。
    """
    pages = _store(ctx, persona).list_pages()
    if project:
        wanted = project.lower()
        pages = [p for p in pages if (p.project or "").lower() == wanted]
    if tag:
        pages = [p for p in pages if tag in p.tags]
    if category:
        wanted_cat = category.strip().lower()
        pages = [p for p in pages if categorize(p, persona) == wanted_cat]
    pages = sorted(pages, key=lambda p: p.updated or "", reverse=True)
    items = [_page_dict(p, persona) for p in pages[: max(1, limit)]]
    return tool_ok(items, total=len(pages))


async def _tool_wiki_search_dispatch(
    ctx: AppContext,
    persona: str,
    query: str | None = None,
    mode: str = "auto",
    project: str | None = None,
    tag: str | None = None,
    category: str | None = None,
    limit: int | None = None,
) -> str:
    """Unified wiki find: mode=auto|semantic|grep|list."""
    m = (mode or "auto").strip().lower()
    if m == "search":
        m = "semantic"
    if m == "auto":
        m = "semantic" if query and query.strip() else "list"
    if m == "semantic":
        if not query or not query.strip():
            return tool_error(ToolErrorCode.VALIDATION_ERROR, "query must not be empty for semantic search")
        if tag or category:
            return tool_error(ToolErrorCode.VALIDATION_ERROR, "tag/category are only supported with mode='list'")
        return await _tool_wiki_search(
            ctx, persona, query, project=project, limit=limit if limit is not None else SEARCH_DEFAULT_LIMIT
        )
    if m == "grep":
        if not query or not query.strip():
            return tool_error(ToolErrorCode.VALIDATION_ERROR, "query (regex pattern) must not be empty for grep")
        if tag or category:
            return tool_error(ToolErrorCode.VALIDATION_ERROR, "tag/category are only supported with mode='list'")
        return await _tool_wiki_grep(
            ctx,
            persona,
            query,
            limit=limit if limit is not None else GREP_DEFAULT_LIMIT,
            project=project,
        )
    if m == "list":
        if query and query.strip():
            return tool_error(ToolErrorCode.VALIDATION_ERROR, "query is not supported with mode='list'")
        return await _tool_wiki_ls(
            ctx,
            persona,
            project=project,
            tag=tag,
            category=category,
            limit=limit if limit is not None else LS_DEFAULT_LIMIT,
        )
    return tool_error(ToolErrorCode.VALIDATION_ERROR, "mode must be one of: auto, semantic, grep, list")


async def _tool_wiki_delete(ctx: AppContext, persona: str, slug: str) -> str:
    """wiki ページを削除する（``index`` は拒否、索引も落とす）。

    存在確認を先に行う: 無い slug を「消した」と返すと、呼び出し側は消えたつも
    りで次の判断をする。
    """
    from nous.application.wiki.vector_index import async_drop_page

    store = _store(ctx, persona)
    prior = store.read_page(slug)
    if isinstance(prior, Failure):
        return tool_error(ToolErrorCode.NOT_FOUND, f"wiki page not found: {slug}")
    result = store.delete_page(slug)
    if isinstance(result, Failure):
        return tool_error(ToolErrorCode.VALIDATION_ERROR, str(result.error))
    # 索引はミラー。落とせなくても削除は成立する（毎サイクルの再同期で直る）。
    await async_drop_page(ctx.settings, persona, slug)
    return tool_ok({"slug": slug, "deleted": True, "title": prior.value.title})


async def _tool_wiki_write(
    ctx: AppContext,
    persona: str,
    slug: str,
    title: str,
    body: str,
    project: str | None = None,
    sources: list[str] | None = None,
) -> str:
    """wiki ページを書く（slug は ``project-<slug>-<topic>`` か ``<persona>-<topic>``）。

    既存ページの ``tags`` は引き継ぐ（書いたことでタグが消えない）。
    """
    store = _store(ctx, persona)
    prior = store.read_page(slug)
    prior_page = prior.value if isinstance(prior, Success) else None
    result = store.write_page(
        slug,
        title,
        body,
        project=project,
        sources=tuple(sources or ()),
        tags=prior_page.tags if prior_page else (),
    )
    if isinstance(result, Failure):
        return tool_error(ToolErrorCode.VALIDATION_ERROR, str(result.error))
    page = result.value
    return tool_ok({"slug": page.slug, "title": page.title, "project": page.project}, **{})


async def _tool_wiki_grep(
    ctx: AppContext,
    persona: str,
    pattern: str,
    limit: int = GREP_DEFAULT_LIMIT,
    project: str | None = None,
) -> str:
    """wiki 本文を行単位の正規表現で grep する（slug・行番号・行テキストを返す）。

    意味検索では取り逃がす「字面が一致しないと嘘になる」照合用。
    目次（index.md）は本文の写しなので対象外。
    """
    if not pattern.strip():
        return tool_error(ToolErrorCode.VALIDATION_ERROR, "pattern must not be empty")
    capped = max(1, min(limit, GREP_MAX_LIMIT))
    try:
        hits = _store(ctx, persona).grep(pattern, limit=capped, project=project)
    except Exception as exc:  # invalid regex は WikiStoreError
        return tool_error(ToolErrorCode.VALIDATION_ERROR, f"{exc}")
    items = [{"slug": slug, "line": line_no, "text": text} for slug, line_no, text in hits]
    return tool_ok(items, total=len(items), pattern=pattern)


__all__ = [
    "_tool_wiki_grep",
    "_tool_wiki_ls",
    "_tool_wiki_outline",
    "_tool_wiki_read",
    "_tool_wiki_search",
    "_tool_wiki_search_dispatch",
    "_tool_wiki_write",
]
