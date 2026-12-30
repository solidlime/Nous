"""Shared fixtures and helpers for unit tests."""

from __future__ import annotations

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nous.domain.shared.result import Success
from nous.infrastructure.sqlite.connection import SQLiteConnection


@pytest.fixture(scope="session")
def _sqlite_schema_template(tmp_path_factory):
    """Build the SQLite schema once per worker instead of per test."""
    data_dir = tmp_path_factory.mktemp("sqlite_template")
    conn = SQLiteConnection(data_dir=str(data_dir), persona="test")
    conn.initialize_schema()
    conn.close()
    return data_dir


@pytest.fixture
def sqlite_conn(tmp_path, _sqlite_schema_template):
    """Shared SQLiteConnection with fully-initialised schema."""
    import shutil

    for name in ("memory.sqlite", "inventory.sqlite"):
        src = _sqlite_schema_template / "test" / "db" / name
        dst = tmp_path / "test" / "db" / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    conn = SQLiteConnection(data_dir=str(tmp_path), persona="test")
    yield conn
    conn.close()


@pytest.fixture(autouse=True)
def _clear_global_state():
    """Isolate module-level state (query cache / background tasks) between tests."""
    from nous.domain.memory.service import _background_tasks
    from nous.domain.search.engine import _query_cache

    _query_cache.clear()
    _background_tasks.clear()
    yield
    _query_cache.clear()
    _background_tasks.clear()


@pytest.fixture
def mock_app_context(tmp_path):
    """Comprehensive mock app context with all common services."""
    ctx = MagicMock()
    ctx.memory_service = MagicMock()
    ctx.memory_service.create_memory = AsyncMock()
    ctx.memory_service.count_memories.return_value = Success(0)
    ctx.search_engine = AsyncMock()
    ctx.search_engine.set_persona = MagicMock(return_value=None)
    ctx.persona_service = MagicMock()
    ctx.equipment_service = MagicMock()
    ctx.entity_service = MagicMock()
    ctx.event_bus = AsyncMock()
    ctx.vector_store = None
    ctx.settings = MagicMock()
    # MagicMock のままだと Path("MagicMock")/... がリポジトリ直下に書かれる。
    ctx.settings.data_root = str(tmp_path)
    return ctx


@asynccontextmanager
async def mcp_tool_context(mock_ctx, persona="test_persona"):
    """Context manager that patches MCP tool dependencies for testing."""
    with (
        patch("nous.api.mcp.tools.AppContextRegistry") as mock_reg,
        patch("nous.api.mcp.tools.get_current_persona", return_value=persona),
    ):
        mock_reg.get.return_value = mock_ctx
        yield mock_reg


@pytest.fixture
def persona_root(tmp_path, monkeypatch):
    r"""\`\`inbox.send()\`\` の宛先実在判定を tmp の \`\`persona_dir\`\` に向ける（実データを触らない）。"""
    import nous.config.settings as settings_mod

    monkeypatch.setenv("NOUS_DATA_ROOT", str(tmp_path))
    settings_mod.get_settings.cache_clear()
    root = tmp_path / "persona"
    root.mkdir()
    yield root
    settings_mod.get_settings.cache_clear()


@pytest.fixture
def personas(persona_root):
    r"""\`\`personas("a", "b")\`\` — inbox の宛先として実在させる persona を並べる。"""

    def make(*names: str) -> None:
        for name in names:
            (persona_root / name).mkdir(exist_ok=True)

    return make
