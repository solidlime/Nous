"""GET /api/chat/{persona}/avatar/manifest と /avatar/files/{path} の契約テスト。"""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from nous.api.http.routers.chat import avatar_packs

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit

PERSONA = "herta"


@pytest.fixture
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    settings = SimpleNamespace(data_root=str(tmp_path))
    monkeypatch.setattr(avatar_packs, "get_settings", lambda: settings)
    ctx = SimpleNamespace(persona=PERSONA)
    monkeypatch.setattr(avatar_packs, "_resolve_request", lambda req: (req.path_params["persona"], ctx))
    return tmp_path


def _avatar_dir(root: Path, persona: str = PERSONA) -> Path:
    return root / "persona" / persona / "media" / "avatar"


def _write_rig(root: Path, rig: dict, persona: str = PERSONA) -> tuple[Path, str]:
    path = _avatar_dir(root, persona) / "rig.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(rig).encode()
    path.write_bytes(raw)
    return path, hashlib.sha256(raw).hexdigest()


def _client() -> TestClient:
    app = Starlette(
        routes=[
            Route("/api/chat/{persona}/avatar/manifest", avatar_packs.get_avatar_manifest, methods=["GET"]),
            Route("/api/chat/{persona}/avatar/files/{path:path}", avatar_packs.serve_avatar_file, methods=["GET"]),
        ]
    )
    return TestClient(app)


class TestManifest:
    def test_returns_rig_and_sha256_version(self, data_root: Path) -> None:
        rig = {"schema": 2, "parts": {"body": {"texture": "parts/body.png"}}}
        _path, version = _write_rig(data_root, rig)
        resp = _client().get(f"/api/chat/{PERSONA}/avatar/manifest")
        assert resp.status_code == 200
        assert resp.json() == {"rig": rig, "version": version}
        assert resp.headers["cache-control"] == "private, no-cache"

    def test_404_when_rig_missing(self, data_root: Path) -> None:
        resp = _client().get(f"/api/chat/{PERSONA}/avatar/manifest")
        assert resp.status_code == 404
        assert resp.json()["ok"] is False

    def test_404_when_rig_symlinks_outside_pack(self, data_root: Path) -> None:
        outside = data_root / "outside.json"
        outside.write_bytes(json.dumps({"schema": 2, "name": "leak"}).encode())
        avatar = _avatar_dir(data_root)
        avatar.mkdir(parents=True)
        (avatar / "rig.json").symlink_to(outside)
        resp = _client().get(f"/api/chat/{PERSONA}/avatar/manifest")
        assert resp.status_code == 404
        assert resp.json()["ok"] is False

    def test_personas_are_isolated(self, data_root: Path) -> None:
        _write_rig(data_root, {"schema": 2, "name": "herta"}, "herta")
        _write_rig(data_root, {"schema": 2, "name": "other"}, "other")
        client = _client()
        assert client.get("/api/chat/herta/avatar/manifest").json()["rig"]["name"] == "herta"
        assert client.get("/api/chat/other/avatar/manifest").json()["rig"]["name"] == "other"
        assert client.get("/api/chat/nobody/avatar/manifest").status_code == 404


class TestFiles:
    def test_serves_png_and_webp_with_types(self, data_root: Path) -> None:
        avatar = _avatar_dir(data_root)
        (avatar / "parts").mkdir(parents=True)
        (avatar / "parts" / "body.png").write_bytes(b"PNGDATA")
        (avatar / "parts" / "face.webp").write_bytes(b"WEBPDATA")
        client = _client()
        png = client.get(f"/api/chat/{PERSONA}/avatar/files/parts/body.png")
        assert png.status_code == 200
        assert png.content == b"PNGDATA"
        assert png.headers["content-type"] == "image/png"
        assert png.headers["cache-control"] == "private, no-cache"
        assert png.headers["etag"]
        webp = client.get(f"/api/chat/{PERSONA}/avatar/files/parts/face.webp")
        assert webp.status_code == 200
        assert webp.headers["content-type"] == "image/webp"

    def test_304_on_if_none_match(self, data_root: Path) -> None:
        avatar = _avatar_dir(data_root)
        avatar.mkdir(parents=True)
        (avatar / "body.png").write_bytes(b"PNG")
        client = _client()
        first = client.get(f"/api/chat/{PERSONA}/avatar/files/body.png")
        etag = first.headers["etag"]
        second = client.get(f"/api/chat/{PERSONA}/avatar/files/body.png", headers={"If-None-Match": etag})
        assert second.status_code == 304
        assert second.content == b""
        assert second.headers["cache-control"] == "private, no-cache"

    @pytest.mark.parametrize("name", ["x.svg", "x.html", "x.json", "x.txt"])
    def test_rejects_non_image_extensions(self, data_root: Path, name: str) -> None:
        avatar = _avatar_dir(data_root)
        avatar.mkdir(parents=True)
        (avatar / name).write_bytes(b"<svg/>")
        resp = _client().get(f"/api/chat/{PERSONA}/avatar/files/{name}")
        assert resp.status_code in (403, 404)

    def test_directory_is_404(self, data_root: Path) -> None:
        avatar = _avatar_dir(data_root)
        (avatar / "parts").mkdir(parents=True)
        resp = _client().get(f"/api/chat/{PERSONA}/avatar/files/parts")
        assert resp.status_code == 404

    def test_traversal_encoded_dots_blocked(self, data_root: Path) -> None:
        media = data_root / "persona" / PERSONA / "media"
        media.mkdir(parents=True)
        (media / "secret.png").write_bytes(b"SECRET")
        resp = _client().get(f"/api/chat/{PERSONA}/avatar/files/%2e%2e/secret.png")
        assert resp.status_code in (400, 404)
        assert b"SECRET" not in resp.content

    def test_traversal_dotdot_direct(self, data_root: Path) -> None:
        media = data_root / "persona" / PERSONA / "media"
        media.mkdir(parents=True)
        (media / "secret.png").write_bytes(b"SECRET")
        req = SimpleNamespace(
            path_params={"persona": PERSONA, "path": "../secret.png"},
            headers={},
        )
        import asyncio

        resp = asyncio.run(avatar_packs.serve_avatar_file(cast("Any", req)))
        assert resp.status_code in (400, 404)

    def test_absolute_path_blocked(self, data_root: Path) -> None:
        (data_root / "secret.png").write_bytes(b"SECRET")
        resp = _client().get(f"/api/chat/{PERSONA}/avatar/files//etc/passwd.png")
        assert resp.status_code in (400, 404)
        assert b"SECRET" not in resp.content

    def test_dot_segment_blocked(self, data_root: Path) -> None:
        avatar = _avatar_dir(data_root)
        (avatar / ".gen-abc").mkdir(parents=True)
        (avatar / ".gen-abc" / "a.png").write_bytes(b"PNG")
        resp = _client().get(f"/api/chat/{PERSONA}/avatar/files/.gen-abc/a.png")
        assert resp.status_code == 400

    def test_symlink_outside_blocked(self, data_root: Path) -> None:
        outside = data_root / "secret.png"
        outside.write_bytes(b"SECRET")
        avatar = _avatar_dir(data_root)
        avatar.mkdir(parents=True)
        (avatar / "leak.png").symlink_to(outside)
        resp = _client().get(f"/api/chat/{PERSONA}/avatar/files/leak.png")
        assert resp.status_code in (400, 404)
        assert b"SECRET" not in resp.content


class TestAuth:
    def test_unauthenticated_is_401_in_strict_mode(self, data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        import nous.api.mcp.middleware as mw
        from nous.api.http.routers.chat.chat_stream import _resolve_request

        monkeypatch.setattr(avatar_packs, "_resolve_request", _resolve_request)
        monkeypatch.setattr(mw, "_resolve_api_key", lambda api_key: "secret")
        resp = _client().get(f"/api/chat/{PERSONA}/avatar/manifest")
        assert resp.status_code == 401
