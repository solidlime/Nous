"""編纂結果の適用（ページ書込み・索引更新・監査）と自走調査の本文追記。

wiki_worker から切り出した。ファイル層（正）と Qdrant 索引の更新順はここに
閉じている（本文がディスクに載ってから源記憶を消す）。
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from nous.application.wiki import vector_index
from nous.application.wiki.journal import _hash_of
from nous.application.workers.wiki_helpers import _EVENT_KEY_SAMPLE, _project_of
from nous.domain.shared.result import Failure, Success
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.wiki.store import render_page

if TYPE_CHECKING:
    from collections.abc import Iterable

    from nous.config.settings import Settings, WikiConfig
    from nous.domain.memory.entities import Memory
    from nous.infrastructure.wiki.store import WikiPage, WikiStore

logger = get_logger(__name__)


class WikiPagesMixin:
    """ページの適用・削除・調査結果の追記（WikiWorker の mixin）。"""

    if TYPE_CHECKING:
        _cfg: WikiConfig
        _settings: Settings
        vector_enabled: bool

        def _record_event(
            self, ctx, persona: str, summary: str, detail: dict | None, *, event_type: str = ...
        ) -> None: ...

        def _delete_sources(self, ctx, persona: str, sources: Iterable[str], seen: set[str]) -> int: ...

    def _write_research(self, ctx, persona: str, store: WikiStore, found: dict[str, dict]) -> None:
        """slug ごとに 1 回だけ ``## 外部情報`` を追記する（ループ内で書かない）。"""
        for slug, entry in found.items():
            page: WikiPage = entry["page"]
            body = self._with_research_section(page, entry["hits"])
            if body == page.body:
                continue  # 同じ URL は二度書かない（ページの updated を無駄に進めない）
            written = store.write_page(
                slug, page.title, body, project=page.project, sources=page.sources, tags=page.tags
            )
            if isinstance(written, Failure):
                # 書込み失敗は編纂全体の失敗ではない（30 分後の再挑戦を誘発しない）。
                self._record_event(
                    ctx,
                    persona,
                    f"warning: research write {slug} failed: {written.error}",
                    {"slug": slug},
                    event_type="wiki.research",
                )
                continue
            if self.vector_enabled:
                vector_index.sync_page(self._settings, persona, slug, page.title, body)
            self._record_event(
                ctx,
                persona,
                f"updated {slug} with {len(entry['hits'])} external sources",
                {"slug": slug, "hits": [h["url"] for h in entry["hits"]]},
                event_type="wiki.research",
            )

    def _with_research_section(self, page: WikiPage, hits: list[dict]) -> str:
        """本文末尾に ``## 外部情報`` 節を足した本文（入らなければ本文のまま）。

        上限判定は frontmatter 込みで行う（``write_page`` と同じ物差し。本文だけで
        測ると必ず書込みに失敗するページを作る）。

        shortcut: 節は 1 つだけ（2 回目以降の調査結果は同じ節に足さない）。
        増やすなら URL 単位の差分追記に変える。
        """
        if "## 外部情報" in page.body:
            return page.body
        lines = [f"- [{h['title']}]({h['url']})" for h in hits if h.get("url")]
        if not lines:
            return page.body
        merged = page.body.rstrip() + "\n\n## 外部情報\n" + "\n".join(lines)
        # write_pageと同じ物差し（frontmatter 込みのレンダリング結果）で測る。
        size = len(render_page(replace(page, body=merged)).encode("utf-8"))
        if size > self._cfg.max_page_bytes:
            logger.warning(
                "WikiWorker: research section does not fit in %d bytes (needs %d)", self._cfg.max_page_bytes, size
            )
            return page.body
        return merged

    def _apply_page(
        self,
        ctx,
        persona: str,
        store: WikiStore,
        topic: str,
        page: dict,
        candidates: dict[str, Memory],
        existing_slugs: set[str],
        seen: set[str],
    ) -> bool:
        """1 ページ分を検証 → ファイル書込み → 索引更新 → 監査。適用したら True。"""
        slug = page.get("slug")
        title = page.get("title")
        body = page.get("body")
        if not isinstance(slug, str) or not isinstance(title, str) or not isinstance(body, str):
            raise ValueError("slug/title/body must be strings")
        if not slug.startswith(f"{topic}-") and slug != topic:
            # クラスタ外 slug は許可しない（topic ファイルの散逸防止）
            raise ValueError(f"slug {slug!r} does not belong to topic {topic!r}")
        if len(body.encode()) > self._cfg.max_page_bytes:
            raise ValueError(f"body too large for {slug}: {len(body.encode())} bytes")

        sources = [s for s in page.get("sources", []) if isinstance(s, str) and s in candidates]
        if not sources:
            raise ValueError(f"page {slug} has no valid sources")
        if len(sources) > self._cfg.max_sources_per_page:
            raise ValueError(f"page {slug} has too many sources ({len(sources)})")

        existing = store.read_page(slug)
        existed = isinstance(existing, Success)
        previous_hash = None
        if isinstance(existing, Success):
            previous_hash = _hash_of(existing.value.title, existing.value.body)
            # 源は減らさない。消えた記憶のキーは「そのページを支えた履歴」で、
            # 改訂で落とすと本文の根拠がどこからも読めなくなる。
            sources = list(dict.fromkeys([*sources, *existing.value.sources]))
            if len(sources) > self._cfg.max_sources_per_page:
                sources = sources[: self._cfg.max_sources_per_page]
        written = store.write_page(
            slug,
            title,
            body,
            project=_project_of(page, topic),
            sources=tuple(sources),
        )
        if isinstance(written, Failure):
            raise RuntimeError(f"write_page failed: {written.error}")
        # ページ本文がディスクに載ってから inbox を消す（先に消すと本文が失われる）。
        deleted = self._delete_sources(ctx, persona, sources, seen)
        if self.vector_enabled:
            vector_index.sync_page(self._settings, persona, slug, title, body)

        for doomed in page.get("delete", []) or []:
            if isinstance(doomed, str) and doomed in existing_slugs and doomed.startswith(f"{topic}-"):
                removed = store.delete_page(doomed)
                if isinstance(removed, Failure):
                    # 消えていないページを「削除済み」と記録すると、幻覚 slug ガードが
                    # 次サイクルで同じページを作り直す（kanban #88 B6）。
                    logger.warning("WikiWorker: delete failed for %s: %s", doomed, removed.error)
                    self._record_event(ctx, persona, f"warning: delete failed {doomed}: {removed.error}", None)
                    continue
                if self.vector_enabled:
                    vector_index.drop_page(self._settings, persona, doomed)
                # 削除も監査に残す（「いつ何が消えたか」を後から追えるように）。
                self._record_event(
                    ctx,
                    persona,
                    f"deleted {doomed} (merged into {slug})",
                    {
                        "slug": doomed,
                        "reason": "merged",
                        "into": slug,
                        "topic": topic,
                        "source_count": len(sources),
                        "input_count": len(candidates),
                    },
                    event_type="wiki.deleted",
                )

        action = "updated" if existed else "created"
        new_hash = _hash_of(title, body)
        # 「なぜこの版になったか」を後から読めるように入力の根拠を残す。
        reason = "created" if not existed else "unchanged-body" if previous_hash == new_hash else "revised"
        self._record_event(
            ctx,
            persona,
            f"{action} {slug} from {len(sources)} memories",
            {
                "slug": slug,
                "action": action,
                "reason": reason,
                "topic": topic,
                "sources": sources,
                "source_count": len(sources),
                "input_count": len(candidates),
                "input_keys": list(candidates.keys())[:_EVENT_KEY_SAMPLE],
                "input_truncated": len(candidates) > _EVENT_KEY_SAMPLE,
                "unused_sources": [k for k in candidates if k not in sources][:_EVENT_KEY_SAMPLE],
                "deletes": page.get("delete", []),
                "deleted": deleted,
                "previous_hash": previous_hash,
                "page_hash": new_hash,
                "body_bytes": len(body.encode()),
            },
        )
        return True
