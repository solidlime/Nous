"""承認ポリシー API（GET/PUT /api/approval/policy）。"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import pytest

from nous.api.http.routers.admin import register_admin_routes
from nous.config.runtime_config import RuntimeConfigManager

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset_singleton():
    RuntimeConfigManager.reset()
    yield
    RuntimeConfigManager.reset()


@pytest.fixture()
def handlers(tmp_path, monkeypatch):
    monkeypatch.setenv("NOUS_PI_AGENT_DIR", str(tmp_path / "agent"))
    from nous.config.settings import Settings

    mock_settings = Settings(data_root=str(tmp_path / "data"))
    monkeypatch.delenv("NOUS_API_KEY", raising=False)
    with patch("nous.config.runtime_config.get_settings", return_value=mock_settings):
        captured: dict = {}

        class FakeMcp:
            def custom_route(self, path, methods):
                def deco(fn):
                    for method in methods:
                        captured[(path, method)] = fn
                    return fn

                return deco

        register_admin_routes(FakeMcp())
        yield captured


class _FakeRequest:
    def __init__(self, body=None, authorization=None, query=""):
        self._body = body if body is not None else {}
        self.headers = {"authorization": authorization} if authorization else {}
        self.query_params = query

    async def json(self):
        return self._body


def _body(resp):
    return json.loads(resp.body)


def _get(handlers, authorization=None):
    return handlers[("/api/approval/policy", "GET")](_FakeRequest(None, authorization))


def _put(handlers, body, authorization=None):
    return handlers[("/api/approval/policy", "PUT")](_FakeRequest(body, authorization))


async def test_get_default_when_missing(handlers):
    resp = await _get(handlers)
    assert resp.status_code == 200
    assert _body(resp) == {"allowAll": False, "allowDirs": []}


async def test_put_then_get_roundtrip(handlers, tmp_path):
    resp = await _put(handlers, {"allowAll": True, "allowDirs": ["/root/workspace/Nous", "/root/workspace/Nous"]})
    assert resp.status_code == 200
    assert _body(resp) == {"allowAll": True, "allowDirs": ["/root/workspace/Nous"]}
    saved = tmp_path / "agent" / "approval-policy.json"
    assert json.loads(saved.read_text()) == {"allowAll": True, "allowDirs": ["/root/workspace/Nous"]}
    assert not list((tmp_path / "agent").glob(".approval-policy.*"))
    resp = await _get(handlers)
    assert _body(resp) == {"allowAll": True, "allowDirs": ["/root/workspace/Nous"]}


async def test_corrupt_file_falls_back_to_default(handlers, tmp_path):
    agent_dir = tmp_path / "agent"
    agent_dir.mkdir(parents=True)
    (agent_dir / "approval-policy.json").write_text("{oops")
    resp = await _get(handlers)
    assert resp.status_code == 200
    assert _body(resp) == {"allowAll": False, "allowDirs": []}


@pytest.mark.parametrize(
    "body",
    [
        {"allowAll": "true", "allowDirs": []},
        {"allowAll": False, "allowDirs": "relative"},
        {"allowAll": False, "allowDirs": ["relative/path"]},
        {"allowAll": False, "allowDirs": ["/"]},
        {"allowAll": False, "allowDirs": ["//"]},
        {"allowAll": False, "allowDirs": ["/a/.."]},
        {"allowAll": False, "allowDirs": [f"/tmp/d{i}" for i in range(51)]},
    ],
)
async def test_put_rejects_invalid(handlers, body):
    resp = await _put(handlers, body)
    assert resp.status_code == 400


async def test_requires_admin_when_key_set(handlers):
    RuntimeConfigManager().update("general", "api_key", "x" * 16)
    assert (await _get(handlers)).status_code == 401
    assert (await _put(handlers, {"allowAll": True, "allowDirs": []})).status_code == 401
    ok = await _put(handlers, {"allowAll": True, "allowDirs": []}, authorization=f"Bearer {'x' * 16}")
    assert ok.status_code == 200


async def test_put_normalizes_and_dedupes_dirs(handlers):
    resp = await _put(
        handlers,
        {"allowAll": False, "allowDirs": ["/a/../a", "/a", "/b/", "/a"]},
    )
    assert resp.status_code == 200
    assert _body(resp) == {"allowAll": False, "allowDirs": ["/a", "/b"]}


async def test_concurrent_puts_leave_readable_json(handlers, tmp_path):
    results = await asyncio.gather(
        _put(handlers, {"allowAll": False, "allowDirs": ["/a"]}),
        _put(handlers, {"allowAll": True, "allowDirs": ["/b"]}),
    )
    assert all(r.status_code == 200 for r in results)
    saved = tmp_path / "agent" / "approval-policy.json"
    parsed = json.loads(saved.read_text())
    assert parsed["allowDirs"] in (["/a"], ["/b"])
    assert not list((tmp_path / "agent").glob(".approval-policy.*"))
