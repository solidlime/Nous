"""Task 5: QdrantClientManager.reconnect is serialized via asyncio.Lock."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

import pytest

from nous.infrastructure.qdrant.client import QdrantClientManager


@pytest.mark.asyncio
async def test_reconnect_holds_lock_during_swap():
    """reconnect() must hold _lock while swapping the client (docstring contract)."""
    mgr = QdrantClientManager(url="http://x:6333")
    release = asyncio.Event()

    class FakeClient:
        async def get_collections(self):
            await release.wait()
            return SimpleNamespace(collections=[])

        async def close(self):
            pass

    with patch("qdrant_client.AsyncQdrantClient", return_value=FakeClient()):
        task = asyncio.create_task(mgr.reconnect(new_url="http://y:6333"))
        await asyncio.sleep(0.05)
        try:
            assert mgr._lock.locked()
        finally:
            release.set()
            result = await task
    assert result["status"] == "connected"
    assert mgr.url == "http://y:6333"


def test_get_client_rebuilds_client_from_dead_loop():
    """Client created on a dead (temporary) event loop is rebuilt in the current loop."""
    mgr = QdrantClientManager(url="http://localhost:6333")

    async def connect():
        return await mgr.connect()

    async def get():
        client = await mgr.get_client()
        return client, asyncio.get_running_loop()

    loop1 = asyncio.new_event_loop()
    try:
        c1 = loop1.run_until_complete(connect())
    finally:
        loop1.close()

    loop2 = asyncio.new_event_loop()
    try:
        c2, running = loop2.run_until_complete(get())
    finally:
        loop2.close()

    assert c2 is not c1
    state = mgr._states.get(running)
    assert state is not None
    assert state.client is c2
    assert mgr._client is None  # no running loop outside coroutine


def test_other_loop_close_health_check_never_closes_live_client():
    """Loop B get_client/health_check/close must not close loop A's live client."""
    mgr = QdrantClientManager(url="http://localhost:6333")

    class FakeClient:
        def __init__(self):
            self.closed = False
            self.collections_called = 0

        async def get_collections(self):
            self.collections_called += 1
            return SimpleNamespace(collections=[])

        async def close(self):
            self.closed = True

    async def scenario():
        with patch("qdrant_client.AsyncQdrantClient", side_effect=lambda **kw: FakeClient()):
            client_a = cast("Any", await mgr.get_client())
            state_a = mgr._states[asyncio.get_running_loop()]

            def run_loop_b():
                async def loop_b():
                    client_b = cast("Any", await mgr.get_client())
                    assert client_b is not client_a
                    state_b = mgr._states[asyncio.get_running_loop()]
                    assert state_b is not state_a
                    assert await mgr.health_check() is True
                    await mgr.close()
                    return client_b, state_b

                return asyncio.run(loop_b())

            client_b, state_b = await asyncio.to_thread(run_loop_b)
            assert client_b.closed is True
            assert client_a.closed is False
            assert client_a.collections_called == 0
            assert await mgr.get_client() is client_a
            assert mgr._states[asyncio.get_running_loop()] is state_a
            await mgr.close()
            assert client_a.closed is True
            assert state_b.client is None

    asyncio.run(scenario())
