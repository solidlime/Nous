"""会話タブの端末パネル（#296）の HTTP 口。handler 直呼びの作法（`test_dev_files_http.py` と同じ）。

exec は必ず差し替える（実ペルソナ・実 sandbox には触らない）。
"""

from __future__ import annotations

import json
from collections.abc import Callable  # noqa: TC003  (実行時に型注釈で使う)
from typing import TYPE_CHECKING, Any

import pytest

from nous.api.http.routers import dev
from nous.api.http.routers.dev import register_dev_routes

if TYPE_CHECKING:
    from pathlib import Path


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
    """handler が触るのは json() と headers/path_params（persona 解決）だけ。"""

    def __init__(self, payload: Any = None) -> None:
        self.path_params: dict[str, str] = {}
        self.headers: dict[str, str] = {}
        self.query_params: dict[str, str] = {}
        self._payload = payload

    async def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _call(mcp: _FakeMcp, path: str, payload: Any = None):
    import asyncio

    return asyncio.run(mcp.route(path, "POST")(_Request(payload)))


def _body(response) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(response.body)
    return payload


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[_FakeMcp, list[dict[str, Any]]]:
    (tmp_path / "herta").mkdir()
    monkeypatch.setattr(dev, "_persona_dir", lambda: tmp_path)
    calls: list[dict[str, Any]] = []

    def fake_run(persona: str, command: str, timeout: float) -> dict[str, Any]:
        calls.append({"persona": persona, "command": command, "timeout": timeout})
        return {
            "status": "ok",
            "exit_code": 0,
            "stdout_tail": "hello\n",
            "stderr_tail": "",
            "truncated": False,
            "log_path": "/tmp/log.txt",
        }

    monkeypatch.setattr(dev, "_run_terminal", fake_run)
    mcp = _FakeMcp()
    register_dev_routes(mcp)
    return mcp, calls


def test_returns_exec_result_unchanged(app: tuple[_FakeMcp, list[dict[str, Any]]]) -> None:
    mcp, calls = app
    response = _call(mcp, "/api/dev/terminal", {"persona": "herta", "command": "ls"})

    assert response.status_code == 200
    assert _body(response)["stdout_tail"] == "hello\n"
    assert calls == [{"persona": "herta", "command": "ls", "timeout": 120.0}]


def test_unknown_persona_is_rejected(app: tuple[_FakeMcp, list[dict[str, Any]]]) -> None:
    mcp, calls = app
    response = _call(mcp, "/api/dev/terminal", {"persona": "nobody", "command": "ls"})

    assert response.status_code == 400
    assert "unknown persona" in _body(response)["error"]["message"]
    assert calls == []


def test_invalid_persona_pattern_is_rejected(app: tuple[_FakeMcp, list[dict[str, Any]]]) -> None:
    mcp, calls = app
    response = _call(mcp, "/api/dev/terminal", {"persona": "../herta", "command": "ls"})

    assert response.status_code == 400
    assert calls == []


def test_empty_command_is_rejected(app: tuple[_FakeMcp, list[dict[str, Any]]]) -> None:
    mcp, calls = app
    response = _call(mcp, "/api/dev/terminal", {"persona": "herta", "command": "   "})

    assert response.status_code == 400
    assert calls == []


def test_too_long_command_is_rejected(app: tuple[_FakeMcp, list[dict[str, Any]]]) -> None:
    mcp, calls = app
    response = _call(mcp, "/api/dev/terminal", {"persona": "herta", "command": "x" * 2001})

    assert response.status_code == 400
    assert calls == []


def test_malformed_json_is_rejected(app: tuple[_FakeMcp, list[dict[str, Any]]]) -> None:
    mcp, _ = app
    response = _call(mcp, "/api/dev/terminal", json.JSONDecodeError("bad", "", 0))

    assert response.status_code == 400


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(9999, 120.0), (0, 1.0), (-5, 1.0), ("abc", 120.0), (None, 120.0), (30, 30.0)],
)
def test_timeout_is_clamped(app: tuple[_FakeMcp, list[dict[str, Any]]], raw: Any, expected: float) -> None:
    mcp, calls = app
    payload: dict[str, Any] = {"persona": "herta", "command": "ls"}
    if raw is not None:
        payload["timeout"] = raw
    _call(mcp, "/api/dev/terminal", payload)

    assert calls and calls[0]["timeout"] == expected


def test_exec_failure_is_500(app: tuple[_FakeMcp, list[dict[str, Any]]], monkeypatch: pytest.MonkeyPatch) -> None:
    mcp, _ = app

    def boom(persona: str, command: str, timeout: float) -> dict[str, Any]:
        raise RuntimeError("docker down")

    monkeypatch.setattr(dev, "_run_terminal", boom)
    response = _call(mcp, "/api/dev/terminal", {"persona": "herta", "command": "ls"})

    assert response.status_code == 500
