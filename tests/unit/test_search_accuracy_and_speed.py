"""Tests for search accuracy (A-F) and speed/lightweight (1-4) upgrades."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from nous.application.memory.recall import context_loader
from nous.application.wiki.search import (
    PROJECT_PAGE_BOOST,
    WIKI_VECTOR_MIN_SCORE,
    search_wiki_pages,
)
from nous.domain.config.chat_config import (
    ChatConfig,
    ChatConfigFileRepository,
    clear_chat_config_cache,
)
from nous.domain.memory.entities import Memory
from nous.domain.search import engine as engine_mod
from nous.domain.search.calibration import (
    calibrate_from_embeddings,
    clear_calibration_cache,
    contrast_normalize_cosine,
    load_calibration,
    save_calibration,
)
from nous.domain.search.engine import SearchEngine, SearchQuery, SearchResult
from nous.domain.search.policy import RankPolicy
from nous.domain.search.scoring import _query_terms
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import get_now
from nous.infrastructure.embedding.model import EmbeddingModel
from nous.infrastructure.qdrant.adapter import QdrantVectorStore
from nous.infrastructure.sqlite import fts_tokenize
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.entity_repo import SQLiteEntityRepository
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository
from nous.infrastructure.sqlite.migrations import run_migrations
from nous.infrastructure.wiki import store as wiki_store_mod
from nous.infrastructure.wiki.store import WikiStore, clear_wiki_page_cache


def _mem(key: str, content: str, *, tags: list[str] | None = None, importance: float = 0.5) -> Memory:
    now = get_now()
    return Memory(
        key=key,
        content=content,
        created_at=now,
        updated_at=now,
        tags=list(tags or ()),
        importance=importance,
    )


# ---------------------------------------------------------------------------
# 1A: Qdrant orphan / state-marker reconciliation & fingerprint check
# ---------------------------------------------------------------------------


class _FakeScrollClient:
    def __init__(self, records: list[SimpleNamespace], on_scroll_done=None) -> None:
        self._records = records
        self._on_scroll_done = on_scroll_done
        self.deleted_batches: list[list] = []

    async def scroll(self, collection_name, limit=256, offset=None, with_payload=True, with_vectors=False):  # noqa: ARG002
        if self._on_scroll_done is not None:
            self._on_scroll_done()
        return self._records, None

    async def delete(self, collection_name, points_selector):  # noqa: ARG002
        self.deleted_batches.append(list(points_selector.points))

    async def retrieve(self, collection_name, ids, with_payload=True, with_vectors=True):  # noqa: ARG002
        return [r for r in self._records if r.id in ids]


class _FakeClientManager:
    def __init__(self, client) -> None:
        self._client = client

    async def get_client(self):
        return self._client


class _DummyEmbedding:
    def __init__(self, model: str = "m1", dimensions: int | None = 4) -> None:
        self.config = SimpleNamespace(model=model, dimensions=dimensions)


@pytest.mark.asyncio
async def test_reconcile_orphans_deletes_dead_blocks_and_state_markers_race_free() -> None:
    events: list[str] = []
    records = [
        SimpleNamespace(id="p_live", payload={"key": "k_live", "content": "normal memory"}),
        SimpleNamespace(id="p_orphan", payload={"key": "k_gone", "content": "old"}),
        SimpleNamespace(id="p_blk_live", payload={"key": "k_live", "memory_key": "k_live", "point_kind": "block"}),
        SimpleNamespace(id="p_blk_gone", payload={"key": "k_gone", "memory_key": "k_gone", "point_kind": "block"}),
        SimpleNamespace(id="p_state", payload={"key": "k_live", "content": "physical_state: sleepy"}),
        SimpleNamespace(id="p_nokey", payload={"content": "no key"}),
    ]
    client = _FakeScrollClient(records, on_scroll_done=lambda: events.append("scroll"))
    store = QdrantVectorStore(_FakeClientManager(client), _DummyEmbedding())  # type: ignore[arg-type]

    def _live_keys() -> set[str]:
        events.append("snapshot")
        return {"k_live"}

    res = await store.reconcile_orphans("herta", _live_keys)
    assert isinstance(res, Success)
    assert res.value == 4
    assert events == ["scroll", "snapshot"]
    deleted = [pid for batch in client.deleted_batches for pid in batch]
    assert set(deleted) == {"p_orphan", "p_blk_gone", "p_state", "p_nokey"}


@pytest.mark.asyncio
async def test_reconcile_orphans_aborts_when_live_keys_none_or_empty() -> None:
    records = [SimpleNamespace(id="p1", payload={"key": "k1", "content": "alive"})]
    client = _FakeScrollClient(records)
    store = QdrantVectorStore(_FakeClientManager(client), _DummyEmbedding())  # type: ignore[arg-type]

    for empty in (None, set()):
        res = await store.reconcile_orphans("herta", lambda e=empty: e)
        assert isinstance(res, Success) and res.value == 0
    assert client.deleted_batches == []


@pytest.mark.asyncio
async def test_retrieve_vectors_drops_mismatched_fingerprint() -> None:
    emb = _DummyEmbedding("m1", 4)
    store = QdrantVectorStore(_FakeClientManager(None), emb)  # type: ignore[arg-type]
    good_fp = store.embedding_fingerprint("same content")
    records = [
        SimpleNamespace(
            id=store._key_to_id("k_good"),
            payload={"key": "k_good", "embedding_fingerprint": good_fp},
            vector=[1.0, 0.0, 0.0, 0.0],
        ),
        SimpleNamespace(
            id=store._key_to_id("k_stale"),
            payload={"key": "k_stale", "embedding_fingerprint": "old-fp"},
            vector=[0.0, 1.0, 0.0, 0.0],
        ),
        SimpleNamespace(
            id=store._key_to_id("k_missing_fp"),
            payload={"key": "k_missing_fp"},
            vector=[0.0, 0.0, 1.0, 0.0],
        ),
    ]
    store.client_manager = _FakeClientManager(_FakeScrollClient(records))  # type: ignore[assignment]
    res = await store.retrieve_vectors(
        "herta",
        ["k_good", "k_stale", "k_missing_fp"],
        expected_contents={"k_good": "same content", "k_stale": "same content", "k_missing_fp": "same content"},
    )
    assert isinstance(res, Success)
    assert list(res.value.keys()) == ["k_good"]


# ---------------------------------------------------------------------------
# 1B: FTS auxiliary filtering & Sudachi _query_terms
# ---------------------------------------------------------------------------


@pytest.mark.skipif(fts_tokenize._get_tokenizer() is None, reason="Sudachi dict required")
def test_fts_query_terms_drops_aux_and_keeps_negation() -> None:
    assert "たい" not in fts_tokenize.query_terms_for_fts("検索精度を上げたい")
    assert "検索" in fts_tokenize.query_terms_for_fts("検索精度を上げたい")
    assert "精度" in fts_tokenize.query_terms_for_fts("検索精度を上げたい")
    assert "しよう" not in fts_tokenize.query_terms_for_fts("今日の夕飯カレーにしようかな")
    assert "カレー" in fts_tokenize.query_terms_for_fts("今日の夕飯カレーにしようかな")
    follow = fts_tokenize.query_terms_for_fts("いいね。検索精度もあげられそう？")
    assert "いい" not in follow
    assert "られ" not in follow
    assert "そう" not in follow
    assert "検索" in follow and "精度" in follow
    neg = fts_tokenize.query_terms_for_fts("拡張が死んでないか")
    assert "ない" in neg
    assert fts_tokenize.query_terms_for_fts("の") == []
    # _query_terms uses Sudachi morphemes when available
    terms = _query_terms("検索精度を上げたい")
    assert "検索" in terms and "精度" in terms and "たい" not in terms


def test_query_terms_fallback_without_sudachi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fts_tokenize, "_get_tokenizer", lambda: None)
    assert _query_terms("Qdrant vector search") == ["qdrant", "vector", "search"]


# ---------------------------------------------------------------------------
# 1C / 1E: REST project boost order, trailing project strip, include_graph default
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rest_search_boosts_before_injection_strips_project_and_defaults_graph(monkeypatch) -> None:
    from nous.api.http.routers.memory import search as search_router

    captured: dict = {}
    graph_calls: list[list[str]] = []

    rows = [
        SearchResult(memory=_mem("plain1", "plain one"), score=1.0, source="keyword"),
        SearchResult(memory=_mem("plain2", "plain two"), score=0.95, source="keyword"),
        SearchResult(
            memory=_mem("proj_hit", "project boosted item", tags=["project:nous"]), score=0.9, source="keyword"
        ),
        SearchResult(memory=_mem("tail", "tail item"), score=0.5, source="keyword"),
    ]

    class _Engine:
        def set_persona(self, _p: str) -> None:
            pass

        async def search(self, q: SearchQuery):
            captured["query"] = q
            return Success(rows[: q.top_k])

    class _Repo:
        def get_entities_for_memories(self, memory_keys, limit=50):  # noqa: ARG002
            graph_calls.append(list(memory_keys))
            return []

        def get_relations_between_entities(self, entity_ids):  # noqa: ARG002
            return []

    ctx = SimpleNamespace(
        search_engine=_Engine(),
        entity_repo=_Repo(),
        memory_repo=None,
        persona_service=None,
        memory_service=SimpleNamespace(get_recent=lambda limit=50: Success([])),
    )

    monkeypatch.setattr(search_router, "_resolve_persona_from_request", lambda _r: "herta")
    monkeypatch.setattr(search_router, "_safe_get_context", lambda _p: ctx)
    monkeypatch.setattr(
        search_router,
        "_load_chat_config",
        lambda persona: ChatConfig(
            persona=persona, memory_digest_count=0, memory_min_score=0.0, memory_relative_min_score=0.0
        ),
    )

    async def _no_ctx(*_args, **_kwargs):
        return ("", "")

    monkeypatch.setattr("nous.application.memory.recall.context_loader._build_context_section", _no_ctx)
    monkeypatch.setattr(search_router, "_emit_prompt_inject", lambda *_a, **_k: None)

    mcp = MagicMock()
    routes: dict = {}

    def _route(path, methods=None):  # noqa: ARG001
        def _deco(fn):
            routes[path] = fn
            return fn

        return _deco

    mcp.custom_route = _route
    search_router.register_search_routes(mcp)
    handler = routes["/api/search/{persona}"]

    req_inject = SimpleNamespace(
        path_params={"persona": "herta"},
        query_params={"q": "検索精度を上げたい nous", "limit": "2", "project": "nous", "inject": "1"},
        headers={},
    )
    resp = await handler(req_inject)
    data = json.loads(resp.body)
    assert captured["query"].text == "検索精度を上げたい"
    assert [r["memory"]["key"] for r in data["results"]] == ["proj_hit", "plain1"]
    rec_section = data["injection"].split("<recalled_memory>\n", 1)[1].split("\n</recalled_memory>", 1)[0]
    rec_lines = [ln for ln in rec_section.splitlines() if ln.strip()]
    assert len(rec_lines) == 2
    assert "proj_hit" in rec_lines[0]
    assert graph_calls == []  # include_graph defaults False when inject=1

    req_manual = SimpleNamespace(
        path_params={"persona": "herta"},
        query_params={"q": "検索精度を上げたい", "limit": "2", "project": "nous"},
        headers={},
    )
    await handler(req_manual)
    assert len(graph_calls) == 1
    assert graph_calls[0] == ["proj_hit", "plain1"]


# ---------------------------------------------------------------------------
# 1D: Wiki hybrid scoring, boost 0.08, floor cutoff
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wiki_search_hybrid_boost_and_floor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert PROJECT_PAGE_BOOST == 0.08
    store = WikiStore(tmp_path, "herta")
    # Create >= 8 pages so vector search engages.
    for i in range(6):
        store.write_page(f"filler-{i}", f"Filler {i}", f"Unrelated body {i}.")
    store.write_page("journal-2026-12-01", "2026-12-01 の記録", "何でもない一日。")
    store.write_page("project-nous-kanban", "Kanban 運用", "プロジェクト管理の説明。", project="nous")
    store.write_page(
        "project-nous-wiki-compilation", "Wiki 編纂とドリーミング", "Wiki 編纂の仕組みをまとめる。", project="nous"
    )

    vec_hits = [
        ("journal-2026-12-01", 0.74),
        ("project-nous-kanban", 0.73),
        ("project-nous-wiki-compilation", 0.75),
    ]

    class _FakeWikiVS:
        def __init__(self, *_a, **_kw) -> None:
            pass

        async def search(self, persona: str, query: str, limit: int = 10):  # noqa: ARG002
            return Success(vec_hits)

    monkeypatch.setattr("nous.application.use_cases.QdrantVectorStore", _FakeWikiVS)
    ctx = SimpleNamespace(
        settings=SimpleNamespace(data_root=str(tmp_path)),
        vector_store=SimpleNamespace(client_manager=object(), embedding=object()),
    )
    hits = await search_wiki_pages(ctx, "herta", "Wiki 編纂", limit=3, project="nous")
    assert hits[0]["slug"] == "project-nous-wiki-compilation"
    assert hits[0]["matched_in"] == "title"
    # Journal pure-vector hit (0.74 - 0.06 = 0.68 < WIKI_VECTOR_MIN_SCORE 0.72) is dropped!
    slugs = [h["slug"] for h in hits]
    assert "journal-2026-12-01" not in slugs
    assert WIKI_VECTOR_MIN_SCORE == 0.72

    # semantic_floor_enabled=False must ignore calibrated artifact in _resolve_wiki_vector_floor.
    cal_path = tmp_path / "cal.json"
    save_calibration(
        cal_path,
        calibrate_from_embeddings([[1.0, 0.0], [0.0, 1.0]], model="m", dimensions=2),
    )
    clear_calibration_cache()
    ctx_disabled = SimpleNamespace(
        settings=SimpleNamespace(
            data_root=str(tmp_path),
            embedding=SimpleNamespace(model="m", dimensions=2),
            search=SimpleNamespace(semantic_floor_enabled=False, semantic_floor_calibration_path=str(cal_path)),
        ),
        vector_store=SimpleNamespace(client_manager=object(), embedding=object()),
    )
    from nous.application.wiki.search import _resolve_wiki_vector_floor

    assert _resolve_wiki_vector_floor(ctx_disabled) == WIKI_VECTOR_MIN_SCORE

    if fts_tokenize._get_tokenizer() is not None:
        from nous.application.wiki.search import _query_terms as wiki_query_terms

        assert "ない" not in wiki_query_terms("動いてない")


# ---------------------------------------------------------------------------
# 1E: entity_repo Stage 2 filter & migration v22 index
# ---------------------------------------------------------------------------


def test_entity_repo_stage2_filters_memory_keys_and_v22_index(tmp_path: Path) -> None:
    conn = SQLiteConnection(data_dir=str(tmp_path), persona="ent_test")
    conn.initialize_schema()
    db = conn.get_memory_db()
    try:
        repo = SQLiteEntityRepository(conn)
        db.execute(
            "INSERT INTO entities (id, entity_type, first_seen, last_seen, mention_count) "
            "VALUES ('hub', 'concept', '2027-01-01T00:00:00+00:00', '2027-01-01T00:00:00+00:00', 10)"
        )
        db.execute("INSERT INTO memory_entities (memory_key, entity_id) VALUES ('m_req', 'hub'), ('m_other', 'hub')")
        db.commit()
        rows = repo.get_entities_for_memories(["m_req"], limit=10)
        assert [r["memory_key"] for r in rows] == ["m_req"]

        db.execute("DROP INDEX IF EXISTS idx_memory_entities_entity")
        db.execute("DELETE FROM _migration_version WHERE version >= 22")
        db.commit()
        run_migrations(db, "ent_test")
        idx = db.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_memory_entities_entity'"
        ).fetchone()
        assert idx is not None
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 1F: WikiStore stat cache & invalidation
# ---------------------------------------------------------------------------


def test_wiki_store_stat_cache_hits_and_invalidates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clear_wiki_page_cache()
    store = WikiStore(tmp_path, "herta")
    store.write_page("p1", "Title 1", "Body 1")
    clear_wiki_page_cache()  # rebuild_index() inside write_page warms the cache
    parse_calls = 0
    orig_parse = wiki_store_mod.parse_page

    def _counting_parse(slug: str, raw: str):
        nonlocal parse_calls
        parse_calls += 1
        return orig_parse(slug, raw)

    monkeypatch.setattr(wiki_store_mod, "parse_page", _counting_parse)
    assert len(store.list_pages()) == 1
    assert parse_calls == 1
    assert len(store.list_pages()) == 1
    assert parse_calls == 1  # stat cache hit

    store.write_page("p1", "Title 2", "Body 2 updated")
    pages = store.list_pages()
    assert pages[0].title == "Title 2"
    assert parse_calls == 2  # invalidated on write

    store.delete_page("p1")
    assert store.list_pages() == []
    clear_wiki_page_cache()


# ---------------------------------------------------------------------------
# 2A: Calibration asymmetric query_vectors, contrast norm, atomic save
# ---------------------------------------------------------------------------


def test_calibration_asymmetric_contrast_and_atomic_save(tmp_path: Path) -> None:
    doc_vecs = [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0]]
    qry_vecs = [[0.0, 1.0], [1.0, 0.0], [0.0, 1.0]]
    art = calibrate_from_embeddings(
        doc_vecs,
        query_vectors=qry_vecs,
        mode="percentile",
        percentile=50.0,
        max_pairs=200,
        seed=0,
        model="m",
        dimensions=2,
    )
    assert art.sample_size == 3
    with pytest.raises(ValueError):
        calibrate_from_embeddings(doc_vecs, query_vectors=[[1.0, 0.0]])

    art_mid = art.__class__(**{**art.to_dict(), "null_mean": 0.6})  # type: ignore[arg-type]
    assert contrast_normalize_cosine(0.6, art_mid) == pytest.approx(0.0)
    assert contrast_normalize_cosine(0.8, art_mid) == pytest.approx(0.5)
    assert contrast_normalize_cosine(1.0, art_mid) == pytest.approx(1.0)
    assert contrast_normalize_cosine(0.8, None) == pytest.approx(0.8)

    out = tmp_path / "cal" / "semantic_floor.json"
    clear_calibration_cache()
    save_calibration(out, art)
    assert load_calibration(out) == art


# ---------------------------------------------------------------------------
# 2B & 2C: Head-only reranker in RankPolicy + shared vectors across MMR
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rank_policy_head_only_reranker_and_shared_vectors() -> None:
    engine_mod._query_cache.clear()
    retrieve_calls: list[list[str]] = []

    async def _retriever(keys: list[str]) -> dict[str, np.ndarray]:
        retrieve_calls.append(list(keys))
        return {k: np.array([1.0, 0.0, 0.0, 0.0], dtype=float) for k in keys}

    class _FakeEncoder:
        async def async_encode_batch(self, texts: list[str], *, is_query: bool = False):  # noqa: ARG002
            return np.array([[1.0, 0.0, 0.0, 0.0] for _ in texts], dtype=float)

    class _FakeReranker:
        enabled = True
        is_loaded = True

        def __init__(self) -> None:
            self.calls = 0

        async def async_score_pairs(self, query: str, contents: list[str], *, max_length: int = 256):  # noqa: ARG002
            self.calls += 1
            return [0.9 if "TARGET" in c else 0.01 for c in contents]

    items = [(_mem(f"k{i}", "TARGET item" if i == 3 else f"filler {i}", importance=0.5), 0.5) for i in range(10)]
    kw = MagicMock()
    kw.search.return_value = Success(items)
    reranker = _FakeReranker()
    eng = SearchEngine(
        keyword_search=kw,
        embedding_provider=lambda: _FakeEncoder(),  # type: ignore[arg-type]
        vector_retriever=_retriever,
        reranker=reranker,
        rerank_enabled=False,
    )

    policy = RankPolicy(mmr_lambda=0.75, relevance_weight=0.5, lexical_weight=0.0, strength_weight=0.0)
    res_off = await eng.search(
        SearchQuery(text="target", top_k=3, mode="hybrid", rank_policy=policy, rerank_override=False)
    )
    assert isinstance(res_off, Success)
    assert reranker.calls == 0
    assert len(retrieve_calls) == 1  # MMR reused vectors from rank_policy!

    retrieve_calls.clear()
    engine_mod._query_cache.clear()
    res_on = await eng.search(
        SearchQuery(text="target", top_k=3, mode="hybrid", rank_policy=policy, rerank_override=True)
    )
    assert isinstance(res_on, Success)
    assert reranker.calls == 1
    assert res_on.value[0].memory.key == "k3"
    assert len(retrieve_calls) == 1


# ---------------------------------------------------------------------------
# 2C: Reflection cache skips Qdrant + timeout fail-open + EmbeddingModel LRU
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reflection_cache_skips_qdrant_and_timeout_fails_open() -> None:
    class _Emb:
        def __init__(self) -> None:
            self._reload_gen = 0
            self.config = SimpleNamespace(model="m", dimensions=2)
            self.batch_calls = 0

        async def async_encode(self, text: str, *, is_query: bool = False):  # noqa: ARG002
            return np.array([1.0, 0.0], dtype=float)

        async def async_encode_batch(self, texts: list[str], *, is_query: bool = False):  # noqa: ARG002
            self.batch_calls += 1
            return np.array([[1.0, 0.0] for _ in texts], dtype=float)

    class _VS:
        def __init__(self, hang: bool = False) -> None:
            self.calls = 0
            self.hang = hang

        async def retrieve_vectors(self, persona: str, keys: list[str], *, expected_contents=None):  # noqa: ARG002
            self.calls += 1
            if self.hang:
                await asyncio.sleep(5.0)
            return Success({k: np.array([1.0, 0.0], dtype=float) for k in keys})

    emb = _Emb()
    vs = _VS()
    ctx = SimpleNamespace(_embedding=emb, _vector_store=vs)
    cands = [_mem("r1", "unique reflection alpha")]
    out1 = await context_loader._select_reflection_insights_async(ctx, "herta", "query", cands)
    out2 = await context_loader._select_reflection_insights_async(ctx, "herta", "query", cands)
    assert out1 == ["unique reflection alpha"]
    assert out2 == ["unique reflection alpha"]
    assert vs.calls == 1  # second call hit _REFLECTION_VEC_CACHE without hitting Qdrant!
    assert emb.batch_calls == 0

    emb2 = _Emb()
    vs_hang = _VS(hang=True)
    ctx2 = SimpleNamespace(_embedding=emb2, _vector_store=vs_hang)
    out_to = await context_loader._select_reflection_insights_async(
        ctx2, "herta", "query", [_mem("r2", "timeout test")]
    )
    assert out_to == ["timeout test"]
    assert emb2.batch_calls == 1  # timed-out Qdrant fell back to async_encode_batch


def test_embedding_model_query_lru_eviction_and_gen_clear(monkeypatch: pytest.MonkeyPatch) -> None:
    model = EmbeddingModel()
    model._session = object()  # type: ignore[assignment]
    model._tokenizer = object()  # type: ignore[assignment]
    model._query_cache_max = 2
    monkeypatch.setattr(model, "_ensure_loaded", lambda: None)
    monkeypatch.setattr(model, "_pool", lambda hidden, mask: np.array([[1.0, 0.0]], dtype=float))

    class _FakeTok:
        def encode(self, _t: str):
            return SimpleNamespace(ids=[1], attention_mask=[1])

    class _FakeSess:
        def __init__(self) -> None:
            self.runs = 0

        def run(self, *_a, **_kw):
            self.runs += 1
            return [np.zeros((1, 1, 2), dtype=float)]

    sess = _FakeSess()
    model._tokenizer = _FakeTok()  # type: ignore[assignment]
    model._session = sess  # type: ignore[assignment]

    model.encode("q1", is_query=True)
    model.encode("q2", is_query=True)
    model.encode("q1", is_query=True)  # cache hit
    assert sess.runs == 2
    model.encode("q3", is_query=True)  # evicts q2, keeps q1 & q3
    assert len(model._query_cache) == 2
    model.encode("q1", is_query=True)  # still cached
    assert sess.runs == 3
    with model._query_cache_lock:
        model._reload_gen += 1
        model._query_cache.clear()
    model.encode("q1", is_query=True)
    assert sess.runs == 4


# ---------------------------------------------------------------------------
# 2D: ChatConfig mtime cache & get_by_tag_groups
# ---------------------------------------------------------------------------


def test_chat_config_mtime_cache_and_invalidation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clear_chat_config_cache()
    repo = ChatConfigFileRepository(str(tmp_path))
    cfg = ChatConfig(persona="herta", memory_min_score=0.42)
    repo.save(cfg)

    loads = 0
    orig_load = repo._load

    def _counting_load(persona: str):
        nonlocal loads
        loads += 1
        return orig_load(persona)

    monkeypatch.setattr(repo, "_load", _counting_load)
    assert repo.get("herta").memory_min_score == pytest.approx(0.42)
    assert loads == 1
    got = repo.get("herta")
    got.memory_min_score = 0.99  # mutate returned copy must not pollute cache
    assert loads == 1
    assert repo.get("herta").memory_min_score == pytest.approx(0.42)
    assert loads == 1

    # Bump mtime externally -> cache reloads
    p = Path(repo._config_path("herta"))
    data = json.loads(p.read_text(encoding="utf-8"))
    data["memory_min_score"] = 0.55
    p.write_text(json.dumps(data), encoding="utf-8")
    st = p.stat()
    os.utime(p, (st.st_atime, st.st_mtime + 5))
    assert repo.get("herta").memory_min_score == pytest.approx(0.55)
    assert loads == 2

    # TOCTOU: if the file changes mid-read, the stale result must NOT be cached under the new stamp.
    def _race_load(persona: str):
        nonlocal loads
        loads += 1
        old_val = orig_load(persona)
        race_data = json.loads(p.read_text(encoding="utf-8"))
        race_data["memory_min_score"] = 0.77
        p.write_text(json.dumps(race_data), encoding="utf-8")
        st2 = p.stat()
        os.utime(p, (st2.st_atime, st2.st_mtime + 10))
        return old_val

    monkeypatch.setattr(repo, "_load", _race_load)
    p_data = json.loads(p.read_text(encoding="utf-8"))
    p_data["memory_min_score"] = 0.66
    p.write_text(json.dumps(p_data), encoding="utf-8")
    st_r = p.stat()
    os.utime(p, (st_r.st_atime, st_r.st_mtime + 10))
    assert repo.get("herta").memory_min_score == pytest.approx(0.66)
    monkeypatch.setattr(repo, "_load", _counting_load)
    assert repo.get("herta").memory_min_score == pytest.approx(0.77)
    assert loads == 4
    clear_chat_config_cache()


def test_get_by_tag_groups_batches_in_single_query(tmp_path: Path) -> None:
    conn = SQLiteConnection(data_dir=str(tmp_path), persona="tag_batch")
    conn.initialize_schema()
    try:
        repo = SQLiteMemoryRepository(conn)
        repo.save(_mem("m1", "carry", tags=["journal:carry"]))
        repo.save(_mem("m2", "reflect", tags=["reflection"]))
        repo.save(_mem("m3", "mm both", tags=["mental_model", "abstracted"]))
        repo.save(_mem("m4", "mm only", tags=["mental_model"]))
        repo.save(_mem("m5", "todo", tags=["journal:todo"]))
        res = repo.get_by_tag_groups(
            [["journal:carry"], ["reflection"], ["mental_model", "abstracted"], ["journal:todo"]]
        )
        assert isinstance(res, Success)
        grouped = res.value
        assert [m.key for m in grouped[("journal:carry",)]] == ["m1"]
        assert [m.key for m in grouped[("reflection",)]] == ["m2"]
        assert [m.key for m in grouped[("mental_model", "abstracted")]] == ["m3"]
        assert [m.key for m in grouped[("journal:todo",)]] == ["m5"]
    finally:
        conn.close()
