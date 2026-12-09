"""WikiWorker tests — ドリーミング（wiki 編纂）の topic 選択・ページ適用・監査記録。

計画書 ``docs/archive/superpowers/plans/2026-11-07-wiki-dreaming.md`` §4.2:
- SELECT: active のみ、project:* タグでクラスタ化、無タグは persona、min_topic_memories 未満は除外
- 適用: slug は topic 配下のみ、sources は候補 key 以外を捨て、空なら拒否、body 上限で拒否
- LLM 失敗・不正 JSON → 例外が外に漏れずファイル無変化、session_events に error 行
- ページ適用毎に session_events へ 1 行（type=wiki.compiled, detail に page_hash）

Qdrant 索引は worker.vector_enabled=False で無効化（LLM 同様、外部依存を分離）。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from nous.application.chat.tools.schedule import AGENT_TASK_TAG, done_tags, due_agent_tasks
from nous.application.wiki.journal import _TODO_TAG
from nous.application.workers.wiki_worker import WikiWorker
from nous.domain.memory.entities import Memory
from nous.domain.memory.service import MemoryService
from nous.domain.shared.result import Failure, Success
from nous.domain.shared.time_utils import get_now
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository
from nous.infrastructure.wiki.store import WikiStore


def _unwrap[T, E](result: Success[T] | Failure[E]) -> T:
    """pyright strict は is_ok 判別子も Failure への .value も narrow しないため isinstance で保証する（#113/#116 と同一理由）。"""
    assert isinstance(result, Success), getattr(result, "error", "unwrap failed")
    return result.value


def _mem(key: str, *, tags: list[str] | None = None, lifecycle: str = "active", content: str | None = None) -> Memory:
    now = get_now()
    return Memory(
        key=key,
        content=content or f"{key} のテスト記憶内容。wiki 編纂の対象となる本文。",
        created_at=now,
        updated_at=now,
        importance=0.6,
        kind="semantic",
        source_type="user_stated",
        lifecycle_status=lifecycle,
        tags=tags or [],
    )


def _settings(tmp_path) -> MagicMock:
    """本物の WikiConfig を持つ settings stub（data_root は tmp_path、LLM/Qdrant は未使用）。"""
    from nous.config.settings import WikiConfig

    s = MagicMock()
    s.wiki = WikiConfig(enabled=True)
    s.data_root = str(tmp_path)
    return s


def _setup(
    tmp_path,
    memories: list[Memory],
    *,
    llm: str | None,
    raise_exc: Exception | None = None,
    cfg_update: dict | None = None,
):
    """DB + worker を用意し、_compile_persona を 1 回実行する。"""
    conn = SQLiteConnection(data_dir=str(tmp_path), persona="test_ww")
    conn.initialize_schema()
    repo = SQLiteMemoryRepository(conn)
    for m in memories:
        repo.save(m)
    ctx = SimpleNamespace(memory_repo=repo, connection=conn)
    worker = WikiWorker(_settings(tmp_path))
    # topic 編纂のテストは日記を止める。日記の窓は当日 [00:00, 実行時刻) なので、
    # 有効なままだと当日の材料が日記に食われて結果が変わる。
    # 日記は TestJournal 側（_journal_setup）が固定時刻で見る。
    worker._cfg = worker._cfg.model_copy(update={"journal_enabled": False, **(cfg_update or {})})
    worker.vector_enabled = False
    worker._ask_llm_for_test = llm
    worker._ask_llm_raise = raise_exc
    worker._compile_persona(ctx, "test_ww")
    return conn, worker


def _pages_json(*pages: dict) -> str:
    return json.dumps({"pages": list(pages)}, ensure_ascii=False)


def _store(tmp_path) -> WikiStore:
    return WikiStore(tmp_path, "test_ww")


def _event_rows(conn) -> list[tuple[str, str, dict]]:
    """(event_type, summary, detail) を古い順に返す。detail は JSON を dict 化したもの。"""
    rows = conn.get_memory_db().execute("SELECT event_type, summary, detail FROM session_events ORDER BY id").fetchall()
    return [(r["event_type"], r["summary"], json.loads(r["detail"]) if r["detail"] else {}) for r in rows]


# ---------------------------------------------------------------------------
# SELECT
# ---------------------------------------------------------------------------


class TestSelectTopics:
    def test_groups_by_project_tag_and_persona(self, tmp_path) -> None:
        """project:* タグでクラスタ化、無タグは persona クラスタ。"""
        memories = [
            _mem("a1", tags=["project:nous", "x"]),
            _mem("a2", tags=["project:nous"]),
            _mem("a3", tags=["project:nous"]),
            _mem("b1"),
            _mem("b2"),
            _mem("b3"),
        ]
        conn, worker = _setup(tmp_path, memories, llm=None)
        try:
            topics = dict(worker._select_topics(memories, get_now(), _store(tmp_path), "test_ww"))
            assert set(topics) == {"project-nous", "persona"}
            assert {m.key for m in topics["project-nous"]} == {"a1", "a2", "a3"}
            assert {m.key for m in topics["persona"]} == {"b1", "b2", "b3"}
        finally:
            conn.close()

    def test_excludes_small_and_non_active_topics(self, tmp_path) -> None:
        """min_topic_memories 未満の topic と非 active 記憶は対象外。"""
        memories = [_mem(f"a{i}", tags=["project:nous"]) for i in range(2)]
        memories += [_mem("arch", tags=["project:dotfiles"], lifecycle="archived") for _ in range(3)]
        conn, worker = _setup(tmp_path, memories, llm=None)
        try:
            assert worker._select_topics(memories, get_now(), _store(tmp_path), "test_ww") == []
        finally:
            conn.close()

    def test_caps_topics_per_cycle(self, tmp_path) -> None:
        """topics_per_cycle を超えるクラスタは件数上位のみ。"""
        memories = []
        for proj, n in (("p1", 5), ("p2", 4), ("p3", 3)):
            memories += [_mem(f"{proj}-{i}", tags=[f"project:{proj}"]) for i in range(n)]
        conn, worker = _setup(tmp_path, memories, llm=None)
        worker._cfg = worker._cfg.model_copy(update={"topics_per_cycle": 2})
        try:
            slugs = [s for s, _ in worker._select_topics(memories, get_now(), _store(tmp_path), "test_ww")]
            assert slugs == ["project-p1", "project-p2"]
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# 適用
# ---------------------------------------------------------------------------


class TestApplyPages:
    def test_writes_page_and_records_event(self, tmp_path) -> None:
        """正常なページはファイルに書かれ、監査行が 1 行入る。"""
        memories = [_mem(f"a{i}", tags=["project:nous"]) for i in range(3)]
        page = {
            "slug": "project-nous-memory",
            "title": "NOUS の記憶設計",
            "body": "## 概要\n\n記憶は SQLite が正。[[project-nous-index]]",
            "sources": ["a0", "a1"],
        }
        conn, _ = _setup(tmp_path, memories, llm=_pages_json(page))
        try:
            stored = _store(tmp_path).read_page("project-nous-memory")
            assert isinstance(stored, Success)
            assert stored.value.title == "NOUS の記憶設計"
            assert stored.value.sources == ("a0", "a1")
            events = _event_rows(conn)
            assert events and events[0][0] == "wiki.compiled"
            assert "created project-nous-memory" in events[0][1]
            # 入力根拠が監査から読める（どの記憶を材料に何を書いたか）
            detail = events[0][2]
            assert detail["reason"] == "created"
            assert detail["input_keys"] == ["a2", "a1", "a0"]  # 新しい順
            assert detail["source_count"] == 2
            assert detail["input_truncated"] is False
            assert detail["previous_hash"] is None
        finally:
            conn.close()

    def test_rejects_foreign_slug_and_invalid_sources(self, tmp_path) -> None:
        """クラスタ外 slug と、候補外 key しか無い sources は拒否される。"""
        memories = [_mem(f"a{i}", tags=["project:nous"]) for i in range(3)]
        pages = _pages_json(
            {"slug": "other-page", "title": "x", "body": "y", "sources": ["a0"]},
            {"slug": "project-nous-ok", "title": "x", "body": "y", "sources": ["not-a-key"]},
        )
        conn, _ = _setup(tmp_path, memories, llm=pages)
        try:
            store = _store(tmp_path)
            assert not store.read_page("other-page").is_ok
            assert not store.read_page("project-nous-ok").is_ok
            summaries = [s for t, s, _d in _event_rows(conn) if t == "wiki.compiled"]
            assert all(s.startswith("error:") for s in summaries)
        finally:
            conn.close()

    def test_rejects_oversized_body(self, tmp_path) -> None:
        """body が max_page_bytes を超えるページは書かれない。"""
        memories = [_mem(f"a{i}", tags=["project:nous"]) for i in range(3)]
        page = {"slug": "project-nous-big", "title": "x", "body": "あ" * 5000, "sources": ["a0"]}
        conn, worker = _setup(tmp_path, memories, llm=_pages_json(page))
        try:
            worker._cfg = worker._cfg.model_copy(update={"max_page_bytes": 100})
            # 2 周目で上限を効かせる（初回は既定 8192 で書かれてしまうため）
            conn2 = conn
            worker._compile_persona(
                SimpleNamespace(memory_repo=SimpleNamespace(find_all=lambda: _ok(memories)), connection=conn2),
                "test_ww",
            )
            assert not _store(tmp_path).read_page("project-nous-big").is_ok
        finally:
            conn.close()

    def test_update_replaces_and_deletes_old_page(self, tmp_path) -> None:
        """既存ページの改訂と、統合による旧ページ削除が反映される。"""
        memories = [_mem(f"a{i}", tags=["project:nous"]) for i in range(3)]
        store = _store(tmp_path)
        store.write_page("project-nous-old", "旧ページ", "旧本文", sources=("a0",))
        page = {
            "slug": "project-nous-new",
            "title": "統合ページ",
            "body": "統合した本文",
            "sources": ["a0", "a1", "a2"],
            "delete": ["project-nous-old"],
        }
        conn, _ = _setup(tmp_path, memories, llm=_pages_json(page))
        try:
            assert store.read_page("project-nous-new").is_ok
            assert not store.read_page("project-nous-old").is_ok
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# 失敗時 fail-safe
# ---------------------------------------------------------------------------


class TestFailSafe:
    def test_llm_exception_leaves_files_and_records_error(self, tmp_path) -> None:
        """LLM 例外では例外が外に漏れず、ファイル無変化 + error 行。"""
        memories = [_mem(f"a{i}", tags=["project:nous"]) for i in range(3)]
        conn, _ = _setup(tmp_path, memories, llm=None, raise_exc=RuntimeError("boom"))
        try:
            assert _store(tmp_path).list_pages() == []
            summaries = [s for t, s, _d in _event_rows(conn) if t == "wiki.compiled"]
            assert any(s.startswith("error:") for s in summaries)
        finally:
            conn.close()

    def test_invalid_json_records_error(self, tmp_path) -> None:
        """JSON でない応答は error 行のみ（ファイル無変化）。"""
        memories = [_mem(f"a{i}", tags=["project:nous"]) for i in range(3)]
        conn, _ = _setup(tmp_path, memories, llm="これは JSON ではない")
        try:
            assert _store(tmp_path).list_pages() == []
            summaries = [s for t, s, _d in _event_rows(conn) if t == "wiki.compiled"]
            assert any("invalid llm response" in s for s in summaries)
        finally:
            conn.close()

    def test_disabled_does_nothing(self, tmp_path) -> None:
        """enabled=False では例外も書込みも起きない。"""
        s = MagicMock()
        from nous.config.settings import WikiConfig

        s.wiki = WikiConfig(enabled=False)
        s.data_root = str(tmp_path)
        WikiWorker(s).run_cycle()  # no contexts → 影響なし、例外なし


def _ok(value):
    from nous.domain.shared.result import Success

    return Success(value)


class TestIndexMaintenance:
    """§4.6-6: 索引維持 — dangling link の修復と stale topic の優先。"""

    def test_repairs_dangling_links(self, tmp_path) -> None:
        """存在しないページへの [[link]] はプレーンテキストへ落ちる。"""
        store = _store(tmp_path)
        store.write_page("project-nous-a", "A", "[[project-nous-ghost]] と [[project-nous-b]] を見よ。", project="nous")
        store.write_page("project-nous-b", "B", "本文 B。", project="nous")

        worker = WikiWorker(_settings(tmp_path))
        repaired = worker._repair_links(store)

        assert repaired == 1
        read = store.read_page("project-nous-a")
        assert isinstance(read, Success)
        body = read.value.body
        assert "[[project-nous-ghost]]" not in body
        assert "project-nous-ghost" in body
        # 実在リンクは残る
        assert "[[project-nous-b]]" in body


class TestPagesAreUniform:
    """編集保護は廃止。旧 ``manual: true`` のページも編纂の通常対象になる。"""

    def _write_legacy_manual(self, tmp_path, slug: str, body: str, project: str = "nous") -> None:
        """手書き判定があった時代のファイルを再現する（旧 frontmatter 付き）。"""
        store = _store(tmp_path)
        path = store.wiki_dir() / f"{slug}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"---\ntitle: ユーザーが書いた題名\nproject: {project}\nsources: a0\nmanual: true\n---\n\n{body}\n",
            encoding="utf-8",
        )
        store.rebuild_index()

    def test_legacy_manual_page_is_overwritten(self, tmp_path) -> None:
        """誤字修正のために手で書いたページも、編纂は普通に上書きする。"""
        memories = [_mem(f"a{i}", tags=["project:nous"]) for i in range(3)]
        self._write_legacy_manual(tmp_path, "project-nous-memory", "手で書いた本文")
        page = {
            "slug": "project-nous-memory",
            "title": "LLM が書き直した題名",
            "body": "LLM の本文",
            "sources": ["a0", "a1"],
        }
        conn, _ = _setup(tmp_path, memories, llm=_pages_json(page))
        try:
            stored = _store(tmp_path).read_page("project-nous-memory")
            assert isinstance(stored, Success)
            assert stored.value.title == "LLM が書き直した題名"
            assert stored.value.body == "LLM の本文"
            summaries = [s for t, s, _d in _event_rows(conn)]
            assert not any("manual" in s for s in summaries), summaries
        finally:
            conn.close()

    def test_legacy_manual_page_is_deleted_by_consolidation(self, tmp_path) -> None:
        """統合の delete 指示は手書きだったページにも普通に効く。"""
        memories = [_mem(f"a{i}", tags=["project:nous"]) for i in range(3)]
        self._write_legacy_manual(tmp_path, "project-nous-notes", "消えてしまう本文")
        page = {
            "slug": "project-nous-overview",
            "title": "Nous 概要",
            "body": "統合後の本文",
            "sources": ["a0", "a1"],
            "delete": ["project-nous-notes"],
        }
        conn, _ = _setup(tmp_path, memories, llm=_pages_json(page))
        try:
            gone = _store(tmp_path).read_page("project-nous-notes")
            assert not gone.is_ok, "manual ページが編集保護で残ってしまった"
            summaries = [s for t, s, _d in _event_rows(conn)]
            assert not any("manual" in s for s in summaries), summaries
        finally:
            conn.close()


class TestSourceDeletion:
    """編纂済みの源記憶は物理削除する（Wiki が正本）。"""

    def test_compile_deletes_sources(self, tmp_path) -> None:
        """編纂に使われた source は消え、監査行に件数が入る。"""
        memories = [_mem(f"a{i}", tags=["project:nous"]) for i in range(3)]
        page = {
            "slug": "project-nous-memory",
            "title": "NOUS の記憶設計",
            "body": "本文",
            "sources": ["a0", "a1"],
        }
        conn, _ = _setup(tmp_path, memories, llm=_pages_json(page))
        try:
            repo = SQLiteMemoryRepository(conn)
            assert _unwrap(repo.find_by_key("a0")) is None
            assert _unwrap(repo.find_by_key("a1")) is None
            assert _unwrap(repo.find_by_key("a2")) is not None, "編纂に使っていない記憶まで消してはいけない"
            detail = (
                conn.get_memory_db()
                .execute("SELECT detail FROM session_events WHERE event_type='wiki.compiled' ORDER BY id DESC LIMIT 1")
                .fetchone()["detail"]
            )
            assert json.loads(detail)["deleted"] == 2
        finally:
            conn.close()


class TestTopicRotation:
    def test_never_compiled_topic_wins_over_big_cluster(self, tmp_path) -> None:
        """未編纂 topic は巨大クラスタより優先される（巡回ローテーション）。"""
        memories = [_mem(f"big{i}", tags=["project:big"]) for i in range(10)]
        memories += [_mem(f"small{i}", tags=["project:small"]) for i in range(3)]
        store = _store(tmp_path)
        # big は編纂済み、small は未編纂
        store.write_page("project-big-page", "Big", "本文", project="big", sources=("big0",))
        worker = WikiWorker(_settings(tmp_path))
        worker._cfg = worker._cfg.model_copy(update={"topics_per_cycle": 1})
        slugs = [s for s, _ in worker._select_topics(memories, get_now(), store, "test_ww")]
        assert slugs == ["project-small"]

    def test_oldest_compiled_goes_before_newer(self, tmp_path) -> None:
        """同条件なら最後に編纂されたのが古い topic から回る（frontmatter updated で順序を作る）。"""
        import re

        memories = [_mem(f"a{i}", tags=["project:a"]) for i in range(3)]
        memories += [_mem(f"b{i}", tags=["project:b"]) for i in range(3)]
        store = _store(tmp_path)
        store.write_page("project-a-page", "A", "本文", project="a", sources=("a0",))
        store.write_page("project-b-page", "B", "本文", project="b", sources=("b0",))
        # write_page は毎回 now を刻むので、frontmatter の updated を直接書き換えて順序を固定する
        for slug, stamp in (
            ("project-a-page", "2026-01-01T00:00:00+00:00"),
            ("project-b-page", "2026-01-02T00:00:00+00:00"),
        ):
            path = store.root / f"{slug}.md"
            path.write_text(
                re.sub(r"^updated:.*$", f"updated: {stamp}", path.read_text(encoding="utf-8"), count=1, flags=re.M),
                encoding="utf-8",
            )
        worker = WikiWorker(_settings(tmp_path))
        worker._cfg = worker._cfg.model_copy(update={"topics_per_cycle": 1})
        slugs = [s for s, _ in worker._select_topics(memories, get_now(), store, "test_ww")]
        assert slugs == ["project-a"]


class TestSchedule:
    def test_default_tz_is_asia_tokyo(self) -> None:
        """既定が UTC に戻ったら落ちる（23:00 JST の意味を守る番人）。"""
        from nous.config.settings import WikiConfig

        assert WikiConfig().run_at_tz == "Asia/Tokyo"
        assert WikiConfig().run_at_hour == 23

    def test_unknown_tz_is_rejected_at_config_load(self) -> None:
        """未知の TZ 名は起動時に落ちる（無言の永久停止を防ぐ）。"""
        import pytest
        from pydantic import ValidationError

        from nous.config.settings import WikiConfig

        with pytest.raises(ValidationError):
            WikiConfig(run_at_tz="Mars/Olympus")

    def test_next_delay_targets_configured_hour(self, tmp_path) -> None:
        """run_at_hour 指定時は 0 < delay <= 24h（次の定刻まで）。"""
        worker = WikiWorker(_settings(tmp_path))
        worker._cfg = worker._cfg.model_copy(update={"run_at_hour": 3})
        delay = worker._next_delay()
        assert 0 < delay <= 86400

    def test_next_delay_uses_run_at_tz_not_container_tz(self, tmp_path, monkeypatch) -> None:
        """定刻は run_at_tz で解釈する（コンテナ TZ=UTC でも 03:00 JST が基準）。"""
        from datetime import datetime
        from zoneinfo import ZoneInfo

        import nous.domain.shared.time_utils as time_utils

        frozen = datetime(2026, 11, 9, 1, 0, tzinfo=ZoneInfo("Asia/Tokyo"))
        seen_tz: list[str | None] = []

        def _fake_get_now(tz: str | None = None) -> datetime:
            seen_tz.append(tz)
            return frozen.astimezone(ZoneInfo(tz or "Asia/Tokyo"))

        monkeypatch.setattr(time_utils, "get_now", _fake_get_now)
        worker = WikiWorker(_settings(tmp_path))
        worker._cfg = worker._cfg.model_copy(update={"run_at_hour": 3, "run_at_tz": "Asia/Tokyo"})
        assert worker._next_delay() == 2 * 3600  # 01:00 JST → 03:00 JST
        assert seen_tz == ["Asia/Tokyo"]

    def test_next_delay_wraps_to_next_day(self, tmp_path, monkeypatch) -> None:
        """定刻を過ぎていれば翌日（+86400）へ回る。"""
        from datetime import datetime
        from zoneinfo import ZoneInfo

        import nous.domain.shared.time_utils as time_utils

        frozen = datetime(2026, 11, 9, 4, 0, tzinfo=ZoneInfo("Asia/Tokyo"))
        monkeypatch.setattr(time_utils, "get_now", lambda tz=None: frozen)
        worker = WikiWorker(_settings(tmp_path))
        worker._cfg = worker._cfg.model_copy(update={"run_at_hour": 3, "run_at_tz": "Asia/Tokyo"})
        assert worker._next_delay() == 23 * 3600

    def test_unknown_tz_falls_back_without_raising(self, tmp_path) -> None:
        """設定検証をすり抜けた不正 TZ でも落ちず、UTC フォールバックで待ち時間を返す。"""
        worker = WikiWorker(_settings(tmp_path))
        worker._cfg = worker._cfg.model_copy(update={"run_at_hour": 3, "run_at_tz": "Mars/Olympus"})
        assert 0 < worker._next_delay() <= 86400

    def test_negative_hour_falls_back_to_interval(self, tmp_path) -> None:
        """run_at_hour<0 は旧来の interval 方式。"""
        worker = WikiWorker(_settings(tmp_path))
        worker._cfg = worker._cfg.model_copy(update={"run_at_hour": -1, "interval_seconds": 3600})
        assert worker._next_delay() == 3600


class TestCycleScopedDeletion:
    """同じ source を 2 ページが引用しても、削除の計上は cycle 内で 1 回。"""

    def test_duplicate_source_counted_once(self, tmp_path) -> None:
        memories = [_mem(f"a{i}", tags=["project:nous"]) for i in range(3)]
        pages = _pages_json(
            {"slug": "project-nous-one", "title": "1", "body": "本文 1", "sources": ["a0"]},
            {"slug": "project-nous-two", "title": "2", "body": "本文 2", "sources": ["a0"]},
        )
        conn, _ = _setup(tmp_path, memories, llm=pages)
        try:
            details = [
                json.loads(r["detail"])
                for r in conn.get_memory_db()
                .execute("SELECT detail FROM session_events WHERE event_type='wiki.compiled' ORDER BY id")
                .fetchall()
            ]
            assert sum(d.get("deleted", 0) for d in details) == 1
        finally:
            conn.close()


class TestRepairLinks:
    def test_repair_links_rewrites_page(self, tmp_path) -> None:
        """dangling link はプレーンテキスト化され、他の frontmatter は保たれる。"""
        store = _store(tmp_path)
        store.write_page(
            "project-nous-notes",
            "ノート",
            "[[project-nous-ghost]] を見よ。",
            project="nous",
            sources=("a0",),
        )
        worker = WikiWorker(_settings(tmp_path))
        assert worker._repair_links(store) == 1
        read = store.read_page("project-nous-notes")
        assert isinstance(read, Success)
        assert read.value.project == "nous"
        assert read.value.sources == ("a0",)
        assert "[[project-nous-ghost]]" not in read.value.body


class TestTopicSelectionAfterArchive:
    def test_topic_with_page_survives_archive_below_min_memories(self, tmp_path) -> None:
        """源を archive して active が 1 件になっても、ページのある topic は巡回対象に残る。"""
        memories = [_mem("a0", tags=["project:nous"]), _mem("a1", tags=["project:nous"])]
        store = _store(tmp_path)
        store.write_page("project-nous-page", "既存", "本文", project="nous", sources=("a0", "a1"))
        # 1 件だけ active に戻す（archive 相当）
        memories[1] = _mem("a1", tags=["project:nous"], lifecycle="archived")

        worker = WikiWorker(_settings(tmp_path))
        slugs = [s for s, _ in worker._select_topics(memories, get_now(), store, "test_ww")]
        assert "project-nous" in slugs
        # ページの無い topic は従来どおり下限で弾く
        lonely = [_mem("b0", tags=["project:lonely"])]
        assert worker._select_topics(lonely, get_now(), store, "test_ww") == []


class TestLlmRetry:
    """空応答・切れ JSON は 1 回だけ予算を倍にして再試行する（2026-11-09 の本番障害）。"""

    _PAGE = {
        "slug": "project-nous-memory",
        "title": "NOUS の記憶設計",
        "body": "## 概要 記憶は SQLite が正。",
        "sources": ["a0", "a1"],
    }

    @staticmethod
    def _run(tmp_path, responses: list[str | None]):
        """_ask_llm を差し替えて _compile_persona を 1 回実行する。"""
        conn = SQLiteConnection(data_dir=str(tmp_path), persona="test_ww")
        conn.initialize_schema()
        repo = SQLiteMemoryRepository(conn)
        for i in range(3):
            repo.save(_mem(f"a{i}", tags=["project:nous"]))
        worker = WikiWorker(_settings(tmp_path))
        worker._cfg = worker._cfg.model_copy(update={"journal_enabled": False})
        worker.vector_enabled = False
        seen: list[int] = []

        def _fake_ask_llm(*_args, **kwargs):
            boost = kwargs.get("boost", 0)
            seen.append(boost)
            resp = responses[len(seen) - 1]
            # 本番の _ask_llm と同じ計器を埋める（監査 detail の検証用）。
            worker._last_llm = {
                "max_tokens": 16000 * (2**boost),
                "text_len": len(resp or ""),
                "stream_error": resp is None,
            }
            return resp

        worker._ask_llm = _fake_ask_llm  # type: ignore[method-assign]
        worker._compile_persona(SimpleNamespace(memory_repo=repo, connection=conn), "test_ww")
        return conn, worker, seen

    def test_empty_response_retries_and_succeeds(self, tmp_path) -> None:
        conn, _w, seen = self._run(tmp_path, ["", _pages_json(self._PAGE)])
        try:
            assert seen == [0, 1]  # 2 回目は予算 2 倍（boost=1）
            assert _store(tmp_path).read_page("project-nous-memory").is_ok
            assert not [s for _t, s, _d in _event_rows(conn) if s.startswith("error:")]
            # 再試行で救ったことが監査に残る（無言の回復を作らない）
            recovered = [(s, d) for _t, s, d in _event_rows(conn) if s.startswith("recovered:")]
            assert len(recovered) == 1
            assert recovered[0][0] == "recovered: project-nous on attempt 2"
            assert recovered[0][1]["max_tokens"] == 32000
        finally:
            conn.close()

    def test_truncated_json_retries_and_succeeds(self, tmp_path) -> None:
        """本番と同じ「文字列の途中で切れた JSON」で再試行する。"""
        # 本文文字列の中に閉じ括弧を入れ、rfind("}") が文字列内を指す形にする
        # （本番の `Unterminated string starting at ... char 4153` と同じ経路）。
        truncated = (
            '{"pages": [{"slug": "project-nous-memory", "title": "NOUS の記憶設計", '
            '"body": "閉じ括弧 } を含む本文の途中'
        )
        conn, _w, seen = self._run(tmp_path, [truncated, _pages_json(self._PAGE)])
        try:
            assert seen == [0, 1]
            assert _store(tmp_path).read_page("project-nous-memory").is_ok
            assert not [s for _t, s, _d in _event_rows(conn) if s.startswith("error:")]
        finally:
            conn.close()

    def test_two_failures_record_single_error_event(self, tmp_path) -> None:
        conn, _w, seen = self._run(tmp_path, [None, None])
        try:
            assert seen == [0, 1]
            errors = [(s, d) for _t, s, d in _event_rows(conn) if s.startswith("error:")]
            assert len(errors) == 1
            msg, detail = errors[0]
            assert "llm stream error" in msg  # None は stream エラーとして区別
            # 監査 detail に「どの attempt で、いくつの予算で、何文字返ったか」が残る
            assert detail["attempt"] == 1
            assert detail["max_tokens"] == 32000
            assert detail["stream_error"] is True
            assert _store(tmp_path).list_pages() == []
        finally:
            conn.close()

    def test_stream_error_and_empty_text_are_distinguished(self, tmp_path) -> None:
        """collect_text の None（stream エラー）と ""（本文なし）を別の文言で残す。"""
        conn_none, _w1, _s1 = self._run(tmp_path / "a", [None, None])
        try:
            msg_none = [s for _t, s, _d in _event_rows(conn_none) if s.startswith("error:")][0]
        finally:
            conn_none.close()
        conn_empty, _w2, _s2 = self._run(tmp_path / "b", ["", ""])
        try:
            msg_empty = [s for _t, s, _d in _event_rows(conn_empty) if s.startswith("error:")][0]
        finally:
            conn_empty.close()
        assert "stream error" in msg_none
        assert "returned no text" in msg_empty
        assert "attempt 2" in msg_none and "attempt 2" in msg_empty

    def test_empty_payload_records_skip_event(self, tmp_path) -> None:
        """{"pages": []} で無言で抜けない（「動いているのに更新されない」を可視化する）。"""
        conn, _w, seen = self._run(tmp_path, ['{"pages": []}'])
        try:
            assert seen == [0]  # 成功扱いなので再試行しない
            skips = [s for _t, s, _d in _event_rows(conn) if s.startswith("skipped:")]
            assert skips == ["skipped: no pages returned for project-nous"]
        finally:
            conn.close()

    def test_bytes_budget_doubles_on_retry(self, tmp_path, monkeypatch) -> None:
        """retry の boost が実際の max_tokens（16000→32000）まで届くことを固定する。"""
        budgets: list[int] = []
        responses = ["", _pages_json(self._PAGE)]

        async def _fake_collect_text(_provider, **kwargs):
            budgets.append(kwargs["max_tokens"])
            return responses[len(budgets) - 1]

        import nous.infrastructure.llm.text_utils as text_utils

        monkeypatch.setattr(text_utils, "collect_text", _fake_collect_text)
        conn = SQLiteConnection(data_dir=str(tmp_path), persona="test_ww")
        conn.initialize_schema()
        repo = SQLiteMemoryRepository(conn)
        for i in range(3):
            repo.save(_mem(f"a{i}", tags=["project:nous"]))
        worker = WikiWorker(_settings(tmp_path))
        worker.vector_enabled = False
        worker._cfg = worker._cfg.model_copy(update={"api_key": "test-key", "journal_enabled": False})
        try:
            worker._compile_persona(SimpleNamespace(memory_repo=repo, connection=conn), "test_ww")
            assert budgets == [16000, 32000]
            assert _store(tmp_path).read_page("project-nous-memory").is_ok
        finally:
            conn.close()


class TestErrorRetry:
    """失敗したサイクルは定刻を待たず短くリトライする（24h 空白の防止）。"""

    def test_error_event_increments_cycle_errors(self, tmp_path) -> None:
        conn = SQLiteConnection(data_dir=str(tmp_path), persona="test_ww")
        conn.initialize_schema()
        try:
            ctx = SimpleNamespace(connection=conn)
            worker = WikiWorker(_settings(tmp_path))
            worker._record_event(ctx, "test_ww", "error: llm returned no text for persona", None)
            worker._record_event(ctx, "test_ww", "created project-x from 5 memories", None)
            assert worker._cycle_errors == 1
        finally:
            conn.close()


class TestNoPersonaContext:
    """persona コンテキストが空のサイクルで丸 1 日空振りしない（kanban #71）。"""

    def test_empty_personas_counts_as_cycle_error(self, tmp_path, monkeypatch) -> None:
        from nous.application.use_cases import AppContextRegistry

        monkeypatch.setattr(AppContextRegistry, "personas", classmethod(lambda cls: []))
        worker = WikiWorker(_settings(tmp_path))
        worker.run_cycle()
        # 静かに return すると _cycle_errors は 0 のままで翌日まで待ってしまう
        assert worker._cycle_errors == 1

    def test_empty_personas_retries_instead_of_waiting_a_day(self, tmp_path, monkeypatch) -> None:
        from nous.application.use_cases import AppContextRegistry

        monkeypatch.setattr(AppContextRegistry, "personas", classmethod(lambda cls: []))
        worker = WikiWorker(_settings(tmp_path))
        worker._empty_retries = 0
        worker._settings.wiki.worker_error_retry_seconds = 0
        planned: list[float] = []

        def fake_next_delay() -> float:
            planned.append(0.0)
            return 0.0

        worker._next_delay = fake_next_delay  # type: ignore[method-assign]
        calls: list[int] = []

        def run_cycle() -> None:
            calls.append(len(calls))
            worker._cycle_errors = 1  # persona 0 件 = 空振り
            if len(calls) >= 2:
                worker._stop_event.set()

        worker.run_cycle = run_cycle  # type: ignore[method-assign]
        worker._run()
        # 定刻を引き直さず短間隔で 2 周目に入った = 丸 1 日を捨てていない
        assert len(calls) == 2
        assert len(planned) == 1


# ---------------------------------------------------------------------------
# 日記（#38）
# ---------------------------------------------------------------------------

_JST = ZoneInfo("Asia/Tokyo")
_DAY = "2026-11-09"


def _mem_at(
    key: str,
    ts: datetime,
    *,
    lifecycle: str = "active",
    tags: list[str] | None = None,
    source_context: str | None = None,
) -> Memory:
    return Memory(
        key=key,
        content=f"{key} の記憶内容。日記の材料になる本文。",
        created_at=ts,
        updated_at=ts,
        importance=0.6,
        kind="semantic",
        source_type="user_stated",
        lifecycle_status=lifecycle,
        tags=tags or [],
        source_context=source_context,
    )


def _journal_setup(
    tmp_path, memories: list[Memory], llm: str | None, raise_exc: Exception | None = None, cfg_update=None
):
    conn = SQLiteConnection(data_dir=str(tmp_path), persona="test_ww")
    conn.initialize_schema()
    repo = SQLiteMemoryRepository(conn)
    for m in memories:
        repo.save(m)
    ctx = SimpleNamespace(memory_repo=repo, connection=conn)
    worker = WikiWorker(_settings(tmp_path))
    # 日記の自律判断は LLM を 1 回余分に叩くので、日記本体・状態反映を見る既存の
    # テストでは切る（応答列で順番を指定しているものが多い）。判断そのものは
    # tests/unit/test_journal_decision.py が見る。
    worker._cfg = worker._cfg.model_copy(update={"journal_decision_enabled": False})
    if cfg_update:
        worker._cfg = worker._cfg.model_copy(update=cfg_update)
    worker.vector_enabled = False
    worker._ask_llm_for_test = llm
    worker._ask_llm_raise = raise_exc
    return conn, worker, ctx


class TestJournal:
    _now = datetime(2026, 11, 9, 23, 0, tzinfo=_JST)
    _body = "## やったこと\n\n- 日記のテストを書いた\n\n## 決めたこと\n\n- なし"

    def test_journal_day_is_calendar_day_cut_at_run_time(self, tmp_path) -> None:
        """日記 1 日は [当日 00:00, 実行時刻)。翌日分は混ぜず、slug/ラベルも当日になる。

        23:00 実行なので窓は [00:00, 23:00)。実行時刻を過ぎた記憶は入らない。
        """
        memories = [
            _mem_at("old", datetime(2026, 11, 8, 23, 0, tzinfo=_JST)),  # 窓の外（前日）
            _mem_at("first", datetime(2026, 11, 9, 0, 0, tzinfo=_JST)),  # 窓の中（先頭ちょうど）
            _mem_at("late", datetime(2026, 11, 9, 22, 59, tzinfo=_JST)),  # 窓の中（末尾近く）
            _mem_at("after", datetime(2026, 11, 9, 23, 30, tzinfo=_JST)),  # 窓の外（実行時刻より後）
        ]
        conn, worker, ctx = _journal_setup(tmp_path, memories, self._body)
        try:
            assert worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now) == ["first", "late"]
            page = _unwrap(_store(tmp_path).read_page(f"journal-{_DAY}"))
            assert page.sources == ("first", "late")  # created_at 昇順
            assert page.title == f"{_DAY} の記録"
            assert page.tags == ("journal", "2026-11")
            assert page.body.startswith("## やったこと")
            summaries = [s for _t, s, _d in _event_rows(conn)]
            assert f"created journal-{_DAY} from 2 memories" in summaries
        finally:
            conn.close()

    def test_no_memories_writes_nothing(self, tmp_path) -> None:
        """窓に記憶が無ければページも監査イベントも作らない。"""
        memories = [_mem_at("today", datetime(2026, 11, 10, 5, 0, tzinfo=_JST))]
        conn, worker, ctx = _journal_setup(tmp_path, memories, self._body)
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert _store(tmp_path).list_slugs() == []
            assert [s for _t, s, _d in _event_rows(conn) if "journal" in s] == []
        finally:
            conn.close()

    def test_same_day_twice_keeps_one_page(self, tmp_path) -> None:
        """同日 2 回走っても slug は 1 つ（2 回目は updated）。"""
        memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        conn, worker, ctx = _journal_setup(tmp_path, memories, self._body)
        store = _store(tmp_path)
        try:
            worker._compile_journal(ctx, "test_ww", store, self._now)
            worker._compile_journal(ctx, "test_ww", store, self._now)
            assert [s for s in store.list_slugs() if s.startswith("journal-")] == [f"journal-{_DAY}"]
            actions = [s.split()[0] for _t, s, _d in _event_rows(conn) if "journal-" in s]
            assert actions == ["created", "updated"]
        finally:
            conn.close()

    def test_sources_capped_by_config(self, tmp_path) -> None:
        """材料は journal_max_sources 件まで（created_at 昇順で先勝ち）。"""
        base = datetime(2026, 11, 9, 0, 0, tzinfo=_JST)  # 窓の先頭（当日 00:00）から
        memories = [_mem_at(f"m{i:02d}", base + timedelta(minutes=i)) for i in range(61)]
        conn, worker, ctx = _journal_setup(tmp_path, memories, self._body)
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            page = _unwrap(_store(tmp_path).read_page(f"journal-{_DAY}"))
            assert len(page.sources) == 60
            assert page.sources[0] == "m00" and page.sources[-1] == "m59"
        finally:
            conn.close()

    def test_llm_failure_records_error_and_keeps_cycle_alive(self, tmp_path) -> None:
        """LLM 失敗は error 行を残し、ページは作らない（例外は外に漏らさない）。"""
        memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        conn, worker, ctx = _journal_setup(tmp_path, memories, None, raise_exc=RuntimeError("boom"))
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert _store(tmp_path).list_slugs() == []
            assert f"error: journal {_DAY}: boom" in [s for _t, s, _d in _event_rows(conn)]
        finally:
            conn.close()

    def test_prompt_has_fixed_headings_and_short_hint(self, tmp_path) -> None:
        memories = [_mem_at(f"m{i}", datetime(2026, 11, 9, 10, 0, tzinfo=_JST)) for i in range(2)]
        conn, worker, _ctx = _journal_setup(tmp_path, memories, self._body)
        try:
            prompt = worker._build_journal_prompt(date(2026, 11, 9), memories, [], self._now)
            for heading in (
                "## やったこと",
                "## 感想",
                "## 決めたこと",
                "## 引っかかったこと",
                "## 未解決",
            ):
                assert heading in prompt
            assert "材料に無い事実は書かない" in prompt
            assert "短く書く" in prompt
            six = memories * 3
            assert "短く書く" not in worker._build_journal_prompt(date(2026, 11, 9), six, [], self._now)
        finally:
            conn.close()

    def test_prompt_lists_open_questions(self, tmp_path) -> None:
        """未解決の問い（open-question 記憶）を ## 未解決 の材料として渡す。"""
        memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        question = _mem_at(
            "q1",
            datetime(2026, 11, 9, 12, 0, tzinfo=_JST),
            tags=["open-question"],
            source_context="open-question:qkey:q:herta:abc123",
        )
        conn, worker, ctx = _journal_setup(tmp_path, memories + [question], self._body)
        prompts: list[str] = []
        worker._ask_text = lambda prompt, boost=0: (prompts.append(prompt), self._body)[1]  # type: ignore[func-returns-value]
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert "未解決の問い（1 件" in prompts[0]
            assert "- q1 の記憶内容" in prompts[0]
        finally:
            conn.close()

    def test_prompt_without_questions_says_none(self, tmp_path) -> None:
        """問いが無ければ材料は (なし)。"""
        memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        conn, worker, ctx = _journal_setup(tmp_path, memories, self._body)
        prompts: list[str] = []
        worker._ask_text = lambda prompt, boost=0: (prompts.append(prompt), self._body)[1]  # type: ignore[func-returns-value]
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert "未解決の問い（0 件" in prompts[0]
            assert "(なし)" in prompts[0]
        finally:
            conn.close()

    def test_state_applied_to_persona(self, tmp_path) -> None:
        """2 回目の呼び出しの JSON で感情・体調を 1 回だけ反映する。"""
        memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        conn, worker, ctx = _journal_setup(tmp_path, memories, None)
        service = _fake_service()
        ctx.persona_service = service
        worker._ask_text = _fake_llm([self._body, _STATE_JSON])
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert _store(tmp_path).read_page(f"journal-{_DAY}").is_ok
            service.update_emotion.assert_called_once_with("test_ww", "happy", 0.8, context=f"journal:journal-{_DAY}")
            assert service.update_physical_state.call_args.kwargs == {
                "physical_state": "落ち着いている",
                "mental_state": "集中している",
                "fatigue": 0.3,
            }
            # 監査は「保存された値」を書く（happy は normalize_emotion で joy になる）
            assert "applied state emotion=joy intensity=0.8" in [s for _t, s, _d in _event_rows(conn)]
        finally:
            conn.close()

    def test_state_can_be_disabled(self, tmp_path) -> None:
        """journal_apply_state=False なら状態反映も LLM 呼び出しもしない。"""
        memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        conn, worker, ctx = _journal_setup(tmp_path, memories, None, cfg_update={"journal_apply_state": False})
        service = _fake_service()
        ctx.persona_service = service
        worker._ask_text = _fake_llm([self._body, _STATE_JSON])
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            service.update_emotion.assert_not_called()
            service.update_physical_state.assert_not_called()
            assert [s for _t, s, _d in _event_rows(conn) if "applied state" in s] == []
        finally:
            conn.close()

    def test_state_empty_response_updates_nothing(self, tmp_path) -> None:
        """状態推定が空/非 JSON なら何もしない（error 行も出さない）。"""
        memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        conn, worker, ctx = _journal_setup(tmp_path, memories, None)
        service = _fake_service()
        ctx.persona_service = service
        worker._ask_text = _fake_llm([self._body, ""])
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            service.update_emotion.assert_not_called()
            assert [s for _t, s, _d in _event_rows(conn) if "journal state" in s] == []
        finally:
            conn.close()

    def test_state_failure_does_not_stop_cycle(self, tmp_path) -> None:
        """状態反映が落ちても日記は残り、error 行だけが増える。"""
        memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        conn, worker, ctx = _journal_setup(tmp_path, memories, None)
        service = _fake_service()
        service.update_emotion.side_effect = RuntimeError("db down")
        ctx.persona_service = service
        worker._ask_text = _fake_llm([self._body, _STATE_JSON])
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert _store(tmp_path).read_page(f"journal-{_DAY}").is_ok
            summaries = [s for _t, s, _d in _event_rows(conn)]
            # 日記本体は成功しているので cycle 失敗には数えない（warning 扱い）
            assert f"warning: journal state journal-{_DAY}: db down" in summaries
        finally:
            conn.close()

    _carry_body = "## やったこと\n\n- 日記\n\n## 伝えたいこと\n\n- 研究の続きを聞きたい\n- 体を休めてほしい\n"

    def _carry_setup(self, tmp_path, body: str):
        memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        conn, worker, ctx = _journal_setup(tmp_path, memories, body)
        ctx.memory_service = MemoryService(ctx.memory_repo)
        return conn, worker, ctx

    @staticmethod
    def _carries(ctx) -> list[Memory]:
        found = ctx.memory_service.get_by_tags(["journal:carry"])
        assert isinstance(found, Success)
        return sorted(found.value, key=lambda m: m.content)

    def test_carry_section_becomes_prospective_memory(self, tmp_path) -> None:
        """「伝えたいこと」の 1 行 = 1 記憶（prospective・3 日 TTL・journal:carry）。"""
        conn, worker, ctx = self._carry_setup(tmp_path, self._carry_body)
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            carries = self._carries(ctx)
            assert [m.content for m in carries] == ["体を休めてほしい", "研究の続きを聞きたい"]
            for m in carries:
                assert m.kind == "prospective"
                assert m.source_type == "llm_inferred"
                assert "journal:carry" in m.tags
                assert m.importance == 0.6
                assert m.confidence == 0.7
                assert m.valid_until == self._now + timedelta(days=3)
        finally:
            conn.close()

    def test_same_carry_is_not_duplicated(self, tmp_path) -> None:
        """同じ文の carry は 2 回目以降のサイクルで作らない。"""
        conn, worker, ctx = self._carry_setup(tmp_path, self._carry_body)
        store = _store(tmp_path)
        try:
            worker._compile_journal(ctx, "test_ww", store, self._now)
            worker._compile_journal(ctx, "test_ww", store, self._now)
            assert len(self._carries(ctx)) == 2
        finally:
            conn.close()

    @staticmethod
    def _seed_carry(ctx, key: str, content: str, created: datetime, expires: datetime) -> None:
        ctx.memory_repo.save(
            Memory(
                key=key,
                content=content,
                created_at=created,
                updated_at=created,
                importance=0.6,
                kind="prospective",
                source_type="llm_inferred",
                confidence=0.7,
                tags=["journal:carry"],
                valid_until=expires,
            )
        )

    def test_expired_carry_does_not_block_recreation(self, tmp_path) -> None:
        """失効した carry は重複判定に数えず、タグも外して溜めない（kanban #88 と同じ病巣）。"""
        conn, worker, ctx = self._carry_setup(tmp_path, self._carry_body)
        try:
            self._seed_carry(
                ctx, "carry_old", "研究の続きを聞きたい", self._now - timedelta(days=5), self._now - timedelta(days=2)
            )
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            carries = self._carries(ctx)
            assert [m.content for m in carries] == ["体を休めてほしい", "研究の続きを聞きたい"]
            assert "carry_old" not in {m.key for m in carries}
            old = ctx.memory_repo.find_by_key("carry_old")
            assert isinstance(old, Success) and old.value is not None
            assert "journal:carry" not in old.value.tags
        finally:
            conn.close()

    def test_live_carry_blocks_duplicate(self, tmp_path) -> None:
        """期限内の同一正文は従来どおり skip する（同日夜の再実行の冪等性を壊さない）。"""
        conn, worker, ctx = self._carry_setup(tmp_path, self._carry_body)
        try:
            self._seed_carry(
                ctx, "carry_live", "研究の続きを聞きたい", self._now - timedelta(days=1), self._now + timedelta(days=1)
            )
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            carries = self._carries(ctx)
            assert [m.content for m in carries] == ["体を休めてほしい", "研究の続きを聞きたい"]
            assert "carry_live" in {m.key for m in carries}
        finally:
            conn.close()

    def test_none_section_saves_nothing(self, tmp_path) -> None:
        """「なし」と書かれた日は記憶を作らない。"""
        body = "## やったこと\n\n- 日記\n\n## 伝えたいこと\n\nなし\n"
        conn, worker, ctx = self._carry_setup(tmp_path, body)
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert self._carries(ctx) == []
        finally:
            conn.close()


_STATE_JSON = json.dumps(
    {
        "emotion": "happy",
        "emotion_intensity": 0.8,
        "physical_state": "落ち着いている",
        "mental_state": "集中している",
        "body_state": {"fatigue": 0.3},
    },
    ensure_ascii=False,
)


def _fake_service() -> MagicMock:
    service = MagicMock()
    service.update_emotion.return_value = Success(None)
    service.update_physical_state.return_value = Success(None)
    return service


def _fake_llm(responses: list[str]):
    seq = list(responses)

    def ask(prompt: str, boost: int = 0) -> str:
        return seq.pop(0) if seq else ""

    return ask


class TestJournalIsolation:
    """日記が topic 編纂の巡回・プロンプト・削除に混ざらないこと（静かに壊れる箇所の番人）。"""

    _now = datetime(2026, 11, 9, 23, 0, tzinfo=_JST)

    def _seed_journal(self, tmp_path) -> WikiStore:
        store = _store(tmp_path)
        store.write_page(
            "journal-2026-11-09",
            "2026-11-09 の記録",
            "## やったこと\n\n- 日記",
            sources=("a",),
            tags=("journal", "2026-11"),
        )
        return store

    def test_last_compiled_ignores_journal(self, tmp_path) -> None:
        """日記は topic の「編纂済み」判定に入らない（入ると topic が巡回から落ちる）。"""
        store = self._seed_journal(tmp_path)
        store.write_page("project-nous-x", "x", "body", project="nous", sources=("m1",))
        conn, worker, _ctx = _journal_setup(tmp_path, [], None)
        try:
            assert "journal-2026-11-09" not in worker._last_compiled(store)
            assert set(worker._last_compiled(store)) == {"project-nous"}
        finally:
            conn.close()

    def test_build_prompt_excludes_journal_pages(self, tmp_path) -> None:
        """topic 編纂プロンプトに日記の slug が載らない（token が日数分だけ膨らむ）。"""
        store = self._seed_journal(tmp_path)
        store.write_page("project-nous-x", "x", "body", project="nous", sources=("m1",))
        conn, worker, _ctx = _journal_setup(tmp_path, [], None)
        try:
            prompt = worker._build_prompt("project-nous", [], store.list_pages(), self._now)
            assert "journal-2026-11-09" not in prompt
            assert "project-nous-x" in prompt
        finally:
            conn.close()

    def test_delete_ignores_journal_slug(self, tmp_path) -> None:
        """LLM が delete に日記を入れても消えない（slug 接頭辞ガード）。"""
        store = self._seed_journal(tmp_path)
        conn, worker, ctx = _journal_setup(tmp_path, [], None)
        candidate = _mem("src", tags=["project:nous"])
        page = {
            "slug": "project-nous-x",
            "title": "x",
            "body": "body",
            "sources": ["src"],
            "delete": ["journal-2026-11-09"],
        }
        try:
            worker._apply_page(
                ctx,
                "test_ww",
                store,
                "project-nous",
                page,
                {"src": candidate},
                {"journal-2026-11-09", "project-nous-x"},
                set(),
            )
            assert store.read_page("journal-2026-11-09").is_ok
        finally:
            conn.close()

    def test_compile_persona_runs_journal_first(self, tmp_path) -> None:
        """日記 → topic の順（逆だと topic が sources を archived に沈めて日記が痩せる）。"""
        memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        memory_topic = [_mem_at(f"p{i}", datetime(2026, 11, 9, 11, 0, tzinfo=_JST)) for i in range(3)]
        for m in memory_topic:
            m.tags = ["project:zzz"]
        conn, worker, ctx = _journal_setup(tmp_path, memories + memory_topic, None)
        order: list[str] = []
        worker._compile_journal = lambda *a, **k: order.append("journal") or []  # type: ignore[func-returns-value]

        def _compose_topic(*a: object, **k: object) -> list[dict]:
            order.append("topic")
            return []

        cast("Any", worker)._compile_topic = _compose_topic
        worker._repair_links = lambda *a, **k: order.append("repair") or 0  # type: ignore[func-returns-value]
        worker._cfg = worker._cfg.model_copy(update={"journal_enabled": True})
        try:
            worker._cfg = worker._cfg.model_copy(update={"min_memories_per_topic": 3})
            worker._compile_persona(ctx, "test_ww")
            assert order and order[0] == "journal" and order[-1] == "repair"
        finally:
            conn.close()

    def test_body_budget_leaves_room_for_frontmatter(self, tmp_path) -> None:
        """sources が多くてもページが書ける（本文予算 = max_page_bytes - frontmatter 実測）。"""
        base = datetime(2026, 11, 9, 0, 0, tzinfo=_JST)  # 窓の先頭（当日 00:00）から
        memories = [_mem_at(f"memory_key_{i:03d}", base + timedelta(minutes=i)) for i in range(60)]
        body = "x" * 7000
        conn, worker, ctx = _journal_setup(tmp_path, memories, body)
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            page = _store(tmp_path).read_page("journal-2026-11-09")
            assert isinstance(page, Success), getattr(page, "error", "write failed")
        finally:
            conn.close()


class TestStripCodeFence:
    def test_text_after_closing_fence_is_dropped(self) -> None:
        """閉じフェンスの後ろの説明文は本文に混ぜない。"""
        from nous.application.wiki.journal import _strip_code_fence

        raw = "```markdown\n## やったこと\n\n- x\n```\n以上の通りです。"
        assert _strip_code_fence(raw) == "## やったこと\n\n- x"

    def test_unclosed_fence_keeps_body(self) -> None:
        """閉じフェンスが無ければ全部本文（途中で切れた応答でも書ける）。"""
        from nous.application.wiki.journal import _strip_code_fence

        assert _strip_code_fence("```markdown\n## やったこと\n- x") == "## やったこと\n- x"

    def test_no_fence_is_returned_stripped(self) -> None:
        from nous.application.wiki.journal import _strip_code_fence

        assert _strip_code_fence("  ## やったこと\n- x \n") == "## やったこと\n- x"


class TestJournalStateInstrumentation:
    _now = datetime(2026, 11, 9, 23, 0, tzinfo=_JST)
    _body = "## やったこと\n\n- 日記"

    def test_no_persona_service_records_skip(self, tmp_path) -> None:
        """persona_service が無いときは黙って何もしないのではなく 1 行残す。"""
        memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        conn, worker, ctx = _journal_setup(tmp_path, memories, self._body)
        worker._ask_text = _fake_llm([self._body])
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            summaries = [s for _t, s, _d in _event_rows(conn)]
            assert "skipped: journal state (no persona_service)" in summaries
        finally:
            conn.close()

    def test_state_failure_is_not_a_cycle_error(self, tmp_path) -> None:
        """状態反映の失敗で cycle を失敗扱いにしない（30 分後の無駄な再挑戦を避ける）。"""
        memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        conn, worker, ctx = _journal_setup(tmp_path, memories, None)
        service = _fake_service()
        service.update_emotion.side_effect = RuntimeError("db down")
        ctx.persona_service = service
        worker._ask_text = _fake_llm([self._body, _STATE_JSON])
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert worker._cycle_errors == 0
        finally:
            conn.close()


class TestRetryScheduling:
    def test_failed_cycle_retries_soon_instead_of_next_day(self, tmp_path) -> None:
        """失敗があったら翌日まで待たず、短い再挑戦間隔で回し直す（例外で日を捨てない）。"""
        worker = WikiWorker(_settings(tmp_path))
        worker._cfg = worker._cfg.model_copy(update={"run_at_hour": 3})
        worker._settings.wiki.worker_error_retry_seconds = 0
        worker._empty_retries = 0
        planned: list[float] = []

        def fake_next_delay() -> float:
            # 1 回目は即実行、2 回目以降は「翌日」を返す（再挑戦がこれを無視することを見る）。
            planned.append(1.0 if planned else 0.0)
            return 86400.0 if len(planned) > 1 else 0.0

        worker._next_delay = fake_next_delay  # type: ignore[method-assign]
        calls: list[int] = []

        def run_cycle() -> None:
            calls.append(len(calls))
            if len(calls) == 1:
                worker._cycle_errors = 1  # 1 周目は失敗したことにする
            else:
                worker._stop_event.set()  # 2 周目で止める

        worker.run_cycle = run_cycle  # type: ignore[method-assign]
        worker._run()
        assert len(calls) == 2
        assert len(planned) == 1  # 再挑戦では定刻を引き直さない


# ---------------------------------------------------------------------------
# 日記の営み（#46: その日の会話ログを材料に足す）
# ---------------------------------------------------------------------------


def _sess_event(
    conn, event_type: str, ts: datetime, detail: dict, persona: str = "test_ww", summary: str = "x"
) -> None:
    """session_events に 1 行入れる（pi hook と同じ形）。"""
    from nous.domain.memory.session_event import SessionEvent
    from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

    SessionEventRepository(conn).insert(
        SessionEvent(
            session_id="s1",
            persona=persona,
            event_type=event_type,
            timestamp=ts,
            summary=summary,
            detail=json.dumps(detail, ensure_ascii=False),
        )
    )


class TestJournalActivity:
    _now = datetime(2026, 11, 9, 23, 0, tzinfo=_JST)
    _day = date(2026, 11, 9)
    # 日記の窓は当日 [00:00, 実行時刻): [2026-11-09 00:00, 2026-11-09 23:00)
    _win_start = datetime(2026, 11, 9, 0, 0, tzinfo=_JST)
    _win_end = datetime(2026, 11, 9, 23, 0, tzinfo=_JST)
    _body = "## 活動\n\n- 11:36 起きた\n\n## やったこと\n\n- 直した"

    def test_collects_only_that_jst_day_in_time_order(self, tmp_path) -> None:
        """窓 [当日 00:00, 23:00) の 2 件を時刻昇順で。前日と翌日分は落とす。"""
        conn, worker, ctx = _journal_setup(tmp_path, [], self._body)
        try:
            _sess_event(conn, "turn.completed", datetime(2026, 11, 9, 15, 20, tzinfo=_JST), {"user_text": "お菓子作り"})
            _sess_event(conn, "turn.completed", datetime(2026, 11, 9, 11, 36, tzinfo=_JST), {"user_text": "起きた"})
            _sess_event(conn, "turn.completed", datetime(2026, 11, 8, 23, 0, tzinfo=_JST), {"user_text": "前の日"})
            _sess_event(conn, "turn.completed", datetime(2026, 11, 10, 0, 10, tzinfo=_JST), {"user_text": "翌日"})
            activity = worker._journal_activity(ctx, "test_ww", self._win_start, self._win_end, _JST)
            lines = activity.splitlines()
            assert [line[:6] for line in lines] == ["- 11:3", "- 15:2"]
            assert "お菓子作り" in activity
            assert "前の日" not in activity
        finally:
            conn.close()

    def test_place_moved_query_uses_small_limit(self, tmp_path) -> None:
        """移動の取得は独立の上限（会話行の予算を食い潰さない）。"""
        conn, worker, ctx = _journal_setup(tmp_path, [], self._body)
        try:
            worker._cfg = worker._cfg.model_copy(update={"journal_activity_max_events": 400})
            with patch(
                "nous.infrastructure.sqlite.session_event_repo.SessionEventRepository.get_by_persona",
                return_value=[],
            ) as get:
                worker._journal_activity(ctx, "test_ww", self._win_start, self._win_end, _JST)
            limits = {c.kwargs["event_type"]: c.kwargs["limit"] for c in get.call_args_list if "event_type" in c.kwargs}
            assert limits["place.moved"] == 50
            assert limits["turn.completed"] == 400
        finally:
            conn.close()

    def test_place_moved_becomes_activity_line(self, tmp_path) -> None:
        """移動は日記の材料になる（`place.moved` を無視すると移動が全部消える）。"""
        conn, worker, ctx = _journal_setup(tmp_path, [], self._body)
        try:
            _sess_event(
                conn,
                "place.moved",
                datetime(2026, 11, 9, 9, 5, tzinfo=_JST),
                {"from": "自室", "to": "観測デッキ", "minutes": 10},
            )
            activity = worker._journal_activity(ctx, "test_ww", self._win_start, self._win_end, _JST)
            assert "09:05" in activity and "観測デッキ へ移動" in activity
        finally:
            conn.close()

    def test_activity_acted_becomes_activity_line(self, tmp_path) -> None:
        """自発活動（#47）も日記の材料になる。"""
        conn, worker, ctx = _journal_setup(tmp_path, [], self._body)
        try:
            _sess_event(
                conn,
                "activity.acted",
                datetime(2026, 11, 9, 9, 5, tzinfo=_JST),
                {},
                summary="自発活動: move (ok) 書斎",
            )
            activity = worker._journal_activity(ctx, "test_ww", self._win_start, self._win_end, _JST)
            assert "09:05" in activity and "自発活動: move" in activity
        finally:
            conn.close()

    def test_session_started_becomes_activity_line(self, tmp_path) -> None:
        conn, worker, ctx = _journal_setup(tmp_path, [], self._body)
        try:
            _sess_event(
                conn,
                "session.started",
                datetime(2026, 11, 9, 9, 5, tzinfo=_JST),
                {"name": "Nous開発", "project": "nous"},
            )
            activity = worker._journal_activity(ctx, "test_ww", self._win_start, self._win_end, _JST)
            assert "09:05" in activity and "Nous開発" in activity
        finally:
            conn.close()

    def test_activity_only_day_still_writes_journal(self, tmp_path) -> None:
        """記憶 0 件でも営みがあれば日記を作る（sources は空）。"""
        conn, worker, ctx = _journal_setup(tmp_path, [], self._body)
        try:
            _sess_event(conn, "turn.completed", datetime(2026, 11, 9, 15, 20, tzinfo=_JST), {"user_text": "お菓子作り"})
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            page = _unwrap(_store(tmp_path).read_page(f"journal-{_DAY}"))
            assert page.sources == ()
            assert [s for _t, s, _d in _event_rows(conn) if "journal-" in s] == [
                f"created journal-{_DAY} from 0 memories"
            ]
        finally:
            conn.close()

    def test_no_memories_and_no_activity_writes_nothing(self, tmp_path) -> None:
        conn, worker, ctx = _journal_setup(tmp_path, [], self._body)
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert not _store(tmp_path).read_page(f"journal-{_DAY}").is_ok
            assert [s for _t, s, _d in _event_rows(conn) if "journal" in s] == []
        finally:
            conn.close()

    def test_activity_chars_cap_is_respected(self, tmp_path) -> None:
        """材料は合計 journal_activity_chars を超えない。溢れる日は等間隔に抜く。"""
        conn, worker, ctx = _journal_setup(tmp_path, [], self._body, cfg_update={"journal_activity_chars": 400})
        try:
            for i in range(10):
                _sess_event(
                    conn,
                    "turn.completed",
                    datetime(2026, 11, 9, 10, i, tzinfo=_JST),
                    {"user_text": "あ" * 200},
                )
            activity = worker._journal_activity(ctx, "test_ww", self._win_start, self._win_end, _JST)
            lines = activity.splitlines()
            assert len(activity) <= 400 + len(lines)  # 改行分の余裕だけ許す
            # 等間隔に抜くので、先頭と末尾（朝と夜）は残る。
            assert lines[0].startswith("- 10:00 ")
            assert lines[-1].startswith("- 10:09 ")
        finally:
            conn.close()

    def test_disabled_returns_empty(self, tmp_path) -> None:
        conn, worker, ctx = _journal_setup(tmp_path, [], self._body, cfg_update={"journal_include_activity": False})
        try:
            _sess_event(conn, "turn.completed", datetime(2026, 11, 9, 11, 36, tzinfo=_JST), {"user_text": "起きた"})
            assert worker._journal_activity(ctx, "test_ww", self._win_start, self._win_end, _JST) == ""
        finally:
            conn.close()

    def test_prompt_has_activity_first_and_forbids_invented_places(self, tmp_path) -> None:
        conn, worker, _ctx = _journal_setup(tmp_path, [], self._body)
        try:
            prompt = worker._build_journal_prompt(self._day, [], [], self._now, activity="- 11:36 起きた")
            assert prompt.index("## 活動") < prompt.index("## やったこと")
            assert "材料に書かれていない設定は書かない" in prompt
            assert "- 11:36 起きた" in prompt
            # 仕事と暮らしを混ぜる指示（生活優先の旧指示は廃止）
            assert "仕事と暮らしが連続する私の一日として書く" in prompt
            assert "どちらかに偏らせない" in prompt
            assert "やったこと は活動に書いた行を繰り返さず" in prompt
            assert "優先して拾う" not in prompt
            # 省略条件は見出し単位（日単位にすると材料が少ない日に空見出しを並べる）。
            assert "各見出しは、その見出しに書ける材料が無ければ省略してよい" in prompt
            # 営みが無い日は「(なし)」を渡す（見出しの省略をプロンプトが許す）。
            assert "(なし)" in worker._build_journal_prompt(self._day, [], [], self._now, activity="")
        finally:
            conn.close()

    def _write_agent(self, tmp_path, name: str = "テスト人形") -> None:
        """agent.yaml（表示名の正本）を置く。表示名は data_root/config/agents/<id>/agent.yaml の name。"""
        d = tmp_path / "config" / "agents" / "test_ww"
        d.mkdir(parents=True, exist_ok=True)
        (d / "agent.yaml").write_text(
            f"id: test_ww\nname: {name}\nsystem_prompt: テスト用\nenabled_skills: []\ndisabled_tools: []\n",
            encoding="utf-8",
        )

    def test_journal_prompt_is_written_by_the_persona_herself(self, tmp_path) -> None:
        """_compile_journal 経由で、agent.yaml の表示名が「本人」として日記プロンプトに届く。

        材料の記憶は表示名で三人称に書かれているので、ID ではなく表示名で名指しする。
        一人称への書き換え規則と、営み材料の話者ラベルも実際のプロンプトで確かめる。
        """
        self._write_agent(tmp_path)
        memories = [
            _mem_at("テスト人形は甘い物を食べた", datetime(2026, 11, 9, 12, 0, tzinfo=_JST)),
        ]
        conn, worker, ctx = _journal_setup(
            tmp_path, memories, None, cfg_update={"life_enabled": False, "journal_apply_state": False}
        )
        worker._journal_decision = lambda *a, **k: ("write", "")
        _sess_event(
            conn,
            "turn.completed",
            datetime(2026, 11, 9, 21, 14, tzinfo=_JST),
            {"user_text": "root 権限を渡して", "assistant_text": "完了したわ"},
        )
        prompts: list[str] = []

        def ask(prompt: str, boost: int = 0) -> str:
            prompts.append(prompt)
            return "## 活動\n\n- 21:14 権限を渡した"

        worker._ask_text = ask
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert len(prompts) == 1  # 判断プロンプトは混ざらない（判断はスタブ）
            prompt = prompts[0]
            assert "あなたは テスト人形 本人です" in prompt  # DI ではなく agent.yaml の name
            assert "記録係" not in prompt
            assert "地の文で自分の名前（テスト人形）は使わない" in prompt
            assert "「テスト人形」や「test_ww」は私自身" in prompt
            # 三人称の材料を一人称へ書き直させる規則がある
            assert "三人称（「テスト人形は〜した」）で書かれていることがある" in prompt
            assert "私が見たこと・したこととして書き直す" in prompt
            # 営み材料の話者ラベルがプロンプトに載る
            assert "相手の発話: root 権限を渡して" in prompt
            assert "私の発話: 完了したわ" in prompt
        finally:
            conn.close()

    def test_prompt_length_hint_counts_activity_rows(self, tmp_path) -> None:
        # length_hint の材料数には営みの行も数える（短い枝は活動を例外扱いし、
        # 活動列挙が「1〜3 行」制限に潰されないようにする）。
        conn, worker, _ctx = _journal_setup(tmp_path, [], self._body)
        try:
            four = "\n".join(f"- 1{i}:00 x" for i in range(4))
            prompt = worker._build_journal_prompt(self._day, [], [], self._now, activity=four)
            assert "短く書く" in prompt
            assert "## 活動 は材料の行を時刻順に洩らさず拾い" in prompt
            assert "他の見出しは最大 3 行" in prompt
            five = "\n".join(f"- 1{i}:00 x" for i in range(5))
            prompt = worker._build_journal_prompt(self._day, [], [], self._now, activity=five)
            assert "短く書く" not in prompt
            assert "## 活動 だけは材料の行を時刻順に列挙する" in prompt
        finally:
            conn.close()

    def test_naive_and_aware_timestamps_do_not_crash(self, tmp_path) -> None:
        """naive（API が timestamp 省略時に datetime.now() で書く）と aware の混在で落ちない。"""
        conn, worker, ctx = _journal_setup(tmp_path, [], self._body)
        try:
            # 2026-11-09 15:20 JST = 06:20 UTC。naive は JST ローカルとして扱う想定。
            _sess_event(conn, "turn.completed", datetime(2026, 11, 9, 15, 20, tzinfo=_JST), {"user_text": "お菓子作り"})
            _sess_event(conn, "turn.completed", datetime(2026, 11, 9, 11, 36), {"user_text": "起きた"})
            activity = worker._journal_activity(ctx, "test_ww", self._win_start, self._win_end, _JST)
            assert "お菓子作り" in activity and "起きた" in activity
        finally:
            conn.close()

    def test_turn_completed_includes_project_in_activity_line(self, tmp_path) -> None:
        """turn.completed 行には detail の project を時刻の後ろ・本文の先頭に [slug] で付ける。

        「活動」に仕事の内容と時間を混ぜる（m00447）ため、日記 LLM はどの
        プロジェクトの作業かを読める必要がある。空白・非文字列は付けない。
        """
        conn, worker, ctx = _journal_setup(tmp_path, [], self._body)
        try:
            _sess_event(
                conn,
                "turn.completed",
                datetime(2026, 11, 9, 21, 14, tzinfo=_JST),
                {"user_text": "root 権限を渡して", "assistant_text": "完了したわ", "project": "nous"},
            )
            _sess_event(
                conn,
                "turn.completed",
                datetime(2026, 11, 9, 22, 0, tzinfo=_JST),
                {"user_text": "おやすみ", "assistant_text": "おやすみなさい"},
            )
            _sess_event(
                conn,
                "turn.completed",
                datetime(2026, 11, 9, 22, 30, tzinfo=_JST),
                {"user_text": "雑談", "project": "   "},
            )
            _sess_event(
                conn,
                "turn.completed",
                datetime(2026, 11, 9, 22, 40, tzinfo=_JST),
                {"user_text": "雑談2", "project": {"a": 1}},
            )
            # 片側だけの発話行（user-only / assistant-only）も話者ラベルで読める。
            _sess_event(
                conn,
                "turn.completed",
                datetime(2026, 11, 9, 22, 50, tzinfo=_JST),
                {"assistant_text": "棚を片づけたわ"},
            )
            # 発話ゼロ（project だけ）の行は中身が無いので落とす。
            _sess_event(
                conn,
                "turn.completed",
                datetime(2026, 11, 9, 22, 55, tzinfo=_JST),
                {"project": "nous"},
            )
            activity = worker._journal_activity(ctx, "test_ww", self._win_start, self._win_end, _JST)
            assert activity.splitlines() == [
                "- 21:14 [nous] 相手の発話: root 権限を渡して / 私の発話: 完了したわ",
                "- 22:00 相手の発話: おやすみ / 私の発話: おやすみなさい",
                "- 22:30 相手の発話: 雑談",
                "- 22:40 相手の発話: 雑談2",
                "- 22:50 私の発話: 棚を片づけたわ",
            ]
        finally:
            conn.close()

    def test_session_started_without_detail_is_dropped(self, tmp_path) -> None:
        """情報ゼロの「セッション開始」行で営みの枠を埋めない。"""
        conn, worker, ctx = _journal_setup(tmp_path, [], self._body)
        try:
            _sess_event(conn, "session.started", datetime(2026, 11, 9, 9, 5, tzinfo=_JST), {})
            assert worker._journal_activity(ctx, "test_ww", self._win_start, self._win_end, _JST) == ""
        finally:
            conn.close()


class TestJournalKeepsExistingPage:
    """源記憶は物理削除されるので、２回目のサイクルは材料 0 件で回ってくる。"""

    _now = datetime(2026, 11, 9, 23, 0, tzinfo=_JST)

    def test_existing_page_is_not_overwritten_without_memories(self, tmp_path) -> None:
        """既存ページがあり、その日の記憶が 0 件なら書かない（瘀せた日記で上書きしない）。"""
        store = _store(tmp_path)
        store.write_page(
            f"journal-{_DAY}",
            f"{_DAY} の記録",
            "## やったこと\n\n- 前のサイクルで書いた本文",
            tags=("journal", "2026-11"),
        )
        conn, worker, ctx = _journal_setup(tmp_path, [], None)
        try:
            _sess_event(conn, "turn.completed", datetime(2026, 11, 9, 15, 20, tzinfo=_JST), {"user_text": "お菓子作り"})
            assert worker._compile_journal(ctx, "test_ww", store, self._now) == []
            page = _unwrap(store.read_page(f"journal-{_DAY}"))
            assert page.body.startswith("## やったこと\n\n- 前のサイクルで書いた本文")
        finally:
            conn.close()

    def test_journal_sources_are_deleted_after_cycle(self, tmp_path, monkeypatch) -> None:
        """日記が取り込んだ源記憶もサイクル末に物理削除される。"""
        import nous.domain.shared.time_utils as time_utils

        monkeypatch.setattr(time_utils, "get_now", lambda tz=None: self._now)
        memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        conn, worker, ctx = _journal_setup(tmp_path, memories, "## やったこと\n\n- 日記")
        try:
            worker._compile_persona(ctx, "test_ww")
            assert _store(tmp_path).read_page(f"journal-{_DAY}").is_ok
            assert _unwrap(SQLiteMemoryRepository(conn).find_by_key("a")) is None
        finally:
            conn.close()


class TestNoTopicSilence:
    """#45: 編纂対象 0 件のときに「何もしなかった」を 1 行残す。"""

    def test_records_skipped_and_never_calls_llm(self, tmp_path) -> None:
        conn, worker = _setup(tmp_path, [], llm=None, raise_exc=RuntimeError("llm must not be called"))
        try:
            summaries = [s for _t, s, _d in _event_rows(conn)]
            skips = [s for s in summaries if s.startswith("skipped: no topic")]
            assert len(skips) == 1, summaries
            assert "memories=0" in skips[0]
        finally:
            conn.close()

    def test_purges_obsolete_memories_before_find_all(self, tmp_path) -> None:
        """archived / tombstoned / consolidated は cycle 冒頭で物理削除され find_all に残らない。"""
        memories = [_mem(f"a{i}", tags=["project:nous"], lifecycle="archived") for i in range(2)]
        memories.append(_mem("t0", tags=["project:nous"], lifecycle="tombstoned"))
        gist = _mem("g0", tags=["project:nous"])
        gist.source_type = "consolidated"
        memories.append(gist)
        memories += [_mem("live1"), _mem("live2")]  # 未編纂の新着（inbox）
        conn, _worker = _setup(tmp_path, memories, llm=None)
        try:
            remaining = {m.key for m in _unwrap(SQLiteMemoryRepository(conn).find_all())}
            assert remaining == {"live1", "live2"}
            purged = [s for _t, s, _d in _event_rows(conn) if s.startswith("purged")]
            assert purged == ["purged 4 obsolete memories"], purged
            # purge -> find_all の順（残り 2 件で topic 選択が走る）
            skips = [s for _t, s, _d in _event_rows(conn) if s.startswith("skipped: no topic")]
            assert "memories=2" in skips[0] and "excluded=0" in skips[0]
        finally:
            conn.close()

    def test_gist_body_is_dumped_before_purge(self, tmp_path) -> None:
        """旧 gist は Wiki に本文が無いので、消す前に JSONL へ本文を退避する。"""
        gist = _mem("g0", tags=["project:nous"])
        gist.source_type = "consolidated"
        gist.content = "gist の要約本文"
        conn, _worker = _setup(tmp_path, [gist], llm=None)
        try:
            assert _unwrap(SQLiteMemoryRepository(conn).find_all()) == []
            dumped = list((tmp_path / "persona" / "test_ww" / "wiki" / "_purged").glob("gists-*.jsonl"))
            assert len(dumped) == 1
            rows = [json.loads(line) for line in dumped[0].read_text(encoding="utf-8").splitlines()]
            assert [r["key"] for r in rows] == ["g0"]
            assert rows[0]["content"] == "gist の要約本文"
        finally:
            conn.close()

    def test_gist_survives_when_dump_fails(self, tmp_path) -> None:
        """退避できなかったら gist は消さない（不可逆な loss を作らない）。"""
        gist = _mem("g0", tags=["project:nous"])
        gist.source_type = "consolidated"
        archived = _mem("a0", tags=["project:nous"], lifecycle="archived")
        conn, worker = _setup(tmp_path, [], llm=None)
        try:
            repo = SQLiteMemoryRepository(conn)
            repo.save(gist)
            repo.save(archived)
            worker._dump_gists = lambda *a, **k: False
            worker._compile_persona(SimpleNamespace(memory_repo=repo, connection=conn), "test_ww")
            remaining = {m.key for m in _unwrap(SQLiteMemoryRepository(conn).find_all())}
            assert remaining == {"g0"}
            warnings = [s for _t, s, _d in _event_rows(conn) if "gist purge skipped" in s]
            assert warnings == ["warning: gist purge skipped (dump failed)"]
        finally:
            conn.close()


class TestPromptRevisionContext:
    """#44: ページ本文と源記憶を文脈に戻さないと「現在形の嘘」が残る。"""

    _now = datetime(2026, 11, 13, 3, 0, tzinfo=_JST)

    def test_topic_page_gets_full_body_and_other_topic_gets_preview(self, tmp_path) -> None:
        """編纂対象 topic のページだけ本文を切らずに渡す（他 topic はプレビュー）。"""
        from nous.infrastructure.wiki.store import WikiStore

        store = WikiStore(tmp_path, "test_ww")
        long_body = "冒頭の説明。" + ("埋め草" * 400) + "末尾の古い記述。"
        store.write_page("project-nous-x", "x", long_body, project="nous", sources=("m1",))
        store.write_page("project-other-y", "y", long_body, project="other", sources=("m2",))
        conn, worker, _ctx = _journal_setup(tmp_path, [], None)
        try:
            prompt = worker._build_prompt("project-nous", [], store.list_pages(), self._now)
        finally:
            conn.close()
        assert "末尾の古い記述" in prompt  # 400 字プレビューでは落ちる位置
        assert '"slug": "project-other-y"' in prompt
        assert "preview" in prompt  # 別 topic はプレビューのまま

    def test_memories_carry_their_day(self, tmp_path) -> None:
        """記憶に when（書かれた日）を付ける。無いと LLM は新旧を判断できない。"""
        conn, worker, _ctx = _journal_setup(tmp_path, [], None)
        try:
            prompt = worker._build_prompt("project-nous", [_mem("m1")], [], self._now)
        finally:
            conn.close()
        assert '"when": "' in prompt

    def test_delete_sources_counts_each_key_once(self, tmp_path) -> None:
        """同じ key を 2 ページが引用しても、削除の計上は cycle 内で 1 回。"""
        conn, worker, ctx = _journal_setup(tmp_path, [], None)
        try:
            ctx.memory_repo.save(_mem("a0"))
            seen: set[str] = set()
            assert worker._delete_sources(ctx, "test_ww", ["a0"], seen) == 1
            assert worker._delete_sources(ctx, "test_ww", ["a0"], seen) == 0
            assert ctx.memory_repo.find_by_key("a0").value is None
        finally:
            conn.close()

    def test_stale_pages_are_named_with_their_age(self, tmp_path) -> None:
        """放置ページを `days_since_update` + ルールで必ず改訂させる（#44 案3）。"""
        from nous.infrastructure.wiki.store import WikiStore

        store = WikiStore(tmp_path, "test_ww")
        store.write_page("project-nous-old", "old", "本文", project="nous", sources=("m1",))
        conn, worker, _ctx = _journal_setup(tmp_path, [], None)
        try:
            later = self._now + timedelta(days=30)
            prompt = worker._build_prompt("project-nous", [], store.list_pages(), later)
        finally:
            conn.close()
        assert '"days_since_update": ' in prompt
        assert "以上のページは**今回必ず改訂する**" in prompt

    def test_revision_keeps_previous_sources(self, tmp_path) -> None:
        """改訂で sources から落ちた記憶が orphan 化しないよう、源は減らさない。"""
        from nous.infrastructure.wiki.store import WikiStore

        store = WikiStore(tmp_path, "test_ww")
        store.write_page("project-nous-x", "x", "本文", project="nous", sources=("old1", "old2"))
        conn, worker, _ctx = _journal_setup(tmp_path, [], None)
        try:
            cands = {
                "old1": _mem("old1", tags=["project:nous"]),
                "old2": _mem("old2", tags=["project:nous"]),
                "new1": _mem("new1", tags=["project:nous"]),
            }
            page = {"slug": "project-nous-x", "title": "x", "body": "新しい本文", "sources": ["new1"]}
            assert worker._apply_page(_ctx, "test_ww", store, "project-nous", page, cands, {"project-nous-x"}, set())
            assert set(_unwrap(store.read_page("project-nous-x")).sources) == {"new1", "old1", "old2"}
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# 日記の暮らし（2026-11-16 / kanban #8: 人物設定から活動を起こす）
# ---------------------------------------------------------------------------


class TestJournalLife:
    _now = datetime(2026, 11, 9, 23, 0, tzinfo=_JST)

    def _write_character(self, tmp_path, text: str | None = "ヘルタ。模擬宇宙を作っている。甘い物が好き。") -> None:
        if text is None:
            return
        d = tmp_path / "persona" / "test_ww"
        d.mkdir(parents=True, exist_ok=True)
        (d / "config.json").write_text(json.dumps({"system_prompt": text}), encoding="utf-8")

    def _off(self, worker) -> None:
        worker._cfg = worker._cfg.model_copy(update={"life_enabled": True, "journal_apply_state": False})

    def test_life_lines_are_merged_into_activity_in_clock_order(self, tmp_path) -> None:
        """生成した暮らしが実ログと同じ材料に時刻順で入る（日記本文にも渡る）。"""
        self._write_character(tmp_path)
        conn, worker, ctx = _journal_setup(tmp_path, [], None)
        self._off(worker)
        # 実ログの営みは session_events から取る。ここでは日記が「材料あり」で進むよう 1 行だけ与える。
        worker._journal_activity = lambda *a, **k: "- 15:20 お菓子を作った"
        prompts: list[str] = []

        def ask(prompt: str, boost: int = 0) -> str:
            prompts.append(prompt)
            if "暮らしの記録" in prompt:
                return "- 14:40 ラウンジで紅茶。砂糖を入れすぎた\n- 09:12 演算ユニットを検算"
            return "## 活動\n\n- 15:20 お菓子を作った"

        worker._ask_text = ask
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            journal_prompt = next(p for p in prompts if "の日記を Markdown で書いてください" in p)
            assert "09:12 演算ユニットを検算" in journal_prompt
            assert "14:40 ラウンジで紅茶" in journal_prompt
            assert journal_prompt.index("09:12") < journal_prompt.index("14:40 ラウンジ")
            assert [s for _t, s, _d in _event_rows(conn) if s.startswith("generated")] == ["generated 2 life lines"]
        finally:
            conn.close()

    def test_no_character_means_no_life_call(self, tmp_path) -> None:
        """設定が読めない人物に生活をでっち上げない（LLM も呼ばない）。"""
        conn, worker, ctx = _journal_setup(tmp_path, [], None)
        self._off(worker)
        worker._journal_activity = lambda *a, **k: "- 15:20 お菓子を作った"
        prompts: list[str] = []

        def ask(prompt: str, boost: int = 0) -> str:
            prompts.append(prompt)
            return "## 活動\n\n- 15:20 お菓子を作った"

        worker._ask_text = ask
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert not any("暮らしの記録" in p for p in prompts)
            assert [s for _t, s, _d in _event_rows(conn) if s.startswith("generated")] == []
        finally:
            conn.close()

    def test_life_disabled_is_not_called(self, tmp_path) -> None:
        self._write_character(tmp_path)
        conn, worker, ctx = _journal_setup(tmp_path, [], None)
        worker._journal_activity = lambda *a, **k: "- 15:20 お菓子を作った"
        worker._cfg = worker._cfg.model_copy(update={"life_enabled": False, "journal_apply_state": False})
        prompts: list[str] = []

        def ask(prompt: str, boost: int = 0) -> str:
            prompts.append(prompt)
            return "## 活動\n\n- 15:20 お菓子を作った"

        worker._ask_text = ask
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert not any("暮らしの記録" in p for p in prompts)
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# 明日やること（#63）
# ---------------------------------------------------------------------------

_BODY = "## 未解決\n\n- 論文の続きを書く"
_TOMORROW_JSON = json.dumps(
    {"tasks": [{"when": "09:30", "prompt": "論文の下書きを読み返す"}, {"when": "21:00", "prompt": "問いの答えを書く"}]},
    ensure_ascii=False,
)


class TestJournalStateIdempotence:
    """同じ slug の感情・体調反映を二度しない（kanban #88 B7）。"""

    def test_previous_instrumentation_does_not_leak(self, tmp_path) -> None:
        """前の呼び出しの計器が次の失敗イベントに載らない（kanban #88 B9）。"""
        _conn, worker, _ctx = _journal_setup(tmp_path, [], None, raise_exc=RuntimeError("boom"))
        worker._last_llm = {"finish_reason": "length"}
        with pytest.raises(RuntimeError):
            worker._ask_text("probe")
        assert worker._last_llm is None

    def test_marker_makes_the_second_application_skip(self, tmp_path) -> None:
        conn, worker, ctx = _journal_setup(tmp_path, [], None)
        try:
            assert worker._state_already_applied(ctx, "test_ww", "journal-2026-11-09") is False
            worker._record_event(
                ctx,
                "test_ww",
                "applied state emotion=joy",
                {"slug": "journal-2026-11-09"},
            )
            assert worker._state_already_applied(ctx, "test_ww", "journal-2026-11-09") is True
            # 別の日記は通常通り適用される
            assert worker._state_already_applied(ctx, "test_ww", "journal-2026-11-10") is False
        finally:
            conn.close()


class TestJournalTomorrow:
    """日記 → 明日やること → 既存スケジューラ（agent:task + cue:time）への登録。"""

    _now = datetime(2026, 11, 9, 23, 0, tzinfo=_JST)

    def _setup(self, tmp_path, memories=None, *, llm=(), cfg_update=None):
        if memories is None:
            memories = [_mem_at("a", datetime(2026, 11, 9, 10, 0, tzinfo=_JST))]
        conn, worker, ctx = _journal_setup(tmp_path, memories, None, cfg_update=cfg_update)
        ctx.memory_service = MemoryService(ctx.memory_repo)
        worker._ask_text = _fake_llm(list(llm))
        return conn, worker, ctx

    @staticmethod
    def _tasks(ctx) -> list[Memory]:
        found = ctx.memory_service.get_by_tags([AGENT_TASK_TAG])
        assert isinstance(found, Success)
        return sorted(found.value, key=lambda m: m.content)

    def test_tasks_are_scheduled_with_cue_tags(self, tmp_path) -> None:
        """2 件が agent:task + cue:time + journal:todo 付きで、時刻も正しく登録される。"""
        conn, worker, ctx = self._setup(tmp_path, llm=[_BODY, _TOMORROW_JSON])
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            tasks = self._tasks(ctx)
            assert [m.content for m in tasks] == ["問いの答えを書く", "論文の下書きを読み返す"]
            assert set(tasks[1].tags) >= {"agent:task", "cue:time:2026-11-10T09:30:00+09:00", "journal:todo"}
            assert set(tasks[0].tags) >= {"agent:task", "cue:time:2026-11-10T21:00:00+09:00", "journal:todo"}
            events = [(t, d) for t, _s, d in _event_rows(conn) if t == "journal.tomorrow"]
            assert [d["tasks"][0]["when"] for _t, d in events] == ["2026-11-10T09:30+09:00"]
        finally:
            conn.close()

    def test_past_clock_rolls_to_next_day(self, tmp_path) -> None:
        """now より前の時刻は翌日にする（過去の予定を作らない）。"""
        conn, worker, ctx = self._setup(
            tmp_path, llm=[_BODY, json.dumps({"tasks": [{"when": "01:00", "prompt": "早朝の続き"}]})]
        )
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert set(self._tasks(ctx)[0].tags) >= {"cue:time:2026-11-10T01:00:00+09:00"}
        finally:
            conn.close()

    def test_existing_task_with_same_content_is_skipped(self, tmp_path) -> None:
        """既存の agent:task と同じ本文は登録しない（予定は日記の材料にはならない）。"""
        seed = _mem_at(
            "t1", datetime(2026, 11, 9, 10, 0, tzinfo=_JST), tags=[AGENT_TASK_TAG, "cue:time:2026-11-10T09:30"]
        )
        seed.content = "論文の下書きを読み返す"
        day = _mem_at("a", datetime(2026, 11, 9, 12, 0, tzinfo=_JST))
        conn, worker, ctx = self._setup(tmp_path, [seed, day], llm=[_BODY, _TOMORROW_JSON])
        try:
            assert worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now) == ["a"]
            assert [m.content for m in self._tasks(ctx)] == ["問いの答えを書く", "論文の下書きを読み返す"]
            assert [m.key for m in self._tasks(ctx) if m.content == "論文の下書きを読み返す"] == ["t1"]
        finally:
            conn.close()

    def test_invalid_json_registers_nothing(self, tmp_path) -> None:
        """壊れた JSON でも例外を出さず、登録もしない（日記は成功のまま）。"""
        conn, worker, ctx = self._setup(tmp_path, llm=[_BODY, "{壊れた"])
        try:
            assert worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now) == ["a"]
            assert _store(tmp_path).read_page(f"journal-{_DAY}").is_ok
            assert self._tasks(ctx) == []
            assert [t for t, _s, _d in _event_rows(conn) if t == "journal.tomorrow"] == []
            assert worker._cycle_errors == 0
            # 失敗は諦めず監査に残す（error: ではなく warning:）。
            assert f"warning: tomorrow tasks is not JSON ({self._now.date()})" in [s for _t, s, _d in _event_rows(conn)]
        finally:
            conn.close()

    def test_empty_tasks_registers_nothing(self, tmp_path) -> None:
        conn, worker, ctx = self._setup(tmp_path, llm=[_BODY, json.dumps({"tasks": []})])
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert self._tasks(ctx) == []
            assert [t for t, _s, _d in _event_rows(conn) if t == "journal.tomorrow"] == []
        finally:
            conn.close()

    def test_disabled_does_not_call_llm(self, tmp_path) -> None:
        conn, worker, ctx = self._setup(tmp_path, llm=[_BODY], cfg_update={"journal_tomorrow_tasks": False})
        prompts: list[str] = []

        def ask(prompt: str, boost: int = 0) -> str:
            prompts.append(prompt)
            return _BODY

        worker._ask_text = ask
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert len(prompts) == 1
            assert self._tasks(ctx) == []
        finally:
            conn.close()

    def test_running_twice_registers_once(self, tmp_path) -> None:
        """同日 2 回走っても 2 重登録しない（既存予定を読む経路で防ぐ）。"""
        conn, worker, ctx = self._setup(tmp_path, llm=[_BODY, _TOMORROW_JSON, _BODY, _TOMORROW_JSON])
        try:
            store = _store(tmp_path)
            worker._compile_journal(ctx, "test_ww", store, self._now)
            worker._compile_journal(ctx, "test_ww", store, self._now)
            assert len(self._tasks(ctx)) == 2
            assert [t for t, _s, _d in _event_rows(conn) if t == "journal.tomorrow"] == ["journal.tomorrow"]
        finally:
            conn.close()

    def test_due_agent_task_is_picked_up_by_scheduler(self, tmp_path) -> None:
        """登録した予定は既存スケジューラ（ProspectiveWorker の照合）が期限ちょうどで拾える。"""
        from nous.domain.memory.cue import parse_time_cues

        conn, worker, ctx = self._setup(tmp_path, llm=[_BODY, _TOMORROW_JSON])
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert [m.content for m in due_agent_tasks(self._tasks(ctx), now=self._now)] == []
            for task in self._tasks(ctx):
                due = parse_time_cues(task)[0]
                assert [m.key for m in due_agent_tasks([task], now=due)] == [task.key]
        finally:
            conn.close()

    def test_done_task_is_not_scheduled_again(self, tmp_path) -> None:
        """実行済み（_finish が agent:task を外した）の予定を再登録しない（journal:todo で防ぐ）。"""
        conn, worker, ctx = self._setup(tmp_path, llm=[_BODY, _TOMORROW_JSON, _BODY, _TOMORROW_JSON])
        try:
            store = _store(tmp_path)
            worker._compile_journal(ctx, "test_ww", store, self._now)
            task = self._tasks(ctx)[0]
            # 本番の _finish（prospective_worker.py:177-181）と同じ経路でタグを落とす。
            ctx.memory_service.update_memory(task.key, tags=done_tags(task, None))
            todo = ctx.memory_service.get_by_tags([_TODO_TAG])
            assert isinstance(todo, Success)
            assert all(AGENT_TASK_TAG not in m.tags for m in todo.value if m.key == task.key)
            before = len(self._tasks(ctx))
            worker._compile_journal(ctx, "test_ww", store, self._now)
            assert len(self._tasks(ctx)) == before == 1
            assert [t for t, _s, _d in _event_rows(conn) if t == "journal.tomorrow"] == ["journal.tomorrow"]
        finally:
            conn.close()

    def test_done_task_older_than_retry_window_is_still_skipped(self, tmp_path) -> None:
        done = _mem_at("t9", self._now - timedelta(hours=25), tags=[_TODO_TAG])
        done.content = "論文の下書きを読み返す"
        day = _mem_at("a", datetime(2026, 11, 9, 12, 0, tzinfo=_JST))
        conn, worker, ctx = self._setup(tmp_path, [done, day], llm=[_BODY, _TOMORROW_JSON])
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert [m.content for m in self._tasks(ctx)] == ["問いの答えを書く"]
        finally:
            conn.close()

    def test_duplicate_prompts_in_one_response_registers_once(self, tmp_path) -> None:
        """同じ本文が 2 件返っても 1 件だけ登録する（バッチ内の重複除去）。"""
        dup = json.dumps(
            {
                "tasks": [
                    {"when": "09:30", "prompt": "論文の下書きを読み返す"},
                    {"when": "18:00", "prompt": "論文の下書きを読み返す "},
                ]
            },
            ensure_ascii=False,
        )
        conn, worker, ctx = self._setup(tmp_path, llm=[_BODY, dup])
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert [m.content for m in self._tasks(ctx)] == ["論文の下書きを読み返す"]
        finally:
            conn.close()

    def test_duplicate_window_boundary(self, tmp_path) -> None:
        """重複窓はちょうど 48 時間まで（30 分後のリトライで閉じない幅）で、超えたら再登録する。"""
        for age, expected in (
            (timedelta(hours=48), ["問いの答えを書く"]),
            (timedelta(hours=48, minutes=1), ["問いの答えを書く", "論文の下書きを読み返す"]),
        ):
            done = _mem_at(f"t{age.total_seconds()}", self._now - age, tags=[_TODO_TAG])
            done.content = "論文の下書きを読み返す"
            day = _mem_at("a", datetime(2026, 11, 9, 12, 0, tzinfo=_JST))
            case_dir = tmp_path / str(int(age.total_seconds()))
            conn, worker, ctx = self._setup(case_dir, [done, day], llm=[_BODY, _TOMORROW_JSON])
            try:
                worker._compile_journal(ctx, "test_ww", _store(case_dir), self._now)
                assert [m.content for m in self._tasks(ctx)] == expected
            finally:
                conn.close()

    def test_pending_task_is_not_a_journal_source(self, tmp_path) -> None:
        """未実行の予定は日記の sources にしない（消化されて発火前に消えない）。"""
        # 予定の created_at は実時計なので、窓が実日付になるよう now を 23:00 に固定する。
        # 窓は [当日 00:00, 23:00) なので、材料は窓内の 12:00 に置く。
        real_now = datetime.now(_JST).replace(hour=12, minute=0, second=0, microsecond=0)
        task = _mem_at("t1", real_now, tags=[AGENT_TASK_TAG, _TODO_TAG])
        task.content = "問いの答えを書く"
        conn, worker, ctx = self._setup(
            tmp_path, [task, _mem_at("a", real_now)], llm=[_BODY, json.dumps({"tasks": []})]
        )
        try:
            store = _store(tmp_path)
            worker._compile_journal(ctx, "test_ww", store, real_now.replace(hour=23))
            page = store.read_page(f"journal-{real_now.date().isoformat()}")
            assert isinstance(page, Success)
            assert task.key not in page.value.sources
            found = ctx.memory_repo.find_by_key(task.key)
            assert isinstance(found, Success) and found.value is not None
        finally:
            conn.close()

    def test_only_pending_task_day_still_writes_journal(self, tmp_path) -> None:
        """記憶が未実行の予定だけの日でも日記を書く（早期 return で日記が抜けない）。"""
        real_now = datetime.now(_JST).replace(hour=12, minute=0, second=0, microsecond=0)
        task = _mem_at("t1", real_now, tags=[AGENT_TASK_TAG, _TODO_TAG])
        conn, worker, ctx = self._setup(tmp_path, [task], llm=[_BODY, json.dumps({"tasks": []})])
        try:
            store = _store(tmp_path)
            worker._compile_journal(ctx, "test_ww", store, real_now.replace(hour=23))
            assert store.read_page(f"journal-{real_now.date().isoformat()}").is_ok
        finally:
            conn.close()

    def test_limit_caps_registrations(self, tmp_path) -> None:
        """LLM が上限を超えて返しても journal_tomorrow_max 件までしか登録しない。"""
        four = json.dumps(
            {"tasks": [{"when": f"{h:02d}:00", "prompt": f"予定 {h:02d}"} for h in (9, 12, 15, 18)]}, ensure_ascii=False
        )
        conn, worker, ctx = self._setup(tmp_path, llm=[_BODY, four], cfg_update={"journal_tomorrow_max": 3})
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert [m.content for m in self._tasks(ctx)] == ["予定 09", "予定 12", "予定 15"]
        finally:
            conn.close()

    def test_invalid_times_are_rejected(self, tmp_path) -> None:
        """24:00・桁不足・空・数値の when は登録しない（正しい 1 件だけ通す）。"""
        mixed = json.dumps(
            {
                "tasks": [
                    {"when": "24:00", "prompt": "範囲外"},
                    {"when": "9:5", "prompt": "桁不足"},
                    {"when": "", "prompt": "空"},
                    {"when": 930, "prompt": "数値"},
                    {"when": "09:30", "prompt": "正しい"},
                ]
            },
            ensure_ascii=False,
        )
        conn, worker, ctx = self._setup(tmp_path, llm=[_BODY, mixed])
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            assert [m.content for m in self._tasks(ctx)] == ["正しい"]
        finally:
            conn.close()

    def test_lookup_failure_registers_nothing_and_warns(self, tmp_path) -> None:
        """既存予定が読めないなら重複を作らないため登録しない（fail-closed）＋ 監査に 1 行。"""
        conn, worker, ctx = self._setup(tmp_path, llm=[_BODY, _TOMORROW_JSON])
        ctx.memory_service.get_by_tags = MagicMock(return_value=Failure("db down"))
        try:
            worker._compile_journal(ctx, "test_ww", _store(tmp_path), self._now)
            # 既存予定を読めないまま登録しない（agent:task の記憶が 1 件も増えない）。
            all_mem = ctx.memory_repo.find_all()
            assert isinstance(all_mem, Success)
            assert [m for m in all_mem.value if AGENT_TASK_TAG in m.tags] == []
            rows = _event_rows(conn)
            assert [s for _t, s, _d in rows if s.startswith("warning: tomorrow tasks")] == [
                "warning: tomorrow tasks skipped (lookup failed): db down"
            ]
            assert [t for t, _s, _d in rows if t == "journal.tomorrow"] == []
        finally:
            conn.close()


def test_parse_life_keeps_only_well_formed_lines() -> None:
    from nous.application.wiki.journal import _parse_life

    raw = "- 9:12 研究\n- 24:00 無効\n- 9:12 研究\n説明\n- 14:40 紅茶"
    assert _parse_life(raw, 10) == ["- 09:12 研究", "- 14:40 紅茶"]
    assert len(_parse_life(raw, 1)) == 1


def test_merge_activity_sorts_by_clock_and_keeps_unknown_last() -> None:
    from nous.application.wiki.journal import _merge_activity

    merged = _merge_activity("- 15:20 会話", "- 09:12 研究\n- 14:40 紅茶\n- 時刻なし")
    assert merged.splitlines() == ["- 09:12 研究", "- 14:40 紅茶", "- 15:20 会話", "- 時刻なし"]


def test_compile_is_serialized_per_persona() -> None:
    """定刻サイクルと手動 API が同じ topic を同時に書かない（kanban #82 B5）。"""
    from unittest.mock import MagicMock

    from nous.application.workers import wiki_worker

    calls: list[str] = []

    def _fake_unlocked(self, ctx, persona: str) -> None:
        calls.append(persona)

    # del で消すと本物のメソッドまで失う（後続テストが落ちる）。元を取り置きして戻す。
    original = wiki_worker.WikiWorker._compile_persona_unlocked
    wiki_worker.WikiWorker._compile_persona_unlocked = _fake_unlocked  # type: ignore[method-assign]
    try:
        worker = wiki_worker.WikiWorker(MagicMock())
        lock = wiki_worker._compile_lock("herta")
        assert lock.acquire(blocking=False)
        try:
            worker._compile_persona(MagicMock(), "herta")
            assert calls == []  # 先に走っている人は待たずに降りる
        finally:
            lock.release()

        worker._compile_persona(MagicMock(), "herta")
        assert calls == ["herta"]
    finally:
        wiki_worker.WikiWorker._compile_persona_unlocked = original  # type: ignore[method-assign]
