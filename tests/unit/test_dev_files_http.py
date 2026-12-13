"""開発タブのファイルツリー HTTP 口（#252）。handler 直呼びの作法（`test_kanban_http.py` と同じ）。"""

from __future__ import annotations

import json
from collections.abc import Callable  # noqa: TC003  (実行時に型注釈で使う)
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from nous.api.http.routers import dev_files
from nous.api.http.routers.dev_files import register_dev_files_routes


class _FakeMcp:
    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], Callable[..., Any]] = {}

    def custom_route(self, path: str, methods: list[str] | None = None):
        methods = [m.upper() for m in (methods or ["GET"])]

        def deco(fn):
            for method in methods:
                self.routes[(path, method)] = fn
            return fn

        return deco

    def route(self, path: str, method: str = "GET") -> Callable[..., Any]:
        return self.routes[(path, method)]


class _Request:
    def __init__(self, query: dict[str, str] | None = None) -> None:
        from starlette.datastructures import QueryParams

        self.query_params = QueryParams(query or {})


def _body(response) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(response.body)
    return payload


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[_FakeMcp, Path]:
    root = tmp_path / "shared" / "workspace"
    root.mkdir(parents=True)
    monkeypatch.setattr(dev_files, "_root", lambda: root)
    mcp = _FakeMcp()
    register_dev_files_routes(mcp)
    return mcp, root


def test_root_lists_dirs_first(app: tuple[_FakeMcp, Path]) -> None:
    mcp, root = app
    (root / "projects").mkdir()
    (root / "notes.txt").write_text("hi")
    (root / "README.md").write_text("readme")

    response = _body(_call(mcp, "/api/dev/files", {}))

    assert [e["name"] for e in response["entries"]] == ["projects", "notes.txt", "README.md"]
    assert response["entries"][0]["type"] == "dir"
    assert response["entries"][1]["type"] == "file"
    assert response["path"] == ""


def test_subdir_is_listed(app: tuple[_FakeMcp, Path]) -> None:
    mcp, root = app
    (root / "projects" / "demo").mkdir(parents=True)

    response = _body(_call(mcp, "/api/dev/files", {"path": "projects"}))

    assert response["path"] == "projects"
    assert [e["name"] for e in response["entries"]] == ["demo"]


def test_parent_traversal_is_refused(app: tuple[_FakeMcp, Path]) -> None:
    mcp, _root = app

    response = _call(mcp, "/api/dev/files", {"path": "../config.json"})

    assert response.status_code == 400
    assert "外" in _body(response)["error"]["message"]


def test_symlink_escape_is_refused(app: tuple[_FakeMcp, Path], tmp_path: Path) -> None:
    mcp, root = app
    outside = tmp_path / "secret.txt"
    outside.write_text("nope")
    (root / "link").symlink_to(outside)

    response = _call(mcp, "/api/dev/file", {"path": "link"})

    assert response.status_code == 400


def test_missing_dir_is_404(app: tuple[_FakeMcp, Path]) -> None:
    mcp, _root = app

    assert _call(mcp, "/api/dev/files", {"path": "nope"}).status_code == 404


def test_file_returns_text(app: tuple[_FakeMcp, Path]) -> None:
    mcp, root = app
    (root / "a.txt").write_text("こんにちは")

    payload = _body(_call(mcp, "/api/dev/file", {"path": "a.txt"}))

    assert payload["text"] == "こんにちは"
    assert payload["path"] == "a.txt"
    assert payload["size"] == len("こんにちは".encode())


def test_binary_is_refused(app: tuple[_FakeMcp, Path]) -> None:
    mcp, root = app
    (root / "a.bin").write_bytes(b"\x00\x01\x02")

    assert _call(mcp, "/api/dev/file", {"path": "a.bin"}).status_code == 415


def test_oversized_is_refused(app: tuple[_FakeMcp, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    mcp, root = app
    monkeypatch.setattr(dev_files, "_MAX_READ", 4)
    (root / "big.txt").write_text("0123456789")

    assert _call(mcp, "/api/dev/file", {"path": "big.txt"}).status_code == 413


def _call(mcp: _FakeMcp, path: str, query: dict[str, str]):
    import asyncio

    return asyncio.run(mcp.route(path)(_Request(query)))


def test_missing_root_is_empty_not_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """manager がまだ /workspace を作っていないだけの状態を「壊れている」と読ませない。"""
    root = tmp_path / "shared" / "workspace"  # 作らない
    monkeypatch.setattr(dev_files, "_root", lambda: root)
    mcp = _FakeMcp()
    register_dev_files_routes(mcp)

    payload = _body(_call(mcp, "/api/dev/files", {}))

    assert payload == {"path": "", "entries": [], "missing": True}


def test_query_returns_matching_files_recursively(app: tuple[_FakeMcp, Path]) -> None:
    """``?q=`` は名前の部分一致（大小無視）で、1階層に限らず掘る。"""
    mcp, root = app
    (root / "deep" / "nested").mkdir(parents=True)
    (root / "deep" / "nested" / "Notes.txt").write_text("x")
    (root / "other.md").write_text("y")

    payload = _body(_call(mcp, "/api/dev/files", {"q": "notes"}))

    assert payload["query"] == "notes"
    assert payload["path"] == ""
    assert payload["truncated"] is False
    assert [(e["path"], e["type"]) for e in payload["entries"]] == [("deep/nested/Notes.txt", "file")]


def test_query_truncates_at_limit(app: tuple[_FakeMcp, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    mcp, root = app
    monkeypatch.setattr(dev_files, "_MAX_SEARCH", 2)
    for name in ("hit1.txt", "hit2.txt", "hit3.txt"):
        (root / name).write_text("x")

    payload = _body(_call(mcp, "/api/dev/files", {"q": "hit"}))

    assert len(payload["entries"]) == 2
    assert payload["truncated"] is True


def test_query_does_not_follow_symlinks(app: tuple[_FakeMcp, Path], tmp_path: Path) -> None:
    """根の外を指す symlink は名前が一致しても出さない（``_safe`` と同じ扱い）。"""
    mcp, root = app
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("nope")
    (root / "linked-dir").symlink_to(outside)
    (root / "linked-file.txt").symlink_to(outside / "secret.txt")

    payload = _body(_call(mcp, "/api/dev/files", {"q": "secret"}))

    assert payload["entries"] == []
