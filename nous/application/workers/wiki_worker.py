"""WikiWorker — ドリーミング（wiki 編纂）worker。

計画書: docs/archive/superpowers/plans/2026-11-07-wiki-dreaming.md §4.2。

記憶の整理は **consolidation（時間軸 gist）→ wiki（トピック編纂）** の 2 段で動く:

- SELECT: persona の active 記憶を project:* タグでクラスタに分ける
  （タグ無しは persona クラスタ）。cycle ごとに上位 topics_per_cycle 件。
- 編纂: クラスタの記憶（本文 preview）+ 既存 wiki ページ目次を LLM に渡し、
  wiki ページ（slug/title/body/sources/delete）を JSON で受け取る。
- 適用: WikiStore.write_page でファイル層（正）を書き、Qdrant 索引
  （collection prefix wiki_）を body_hash 変化時のみ更新する。
- 監査: ページ毎に session_events へ 1 行（wiki.compiled）。失敗は
  error: ... 行として記録し、ファイルは変えない（fail-safe）。

このモジュールはライフサイクル（thread/定刻/ロック）と cycle の骨格だけを持ち、
編纂の中身は隣のモジュールへ分けてある（互換のため名前は全部ここから再輸出する）:

- wiki_helpers — 日付・topic 変換の純関数
- wiki_prompt — プロンプトのテンプレートと組み立て
- wiki_llm — LLM 呼び出しと応答パース
- wiki_pages — ページ適用・索引更新・監査
- wiki_maintenance — 掃除・削除・リンク修復
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from nous.application.wiki.conflicts import ConflictsMixin
from nous.application.wiki.journal import _JOURNAL_SLUG_PREFIX, JournalMixin, _is_pending_task
from nous.application.workers.wiki_helpers import (
    _EVENT_KEY_SAMPLE,
    _by_recency,
    _day_of,
    _days_since,
    _local_day,
    _project_of,
    _topic_of,
    _topic_of_page,
)
from nous.application.workers.wiki_llm import WikiLLMMixin
from nous.application.workers.wiki_maintenance import _GIST_DUMP_SUBDIR, WikiMaintenanceMixin
from nous.application.workers.wiki_pages import WikiPagesMixin
from nous.application.workers.wiki_prompt import (
    _CONFLICT_OFF,
    _CONFLICT_ON,
    _PAGE_PREVIEW_CHARS,
    _WIKI_PROMPT,
    WikiPromptMixin,
)
from nous.application.workers.wiki_relations import RelationExtractionMixin
from nous.domain.shared.result import Success
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.wiki.store import INDEX_SLUG

if TYPE_CHECKING:
    from nous.config.settings import Settings, WikiConfig
    from nous.domain.memory.entities import Memory
    from nous.infrastructure.wiki.store import WikiStore

__all__ = [
    "WikiWorker",
    "_COMPILE_LOCKS",
    "_CONFLICT_OFF",
    "_CONFLICT_ON",
    "_EVENT_KEY_SAMPLE",
    "_GIST_DUMP_SUBDIR",
    "_PAGE_PREVIEW_CHARS",
    "_WIKI_PROMPT",
    "_by_recency",
    "_compile_lock",
    "_day_of",
    "_days_since",
    "_local_day",
    "_project_of",
    "_topic_of",
    "_topic_of_page",
]

logger = get_logger(__name__)

#: persona → 編纂ロック。定刻サイクルと手動 API は ``WikiWorker`` を別インスタンスで作るので、
#: インスタンス変数では排他にならない（同じ topic を同時に書くと片方の改訂が消える、kanban #82 B5）。
_COMPILE_LOCKS: dict[str, threading.Lock] = {}
_COMPILE_LOCKS_GUARD = threading.Lock()


def _compile_lock(persona: str) -> threading.Lock:
    with _COMPILE_LOCKS_GUARD:
        return _COMPILE_LOCKS.setdefault(persona, threading.Lock())


class WikiWorker(
    WikiMaintenanceMixin,
    WikiPagesMixin,
    WikiLLMMixin,
    RelationExtractionMixin,
    WikiPromptMixin,
    JournalMixin,
    ConflictsMixin,
):
    """wiki 編纂 worker（常駐 thread + graceful shutdown）。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        cfg: WikiConfig = settings.wiki
        self._cfg = cfg
        self._running = False
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        #: 定刻に persona コンテキストが空だった時の再試行回数（1 日を空振りで捨てない）。
        #: 間隔は ``_retry_seconds`` = ``wiki.worker_retry_seconds``。
        self._empty_retries = 30
        #: サイクル内で error イベントが出た件数。0 より大きければ定刻を待たず短くリトライする。
        self._cycle_errors = 0
        #: 直近の LLM 呼び出しの計器（attempt/max_tokens/text_len/stream_error）。監査イベントに載せる。
        self._last_llm: dict | None = None
        #: 編纂中のペルソナのチャット設定（WikiConfig に鍵が無いとき接続先を流用する・#66）。
        self._chat_config: object | None = None
        #: テスト用: False にすると Qdrant 索引更新を行わない（既定は有効）。
        self.vector_enabled = True

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    #: 1 サイクルで LLM を呼ぶ最大回数（空応答・切れ JSON 等の再試行込み）。
    _llm_attempts = 2

    @property
    def _retry_seconds(self) -> float:
        """空コンテキスト時の再試行間隔（秒）。設定を毎サイクル読み直す。"""
        return float(self._settings.wiki.worker_retry_seconds)

    @property
    def _error_retry_seconds(self) -> float:
        """サイクルが失敗したときの再試行間隔（秒）。1 回の一時障害で 24h 空くのを防ぐ。

        設定を毎サイクル読み直す（hot reload を次サイクルに効かせる）。
        """
        return float(self._settings.wiki.worker_error_retry_seconds)

    def start(self) -> None:
        if self._running:
            return
        self._stop_event.clear()
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True, name="wiki-worker")
        self._thread.start()
        logger.info(
            "WikiWorker started (at_hour=%d %s interval=%ds topics=%d)",
            self._cfg.run_at_hour,
            self._cfg.run_at_tz,
            self._cfg.interval_seconds,
            self._cfg.topics_per_cycle,
        )
        if self._cfg.run_at_hour >= 0:
            logger.info("WikiWorker next run in %.0fs", self._next_delay())

    def stop(self, timeout: float = 5.0) -> None:
        self._running = False
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
            if self._thread.is_alive():
                logger.warning("WikiWorker thread did not stop within %.1fs", timeout)
        logger.info("WikiWorker stopped")

    def _run(self) -> None:
        try:
            first = True
            retry_now = False
            while not self._stop_event.is_set():
                scheduled = self._cfg.run_at_hour >= 0
                # 定刻方式は常に待つ。interval 方式は従来どおり初回だけ即実行する。
                # 失敗直後は「翌日」ではなく短間隔（_error_retry_seconds）だけ待って回し直す。
                delay = (
                    self._error_retry_seconds if retry_now else self._next_delay() if scheduled or not first else 0.0
                )
                retry_now = False
                first = False
                if delay > 0 and self._stop_event.wait(delay):
                    return  # 停止指示
                if scheduled:
                    # 定刻に persona コンテキストが空（初リクエスト前）なら、1 日捨てずに短間隔で再試行する。
                    for _ in range(self._empty_retries):
                        if self._stop_event.is_set() or self._has_contexts():
                            break
                        if self._stop_event.wait(self._retry_seconds):
                            return
                try:
                    self._cycle_errors = 0
                    self.run_cycle()
                except Exception:
                    logger.exception("Wiki cycle failed")
                if scheduled and self._cycle_errors:
                    # 一時障害で丸 1 日空くのを防ぐ。失敗があれば 30 分後に再挑戦する。
                    logger.warning(
                        "WikiWorker: %d topic(s) failed — retrying in %.0fs instead of a full day",
                        self._cycle_errors,
                        self._error_retry_seconds,
                    )
                    retry_now = True
        finally:
            self._close_thread_connections()

    @staticmethod
    def _close_thread_connections() -> None:
        """Close SQLite connections owned by this worker thread (best-effort)."""
        from nous.application.use_cases import AppContextRegistry

        try:
            contexts = AppContextRegistry.snapshot()
        except Exception:
            logger.debug("WikiWorker: context snapshot unavailable on exit", exc_info=True)
            return
        for persona, ctx in contexts:
            try:
                ctx.connection.close()
            except Exception:
                logger.debug(
                    "WikiWorker: failed to close SQLite connection for %s",
                    persona,
                    exc_info=True,
                )

    def _next_delay(self) -> float:
        """次サイクルまでの待ち秒数。

        ``run_at_hour >= 0`` なら毎日その時刻（``run_at_tz``、既定 Asia/Tokyo の 03:00）に
        走らせる。``-1`` なら旧来の「前サイクル終了から interval_seconds 後」。
        コンテナの TZ には依存しない（UTC 運用でも 03:00 JST になる）。
        """
        if self._cfg.run_at_hour < 0:
            return float(self._cfg.interval_seconds)
        from nous.domain.shared.time_utils import get_now

        try:
            now = get_now(self._cfg.run_at_tz)
        except Exception:
            logger.warning(
                "WikiWorker: unknown run_at_tz %r — falling back to UTC",
                self._cfg.run_at_tz,
            )
            now = datetime.now(UTC)  # ZoneInfo を再参照しない（tzdata 不在時に同じ例外を踏む）
        target = now.replace(hour=self._cfg.run_at_hour, minute=0, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return (target - now).total_seconds()

    @staticmethod
    def _has_contexts() -> bool:
        """persona コンテキストが 1 つでも生成済みか（遅延生成なので起動直後は空）。"""
        from nous.application.use_cases import AppContextRegistry

        try:
            return bool(AppContextRegistry.personas())
        except Exception:
            logger.debug("WikiWorker: context registry unavailable", exc_info=True)
            return False

    # ------------------------------------------------------------------
    # 1 cycle
    # ------------------------------------------------------------------

    def run_cycle(self) -> None:
        """1 cycle 実行（手動運転・検証用に public）。enabled=False なら何もしない。"""
        if not self._cfg.enabled:
            logger.debug("WikiWorker disabled, skip")
            return
        from nous.application.use_cases import AppContextRegistry

        try:
            personas = AppContextRegistry.personas()
        except Exception:
            logger.exception("WikiWorker: failed to list personas")
            return

        if not personas:
            # persona コンテキストは初回リクエストで遅延生成される。定刻に 0 件だと
            # 以前は for が 0 回で静かに終わり、_cycle_errors も 0 なので翌日まで
            # 丸 1 日空振りしていた（kanban #71）。失敗扱いにして短間隔で再挑戦させる。
            self._cycle_errors += 1
            logger.warning(
                "WikiWorker: no persona context yet — nothing compiled (retrying in %.0fs)",
                self._error_retry_seconds,
            )
            return

        for persona in personas:
            try:
                ctx = AppContextRegistry.get(persona)
                self._compile_persona(ctx, persona)
            except Exception:
                logger.exception("WikiWorker: error for persona=%s", persona)

    # ------------------------------------------------------------------
    # SELECT
    # ------------------------------------------------------------------

    def _select_topics(
        self, memories: list[Memory], now: datetime, store: WikiStore, persona: str
    ) -> list[tuple[str, list[Memory]]]:
        """クラスタ（topic slug, 記憶リスト）を返す。cycle 上限 topics_per_cycle 件。

        優先度: 最後に編纂された時刻が古い順（未編纂は最優先）→ 記憶数降順。
        """
        buckets: dict[str, list[Memory]] = {}
        for m in memories:
            if m.lifecycle_status != "active":
                continue
            if getattr(m, "source_type", "") == "consolidated":
                continue
            # #147: 日記の「伝えたいこと」は編纂で物理削除せず、TTL で失効させる。
            if "journal:carry" in m.tags:
                continue
            buckets.setdefault(_topic_of(m), []).append(m)

        last_compiled = self._last_compiled(store)
        # 既にページのある topic は新着 1 件でも巡回対象にする。編纂で源を物理削除すると
        # active が減り、min_topic_memories の下限でその topic が永久に選ばれなくなるため。
        min_memories = self._settings.wiki.min_topic_memories
        topics = [
            (slug, mems)
            for slug, mems in buckets.items()
            if len(mems) >= (1 if slug in last_compiled else min_memories)
        ]
        # 並び順: 最後に編纂された時刻が古い順（未編纂は "" で最優先）
        # → 同順位は記憶数降順。これで小クラスタにも巡回が回る。
        topics.sort(key=lambda item: (last_compiled.get(item[0], ""), -len(item[1])))
        selected = topics[: self._cfg.topics_per_cycle]
        return [(slug, self._most_recent(mems)) for slug, mems in selected]

    def _last_compiled(self, store: WikiStore) -> dict[str, str]:
        """topic → 最後に編纂された時刻（ページ updated の最大値）。"""
        latest: dict[str, str] = {}
        for page in store.list_pages():
            if page.slug.startswith(_JOURNAL_SLUG_PREFIX) or not page.sources or not page.updated:
                continue
            topic = _topic_of_page(page)
            if page.updated > latest.get(topic, ""):
                latest[topic] = page.updated
        return latest

    def _most_recent(self, memories: list[Memory]) -> list[Memory]:
        return _by_recency(memories)[: self._cfg.max_memories_per_topic]

    # ------------------------------------------------------------------
    # 編纂
    # ------------------------------------------------------------------

    def _compile_persona(self, ctx, persona: str) -> None:
        """persona 単位で直列化して編纂する。先に走っている人が居たら何もしない。"""
        lock = _compile_lock(persona)
        if not lock.acquire(blocking=False):
            logger.info("WikiWorker: compile already running persona=%s — skipped", persona)
            return
        try:
            self._compile_persona_unlocked(ctx, persona)
        finally:
            lock.release()

    def _load_chat_config(self, ctx, persona: str) -> None:
        """wiki 専用の鍵が無ければ、このペルソナのチャット設定（チャットタブの値）を使う。

        チャットタブの保存は config.json に書くので、ctx.config（起動時の写し）より
        config.json を優先する（保存して再起動しなくても次のサイクルから反映される）。
        """
        self._chat_config = getattr(ctx, "config", None)
        try:
            from nous.domain.config.chat_config import ChatConfigFileRepository

            self._chat_config = ChatConfigFileRepository(str(self._settings.data_root)).get(persona)
        except Exception:
            logger.debug("WikiWorker: chat config load failed for %s", persona, exc_info=True)

    def _compile_persona_unlocked(self, ctx, persona: str) -> None:
        from nous.domain.shared.time_utils import get_now
        from nous.infrastructure.wiki.store import WikiStore

        now = get_now(self._cfg.run_at_tz)
        store = WikiStore(self._settings.data_root, persona)
        self._load_chat_config(ctx, persona)
        # Zero Inbox: Wiki/日記が吸収済みの記憶を先に物理削除する（旧 archived の溜まり場を消す）。
        purged, purged_keys = self._purge_obsolete(ctx, persona)
        if purged:
            self._record_event(
                ctx,
                persona,
                f"purged {purged} obsolete memories",
                {"purged": purged, "keys": purged_keys[:_EVENT_KEY_SAMPLE]},
            )
        self._dedupe_open_questions(ctx, persona)
        all_result = ctx.memory_repo.find_all()
        memories: list[Memory] = list(all_result.value) if isinstance(all_result, Success) else []
        deleted_seen: set[str] = set()
        journal_sources = self._compile_journal(ctx, persona, store, now)
        questions: list[dict] = []
        # 未実行の予定（agent:task）は topic の源にしない。topic の sources 経由で
        # `_delete_sources` に消されると、発火前に予定が消えるため。
        topics = self._select_topics([m for m in memories if not _is_pending_task(m)], now, store, persona)
        if not topics:
            # 「起動して何もしなかった」と「壊れて何もできなかった」を後から区別する（#45）。
            # buckets も出す: memories があってもクラスタが小さければ topic 0 件になる。
            excluded = sum(
                1 for m in memories if m.lifecycle_status != "active" or getattr(m, "source_type", "") == "consolidated"
            )
            self._record_event(
                ctx,
                persona,
                f"skipped: no topic (memories={len(memories)}, excluded={excluded}, buckets=0)",
                {"memories": len(memories), "excluded": excluded, "buckets": 0},
            )
        for topic, selected in topics:
            try:
                questions.extend(self._compile_topic(ctx, persona, store, topic, selected, now, deleted_seen) or [])
            except Exception:
                logger.exception("WikiWorker: topic=%s failed", topic)
                self._record_event(ctx, persona, f"error: topic {topic} failed", None)
        # 自走調査（#40）: 編纂で出た問いを登録 MCP ツールで確かめ、本文に根拠を足す。
        self._resolve_questions(ctx, persona, store, questions)
        # 索引維持（§4.6-6）: 外部リンクの dangling をプレーンテキストに落とす。
        repaired = self._repair_links(store)
        if repaired:
            logger.info("WikiWorker: persona=%s repaired %d pages with dangling links", persona, repaired)
        try:
            rel = self._extract_relations(ctx, persona, store, now)
            if rel.get("pages", 0) > 0 or rel.get("errors", 0) > 0 or rel.get("aborted"):
                detail = {
                    "pages": rel["pages"],
                    "facts": rel["facts"],
                    "failed": rel["failed"],
                    "errors": rel["errors"],
                    "aborted": rel["aborted"],
                    "remaining": rel["remaining"],
                    **(self._last_llm or {}),
                }
                self._record_event(
                    ctx,
                    persona,
                    f"relations extracted: {rel['pages']} pages, {rel['facts']} facts",
                    detail,
                    event_type="wiki.relations",
                )
                logger.info(
                    "WikiWorker: persona=%s relations extracted pages=%d facts=%d failed=%d errors=%d aborted=%s remaining=%d",
                    persona,
                    rel["pages"],
                    rel["facts"],
                    rel["failed"],
                    rel["errors"],
                    rel["aborted"],
                    rel["remaining"],
                )
        except Exception:
            logger.exception("WikiWorker: relation extraction failed for persona=%s", persona)
            self._record_event(ctx, persona, "error: relation extraction failed", None, event_type="wiki.relations")
        # 日記が取り込んだ源記憶も物理削除する（ページが正本）。
        self._delete_sources(ctx, persona, journal_sources, deleted_seen)

    # ------------------------------------------------------------------
    # 日記（前日 JST の記憶 → 1 ページ）
    # ------------------------------------------------------------------

    def _compile_topic(
        self,
        ctx,
        persona: str,
        store: WikiStore,
        topic: str,
        memories: list[Memory],
        now: datetime,
        seen: set[str],
    ) -> list[dict]:
        """1 topic 分を編纂する。戻り値は調査に回す問い（``topic`` を埋めたもの）。"""
        pages = store.list_pages()
        memories = self._topic_memories(memories)
        candidate_keys = [m.key for m in memories]  # 監査イベントの入力根拠
        payload, error, attempt = self._ask_and_parse(topic, memories, pages, now)
        if payload is None:
            self._record_event(
                ctx,
                persona,
                f"error: {error}",
                {
                    "topic": topic,
                    "attempt": attempt,
                    "input_count": len(memories),
                    "input_keys": candidate_keys[:_EVENT_KEY_SAMPLE],
                    **(self._last_llm or {}),
                },
            )
            return []
        page_dicts = payload["pages"]
        if not page_dicts:
            # 成功扱いで無言で抜けると「動いているのに更新されない」がログに残らない。
            self._record_event(
                ctx,
                persona,
                f"skipped: no pages returned for {topic}",
                {"topic": topic, "input_count": len(memories), "input_keys": candidate_keys[:_EVENT_KEY_SAMPLE]},
                event_type="wiki.compiled",
            )
        elif attempt:
            # 再試行で救ったことを残す（「効いたのかモデルを替えるべきか」を後から判定する）。
            self._record_event(
                ctx,
                persona,
                f"recovered: {topic} on attempt {attempt + 1}",
                {
                    "topic": topic,
                    "attempt": attempt,
                    "input_count": len(memories),
                    "input_keys": candidate_keys[:_EVENT_KEY_SAMPLE],
                    **(self._last_llm or {}),
                },
                event_type="wiki.compiled",
            )

        candidates = {m.key: m for m in memories}
        existing_slugs = {p.slug for p in pages}
        compiled = 0
        written_slugs: set[str] = set()
        deleted_slugs: set[str] = set()
        for page in page_dicts:
            try:
                if self._apply_page(ctx, persona, store, topic, page, candidates, existing_slugs, seen):
                    compiled += 1
                    written_slugs.add(str(page.get("slug")))
                    deleted_slugs.update(str(d) for d in page.get("delete", []) or [] if isinstance(d, str))
            except Exception as e:
                logger.warning("WikiWorker: page apply failed (%s): %s", page.get("slug"), e)
                self._record_event(
                    ctx,
                    persona,
                    f"error: page {page.get('slug')} failed: {e}",
                    {"topic": topic, "slug": page.get("slug")},
                )

        # 幻覚 slug ガードは「実際に書けた slug ∪ 既存から今サイクルで消したものを除いたもの」。
        # 目次と日記は矛盾の当事者にならないので外す。
        known = (existing_slugs - deleted_slugs) | written_slugs
        known_slugs = {s for s in known if s and s != INDEX_SLUG and not s.startswith(_JOURNAL_SLUG_PREFIX)}

        if self._cfg.conflict_check_enabled:
            self._apply_conflicts(
                ctx,
                persona,
                payload["conflicts"],
                payload["questions"],
                store=store,
                topic=topic,
                known_slugs=known_slugs,
            )

        logger.info("WikiWorker: persona=%s topic=%s compiled %d pages", persona, topic, compiled)
        return [
            {**item, "topic": str(item.get("topic") or topic)}
            for item in payload["questions"]
            if str(item.get("query") or "").strip()
        ]

    def _topic_memories(self, memories: list[Memory]) -> list[Memory]:
        return _by_recency(memories)[: self._cfg.max_memories_per_topic]

    # ------------------------------------------------------------------
    # session_events 監査
    # ------------------------------------------------------------------

    def _record_event(
        self, ctx, persona: str, summary: str, detail: dict | None, *, event_type: str = "wiki.compiled"
    ) -> None:
        if summary.startswith("error:"):
            self._cycle_errors += 1
        try:
            from nous.domain.memory.session_event import SessionEvent
            from nous.domain.shared.time_utils import get_now
            from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

            SessionEventRepository(ctx.connection).insert(
                SessionEvent(
                    session_id="wiki_worker",
                    persona=persona,
                    event_type=event_type,
                    timestamp=get_now(),
                    summary=summary[:200],
                    detail=json.dumps(detail, ensure_ascii=False) if detail else None,
                    metadata=None,
                )
            )
        except Exception:
            logger.exception("WikiWorker: failed to record event")
