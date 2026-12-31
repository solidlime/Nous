"""ドリーミング関係抽出（wiki ページ → オントロジー）の単体テスト。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from nous.application.wiki.relations import (
    SEED_RELATION_TYPES,
    build_relation_prompt,
    parse_relation_response,
)
from nous.application.workers.wiki_worker import WikiWorker
from nous.domain.shared.errors import RepositoryError
from nous.domain.shared.result import Failure, Success
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository
from nous.infrastructure.sqlite.relation_repo import SQLiteRelationRepository
from nous.infrastructure.wiki.store import WikiStore


def _settings(tmp_path, **cfg):
    from nous.config.settings import WikiConfig

    s = MagicMock()
    s.wiki = WikiConfig(enabled=True, **cfg)
    s.data_root = str(tmp_path)
    return s


class FakeRelationRepo:
    def __init__(self, *, hashes=None, declare_fail=None, types=None):
        self.hashes = dict(hashes or {})
        self.types = list(types or [])
        self.declare_fail = set(declare_fail or ())
        self.declared_types: list[tuple[str, dict]] = []
        self.relations: list[tuple[str, str, str, dict]] = []
        self.marks: list[tuple[str, str, int]] = []

    def list_relation_types(self):
        return Success(self.types)

    def declare_relation_type(self, name, **kwargs):
        self.declared_types.append((name, kwargs))
        return Success({"name": name})

    def get_extraction_hashes(self):
        return Success(self.hashes)

    def declare_relation(self, subject, predicate, object_, **kwargs):
        self.relations.append((subject, predicate, object_, kwargs))
        if (subject, predicate, object_) in self.declare_fail:
            return Failure(RepositoryError("boom"))
        return Success({})

    def mark_extraction(self, source, content_hash, facts_added=0):
        self.marks.append((source, content_hash, facts_added))
        self.hashes[source] = content_hash
        return Success(None)


def _write_page(tmp_path, persona, slug, title, body="本文"):
    store = WikiStore(tmp_path, persona)
    res = store.write_page(slug, title, body)
    assert isinstance(res, Success), res
    return store


def _hash_of(worker, store, slug):
    page = next(p for p in store.list_pages() if p.slug == slug)
    return worker._page_content_hash(page)


def _facts_json(*facts):
    import json

    return json.dumps({"facts": [{"subject": s, "predicate": p, "object": o} for s, p, o in facts]}, ensure_ascii=False)


# ---------------------------------------------------------------------------
# パーサ・プロンプト
# ---------------------------------------------------------------------------


class TestParser:
    def test_code_fenced_json_accepted(self):
        text = '説明です\n```json\n{"facts":[{"subject":"Nous","predicate":"uses","object":"SQLite"}]}\n```'
        assert parse_relation_response(text) == [("Nous", "uses", "SQLite")]

    def test_missing_facts_and_non_list_raise(self):
        with pytest.raises(ValueError):
            parse_relation_response('{"other": []}')
        with pytest.raises(ValueError):
            parse_relation_response('{"facts": "nope"}')

    def test_invalid_items_skipped(self):
        text = (
            '{"facts":['
            '"not-a-dict",'
            '{"subject":"","predicate":"uses","object":"x"},'
            '{"subject":"a","predicate":"unknown","object":"b"},'
            '{"subject":"Same","predicate":"part_of","object":"Same"},'
            '{"subject":123,"predicate":"uses","object":"x"},'
            '{"subject":"  Nous  ","predicate":" USES ","object":"  SQLite  "}'
            "]}"
        )
        assert parse_relation_response(text) == [("Nous", "uses", "SQLite")]

    def test_dedup_and_limit(self):
        dup = '{"facts":[{"subject":"a","predicate":"uses","object":"b"},{"subject":" a ","predicate":"uses","object":"b"}]}'
        assert parse_relation_response(dup) == [("a", "uses", "b")]
        items = ",".join(f'{{"subject":"s{i}","predicate":"uses","object":"o{i}"}}' for i in range(20))
        out = parse_relation_response('{"facts":[' + items + "]}")
        assert len(out) == 12
        assert len(parse_relation_response('{"facts":[' + items + "]}", max_facts=3)) == 3

    def test_prompt_puts_page_last(self):
        from nous.infrastructure.wiki.store import WikiPage

        page = WikiPage(slug="s", title="タイトルX", body="本文Y" * 3000)
        prompt = build_relation_prompt(page)
        assert prompt.rstrip().endswith("本文Y" * 100)  # 6000 字で切られる
        assert "タイトルX" in prompt
        assert prompt.index("許可述語") < prompt.index("タイトルX")


# ---------------------------------------------------------------------------
# シード関係型
# ---------------------------------------------------------------------------


class TestSeedTypes:
    def test_declare_twice_is_idempotent_and_fields_match(self, sqlite_conn, tmp_path):
        repo = SQLiteRelationRepository(sqlite_conn)
        worker = WikiWorker(_settings(tmp_path))
        ctx = SimpleNamespace(relation_repo=repo)
        worker._ensure_seed_relation_types(ctx)
        first = repo.list_relation_types()
        assert isinstance(first, Success)
        types_after_first = first.value
        worker._ensure_seed_relation_types(ctx)
        listed = repo.list_relation_types()
        assert isinstance(listed, Success)
        types = listed.value
        assert len(types) == len(types_after_first) == 11

        names = {t["name"] for t in types}
        assert {"related_to", "part_of", "uses", "depends_on", "member_of", "located_in"} <= names
        assert {"has_part", "used_by", "depended_on_by", "has_member", "contains"} <= names
        by_name = {t["name"]: t for t in types}
        assert by_name["part_of"]["transitive"] is True
        assert by_name["related_to"]["symmetric"] is True
        assert by_name["part_of"]["inverse_of"] == "has_part"
        assert by_name["has_part"]["inverse_of"] is None

    def test_seed_order_has_plain_inverses_first(self):
        names = [str(s["name"]) for s in SEED_RELATION_TYPES]
        for spec in SEED_RELATION_TYPES:
            inverse = spec.get("inverse_of")
            if inverse:
                assert names.index(str(inverse)) < names.index(str(spec["name"]))


# ---------------------------------------------------------------------------
# worker 抽出
# ---------------------------------------------------------------------------


class TestExtractRelations:
    def test_topic_pages_before_journal_and_cap(self, tmp_path, monkeypatch):
        persona = "p1"
        store = _write_page(tmp_path, persona, "journal-2026-01-01", "日記", "日記本文")
        _write_page(tmp_path, persona, "z-topic", "Zトピック", "z本体")
        _write_page(tmp_path, persona, "a-topic", "Aトピック", "a本体")
        repo = FakeRelationRepo()
        worker = WikiWorker(_settings(tmp_path, relation_extract_pages_per_cycle=2))
        calls = []

        def fake_ask(prompt, boost=0):
            calls.append(prompt)
            return '{"facts":[]}'

        monkeypatch.setattr(worker, "_ask_text", fake_ask)
        ctx = SimpleNamespace(relation_repo=repo)
        out = worker._extract_relations(ctx, persona, store, __import__("datetime").datetime.now())
        assert out["pages"] == 2
        assert out["remaining"] == 1
        assert "Aトピック" in calls[0] and "Zトピック" in calls[1]
        assert all("日記" not in c for c in calls)
        # 0 件でも mark される
        assert [m[0] for m in repo.marks] == ["wiki:a-topic", "wiki:z-topic"]
        assert all(m[2] == 0 for m in repo.marks)

    def test_changed_hash_only_and_evidence_merge_active(self, tmp_path, monkeypatch):
        persona = "p2"
        store = _write_page(tmp_path, persona, "page-a", "A", "本体A")
        _write_page(tmp_path, persona, "page-b", "B", "本体B")
        worker = WikiWorker(_settings(tmp_path))
        hash_a = _hash_of(worker, store, "page-a")
        repo = FakeRelationRepo(hashes={"wiki:page-a": hash_a})
        calls = []

        def fake_ask(prompt, boost=0):
            calls.append(prompt)
            return _facts_json(("Nous", "uses", "SQLite"), ("SQLite", "part_of", "Nous"))

        monkeypatch.setattr(worker, "_ask_text", fake_ask)
        ctx = SimpleNamespace(relation_repo=repo)
        out = worker._extract_relations(ctx, persona, store, __import__("datetime").datetime.now())
        assert out == {
            "pages": 1,
            "facts": 2,
            "failed": 0,
            "errors": 0,
            "aborted": False,
            "remaining": 0,
        }
        assert len(calls) == 1 and "B" in calls[0]
        assert repo.relations[0][:3] == ("Nous", "uses", "SQLite")
        assert repo.relations[0][3] == {"evidence": ["wiki:page-b"], "merge_active": True}
        assert repo.marks == [("wiki:page-b", _hash_of(worker, store, "page-b"), 2)]

    def test_parse_failure_not_marked_and_next_page_continues(self, tmp_path, monkeypatch):
        persona = "p3"
        store = _write_page(tmp_path, persona, "a-bad", "BAD", "bad本体")
        _write_page(tmp_path, persona, "b-good", "GOOD", "good本体")
        repo = FakeRelationRepo()
        worker = WikiWorker(_settings(tmp_path))

        def fake_ask(prompt, boost=0):
            if "BAD" in prompt:
                return "not json at all"
            return _facts_json(("X", "uses", "Y"))

        monkeypatch.setattr(worker, "_ask_text", fake_ask)
        out = worker._extract_relations(
            SimpleNamespace(relation_repo=repo), persona, store, __import__("datetime").datetime.now()
        )
        assert out["pages"] == 1
        assert [m[0] for m in repo.marks] == ["wiki:b-good"]

    def test_llm_none_retries_boost_and_does_not_mark(self, tmp_path, monkeypatch):
        persona = "p4"
        store = _write_page(tmp_path, persona, "a-page", "A", "本体")
        _write_page(tmp_path, persona, "b-page", "B", "本体B")
        repo = FakeRelationRepo()
        worker = WikiWorker(_settings(tmp_path))
        seen = []

        def fake_ask(prompt, boost=0):
            seen.append((prompt, boost))
            worker._last_llm = {"stream_error": False, "truncated": False}
            if "A" in prompt:
                return None
            return _facts_json(("X", "uses", "Y"))

        monkeypatch.setattr(worker, "_ask_text", fake_ask)
        out = worker._extract_relations(
            SimpleNamespace(relation_repo=repo), persona, store, __import__("datetime").datetime.now()
        )
        assert [b for p, b in seen if "A" in p] == [0, 1]
        assert "wiki:a-page" not in [m[0] for m in repo.marks]
        assert [m[0] for m in repo.marks] == ["wiki:b-page"]
        assert out["pages"] == 1
        assert out["errors"] == 1
        assert out["aborted"] is False

    def test_llm_stream_error_breaks_loop(self, tmp_path, monkeypatch):
        persona = "p5"
        store = _write_page(tmp_path, persona, "a-page", "A", "本体A")
        _write_page(tmp_path, persona, "b-page", "B", "本体B")
        repo = FakeRelationRepo()
        worker = WikiWorker(_settings(tmp_path))
        seen = []

        def fake_ask(prompt, boost=0):
            seen.append(prompt)
            worker._last_llm = {"stream_error": True, "truncated": False}
            return None

        monkeypatch.setattr(worker, "_ask_text", fake_ask)
        out = worker._extract_relations(
            SimpleNamespace(relation_repo=repo), persona, store, __import__("datetime").datetime.now()
        )
        assert len(seen) == 2  # first page retry 1 回で break
        assert out["pages"] == 0
        assert out["aborted"] is True
        assert repo.marks == []

    def test_declare_failure_continues_other_facts(self, tmp_path, monkeypatch):
        persona = "p6"
        store = _write_page(tmp_path, persona, "a-page", "A", "本体")
        repo = FakeRelationRepo(declare_fail={("NOU", "uses", "bad")})
        worker = WikiWorker(_settings(tmp_path))

        def fake_ask(prompt, boost=0):
            return _facts_json(("NOU", "uses", "bad"), ("Nou", "uses", "Good"))

        monkeypatch.setattr(worker, "_ask_text", fake_ask)
        out = worker._extract_relations(
            SimpleNamespace(relation_repo=repo), persona, store, __import__("datetime").datetime.now()
        )
        assert out["facts"] == 1 and out["failed"] == 1
        assert repo.marks[0][2] == 1

    def test_truncated_first_page_does_not_block_second_page(self, tmp_path, monkeypatch):
        persona = "p_trunc"
        store = _write_page(tmp_path, persona, "a-page", "A", "本体A")
        _write_page(tmp_path, persona, "b-page", "B", "本体B")
        repo = FakeRelationRepo()
        worker = WikiWorker(_settings(tmp_path))

        def fake_ask(prompt, boost=0):
            if "A" in prompt:
                worker._last_llm = {"stream_error": False, "truncated": True}
                return None
            return _facts_json(("X", "uses", "Y"))

        monkeypatch.setattr(worker, "_ask_text", fake_ask)
        out = worker._extract_relations(
            SimpleNamespace(relation_repo=repo), persona, store, __import__("datetime").datetime.now()
        )
        assert out["pages"] == 1
        assert out["errors"] == 1
        assert out["aborted"] is False
        assert [m[0] for m in repo.marks] == ["wiki:b-page"]

    def test_stream_error_aborts_without_touching_later_pages(self, tmp_path, monkeypatch):
        persona = "p_abort"
        store = _write_page(tmp_path, persona, "a-page", "A", "本体A")
        _write_page(tmp_path, persona, "b-page", "B", "本体B")
        repo = FakeRelationRepo()
        worker = WikiWorker(_settings(tmp_path))
        seen = []

        def fake_ask(prompt, boost=0):
            seen.append(prompt)
            worker._last_llm = {"stream_error": True, "truncated": False}
            return None

        monkeypatch.setattr(worker, "_ask_text", fake_ask)
        out = worker._extract_relations(
            SimpleNamespace(relation_repo=repo), persona, store, __import__("datetime").datetime.now()
        )
        assert len(seen) == 2
        assert out["aborted"] is True
        assert out["pages"] == 0
        assert repo.marks == []

    def test_all_declare_fail_not_marked_and_empty_facts_marked(self, tmp_path, monkeypatch):
        persona = "p_decl"
        store = _write_page(tmp_path, persona, "a-page", "A", "本体A")
        _write_page(tmp_path, persona, "b-page", "B", "本体B")
        repo = FakeRelationRepo(declare_fail={("NOU", "uses", "bad")})
        worker = WikiWorker(_settings(tmp_path))

        def fake_ask(prompt, boost=0):
            if "A" in prompt:
                return _facts_json(("NOU", "uses", "bad"))
            return _facts_json()

        monkeypatch.setattr(worker, "_ask_text", fake_ask)
        out = worker._extract_relations(
            SimpleNamespace(relation_repo=repo), persona, store, __import__("datetime").datetime.now()
        )
        assert out["pages"] == 1
        assert out["failed"] == 1
        assert out["errors"] == 1
        assert [m[0] for m in repo.marks] == ["wiki:b-page"]
        assert repo.marks[0][2] == 0

    def test_disabled_noop(self, tmp_path, monkeypatch):
        persona = "p7"
        store = _write_page(tmp_path, persona, "a-page", "A", "本体")
        repo = FakeRelationRepo()
        worker = WikiWorker(_settings(tmp_path, relation_extract_enabled=False))
        called = []

        def fake_ask(prompt, boost=0):
            called.append(prompt)
            return '{"facts":[]}'

        monkeypatch.setattr(worker, "_ask_text", fake_ask)
        out = worker._extract_relations(
            SimpleNamespace(relation_repo=repo), persona, store, __import__("datetime").datetime.now()
        )
        assert out == {
            "pages": 0,
            "facts": 0,
            "failed": 0,
            "errors": 0,
            "aborted": False,
            "remaining": 0,
        }
        assert called == []
        assert repo.marks == []


# ---------------------------------------------------------------------------
# 配線（_compile_persona_unlocked 経由）
# ---------------------------------------------------------------------------


def test_compile_persona_unlocked_runs_extraction_and_records_event(tmp_path):
    conn = SQLiteConnection(data_dir=str(tmp_path), persona="test_rel")
    conn.initialize_schema()
    try:
        memory_repo = SQLiteMemoryRepository(conn)
        relation_repo = SQLiteRelationRepository(conn)
        WikiStore(tmp_path, "test_rel").write_page("project-nous-page", "Nous のページ", "Nous は SQLite を使う。")
        ctx = SimpleNamespace(memory_repo=memory_repo, relation_repo=relation_repo, connection=conn)
        worker = WikiWorker(_settings(tmp_path))
        worker._cfg = worker._cfg.model_copy(update={"journal_enabled": False})
        worker.vector_enabled = False
        worker._ask_text = lambda prompt, boost=0: '{"facts":[{"subject":"Nous","predicate":"uses","object":"SQLite"}]}'

        worker._compile_persona_unlocked(ctx, "test_rel")

        hashes = relation_repo.get_extraction_hashes()
        assert isinstance(hashes, Success)
        assert "wiki:project-nous-page" in hashes.value
        rows = (
            conn.get_memory_db()
            .execute("SELECT event_type, summary, detail FROM session_events WHERE event_type = 'wiki.relations'")
            .fetchall()
        )
        assert rows
        assert "relations extracted: 1 pages, 1 facts" in rows[0]["summary"]
    finally:
        conn.close()


class TestExtractRelationsPersona:
    def test_manual_path_loads_chat_config_and_reaches_llm(self, tmp_path, monkeypatch):
        from unittest.mock import patch

        from nous.application.wiki.llm_target import resolve_llm
        from nous.config.settings import WikiConfig

        persona = "p_manual"
        store = _write_page(tmp_path, persona, "a-page", "A", "本体A")
        repo = FakeRelationRepo()
        settings = _settings(tmp_path)
        settings.wiki = WikiConfig(enabled=True)
        worker = WikiWorker(settings)
        chat = SimpleNamespace(provider="openai", api_key="sk-test", base_url="http://localhost:9", model="m")
        seen = []

        def fake_ask(prompt, boost=0):
            _p, _m, key, base_url = resolve_llm(worker._cfg, worker._settings, worker._chat_config)
            seen.append((key, base_url))
            return _facts_json(("X", "uses", "Y"))

        monkeypatch.setattr(WikiConfig, "get_effective_api_key", lambda self, settings: "")
        monkeypatch.setattr(worker, "_ask_text", fake_ask)
        with patch(
            "nous.domain.config.chat_config.ChatConfigFileRepository.get",
            return_value=chat,
        ):
            out = worker._extract_relations_persona(SimpleNamespace(relation_repo=repo), persona)
        assert out["pages"] == 1
        assert seen == [("sk-test", "http://localhost:9")]
        assert [m[0] for m in repo.marks] == ["wiki:a-page"]
        assert store is not None

    def test_manual_path_skips_cleanly_while_lock_held(self, tmp_path, monkeypatch):
        from unittest.mock import patch

        from nous.application.workers.wiki_worker import _compile_lock

        persona = "p_locked"
        _write_page(tmp_path, persona, "a-page", "A", "本体")
        repo = FakeRelationRepo()
        worker = WikiWorker(_settings(tmp_path))
        called = []

        def fake_ask(prompt, boost=0):
            called.append(prompt)
            return _facts_json(("X", "uses", "Y"))

        monkeypatch.setattr(worker, "_ask_text", fake_ask)
        ctx = SimpleNamespace(relation_repo=repo)
        with patch(
            "nous.domain.config.chat_config.ChatConfigFileRepository.get",
            return_value=SimpleNamespace(provider="openai", api_key="k", base_url="", model="m"),
        ):
            lock = _compile_lock(persona)
            assert lock.acquire(blocking=False)
            try:
                out = worker._extract_relations_persona(ctx, persona)
            finally:
                lock.release()
            assert out["pages"] == 0
            assert out["aborted"] is False
            assert called == []
            assert repo.marks == []
            out2 = worker._extract_relations_persona(ctx, persona)
            assert out2["pages"] == 1
            assert called and repo.marks


def test_compile_records_audit_event_when_only_errors(tmp_path):
    conn = SQLiteConnection(data_dir=str(tmp_path), persona="test_rel_err")
    conn.initialize_schema()
    try:
        memory_repo = SQLiteMemoryRepository(conn)
        relation_repo = SQLiteRelationRepository(conn)
        WikiStore(tmp_path, "test_rel_err").write_page("project-nous-page", "Nous のページ", "Nous は SQLite を使う。")
        ctx = SimpleNamespace(memory_repo=memory_repo, relation_repo=relation_repo, connection=conn)
        worker = WikiWorker(_settings(tmp_path))
        worker._cfg = worker._cfg.model_copy(update={"journal_enabled": False})
        worker.vector_enabled = False

        def fake_ask(prompt, boost=0):
            worker._last_llm = {"stream_error": False, "truncated": True}
            return None

        worker._ask_text = fake_ask
        worker._compile_persona_unlocked(ctx, "test_rel_err")
        rows = (
            conn.get_memory_db()
            .execute("SELECT summary, detail FROM session_events WHERE event_type = 'wiki.relations'")
            .fetchall()
        )
        assert len(rows) == 1
        import json

        detail = json.loads(rows[0]["detail"])
        assert detail["pages"] == 0
        assert detail["errors"] == 1
        assert detail["aborted"] is False
        assert detail["truncated"] is True
    finally:
        conn.close()
