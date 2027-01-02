from __future__ import annotations

import asyncio
import contextlib
import weakref
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from nous.infrastructure import runtime_status
from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from qdrant_client import AsyncQdrantClient

logger = get_logger(__name__)


@dataclass
class _LoopState:
    """Per-event-loop Qdrant client state (no strong reference to the loop)."""

    client: AsyncQdrantClient | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class QdrantClientManager:
    """Manages Qdrant client lifecycle with async-first API.

    Clients are isolated per running event loop so a temporary loop (e.g.
    asyncio.run in a worker thread) can never close another loop's client.
    """

    def __init__(self, url: str = "http://localhost:6333", api_key: str | None = None) -> None:
        self.url = url
        self.api_key = api_key
        self._states: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopState] = weakref.WeakKeyDictionary()

    @staticmethod
    def _running_loop() -> asyncio.AbstractEventLoop:
        return asyncio.get_running_loop()

    def _state(self, loop: asyncio.AbstractEventLoop | None = None) -> _LoopState:
        loop = loop or self._running_loop()
        state = self._states.get(loop)
        if state is None:
            state = _LoopState()
            self._states[loop] = state
        return state

    @property
    def _client(self) -> AsyncQdrantClient | None:
        try:
            state = self._states.get(asyncio.get_running_loop())
        except RuntimeError:
            return None
        return state.client if state is not None else None

    @property
    def _lock(self) -> asyncio.Lock:
        return self._state().lock

    async def get_client(self) -> AsyncQdrantClient:
        """Get a client bound to the current running loop."""
        state = self._state()
        async with state.lock:
            return await self._connect_locked(state)

    async def connect(self) -> AsyncQdrantClient:
        """Lazily connect to Qdrant on the current running loop."""
        state = self._state()
        async with state.lock:
            return await self._connect_locked(state)

    async def _connect_locked(self, state: _LoopState) -> AsyncQdrantClient:
        """Create the current loop's client if absent. Caller must hold state.lock."""
        if state.client is None:
            from qdrant_client import AsyncQdrantClient

            state.client = AsyncQdrantClient(
                url=self.url,
                api_key=self.api_key,
                timeout=30,
            )
            logger.info("Qdrant client connected to %s", self.url)
        return state.client

    async def close(self) -> None:
        """Close the current loop's Qdrant client and drop its state entry."""
        loop = self._running_loop()
        state = self._states.pop(loop, None)
        if state is None or state.client is None:
            return
        try:
            await state.client.close()
        except Exception as e:
            logger.warning("Error closing Qdrant client: %s", e)
        finally:
            state.client = None

    async def health_check(self) -> bool:
        """Check if Qdrant is reachable (async)."""
        try:
            client = await self.get_client()
            await client.get_collections()
            runtime_status.report("qdrant", ok=True, url=self.url, error="")
            return True
        except Exception as e:
            logger.warning("Qdrant health check failed: %s", e)
            runtime_status.report("qdrant", ok=False, url=self.url, error=str(e))
            return False

    async def reconnect(
        self,
        new_url: str | None = None,
        new_api_key: str | None = None,
    ) -> dict:
        """Reconnect the current loop's client and clear other loops' cached state."""
        loop = self._running_loop()
        state = self._state(loop)
        async with state.lock:
            old_client = state.client
            old_url = self.url
            old_api_key = self.api_key

            if new_url:
                self.url = new_url
            if new_api_key is not None:
                self.api_key = new_api_key

            state.client = None

            try:
                client = await self._connect_locked(state)
                collections = await client.get_collections()
                # Other loops' clients are not closed from this loop; just drop cache.
                for other_loop in [lp for lp in list(self._states.keys()) if lp is not loop]:
                    self._states.pop(other_loop, None)
                if old_client is not None:
                    with contextlib.suppress(Exception):
                        await old_client.close()
                logger.info("Qdrant reconnected to %s", self.url)
                return {
                    "status": "connected",
                    "url": self.url,
                    "collections": len(collections.collections),
                    "message": f"Connected to {self.url}",
                }
            except Exception as e:
                logger.error("Failed to reconnect to Qdrant: %s", e)
                state.client = old_client
                self.url = old_url
                self.api_key = old_api_key
                return {
                    "status": "error",
                    "url": self.url,
                    "collections": 0,
                    "message": f"Reconnect failed, reverted: {e}",
                }

    async def get_connection_status(self) -> dict:
        """Return current loop's connection status without crossing loops."""
        try:
            state = self._states.get(asyncio.get_running_loop())
        except RuntimeError:
            return {"status": "disconnected", "url": self.url, "collections": []}
        if state is None or state.client is None:
            return {"status": "disconnected", "url": self.url, "collections": []}
        try:
            collections = await state.client.get_collections()
            return {
                "status": "connected",
                "url": self.url,
                "collections": [c.name for c in collections.collections],
            }
        except Exception:
            return {"status": "disconnected", "url": self.url, "collections": []}
