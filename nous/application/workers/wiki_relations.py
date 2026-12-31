"""wiki ページからオントロジー関係を抽出する mixin（ドリーミング）."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from nous.application.wiki.relations import (
    SEED_RELATION_TYPES,
    build_relation_prompt,
    parse_relation_response,
)
from nous.domain.shared.result import Failure
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from datetime import datetime

    from nous.config.settings import Settings, WikiConfig
    from nous.infrastructure.wiki.store import WikiPage, WikiStore

logger = get_logger(__name__)

_SEED_DEFAULTS = {
    "inverse_of": None,
    "transitive": False,
    "functional": False,
    "symmetric": False,
    "domain_type": None,
    "range_type": None,
}


class RelationExtractionMixin:
    """wiki ページ → 型付き関係（subject, predicate, object）の抽出（WikiWorker の mixin）。"""

    if TYPE_CHECKING:
        _cfg: WikiConfig
        _settings: Settings
        _last_llm: dict | None

        def _ask_text(self, prompt: str, boost: int = 0) -> str | None: ...
        def _load_chat_config(self, ctx, persona: str) -> None: ...

    @staticmethod
    def _page_content_hash(page: WikiPage) -> str:
        """ページ内容（title + body）の安定ハッシュ（抽出済み判定用）。"""
        raw = page.title + "\n" + page.body
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    def _ensure_seed_relation_types(self, ctx) -> None:
        """シード関係型を冪等に宣言する。既存はスキップ、失敗は warning で続行。"""
        repo = getattr(ctx, "relation_repo", None)
        if repo is None:
            return
        listed = repo.list_relation_types()
        if isinstance(listed, Failure):
            logger.warning("WikiWorker: list_relation_types failed: %s", listed.error)
            return
        existing = {t["name"]: t for t in listed.value}
        for spec in SEED_RELATION_TYPES:
            name = str(spec["name"])
            fields = {key: spec.get(key, default) for key, default in _SEED_DEFAULTS.items()}
            if name in existing:
                row = existing[name]
                mismatch = any(
                    row.get(key) != value
                    for key, value in fields.items()
                    if not (key in ("transitive", "functional", "symmetric") and bool(row.get(key)) == bool(value))
                )
                if mismatch:
                    logger.warning("WikiWorker: relation type '%s' exists with different definition — skipped", name)
                continue
            result = repo.declare_relation_type(name, **fields)
            if isinstance(result, Failure):
                logger.warning("WikiWorker: declare_relation_type '%s' failed: %s", name, result.error)

    def _extract_relations(self, ctx, persona: str, store: WikiStore, now: datetime) -> dict:
        """未抽出・内容変化ページから関係を抽出してオントロジーへ蓄積する。"""
        zero = {"pages": 0, "facts": 0, "failed": 0, "errors": 0, "aborted": False, "remaining": 0}
        if not self._cfg.relation_extract_enabled:
            return zero
        repo = getattr(ctx, "relation_repo", None)
        if repo is None:
            return zero
        hashes_result = repo.get_extraction_hashes()
        if isinstance(hashes_result, Failure):
            logger.warning("WikiWorker: get_extraction_hashes failed: %s", hashes_result.error)
            return zero
        known: dict[str, str] = hashes_result.value or {}

        pending: list[tuple[WikiPage, str]] = []
        for page in store.list_pages():
            if page.is_index:
                continue
            content_hash = self._page_content_hash(page)
            if known.get(f"wiki:{page.slug}") == content_hash:
                continue
            pending.append((page, content_hash))
        # topic ページを先、journal ページを後。同順位は slug 昇順。
        pending.sort(key=lambda item: (1 if item[0].slug.startswith("journal-") else 0, item[0].slug))

        limit = int(self._cfg.relation_extract_pages_per_cycle)
        if limit <= 0:
            return {**zero, "remaining": len(pending)}
        selected = pending[:limit]
        self._ensure_seed_relation_types(ctx)

        pages_done = 0
        facts_done = 0
        failed = 0
        errors = 0
        aborted = False
        for page, content_hash in selected:
            prompt = build_relation_prompt(page)
            raw = self._ask_text(prompt)
            if raw is None:
                raw = self._ask_text(prompt, boost=1)
                if raw is None:
                    last = self._last_llm or {}
                    if last.get("stream_error"):
                        aborted = True
                        break
                    # truncated 等はそのページを失敗として記録し、次ページへ進む（mark しない）。
                    errors += 1
                    continue
            try:
                facts = parse_relation_response(raw)
            except ValueError as e:
                logger.warning("WikiWorker: relation parse failed for %s: %s", page.slug, e)
                errors += 1
                continue
            facts_added = 0
            page_failed = 0
            for subject, predicate, object_ in facts:
                result = repo.declare_relation(
                    subject,
                    predicate,
                    object_,
                    evidence=[f"wiki:{page.slug}"],
                    merge_active=True,
                )
                if isinstance(result, Failure):
                    failed += 1
                    page_failed += 1
                    logger.debug("WikiWorker: declare_relation failed (%s): %s", page.slug, result.error)
                    continue
                facts_done += 1
                facts_added += 1
            if facts and facts_added == 0 and page_failed > 0:
                # 全件 declare 失敗は mark しない（次サイクル再挑戦）。
                errors += 1
                continue
            marked = repo.mark_extraction(f"wiki:{page.slug}", content_hash, facts_added)
            if isinstance(marked, Failure):
                logger.warning("WikiWorker: mark_extraction failed for %s: %s", page.slug, marked.error)
            pages_done += 1

        return {
            "pages": pages_done,
            "facts": facts_done,
            "failed": failed,
            "errors": errors,
            "aborted": aborted,
            "remaining": max(0, len(pending) - pages_done),
        }

    def _extract_relations_persona(self, ctx, persona: str) -> dict:
        """手動ルート用ラッパ: now と WikiStore を用意して抽出する。"""
        from nous.application.workers.wiki_worker import _compile_lock
        from nous.domain.shared.time_utils import get_now
        from nous.infrastructure.wiki.store import WikiStore

        lock = _compile_lock(persona)
        if not lock.acquire(blocking=False):
            logger.info("WikiWorker: compile/extract already running persona=%s — skipped", persona)
            return {"pages": 0, "facts": 0, "failed": 0, "errors": 0, "aborted": False, "remaining": 0}
        try:
            self._load_chat_config(ctx, persona)
            now = get_now(self._cfg.run_at_tz)
            store = WikiStore(self._settings.data_root, persona)
            return self._extract_relations(ctx, persona, store, now)
        finally:
            lock.release()
