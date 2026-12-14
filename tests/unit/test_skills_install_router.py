"""スキル install/delete ルートのテスト（#308 S2）。

ローカルパス取り込み・重複409・削除の二段確認・不在404・不正名400を機械判定する。
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from nous.api.http.routers.persona import skills as skills_router

pytestmark = pytest.mark.unit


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


def _make_skill(root, name: str) -> None:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {name} desc\n---\nbody\n", encoding="utf-8")


@pytest.fixture
def env(tmp_path, monkeypatch):
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    persona_dir = tmp_path / "persona"
    settings = SimpleNamespace(skills_dir=str(skills_dir), persona_dir=str(persona_dir))
    monkeypatch.setattr("nous.config.settings.get_settings", lambda: settings)
    mcp = FakeMCP()
    skills_router.register_skills_routes(mcp)
    return SimpleNamespace(mcp=mcp, skills_dir=skills_dir, persona_dir=persona_dir, tmp=tmp_path)


def _body(res):
    return json.loads(res.body)


def test_install_local_single_and_collection(env) -> None:
    src = env.tmp / "src-one"
    _make_skill(src, "my-skill")
    # src 自体がスキルディレクトリ（rename して入る）
    handler = env.mcp.routes[("/api/skills/install", "POST")]
    res = asyncio.run(handler(FakeRequest(body={"source": str(src / "my-skill")})))
    assert res.status_code == 201
    assert _body(res)["installed"] == ["my-skill"]
    assert (env.skills_dir / "my-skill" / "SKILL.md").is_file()

    # コレクション: 直下のスキル群をまとめて
    coll = env.tmp / "coll"
    _make_skill(coll, "alpha")
    _make_skill(coll, "beta")
    (coll / "notaskill").mkdir()
    res = asyncio.run(handler(FakeRequest(body={"source": str(coll)})))
    assert res.status_code == 201
    assert _body(res)["installed"] == ["alpha", "beta"]


def test_install_duplicate_409_and_overwrite(env) -> None:
    src = env.tmp / "src"
    _make_skill(src, "dup")
    handler = env.mcp.routes[("/api/skills/install", "POST")]
    asyncio.run(handler(FakeRequest(body={"source": str(src / "dup")})))
    res = asyncio.run(handler(FakeRequest(body={"source": str(src / "dup")})))
    assert res.status_code == 409
    res = asyncio.run(handler(FakeRequest(body={"source": str(src / "dup"), "overwrite": True})))
    assert res.status_code == 201


def test_install_bad_source_400(env) -> None:
    handler = env.mcp.routes[("/api/skills/install", "POST")]
    res = asyncio.run(handler(FakeRequest(body={"source": "relative/path"})))
    assert res.status_code == 400
    res = asyncio.run(handler(FakeRequest(body={})))
    assert res.status_code == 400
    empty = env.tmp / "empty"
    empty.mkdir()
    res = asyncio.run(handler(FakeRequest(body={"source": str(empty)})))
    assert res.status_code == 400


def test_delete_two_step_and_missing(env) -> None:
    _make_skill(env.skills_dir, "gone")
    handler = env.mcp.routes[("/api/skills/{name}", "DELETE")]
    res = asyncio.run(handler(FakeRequest({"name": "gone"})))
    assert res.status_code == 409
    res = asyncio.run(handler(FakeRequest({"name": "gone"}, query_params={"confirm": "1"})))
    assert res.status_code == 200
    assert not (env.skills_dir / "gone").exists()
    res = asyncio.run(handler(FakeRequest({"name": "gone"}, query_params={"confirm": "1"})))
    assert res.status_code == 404
    res = asyncio.run(handler(FakeRequest({"name": "../evil"}, query_params={"confirm": "1"})))
    assert res.status_code == 400


def test_list_scope_fields(env) -> None:
    _make_skill(env.skills_dir, "shared2")
    _make_skill(env.persona_dir / "herta" / "skills", "shared2")
    handler = env.mcp.routes[("/api/skills/{persona}", "GET")]
    res = asyncio.run(handler(FakeRequest({"persona": "herta"})))
    items = {i["name"]: i["scope"] for i in json.loads(res.body)}
    assert items["shared2"] == "persona"
    handler_g = env.mcp.routes[("/api/skills", "GET")]
    res = asyncio.run(handler_g(FakeRequest()))
    items = {i["name"]: i["scope"] for i in json.loads(res.body)}
    assert items["shared2"] == "global"
