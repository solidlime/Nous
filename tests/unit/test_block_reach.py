"""#395: block splitter / aggregation / write linkage / engine block reach。"""

from __future__ import annotations

import asyncio
import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from nous.application.memory.block_index import delete_memory_blocks, replace_memory_blocks
from nous.application.use_cases import QdrantSemanticSearch
from nous.domain.memory.entities import Memory
from nous.domain.search.block_split import (
    BLOCK_EXAMINED_CAP,
    BLOCK_PER_PARENT_CAP,
    BLOCK_RESERVATION,
    aggregate_block_hits,
    split_blocks,
)
from nous.domain.search.diagnostics import BLOCK_INDEX_PARTIAL, SearchDiagnostics
from nous.domain.search.engine import SearchEngine, SearchQuery
from nous.domain.shared.errors import SearchError, VectorStoreError
from nous.domain.shared.result import Failure, Success


def _mem(key: str, content: str = "c") -> Memory:
    now = datetime.now(UTC)
    return Memory(key=key, content=content, created_at=now, updated_at=now, importance=0.5, emotion="neutral", tags=[])


# ---------------- splitter ----------------


def test_split_blocks_empty_and_short():
    assert split_blocks("") == ([], False)
    assert split_blocks("   \n ") == ([], False)
    blocks, partial = split_blocks("短い断片")
    assert blocks == ["短い断片"] and partial is False


def test_split_blocks_prefers_blank_line_then_newline_then_sentence():
    text = "A" * 100 + "\n\n" + "B" * 100 + "\n" + "C" * 20
    blocks, partial = split_blocks(text, max_chars=150)
    assert blocks[0] == "A" * 100
    assert all(len(b) <= 150 for b in blocks)
    assert not partial

    text2 = "A" * 80 + "\n" + "B" * 80
    blocks2, _ = split_blocks(text2, max_chars=100)
    assert blocks2[0] == "A" * 80

    text3 = "あ" * 30 + "。" + "い" * 30
    blocks3, _ = split_blocks(text3, max_chars=40)
    assert blocks3[0].endswith("。")
    assert len(blocks3[0]) == 31


def test_split_blocks_no_split_inside_code_fence_when_possible():
    fence = "```\nline1。\nline2。\n```"
    text = "A" * 30 + "\n\n" + fence + "\n\n" + "B" * 30
    blocks, _ = split_blocks(text, max_chars=60)
    assert any(fence in b for b in blocks)
    assert all(len(b) <= 60 for b in blocks)


def test_split_blocks_deterministic_and_capped():
    text = "\n\n".join(("段落" + str(i) + "。") * 20 for i in range(10))
    blocks1, _ = split_blocks(text, max_chars=100)
    blocks2, _ = split_blocks(text, max_chars=100)
    assert blocks1 == blocks2
    blocks3, partial = split_blocks(text, max_chars=100, max_blocks=2)
    assert len(blocks3) == 2 and partial is True


def test_aggregate_block_hits_caps_and_keeps_parent_max():
    hits = [
        ("a", 0.9),
        ("a", 0.8),
        ("a", 0.7),
        ("a", 0.6),
        ("a", 0.95),
        ("b", 0.85),
        ("c", 0.5),
    ]
    agg = aggregate_block_hits(hits, examined_cap=64, per_parent_cap=BLOCK_PER_PARENT_CAP)
    keys = [k for k, _ in agg]
    assert keys.count("a") == 1
    assert dict(agg)["a"] == 0.95
    assert keys[0] == "a"
    assert keys == sorted(keys, key=lambda k: dict(agg)[k], reverse=True)
    # examined cap limits scan: only top 2 raw hits considered
    agg2 = aggregate_block_hits(hits, examined_cap=2)
    assert [k for k, _ in agg2] == ["a"]


# ---------------- block index write/update/delete ----------------


class FakeVectorStore:
    def __init__(self, upsert_fail: bool = False, delete_fail: bool = False, raise_upsert: bool = False):
        self.calls: list[tuple] = []
        self.blocks: dict[tuple[str, str], list[str]] = {}
        self.upsert_fail = upsert_fail
        self.delete_fail = delete_fail
        self.raise_upsert = raise_upsert

    async def delete_blocks(self, persona, key):
        self.calls.append(("delete_blocks", persona, key))
        self.blocks.pop((persona, key), None)
        if self.delete_fail:
            return Failure(VectorStoreError("delete failed"))
        return Success(None)

    async def upsert_blocks(self, persona, key, blocks, batch_size=64):
        self.calls.append(("upsert_blocks", persona, key, list(blocks), batch_size))
        if self.raise_upsert:
            raise RuntimeError("boom")
        if self.upsert_fail:
            return Failure(VectorStoreError("upsert failed"))
        self.blocks[(persona, key)] = list(blocks)
        return Success(len(blocks))


def test_write_short_has_no_extra_cost():
    vs = FakeVectorStore()
    assert asyncio.run(replace_memory_blocks(vs, "p", "k1", "short")) is None
    assert vs.calls == []
    # update long -> short deletes stale blocks
    assert asyncio.run(replace_memory_blocks(vs, "p", "k1", "short", delete_if_short=True)) is None
    assert vs.calls == [("delete_blocks", "p", "k1")]


def test_write_long_regenerates_and_update_replaces():
    vs = FakeVectorStore()
    long_text = ("A" * 700 + "。\n\n") * 3
    assert asyncio.run(replace_memory_blocks(vs, "p", "k1", long_text, min_chars=739, max_chars=739)) is None
    kinds = [c[0] for c in vs.calls]
    assert kinds == ["delete_blocks", "upsert_blocks"]
    assert vs.calls[1][4] == 64  # batch 64
    expected, _ = split_blocks(long_text, max_chars=739)
    assert vs.blocks[("p", "k1")] == expected
    # update: delete old then upsert new
    vs.calls.clear()
    assert asyncio.run(replace_memory_blocks(vs, "p", "k1", long_text + "追記", min_chars=739)) is None
    assert [c[0] for c in vs.calls] == ["delete_blocks", "upsert_blocks"]


def test_write_failure_never_raises_and_reports_advisory():
    vs = FakeVectorStore(upsert_fail=True)
    long_text = "A" * 1000
    adv = asyncio.run(replace_memory_blocks(vs, "p", "k1", long_text, min_chars=739))
    assert adv == BLOCK_INDEX_PARTIAL
    vs2 = FakeVectorStore(raise_upsert=True)
    adv2 = asyncio.run(replace_memory_blocks(vs2, "p", "k1", long_text, min_chars=739))
    assert adv2 == BLOCK_INDEX_PARTIAL


def test_delete_blocks_reports_failure_without_raising():
    vs = FakeVectorStore(delete_fail=True)
    assert asyncio.run(delete_memory_blocks(vs, "p", "k1")) == BLOCK_INDEX_PARTIAL
    vs2 = FakeVectorStore()
    assert asyncio.run(delete_memory_blocks(vs2, "p", "k1")) is None
    assert ("delete_blocks", "p", "k1") in vs2.calls


def test_vector_stack_event_handlers_wire_blocks():
    from nous.application.context.vector_stack import VectorStackMixin

    class FakeParentStore(FakeVectorStore):
        async def upsert(self, persona, key, content, lifecycle_status="active"):
            self.calls.append(("upsert", persona, key))
            return Success(None)

        async def delete(self, persona, key):
            self.calls.append(("delete", persona, key))
            return Success(None)

    class Dummy(VectorStackMixin):
        pass

    long_mem = _mem("k1", "A" * 1000)
    dummy: Any = Dummy()
    dummy._vector_store = FakeParentStore()
    dummy.persona = "test"
    dummy.settings = SimpleNamespace(
        search=SimpleNamespace(block_min_chars=739, block_max_chars=739, block_max_blocks=512)
    )
    dummy.memory_repo = SimpleNamespace(find_by_key=lambda key: Success(long_mem))
    asyncio.run(VectorStackMixin._on_memory_vector_upsert(dummy, "memory.updated", {"key": "k1", "persona": "p"}))
    names = [c[0] for c in dummy._vector_store.calls]
    assert "upsert" in names and "upsert_blocks" in names and "delete_blocks" in names
    dummy._vector_store.calls.clear()
    asyncio.run(VectorStackMixin._on_memory_vector_delete(dummy, "memory.deleted", {"key": "k1", "persona": "p"}))
    names = [c[0] for c in dummy._vector_store.calls]
    assert "delete" in names and "delete_blocks" in names


# ---------------- engine block reach ----------------


class FakeKeyword:
    def __init__(self, pairs=None):
        self.pairs = pairs or []

    def search(self, query, limit=10, date_from=None, date_to=None, tags=None, **kwargs):
        return Success(self.pairs)


class FakeSemantic:
    persona = "p"

    def __init__(self, normal, block_result, is_failure=False):
        self.normal = normal
        self.block_result = block_result
        self.is_failure = is_failure
        self.block_calls: list[dict] = []

    async def search(self, query, limit=10, date_from=None, date_to=None):
        if self.is_failure:
            return Failure(SearchError("sem down"))
        return Success(self.normal)

    async def search_blocks(self, query, limit=32, date_from=None, date_to=None):
        self.block_calls.append({"limit": limit})
        if isinstance(self.block_result, Failure):
            return self.block_result
        return Success(self.block_result)


def test_engine_block_reservation_and_bounded_call():
    m1, m2, m3, m4 = _mem("m1"), _mem("m2"), _mem("m3"), _mem("m4")
    sem = FakeSemantic(
        normal=[(m1, 0.9)],
        block_result=[(m2, 0.8), (m1, 0.99), (m3, 0.7), (m4, 0.6)],
    )
    engine = SearchEngine(keyword_search=FakeKeyword(), semantic_search=sem)
    diag = SearchDiagnostics(trace_enabled=True)
    result = asyncio.run(engine.search(SearchQuery(text="q", mode="hybrid", top_k=10, diagnostics=diag)))
    assert isinstance(result, Success)
    keys = {r.memory.key for r in result.value}
    assert "m1" in keys
    assert "m2" in keys and "m3" in keys
    assert "m4" not in keys  # reservation cap = 2 block-only parents
    assert len(sem.block_calls) == 1
    assert sem.block_calls[0]["limit"] <= BLOCK_EXAMINED_CAP
    block_trace = [t for t in diag.trace if t.get("stage") == "block_reach"]
    assert block_trace and block_trace[0]["reserved"] == BLOCK_RESERVATION


def test_engine_block_failure_degrades_with_advisory():
    m1 = _mem("m1")
    sem = FakeSemantic(normal=[(m1, 0.9)], block_result=Failure(SearchError("block boom")))
    engine = SearchEngine(keyword_search=FakeKeyword(), semantic_search=sem)
    diag = SearchDiagnostics(trace_enabled=False)
    result = asyncio.run(engine.search(SearchQuery(text="q", mode="hybrid", top_k=5, diagnostics=diag)))
    assert isinstance(result, Success)
    assert "m1" in {r.memory.key for r in result.value}
    assert any(a.code == BLOCK_INDEX_PARTIAL for a in diag.advisories)


def test_engine_semantic_only_merges_blocks():
    m1, m2 = _mem("m1"), _mem("m2")
    sem = FakeSemantic(normal=[(m1, 0.9)], block_result=[(m2, 0.85)])
    engine = SearchEngine(keyword_search=FakeKeyword(), semantic_search=sem)
    result = asyncio.run(engine.search(SearchQuery(text="q", mode="semantic", top_k=5)))
    assert isinstance(result, Success)
    assert {"m1", "m2"} <= {r.memory.key for r in result.value}


def test_qdrant_semantic_search_blocks_aggregates_and_propagates_failure():
    class FakeVS:
        def __init__(self):
            self.limits: list[int] = []

        async def search_blocks(self, persona, query, limit):
            self.limits.append(limit)
            return Success([("m1", 0.9), ("m1", 0.8), ("m2", 0.7)])

    class FakeRepo:
        def find_by_keys(self, keys):
            return Success({k: _mem(k) for k in keys})

    vs = FakeVS()
    adapter = QdrantSemanticSearch(cast("Any", vs), cast("Any", FakeRepo()))
    adapter.persona = "p"
    res = asyncio.run(adapter.search_blocks("q", limit=1000))
    assert isinstance(res, Success)
    assert [m.key for m, _ in res.value] == ["m1", "m2"]
    assert vs.limits == [BLOCK_EXAMINED_CAP]

    class FailVS:
        async def search_blocks(self, persona, query, limit):
            return Failure(VectorStoreError("down"))

    adapter2 = QdrantSemanticSearch(cast("Any", FailVS()), cast("Any", FakeRepo()))
    res2 = asyncio.run(adapter2.search_blocks("q", limit=8))
    assert isinstance(res2, Failure)


# ---------------- qdrant adapter block API ----------------


def test_qdrant_adapter_block_methods():
    from nous.infrastructure.qdrant.adapter import QdrantVectorStore

    class FakeClient:
        def __init__(self):
            self.upserted: list = []
            self.deleted: list = []
            self.queries: list[dict] = []

        async def upsert(self, collection_name, points):
            self.upserted.extend(points)

        async def delete(self, collection_name, points_selector):
            self.deleted.append(points_selector)

        async def query_points(self, collection_name, query, limit=10, query_filter=None, **kwargs):
            self.queries.append({"limit": limit, "query_filter": query_filter})
            return SimpleNamespace(
                points=[SimpleNamespace(payload={"point_kind": "block", "memory_key": "k1", "key": "k1"}, score=0.5)]
            )

    client = FakeClient()
    mgr = SimpleNamespace(get_client=lambda: _async_value(client))

    async def _encode_batch(texts, is_query=False):
        return _array_batch(texts)

    async def _encode_one(text, is_query=False):
        return _array_one()

    emb = SimpleNamespace(
        config=SimpleNamespace(model="m", dimensions=None),
        is_loaded=True,
        ensure_loaded_background=lambda: None,
        async_encode_batch=_encode_batch,
        async_encode=_encode_one,
    )
    store = QdrantVectorStore(cast("Any", mgr), cast("Any", emb), "memory_")
    res = asyncio.run(store.upsert_blocks("p", "k1", ["a", "b"], batch_size=1))
    assert isinstance(res, Success) and len(client.upserted) == 2
    ids = [p.id for p in client.upserted]
    assert ids[0] == store.block_point_id("k1", 0) and ids[1] == store.block_point_id("k1", 1)
    payload = client.upserted[0].payload
    assert payload["point_kind"] == "block" and payload["persona"] == "p"
    assert payload["memory_key"] == "k1" and payload["block_index"] == 0 and payload["block_count"] == 2

    sres = asyncio.run(store.search_blocks("p", "query", limit=999))
    assert isinstance(sres, Success) and sres.value == [("k1", 0.5)]
    assert client.queries[-1]["limit"] == 64
    assert client.queries[-1]["query_filter"] is not None

    dres = asyncio.run(store.delete_blocks("p", "k1"))
    assert isinstance(dres, Success) and len(client.deleted) == 1

    # parent search excludes block points via filter
    pres = asyncio.run(store.search("p", "query", limit=5))
    assert isinstance(pres, Success)
    assert client.queries[-1]["query_filter"] is not None


async def _async_value(v):
    return v


def _array_batch(texts):
    return np.array([[0.1, 0.2] for _ in texts])


def _array_one():
    return np.array([0.1, 0.2])


# ---------------- qdrant absent fallback ----------------


def test_engine_without_semantic_adapter_still_works():
    m1 = _mem("m1")
    engine = SearchEngine(keyword_search=FakeKeyword([(m1, 0.7)]), semantic_search=None)
    result = asyncio.run(engine.search(SearchQuery(text="q", mode="hybrid", top_k=5)))
    assert isinstance(result, Success) and [r.memory.key for r in result.value] == ["m1"]


# ---------------- backfill script split function ----------------


def test_backfill_plan_blocks_single_function():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "backfill_memory_blocks.py"
    spec = importlib.util.spec_from_file_location("backfill_memory_blocks", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.plan_blocks("short") == []
    long_text = ("あ" * 400 + "。\n\n") * 3
    blocks = mod.plan_blocks(long_text, min_chars=739, max_chars=739)
    assert blocks and all(len(b) <= 739 for b in blocks)
