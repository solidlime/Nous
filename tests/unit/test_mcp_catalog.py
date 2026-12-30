"""MCPカタログ + わりあてAPIのテスト（#308 S1）。

移行の冪等性・マスク保持・削除時detach・重複409・検証400を機械判定する。
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from nous.domain.config import mcp_catalog
from nous.domain.config.chat_config import ChatConfig, ChatConfigFileRepository

pytestmark = pytest.mark.unit


@pytest.fixture
def data_root(tmp_path, monkeypatch):
    root = str(tmp_path)
    settings = SimpleNamespace(data_root=root)
    monkeypatch.setattr("nous.config.settings.get_settings", lambda: settings)
    return root


def _persona(root: str, name: str, mcp_servers: list[dict]) -> None:
    repo = ChatConfigFileRepository(root)
    cfg = ChatConfig(persona=name, mcp_servers=mcp_servers)
    repo.save(cfg)


def test_migration_idempotent_and_headers_preserved(data_root: str) -> None:
    _persona(
        data_root,
        "herta",
        [
            {
                "name": "My Hub",
                "transport": "http",
                "url": "http://x:1",
                "headers": {"Authorization": "Bearer secret-token-123"},
            }
        ],
    )
    cat1 = mcp_catalog.load_catalog(data_root)
    assert [s["id"] for s in cat1["servers"]] == ["my-hub"]
    assert cat1["servers"][0]["headers"]["Authorization"] == "Bearer secret-token-123"
    with open(mcp_catalog.catalog_path(data_root), encoding="utf-8") as f:
        saved = f.read()
    cat2 = mcp_catalog.ensure_mcp_catalog_migrated(data_root)
    assert cat2 == cat1
    with open(mcp_catalog.catalog_path(data_root), encoding="utf-8") as f:
        assert f.read() == saved
    repo = ChatConfigFileRepository(data_root)
    assert repo.get("herta").mcp_enabled == ["my-hub"]


def test_masked_list_hides_secret(data_root: str) -> None:
    _persona(
        data_root,
        "herta",
        [{"name": "hub", "url": "http://x", "headers": {"Authorization": "Bearer secret-token-123"}}],
    )
    cat = mcp_catalog.load_catalog(data_root)
    masked = mcp_catalog.mask_server(cat["servers"][0])
    assert masked["headers"]["Authorization"] == "Bear****"
    eff = mcp_catalog.effective_mcp_servers(data_root, ChatConfigFileRepository(data_root).get("herta"))
    assert eff[0]["headers"]["Authorization"] == "Bearer secret-token-123"


class FakeMCP:
    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], Any] = {}

    def custom_route(self, path: str, methods: list[str]):
        def register(fn):
            for m in methods:
                self.routes[(path, m)] = fn
            return fn

        return register


class FakeRequest:
    def __init__(self, path_params=None, body=None, query_params=None):
        self.path_params = path_params or {}
        self._body = body
        self.query_params = query_params or {}

    async def json(self):
        return self._body


@pytest.fixture
def routes(data_root, monkeypatch):
    from nous.api.http.routers import mcp_servers as router

    monkeypatch.setattr(router, "get_settings", lambda: SimpleNamespace(data_root=data_root))

    _persona(
        data_root,
        "herta",
        [{"name": "hub", "url": "http://x", "headers": {"Authorization": "Bearer secret-token-123"}}],
    )
    mcp = FakeMCP()
    router.register_mcp_server_routes(mcp)
    return mcp


def _post(mcp, body):
    return asyncio.run(mcp.routes[("/api/mcp/servers", "POST")](FakeRequest(body=body)))


def _body(res):
    return json.loads(res.body)


def test_router_create_duplicate_and_validation(routes) -> None:
    res = _post(routes, {"name": "Hub", "transport": "http", "url": "http://y"})
    assert res.status_code == 409  # hub は移行で登録済み
    res = _post(routes, {"name": "newone", "transport": "http"})
    assert res.status_code == 400
    res = _post(routes, {"name": "stdio1", "transport": "stdio", "command": "uvx", "args": ["mcp"]})
    assert res.status_code == 201
    assert _body(res)["id"] == "stdio1"


def test_router_mask_keep_roundtrip(routes) -> None:
    put = routes.routes[("/api/mcp/servers/{sid}", "PUT")]
    res = asyncio.run(put(FakeRequest({"sid": "hub"}, body={"headers": {"Authorization": "Bear****"}})))
    assert res.status_code == 200
    res = asyncio.run(
        put(FakeRequest({"sid": "hub"}, body={"headers": {"Authorization": {"$set": "Bearer new-token-999"}}}))
    )
    assert _body(res)["headers"]["Authorization"] == "Bear****"
    cat = mcp_catalog.load_catalog(str(routes.__dict__.get("root", "")) or _root(routes))
    assert cat["servers"][0]["headers"]["Authorization"] == "Bearer new-token-999"


def _root(mcp) -> str:
    from nous.config.settings import get_settings

    return get_settings().data_root


def test_router_delete_requires_confirm_and_detaches(routes, data_root) -> None:
    delete = routes.routes[("/api/mcp/servers/{sid}", "DELETE")]
    res = asyncio.run(delete(FakeRequest({"sid": "hub"})))
    assert res.status_code == 409
    assert _body(res).get("assigned") == ["herta"]
    res = asyncio.run(delete(FakeRequest({"sid": "hub"}, query_params={"confirm": "1"})))
    assert res.status_code == 200
    assert _body(res)["detached"] == ["herta"]
    assert ChatConfigFileRepository(data_root).get("herta").mcp_enabled == []


def test_router_assignment_unknown_id_400(routes) -> None:
    put = routes.routes[("/api/mcp/assignments/{persona}", "PUT")]
    res = asyncio.run(put(FakeRequest({"persona": "herta"}, body={"servers": ["nope"]})))
    assert res.status_code == 400
    res = asyncio.run(put(FakeRequest({"persona": "herta"}, body={"servers": ["hub"]})))
    assert res.status_code == 200
