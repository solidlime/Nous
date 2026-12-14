"""pi拡張ルーターのテスト（#308 S3）。subprocess は差し替えて機械判定する。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from nous.api.http.routers import pi_extensions

pytestmark = pytest.mark.unit

LIST_OUT = """User packages:
  git:github.com/solidlime/Nous
    /root/.pi/agent/git/github.com/solidlime/Nous
  npm:pi-lens
    /root/.pi/agent/npm/node_modules/pi-lens
Project packages:
  npm:local-thing
    /somewhere/.pi/npm/node_modules/local-thing
"""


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
    def __init__(self, body=None, query_params=None):
        self._body = body
        self.query_params = query_params or {}

    async def json(self):
        return self._body


@pytest.fixture
def env(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(args, **kwargs):
        calls.append(args)
        joined = " ".join(args)
        if joined.endswith("list"):
            return SimpleNamespace(returncode=0, stdout=LIST_OUT, stderr="")
        return SimpleNamespace(returncode=0, stdout="done ok", stderr="")

    monkeypatch.setattr(pi_extensions, "pi_binary", lambda: "/fake/pi")

    real_run = pi_extensions.subprocess.run
    monkeypatch.setattr(pi_extensions.subprocess, "run", fake_run)
    mcp = FakeMCP()
    pi_extensions.register_pi_extension_routes(mcp)
    return SimpleNamespace(mcp=mcp, calls=calls, real_run=real_run)


def _body(res):
    return json.loads(res.body)


def test_parse_pi_list() -> None:
    items = pi_extensions.parse_pi_list(LIST_OUT)
    assert items == [
        {"source": "git:github.com/solidlime/Nous", "path": "/root/.pi/agent/git/github.com/solidlime/Nous"},
        {"source": "npm:pi-lens", "path": "/root/.pi/agent/npm/node_modules/pi-lens"},
        {"source": "npm:local-thing", "path": "/somewhere/.pi/npm/node_modules/local-thing"},
    ]


def test_list_and_install(env) -> None:
    res = asyncio.run(env.mcp.routes[("/api/pi-extensions", "GET")](FakeRequest()))
    assert res.status_code == 200
    assert len(_body(res)["extensions"]) == 3

    res = asyncio.run(
        env.mcp.routes[("/api/pi-extensions/install", "POST")](FakeRequest({"source": "npm:@foo/bar"}))
    )
    assert res.status_code == 201
    assert env.calls[-1] == ["/fake/pi", "install", "npm:@foo/bar"]


def test_install_bad_source_and_remove_two_step(env) -> None:
    res = asyncio.run(
        env.mcp.routes[("/api/pi-extensions/install", "POST")](FakeRequest({"source": "rm -rf /; evil"}))
    )
    assert res.status_code == 400
    delete = env.mcp.routes[("/api/pi-extensions", "DELETE")]
    res = asyncio.run(delete(FakeRequest(query_params={"source": "npm:pi-lens"})))
    assert res.status_code == 409
    res = asyncio.run(delete(FakeRequest(query_params={"source": "npm:pi-lens", "confirm": "1"})))
    assert res.status_code == 200
    assert env.calls[-1] == ["/fake/pi", "remove", "npm:pi-lens"]
