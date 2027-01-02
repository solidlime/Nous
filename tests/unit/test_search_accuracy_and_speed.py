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
    # Journal pure-vector hit (0.74 - 0.08 = 0.66 < WIKI_VECTOR_MIN_SCORE 0.72) is dropped!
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


# ---------------------------------------------------------------------------
# 改善 1: Qdrant missing-vector backfill & upsert_batch payload
# ---------------------------------------------------------------------------


class _FakeBackfillClient:
    def __init__(
        self,
        initial_records: list[SimpleNamespace],
        *,
        page_size: int | None = None,
        fail_on_upsert_call: int | None = None,
        on_scroll_done=None,
    ) -> None:
        self._records: dict[str, SimpleNamespace] = {str(r.id): r for r in initial_records}
        self._page_size = page_size
        self._fail_on_upsert_call = fail_on_upsert_call
        self._on_scroll_done = on_scroll_done
        self.upsert_calls: list[list] = []
        self.deleted_selectors: list = []
        self.scroll_calls = 0

    async def scroll(self, collection_name, limit=256, offset=None, with_payload=True, with_vectors=False):  # noqa: ARG002
        self.scroll_calls += 1
        items = list(self._records.values())
        if self._page_size is None:
            if self._on_scroll_done is not None:
                self._on_scroll_done()
            return items, None
        start = 0 if offset is None else int(offset)
        page = items[start : start + self._page_size]
        next_offset = start + self._page_size if start + self._page_size < len(items) else None
        if next_offset is None and self._on_scroll_done is not None:
            self._on_scroll_done()
        return page, next_offset

    async def upsert(self, collection_name, points):  # noqa: ARG002
        call_num = len(self.upsert_calls) + 1
        if self._fail_on_upsert_call is not None and call_num == self._fail_on_upsert_call:
            self.upsert_calls.append([])
            raise RuntimeError("transient qdrant error")
        self.upsert_calls.append(list(points))
        for p in points:
            self._records[str(p.id)] = SimpleNamespace(id=p.id, payload=dict(p.payload))

    async def delete(self, collection_name, points_selector):  # noqa: ARG002
        self.deleted_selectors.append(points_selector)


class _BatchEmbedding:
    def __init__(self, model: str = "m1", dimensions: int | None = 4, on_encode=None) -> None:
        self.config = SimpleNamespace(model=model, dimensions=dimensions)
        self.batch_sizes: list[int] = []
        self._on_encode = on_encode

    async def async_encode_batch(self, texts: list[str], *, is_query: bool = False):  # noqa: ARG002
        self.batch_sizes.append(len(texts))
        if self._on_encode is not None:
            self._on_encode(texts)
        return np.array([[1.0, 0.0, 0.0, 0.0] for _ in texts], dtype=float)


@pytest.mark.asyncio
async def test_backfill_missing_upserts_only_missing_in_microbatches_and_is_resumable() -> None:
    events: list[str] = []
    emb = _BatchEmbedding()
    existing_recs = [
        SimpleNamespace(id="id_exist1", payload={"key": "k_exist", "content": "already indexed"}),
        SimpleNamespace(id="id_exist2", payload={"key": "k_exist2", "content": "already indexed 2"}),
    ]
    client = _FakeBackfillClient(existing_recs, page_size=1, on_scroll_done=lambda: events.append("scroll_done"))
    store = QdrantVectorStore(_FakeClientManager(client), emb)  # type: ignore[arg-type]

    live_rows = [
        ("k_new1", "fresh memory one", "active"),
        ("k_new2", "fresh memory two", "active"),
        ("k_new3", "fresh memory three", "active"),
        ("k_exist", "already indexed", "active"),
        ("k_exist2", "already indexed 2", "active"),
        ("k_tomb", "deleted memory", "tombstoned"),
        ("k_state", "physical_state: sleepy", "active"),
        ("k_new1", "duplicate row ignored", "active"),
    ]

    def _snapshot():
        events.append("snapshot")
        return live_rows

    res1 = await store.backfill_missing("herta", _snapshot, batch_size=2, yield_sleep_s=0.0)
    assert isinstance(res1, Success)
    assert res1.value == 3
    assert client.scroll_calls == 2  # multi-page scroll collected all pages
    assert events == ["scroll_done", "snapshot"]  # scroll completes before snapshot
    assert emb.batch_sizes == [2, 1]
    upserted_points = [p for call in client.upsert_calls for p in call]
    assert [p.payload["key"] for p in upserted_points] == ["k_new1", "k_new2", "k_new3"]
    for p in upserted_points:
        assert p.payload["lifecycle_status"] == "active"
        assert p.payload["embedding_fingerprint"] == store.embedding_fingerprint(p.payload["content"])
        assert isinstance(p.payload["created_at"], str) and p.payload["created_at"]

    # Second run is a resumable no-op (0 encodes, 0 upserts).
    emb.batch_sizes.clear()
    client.upsert_calls.clear()
    res2 = await store.backfill_missing("herta", lambda: live_rows, batch_size=2, yield_sleep_s=0.0)
    assert isinstance(res2, Success)
    assert res2.value == 0
    assert emb.batch_sizes == []
    assert client.upsert_calls == []


@pytest.mark.asyncio
async def test_backfill_missing_resumes_after_mid_run_failure() -> None:
    emb = _BatchEmbedding()
    client = _FakeBackfillClient([], fail_on_upsert_call=2)
    store = QdrantVectorStore(_FakeClientManager(client), emb)  # type: ignore[arg-type]
    live_rows = [
        ("k1", "one", "active"),
        ("k2", "two", "active"),
        ("k3", "three", "active"),
    ]
    res1 = await store.backfill_missing("herta", lambda: live_rows, batch_size=2, yield_sleep_s=0.0)
    assert not res1.is_ok
    assert [p.payload["key"] for call in client.upsert_calls for p in call] == ["k1", "k2"]

    # Resume with Qdrant healthy again -> only k3 is encoded & upserted.
    client._fail_on_upsert_call = None
    client.upsert_calls.clear()
    emb.batch_sizes.clear()
    res2 = await store.backfill_missing("herta", lambda: live_rows, batch_size=2, yield_sleep_s=0.0)
    assert isinstance(res2, Success) and res2.value == 1
    assert emb.batch_sizes == [1]
    assert [p.payload["key"] for call in client.upsert_calls for p in call] == ["k3"]


@pytest.mark.asyncio
async def test_backfill_missing_aborts_on_none_or_empty_and_guards_mid_encode_race() -> None:
    state: dict[str, tuple[str, str]] = {
        "k_keep": ("stable text", "active"),
        "k_tomb_mid": ("will delete during encode", "active"),
        "k_edit_mid": ("old text before edit", "active"),
        "k_pre_drop": ("already deleted before encode", "active"),
    }

    def _on_encode(_texts: list[str]) -> None:
        # Simulate concurrent delete and edit during multi-second J4125 encode.
        state.pop("k_tomb_mid", None)
        if "k_edit_mid" in state:
            state["k_edit_mid"] = ("new text after edit", "active")

    emb = _BatchEmbedding(on_encode=_on_encode)
    client = _FakeBackfillClient([])
    store = QdrantVectorStore(_FakeClientManager(client), emb)  # type: ignore[arg-type]

    for empty in (None, []):
        res = await store.backfill_missing("herta", lambda e=empty: e, batch_size=2, yield_sleep_s=0.0)
        assert isinstance(res, Success) and res.value == 0
    assert client.upsert_calls == []

    def _refresh(keys: list[str]) -> list[tuple[str, str, str]]:
        out: list[tuple[str, str, str]] = []
        for k in keys:
            if k == "k_pre_drop":
                continue
            if k in state:
                c, lc = state[k]
                out.append((k, c, lc))
        return out

    res = await store.backfill_missing(
        "herta",
        lambda: [(k, c, lc) for k, (c, lc) in state.items()],
        batch_size=4,
        yield_sleep_s=0.0,
        refresh_rows_fn=_refresh,
    )
    assert isinstance(res, Success) and res.value == 1
    upserted = [p for call in client.upsert_calls for p in call]
    assert [p.payload["key"] for p in upserted] == ["k_keep"]
    assert upserted[0].payload["content"] == "stable text"


@pytest.mark.asyncio
async def test_backfill_missing_block_throttling_tombstone_cleanup_and_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    orig_sleep = asyncio.sleep

    async def _fake_sleep(delay: float):
        sleeps.append(delay)
        await orig_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", _fake_sleep)

    long_a = "A" * 120
    long_tomb = "B" * 120
    records = [
        SimpleNamespace(id="main_done", payload={"key": "k_done", "content": "x" * 120}),
        SimpleNamespace(id="blk_done", payload={"key": "k_done", "memory_key": "k_done", "point_kind": "block"}),
        SimpleNamespace(id="main_a", payload={"key": "k_a", "content": long_a}),
        SimpleNamespace(id="main_tomb", payload={"key": "k_tomb", "content": long_tomb}),
    ]
    live_map: dict[str, tuple[str, str]] = {
        "k_done": ("x" * 120, "active"),
        "k_a": (long_a, "active"),
        "k_tomb": (long_tomb, "active"),
    }

    def _on_encode(texts: list[str]) -> None:
        if any(t.startswith("BBB") for t in texts):
            live_map.pop("k_tomb", None)

    emb = _BatchEmbedding(on_encode=_on_encode)
    client = _FakeBackfillClient(records)
    store = QdrantVectorStore(_FakeClientManager(client), emb)  # type: ignore[arg-type]

    # block_min_chars=0 skips block backfill entirely.
    res_skip = await store.backfill_missing(
        "herta",
        lambda: [(k, c, lc) for k, (c, lc) in live_map.items()],
        batch_size=2,
        yield_sleep_s=0.01,
        block_min_chars=0,
    )
    assert isinstance(res_skip, Success) and res_skip.value == 0
    assert emb.batch_sizes == []

    # Real replace_memory_blocks + upsert_blocks throttled by batch_size=2 & yield_sleep_s=0.01.
    res = await store.backfill_missing(
        "herta",
        lambda: [(k, c, lc) for k, (c, lc) in live_map.items()],
        batch_size=2,
        yield_sleep_s=0.01,
        refresh_rows_fn=lambda ks: [(k, *live_map[k]) for k in ks if k in live_map],
        block_min_chars=20,
        block_max_chars=25,
        block_max_blocks=10,
    )
    assert isinstance(res, Success) and res.value == 0
    assert all(bs <= 2 for bs in emb.batch_sizes) and len(emb.batch_sizes) >= 3
    assert sleeps and all(s == 0.01 for s in sleeps)
    # Mid-encode tombstone for k_tomb left no block points and invoked delete_blocks.
    assert not any(call for call in client.upsert_calls if any(p.payload["key"] == "k_tomb" for p in call))
    assert any(
        getattr(cond, "key", None) == "memory_key" and getattr(cond.match, "value", None) == "k_tomb"
        for sel in client.deleted_selectors
        for cond in getattr(sel, "must", [])
    )
    assert any(
        p.payload["key"] == "k_a" and p.payload["point_kind"] == "block" for call in client.upsert_calls for p in call
    )

    # BLOCK_INDEX_PARTIAL return (truncation via block_max_blocks=1) must not raise/break.
    client2 = _FakeBackfillClient([SimpleNamespace(id="m_trunc", payload={"key": "k_trunc", "content": "C" * 120})])
    store2 = QdrantVectorStore(_FakeClientManager(client2), _BatchEmbedding())  # type: ignore[arg-type]
    res_partial = await store2.backfill_missing(
        "herta",
        lambda: [("k_trunc", "C" * 120, "active")],
        batch_size=2,
        yield_sleep_s=0.0,
        block_min_chars=20,
        block_max_chars=25,
        block_max_blocks=1,
    )
    assert isinstance(res_partial, Success) and res_partial.value == 0


def test_start_embedding_migration_ordering_and_calibrated_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    from nous.application.context.vector_stack import VectorStackMixin
    from nous.domain.shared.result import Failure

    persona = "mig_test"
    conn = SQLiteConnection(data_dir=str(tmp_path / "persona"), persona=persona)
    conn.initialize_schema()
    db = conn.get_memory_db()
    db.execute(
        "INSERT INTO memories (key, content, created_at, updated_at, lifecycle_status) "
        "VALUES ('k_old', 'older body', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00', 'active'),"
        "('k_new', 'newer body', '2027-01-01T00:00:00+00:00', '2027-01-01T00:00:00+00:00', 'active'),"
        "('k_tomb', 'gone body', '2027-01-02T00:00:00+00:00', '2027-01-02T00:00:00+00:00', 'tombstoned'),"
        "('k_state', 'physical_state: sleepy', '2027-01-02T01:00:00+00:00', '2027-01-02T01:00:00+00:00', 'active')"
    )
    db.commit()
    conn.close()

    events: list[str] = []
    captured_rows: list[tuple[str, str, str]] = []
    refreshed_rows: list[tuple[str, str, str]] = []
    healthy = True

    class _FakeMgr:
        def __init__(self, *_a, **_kw) -> None:
            pass

        async def connect(self) -> None:
            pass

        async def health_check(self) -> bool:
            return healthy

        async def close(self) -> None:
            pass

    class _FakeVS:
        def __init__(self, *_a, **_kw) -> None:
            pass

        async def reconcile_orphans(self, _p: str, _fn):
            events.append("reconcile")
            return Success(0)

        async def reencode_stale(self, _p: str, batch_size: int = 32):  # noqa: ARG002
            events.append("reencode")
            return Success(0)

        async def backfill_missing(self, _p: str, live_rows_fn, refresh_rows_fn=None, **_kw):
            events.append("backfill")
            captured_rows.extend(live_rows_fn() or [])
            if refresh_rows_fn is not None:
                refreshed_rows.extend(refresh_rows_fn(["k_new", "k_tomb", "k_state"]))
            return Failure(RuntimeError("partial fail"))  # must still invalidate cache

    monkeypatch.setattr("nous.application.use_cases.QdrantClientManager", _FakeMgr)
    monkeypatch.setattr("nous.application.use_cases.QdrantVectorStore", _FakeVS)
    monkeypatch.setattr(
        "nous.domain.search.calibration.load_calibration",
        lambda _p: events.append("calibrate") or None,
    )
    monkeypatch.setattr(
        "nous.application.context.vector_stack.invalidate_query_cache",
        lambda: events.append("invalidate"),
    )

    orig_thread = threading.Thread

    def _thread_factory(*args, **kwargs):
        if str(kwargs.get("name", "")).startswith("embedding-migration-"):
            target = kwargs["target"]

            class _SyncThread:
                def start(self) -> None:
                    target()

            return _SyncThread()
        return orig_thread(*args, **kwargs)

    monkeypatch.setattr(threading, "Thread", _thread_factory)

    class _Host(VectorStackMixin):
        def __init__(self) -> None:
            self.persona = persona
            self.settings = SimpleNamespace(
                data_root=str(tmp_path),
                qdrant=SimpleNamespace(url="http://q", api_key=None, collection_prefix="memory_"),
                search=SimpleNamespace(
                    semantic_floor_enabled=True,
                    semantic_floor_calibration_path=str(tmp_path / "cal.json"),
                    block_min_chars=739,
                    block_max_chars=739,
                    block_max_blocks=512,
                ),
            )

    host = _Host()
    emb_stub = SimpleNamespace(config=SimpleNamespace(batch_size=8, model="m", dimensions=2))
    host._start_embedding_migration(SimpleNamespace(embedding=emb_stub))  # type: ignore[arg-type]

    assert events == ["reconcile", "reencode", "calibrate", "backfill", "invalidate"]
    assert [r[0] for r in captured_rows] == ["k_new", "k_old"]
    assert [r[0] for r in refreshed_rows] == ["k_new"]

    # Qdrant unhealthy -> fallback _auto_calibrate_floor still runs outside _migrate.
    events.clear()
    healthy = False
    host._start_embedding_migration(SimpleNamespace(embedding=emb_stub))  # type: ignore[arg-type]
    assert events == ["calibrate"]


@pytest.mark.asyncio
async def test_upsert_batch_writes_lifecycle_status_and_created_at() -> None:
    emb = _BatchEmbedding()
    client = _FakeBackfillClient([])
    store = QdrantVectorStore(_FakeClientManager(client), emb)  # type: ignore[arg-type]
    res = await store.upsert_batch("herta", [("k1", "hello"), ("k2", "world")], batch_size=2)
    assert isinstance(res, Success) and res.value == 2
    points = client.upsert_calls[0]
    for p in points:
        assert p.payload["lifecycle_status"] == "active"
        assert isinstance(p.payload["created_at"], str) and p.payload["created_at"]


# ---------------------------------------------------------------------------
# 改善 2: Wiki journal date-aware penalty & active-vector weak-TF cutoff
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wiki_search_drops_unrelated_old_journal_and_weak_body_hits_under_vector_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nous.domain.search.calibration import CalibrationArtifact

    store = WikiStore(tmp_path, "herta")
    for i in range(6):
        store.write_page(f"filler-{i}", f"Filler {i}", f"Unrelated filler text {i}.")
    store.write_page("journal-2026-11-20", "2026-11-20 の記録", "## 今日の出来事\n今日もいい一日だった。")
    store.write_page("journal-2026-11-22", "2026-11-22 の記録", "alpha beta")
    store.write_page("project-nous-tf-half", "補助ページ", "alpha beta", project="nous")
    store.write_page("persona-raurau-collaboration", "らうらうとの協業", "かわいい絵を褒めた。")
    store.write_page("project-nous-hertia-star-naming", "ヘルタ星命名", "これについて書いた。", project="nous")
    store.write_page("project-nous-strong-fallback", "補助メモ", "これ 直せる 作業を整理した。", project="nous")

    cal_path = tmp_path / "cal_floor.json"
    save_calibration(
        cal_path,
        CalibrationArtifact(
            version=1,
            mode="percentile",
            floor=0.76,
            null_mean=0.71,
            null_std=0.04,
            sample_size=200,
            pairs=4096,
            measured_at="2027-01-02T00:00:00+00:00",
            model="m",
            dimensions=2,
        ),
    )
    clear_calibration_cache()

    vec_by_query: dict[str, list[tuple[str, float]]] = {
        # vec=0.75 (< floor=0.76): heading match on unrelated journal must NOT turn into a net boost.
        "今日 夕飯 カレー かな": [("journal-2026-11-20", 0.75)],
        "猫 寝顔 かわいい 動画": [("persona-raurau-collaboration", 0.68)],
        "これ 直せる かな": [("filler-0", 0.50)],
        "alpha beta gamma delta": [("filler-0", 0.50)],
    }

    class _FakeWikiVS:
        def __init__(self, *_a, **_kw) -> None:
            pass

        async def search(self, persona: str, query: str, limit: int = 10):  # noqa: ARG002
            return Success(vec_by_query.get(query, []))

    monkeypatch.setattr("nous.application.use_cases.QdrantVectorStore", _FakeWikiVS)
    ctx = SimpleNamespace(
        settings=SimpleNamespace(
            data_root=str(tmp_path),
            embedding=SimpleNamespace(model="m", dimensions=2),
            search=SimpleNamespace(semantic_floor_enabled=True, semantic_floor_calibration_path=str(cal_path)),
        ),
        vector_store=SimpleNamespace(client_manager=object(), embedding=object()),
    )

    assert await search_wiki_pages(ctx, "herta", "今日 夕飯 カレー かな", limit=3, project="nous") == []
    assert await search_wiki_pages(ctx, "herta", "猫 寝顔 かわいい 動画", limit=3, project="nous") == []
    fallback_hits = await search_wiki_pages(ctx, "herta", "これ 直せる かな", limit=3, project="nous")
    assert [h["slug"] for h in fallback_hits] == ["project-nous-strong-fallback"]
    # Differentiate WIKI_TF_FALLBACK_MIN (0.5) vs WIKI_JOURNAL_TF_FALLBACK_MIN (0.6).
    tf_diff_hits = await search_wiki_pages(ctx, "herta", "alpha beta gamma delta", limit=5, project="nous")
    assert [h["slug"] for h in tf_diff_hits] == ["project-nous-tf-half"]


@pytest.mark.asyncio
async def test_wiki_search_exempts_journal_matching_explicit_date_or_time_cue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from nous.domain.search.calibration import CalibrationArtifact

    fixed_now = datetime(2027, 1, 2, 12, 0, tzinfo=ZoneInfo("Asia/Tokyo"))
    monkeypatch.setattr("nous.domain.search.time_cue.get_now", lambda: fixed_now)

    store = WikiStore(tmp_path, "herta")
    for i in range(6):
        store.write_page(f"filler-{i}", f"Filler {i}", f"Unrelated filler text {i}.")
    store.write_page("journal-2026-11-20", "メモ A", "何でもない一日。")
    store.write_page("journal-2026-11-02", "メモ B", "何でもない一日。")
    store.write_page("journal-2026-01-02", "メモ C", "何でもない一日。")
    store.write_page("journal-2027-01-01", "メモ D", "何でもない一日。")
    store.write_page("journal-2026-12-20", "メモ E", "何でもない一日。")
    store.write_page("journal-2026-06-01", "メモ F", "何でもない一日。")

    cal_path = tmp_path / "cal_floor2.json"
    save_calibration(
        cal_path,
        CalibrationArtifact(
            version=1,
            mode="percentile",
            floor=0.76,
            null_mean=0.71,
            null_std=0.04,
            sample_size=200,
            pairs=4096,
            measured_at="2027-01-02T00:00:00+00:00",
            model="m",
            dimensions=2,
        ),
    )
    clear_calibration_cache()

    vec_hits = [
        ("journal-2026-11-20", 0.78),
        ("journal-2026-11-02", 0.78),
        ("journal-2026-01-02", 0.78),
        ("journal-2027-01-01", 0.78),
        ("journal-2026-12-20", 0.78),
        ("journal-2026-06-01", 0.78),
    ]

    class _FakeWikiVS:
        def __init__(self, *_a, **_kw) -> None:
            pass

        async def search(self, persona: str, query: str, limit: int = 10):  # noqa: ARG002
            return Success(vec_hits)

    monkeypatch.setattr("nous.application.use_cases.QdrantVectorStore", _FakeWikiVS)
    ctx = SimpleNamespace(
        settings=SimpleNamespace(
            data_root=str(tmp_path),
            embedding=SimpleNamespace(model="m", dimensions=2),
            search=SimpleNamespace(semantic_floor_enabled=True, semantic_floor_calibration_path=str(cal_path)),
        ),
        vector_store=SimpleNamespace(client_manager=object(), embedding=object()),
    )

    # Exact explicit dates and zero-padded/non-padded Japanese/slash forms.
    assert [h["slug"] for h in await search_wiki_pages(ctx, "herta", "2026-11-20 の出来事", limit=5)] == [
        "journal-2026-11-20"
    ]
    for fmt_q in ("2026/01/02 の出来事", "01月02日 の出来事", "1月2日 の出来事", "2026-01-02 の出来事"):
        assert [h["slug"] for h in await search_wiki_pages(ctx, "herta", fmt_q, limit=5)] == ["journal-2026-01-02"]

    # Digit-boundary collisions & bare ratios must NOT exempt unrelated journals.
    assert await search_wiki_pages(ctx, "herta", "11/20 の出来事", limit=5) == []
    assert await search_wiki_pages(ctx, "herta", "全体の1/2が完了", limit=5) == []
    assert await search_wiki_pages(ctx, "herta", "2026-11-200 の記録", limit=5) == []

    # High-confidence narrow time_cue ("昨日") exempts only yesterday.
    yday_hits = await search_wiki_pages(ctx, "herta", "昨日 散歩 買い物", limit=5)
    assert [h["slug"] for h in yday_hits] == ["journal-2027-01-01"]

    # Medium-confidence / broad time cues ("最近", "去年") must NOT exempt journals.
    assert await search_wiki_pages(ctx, "herta", "最近 散歩 買い物", limit=5) == []
    assert await search_wiki_pages(ctx, "herta", "去年 散歩 買い物", limit=5) == []
