"""cycle 冒頭の掃除（旧 gist/archived の物理削除）とリンク修復・源記憶の削除。

wiki_worker から切り出した。不可逆な削除が集まるので、失敗時は「消さない」側に
倒す（fail-closed）規則をここに閉じている。
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

from nous.application.wiki import vector_index
from nous.domain.shared.result import Success
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterable

    from nous.config.settings import Settings, WikiConfig
    from nous.infrastructure.wiki.store import WikiStore

_GIST_DUMP_SUBDIR = "_purged"  # 旧 gist を消す前の退避先（<persona>/wiki/_purged/）

logger = get_logger(__name__)


class WikiMaintenanceMixin:
    """掃除・削除・リンク修復（WikiWorker の mixin）。"""

    if TYPE_CHECKING:
        _cfg: WikiConfig
        _settings: Settings
        vector_enabled: bool

        def _record_event(
            self, ctx, persona: str, summary: str, detail: dict | None, *, event_type: str = ...
        ) -> None: ...

    def _delete_sources(self, ctx, persona: str, sources: Iterable[str], seen: set[str]) -> int:
        """編纂に消化された源記憶を物理削除する（Wiki が正本。inbox には残さない）。

        同じ key を複数ページ／日記が引用しうるので ``seen`` で cycle 内の二重計上を防ぐ。
        失敗したキーは ``seen`` に入れない（次サイクルで再挑戦させる）。
        """
        keys = [key for key in dict.fromkeys(sources) if key not in seen]
        if not keys:
            return 0
        try:
            result = ctx.memory_repo.delete_many(keys)
        except Exception:
            logger.warning("WikiWorker: failed to delete sources for %s", persona, exc_info=True)
            return 0
        if not isinstance(result, Success):
            # delete_many はチャンク単位で all-or-nothing。毒キー 1 件で全部戻ると、
            # ページは sources を書き終えているので毎サイクル同じ記憶が選ばれ本文が太る。
            # 1 件ずつ再試行し、なお失敗するキーは tombstone して inbox（active）から外す
            # （tombstoned は次サイクルの _purge_obsolete が拾う）。
            logger.warning("WikiWorker: batch delete failed, retrying per key: %s", result.error)
            deleted = 0
            for key in keys:
                one = ctx.memory_repo.delete_many([key])
                if isinstance(one, Success):
                    seen.add(key)
                    deleted += 1
                    continue
                ctx.memory_repo.tombstone(key)
                seen.add(key)
                logger.warning("WikiWorker: source %s could not be deleted; tombstoned", key)
            if deleted and self.vector_enabled:
                vector_index.drop_memories(self._settings, persona, [k for k in keys if k in seen])
            return deleted
        seen.update(keys)
        if self.vector_enabled:
            vector_index.drop_memories(self._settings, persona, keys)
        return int(result.value)

    def _repair_links(self, store: WikiStore) -> int:
        """dangling な wikilink をプレーンテキストにする（repoint は意味判断が要るので削除側に倒す）。"""
        repaired = 0
        for slug, targets in store.dangling_links().items():
            page_result = store.read_page(slug)
            if not isinstance(page_result, Success):
                continue
            page = page_result.value
            body = page.body
            for target in targets:
                body = body.replace(f"[[{target}]]", target)
            if body != page.body:
                written = store.write_page(
                    slug,
                    page.title,
                    body,
                    project=page.project,
                    sources=page.sources,
                    tags=page.tags,
                )
                # 書けないものを直したと数えない（次のサイクルでまた試す）。
                if isinstance(written, Success):
                    repaired += 1
                else:
                    logger.warning("WikiWorker: link repair failed for %s: %s", slug, written.error)
        return repaired

    def _purge_obsolete(self, ctx, persona: str) -> tuple[int, list[str]]:
        """archived / tombstoned / consolidated（旧 gist）を cycle 冒頭で一括物理削除する。

        ``consolidated`` だけは**消す前に JSONL へ退避する**。gist は Wiki の topic 候補から
        除外されているので、Wiki 側に本文のコピーが無い（消したら二度と戻らない）。
        退避に失敗したら gist は消さない（fail-closed）。戻り値は (削除件数, 消したキー)。
        """
        try:
            found = ctx.memory_repo.find_obsolete()
        except Exception:
            logger.warning("WikiWorker: obsolete key lookup failed for %s", persona, exc_info=True)
            return 0, []
        if not isinstance(found, Success) or not found.value:
            return 0, []
        rows = found.value
        gist_keys = [r["key"] for r in rows if r.get("source_type") == "consolidated"]
        keys = [r["key"] for r in rows if r.get("source_type") != "consolidated"]
        if gist_keys:
            if self._dump_gists(ctx, persona, gist_keys):
                keys.extend(gist_keys)
            else:
                self._record_event(
                    ctx,
                    persona,
                    "warning: gist purge skipped (dump failed)",
                    {"keys": len(gist_keys)},
                )
        if not keys:
            return 0, []
        try:
            result = ctx.memory_repo.delete_many(keys)
        except Exception:
            logger.warning("WikiWorker: purge failed for %s", persona, exc_info=True)
            return 0, []
        if not isinstance(result, Success):
            logger.warning("WikiWorker: purge failed for %s: %s", persona, result.error)
            return 0, []
        if self.vector_enabled:
            vector_index.drop_memories(self._settings, persona, keys)
        logger.info("WikiWorker: persona=%s purged %d obsolete memories", persona, result.value)
        return int(result.value), keys

    def _dump_gists(self, ctx, persona: str, keys: list[str]) -> bool:
        """旧 gist の本文を ``<persona>/wiki/_purged/gists-YYYYMMDD.jsonl`` に退避する。

        失敗したら False を返し、呼び手は gist を消さない（不可逆な loss を防ぐ）。
        """
        from nous.domain.shared.time_utils import get_now
        from nous.infrastructure.wiki.store import WikiStore, write_shared

        dumped = ctx.memory_repo.dump_rows(keys)
        if not isinstance(dumped, Success) or not dumped.value:
            logger.warning("WikiWorker: gist dump read failed for %s", persona)
            return False
        day = get_now(self._cfg.run_at_tz).strftime("%Y%m%d")
        path = WikiStore(self._settings.data_root, persona).root / _GIST_DUMP_SUBDIR / f"gists-{day}.jsonl"
        # _purged は wiki 配下 = ペルソナが 0777 で書ける。symlink を先に置かれると
        # 日付から名前が予測できるため、root で任意ファイルを読ませ/append させられる。
        # 読みもリンク拒否で開く（is_symlink() の check-then-use を避ける）。
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            existing = ""
        except OSError as exc:
            logger.warning("WikiWorker: gist dump target refused for %s: %s", persona, exc)
            return False
        else:
            try:
                with os.fdopen(fd, encoding="utf-8") as fh:
                    existing = fh.read()
            except (OSError, UnicodeDecodeError) as exc:
                logger.warning("WikiWorker: gist dump read failed for %s: %s", persona, exc)
                return False
        try:
            added = "".join(json.dumps(row, ensure_ascii=False, default=str) + "\n" for row in dumped.value)
            # mode/dir_mode は書く側（write_shared）が握る。ここで chmod を打たない。
            write_shared(path, existing + added)
        except Exception:
            logger.warning("WikiWorker: gist dump write failed for %s", persona, exc_info=True)
            return False
        logger.info("WikiWorker: persona=%s dumped %d gists to %s", persona, len(dumped.value), path)
        return True
