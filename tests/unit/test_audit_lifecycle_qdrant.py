"""Regression tests for audit Lane 1B (#3, #4, #6, #11, #18)."""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest

from nous.application.wiki.conflicts import ConflictsMixin
from nous.domain.memory import service as memory_service_module
from nous.domain.shared.result import Success
from nous.infrastructure.qdrant.adapter import QdrantVectorStore
from nous.infrastructure.qdrant.client import QdrantClientManager


def _make_store(client, *, model="test-model", dimensions=2):
    mgr = MagicMock()
    mgr.get_client = AsyncMock(return_value=client)
    embedding = MagicMock()
    embedding.config = SimpleNamespace(model=model, dimensions=dimensions)
    embedding.is_loaded = True
    embedding.async_encode = AsyncMock(return_value=np.array([0.1, 0.2]))
    embedding.async_encode_batch = AsyncMock(
        side_effect=lambda texts, is_query=False: np.array([[1.0, 0.0] for _ in texts]),
    )
    return QdrantVectorStore(mgr, embedding, "memory_"), embedding


# #3 -------------------------------------------------------------------------


def test_cross_loop_client_isolation_close_and_health_check():
    mgr = QdrantClientManager(url="http://localhost:6333")

    class FakeClient:
        def __init__(self):
            self.closed = False
            self.health_calls = 0

        async def get_collections(self):
            self.health_calls += 1
            return SimpleNamespace(collections=[SimpleNamespace(name="memory_p")])

        async def close(self):
            self.closed = True

    async def scenario():
        with patch("qdrant_client.AsyncQdrantClient", side_effect=lambda **kw: FakeClient()):
            client_a: Any = await mgr.get_client()

            def loop_b():
                async def work():
                    client_b: Any = await mgr.get_client()
                    assert client_b is not client_a
                    assert await mgr.health_check() is True
                    await mgr.close()
                    return client_b

                return asyncio.run(work())

            client_b: Any = await asyncio.to_thread(loop_b)
            assert client_b.closed is True
            assert client_a.closed is False
            assert client_a.health_calls == 0
            assert await mgr.get_client() is client_a
            await mgr.close()
            assert client_a.closed is True

    asyncio.run(scenario())


# #4 -------------------------------------------------------------------------


class _LifecycleClient:
    def __init__(self, existing):
        self.existing = existing
        self.payloads = []
        self.upserted = []

    async def retrieve(self, collection_name, ids, with_payload=True, with_vectors=False):
        return [SimpleNamespace(payload=dict(self.existing), id=ids[0])]

    async def set_payload(self, collection_name, payload, points):
        self.payloads.append(payload)

    async def upsert(self, collection_name, points):
        self.upserted.extend(points)


@pytest.mark.asyncio
async def test_upsert_early_return_syncs_lifecycle_status():
    existing = {
        "key": "k1",
        "content": "hello",
        "lifecycle_status": "active",
    }
    client = _LifecycleClient(existing)
    store, embedding = _make_store(client)
    existing["embedding_fingerprint"] = store.embedding_fingerprint("hello")

    result = await store.upsert("p", "k1", "hello", lifecycle_status="tombstoned")

    assert result.is_ok
    embedding.async_encode.assert_not_awaited()
    assert client.upserted == []
    assert client.payloads == [{"lifecycle_status": "tombstoned"}]


@pytest.mark.asyncio
async def test_upsert_prev_none_updates_missing_lifecycle_and_fingerprint():
    existing = {
        "key": "k1",
        "content": "hello",
        "lifecycle_status": "archived",
    }
    client = _LifecycleClient(existing)
    store, embedding = _make_store(client)

    result = await store.upsert("p", "k1", "hello", lifecycle_status="active")

    assert result.is_ok
    embedding.async_encode.assert_not_awaited()
    assert client.payloads == [
        {
            "embedding_fingerprint": store.embedding_fingerprint("hello"),
            "lifecycle_status": "active",
        }
    ]


@pytest.mark.asyncio
async def test_search_filter_excludes_blocks_and_tombstoned_only():
    class SearchClient:
        def __init__(self):
            self.query_filter = None

        async def query_points(self, **kwargs):
            self.query_filter = kwargs["query_filter"]
            return SimpleNamespace(points=[])

    client = SearchClient()
    store, _embedding = _make_store(client)
    result = await store.search("p", "query")

    assert result.is_ok
    query_filter: Any = client.query_filter
    pairs = {(cond.key, cond.match.value) for cond in query_filter.must_not}
    assert pairs == {
        ("point_kind", "block"),
        ("lifecycle_status", "tombstoned"),
    }
    assert not query_filter.must


# #11 ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_upsert_blocks_stores_content_for_reencode():
    class UpsertClient:
        def __init__(self):
            self.points = []

        async def upsert(self, collection_name, points):
            self.points.extend(points)

    client = UpsertClient()
    store, _embedding = _make_store(client)
    result = await store.upsert_blocks("p", "k1", ["first block", "second block"])

    assert result.is_ok
    assert [pt.payload["content"] for pt in client.points] == ["first block", "second block"]
    assert all(pt.payload["point_kind"] == "block" for pt in client.points)


@pytest.mark.asyncio
async def test_reencode_stale_reencodes_block_and_warns_on_contentless_block(caplog):
    stale_fp = "stale-fingerprint"

    class ReencodeClient:
        def __init__(self):
            self.records = [
                SimpleNamespace(
                    id="block-1",
                    payload={
                        "key": "k1",
                        "point_kind": "block",
                        "content": "block text",
                        "block_index": 0,
                        "embedding_fingerprint": stale_fp,
                        "lifecycle_status": "active",
                    },
                ),
                SimpleNamespace(
                    id="legacy-block",
                    payload={"key": "k1", "point_kind": "block"},
                ),
                SimpleNamespace(
                    id="memory-1",
                    payload={"key": "k2", "content": "memory text", "embedding_fingerprint": "stale"},
                ),
            ]
            self.upserted = []
            self._offset = 0

        async def get_collection(self, collection_name):
            return SimpleNamespace(points_count=len(self.records))

        async def scroll(self, collection_name, limit=10, offset=None, with_payload=True, with_vectors=False):
            self._offset = 0 if offset is None else offset
            page = self.records[self._offset : self._offset + limit]
            nxt = self._offset + limit if self._offset + limit < len(self.records) else None
            return page, nxt

        async def upsert(self, collection_name, points):
            self.upserted.extend(points)

    client = ReencodeClient()
    store, embedding = _make_store(client, model="model-a", dimensions=2)

    with caplog.at_level(logging.WARNING):
        result = await store.reencode_stale("p", batch_size=10)

    assert isinstance(result, Success)
    value: int = result.value
    assert value == 2
    assert sorted(pt.id for pt in client.upserted) == ["block-1", "memory-1"]
    block_payload = next(pt.payload for pt in client.upserted if pt.id == "block-1")
    assert block_payload["content"] == "block text"
    assert block_payload["point_kind"] == "block"
    assert block_payload["block_index"] == 0
    assert block_payload["lifecycle_status"] == "active"
    assert block_payload["embedding_fingerprint"] == store.embedding_fingerprint("block text")
    assert "1 legacy block points missing content" in caplog.text
    encoded = [text for call in embedding.async_encode_batch.await_args_list for text in call.args[0]]
    assert sorted(encoded) == ["block text", "memory text"]


# #6 -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_drain_background_tasks_waits_for_current_loop_task():
    done = asyncio.Event()

    async def work():
        await asyncio.sleep(0.01)
        done.set()

    task = memory_service_module._track_background_task(work())
    await memory_service_module.drain_background_tasks(timeout=1.0)

    assert done.is_set()
    assert task.done()
    assert not task.cancelled()


@pytest.mark.asyncio
async def test_drain_background_tasks_cancels_hung_task_on_timeout(caplog):
    cancelled = asyncio.Event()

    async def hang():
        try:
            await asyncio.sleep(60)
        finally:
            cancelled.set()

    task = memory_service_module._track_background_task(hang())
    await asyncio.sleep(0)
    with caplog.at_level(logging.WARNING):
        await memory_service_module.drain_background_tasks(timeout=0.05)

    assert cancelled.is_set()
    assert task.cancelled()
    assert "cancelled 1 task(s)" in caplog.text


def test_drain_background_tasks_ignores_other_loop_task():
    other_loop = asyncio.new_event_loop()
    task = other_loop.create_task(asyncio.sleep(60))
    memory_service_module._background_tasks.add(task)
    try:
        asyncio.run(memory_service_module.drain_background_tasks(timeout=0.05))
        assert not task.done()
    finally:
        memory_service_module._background_tasks.discard(task)
        task.cancel()
        other_loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
        other_loop.close()


# #18 ------------------------------------------------------------------------


def test_import_nous_main_has_no_side_effects_and_no_mcp_attr():
    code = (
        "import threading; "
        "before = {t.ident for t in threading.enumerate()}; "
        "import nous.main as m; "
        "after = {t.ident for t in threading.enumerate()}; "
        "assert not hasattr(m, 'mcp'), 'module-level mcp must be removed'; "
        "assert after == before, f'import started threads: {after - before}'; "
        "print('clean-import')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(Path(__file__).resolve().parents[2]),
        capture_output=True,
        text=True,
        env=os.environ.copy(),
    )
    assert result.returncode == 0, result.stderr
    assert "clean-import" in result.stdout


def test_create_app_without_start_workers_starts_no_thread(tmp_path):
    code = (
        "import threading; "
        "import nous.main as m; "
        "before = {t.ident for t in threading.enumerate()}; "
        "mcp = m.create_app(start_workers=False); "
        "after = {t.ident for t in threading.enumerate()}; "
        "assert after == before, f'create_app started threads: {after - before}'; "
        "assert mcp is not None; "
        "print('no-worker')"
    )
    env = os.environ.copy()
    env["NOUS_DATA_ROOT"] = str(tmp_path)
    env["NOUS_PI_AGENT_DIR"] = str(tmp_path / "pi")
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(Path(__file__).resolve().parents[2]),
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "no-worker" in result.stdout


def test_journal_run_with_drain_waits_for_background_task():
    from nous.application.wiki import journal

    completed = []

    async def create_memory():
        async def evolve():
            await asyncio.sleep(0.02)
            completed.append(True)

        memory_service_module._track_background_task(evolve())
        return Success(None)

    result = asyncio.run(journal._run_with_drain(create_memory()))

    assert result.is_ok
    assert completed == [True]


def test_conflicts_record_open_question_drains_background_task():
    completed = []

    class FakeWorker(ConflictsMixin):
        def __init__(self):
            self._cfg: Any = SimpleNamespace(max_open_questions=3)

        @staticmethod
        def _open_questions(ctx):
            return []

        def _record_event(self, ctx, persona, summary, detail=None, *, event_type="wiki.compiled"):
            pass

    async def create_memory(**kwargs):
        async def evolve():
            await asyncio.sleep(0.02)
            completed.append(True)

        memory_service_module._track_background_task(evolve())
        return Success(None)

    ctx = SimpleNamespace(memory_service=SimpleNamespace(create_memory=create_memory))
    worker = FakeWorker()

    worker._record_open_question(
        ctx,
        "persona",
        "what changed?",
        topic="topic",
        key="open-question-key",
    )

    assert completed == [True]
