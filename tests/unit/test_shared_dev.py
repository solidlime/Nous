"""共有 sandbox（S6-1）クライアントと dev_workspace ツールのテスト。

docker も実 HTTP も使わない: ``httpx.AsyncClient`` を差し替えて、契約
（plans/2026-12-01-s6-1-shared-sandbox.md の HTTP 契約）だけを検証する。
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest

from nous.domain.config.chat_config import ChatConfig

_URL = "http://sandbox-manager:8080"
TOKEN = "test-token"


class FakeResponse:
    def __init__(self, status_code: int = 200, payload: object = None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self) -> object:
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakeClient:
    """httpx.AsyncClient の差し替え。送られた要求とタイムアウトを記録する。"""

    responses: list[FakeResponse] = []
    calls: list[dict[str, Any]] = []
    error: Exception | None = None

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs

    async def __aenter__(self) -> FakeClient:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        FakeClient.calls.append({"method": method, "url": url, "timeout": self.kwargs.get("timeout"), **kwargs})
        if FakeClient.error is not None:
            raise FakeClient.error
        return FakeClient.responses.pop(0)


@pytest.fixture(autouse=True)
def fake_http(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeClient.responses = []
    FakeClient.calls = []
    FakeClient.error = None
    monkeypatch.setattr("nous.application.chat.tools.shared_dev.httpx.AsyncClient", FakeClient)


def _config(**kwargs: Any) -> ChatConfig:
    base: dict[str, Any] = {
        "sandbox_enabled": True,
        "sandbox_manager_url": _URL,
        "sandbox_manager_token": TOKEN,
        "shell_timeout_seconds": 30,
    }
    base.update(kwargs)
    return ChatConfig(**base)


def _dev(**kwargs: Any) -> Any:
    from nous.application.chat.tools.shared_dev import SharedDev

    return SharedDev(_config(**kwargs))


class TestSettings:
    def test_factory_needs_enabled_and_url(self) -> None:
        from nous.application.chat.tools.shared_dev import SharedDev, shared_dev

        assert isinstance(shared_dev(_config()), SharedDev)
        assert shared_dev(_config(sandbox_enabled=False)) is None
        assert shared_dev(_config(sandbox_manager_url="")) is None

    def test_env_kill_switch_disables_factory(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from nous.application.chat.tools.shared_dev import shared_dev

        monkeypatch.setenv("NOUS_SANDBOX_ENABLED", "false")
        assert shared_dev(_config()) is None


class TestUrlsAndHeaders:
    async def test_acquire_posts_contract_with_token_header(self) -> None:
        FakeClient.responses = [FakeResponse(payload={"status": "ok", "lease_id": "L1"})]
        result = await _dev().acquire("worktree:demo", "p1")
        call = FakeClient.calls[0]
        assert call["method"] == "POST"
        assert call["url"] == f"{_URL}/shared/lease/acquire"
        assert call["headers"] == {"X-Sandbox-Token": TOKEN}
        assert call["json"] == {"resource_key": "worktree:demo", "actor": "p1"}
        assert call["timeout"] == 20.0  # 10（lease は DB 1 回）+ TIMEOUT_GRACE_SECONDS
        assert result == {"status": "ok", "lease_id": "L1"}

    async def test_trailing_slash_in_url_is_dropped(self) -> None:
        FakeClient.responses = [FakeResponse(payload={"status": "ok"})]
        await _dev(sandbox_manager_url=f"{_URL}/").release("L1")
        assert FakeClient.calls[0]["url"] == f"{_URL}/shared/lease/release"

    async def test_leases_and_status_are_get(self) -> None:
        FakeClient.responses = [FakeResponse(payload={"leases": []}), FakeResponse(payload={"running": True})]
        dev = _dev()
        assert await dev.leases() == {"leases": []}
        assert await dev.status() == {"running": True}
        assert [(c["method"], c["url"]) for c in FakeClient.calls] == [
            ("GET", f"{_URL}/shared/leases"),
            ("GET", f"{_URL}/shared/status"),
        ]


class TestExecRun:
    async def test_exec_sends_actor_command_lease_and_cwd(self) -> None:
        FakeClient.responses = [FakeResponse(payload={"status": "ok", "exit_code": 0})]
        await _dev().exec("p1", "ls", "L1", "/workspace/demo")
        assert FakeClient.calls[0]["json"] == {
            "actor": "p1",
            "command": "ls",
            "lease_id": "L1",
            "cwd": "/workspace/demo",
            "timeout_seconds": 30.0,
        }

    async def test_exec_timeout_is_requested_timeout_plus_grace(self) -> None:
        FakeClient.responses = [FakeResponse(payload={"status": "ok"})]
        await _dev().exec("p1", "ls", "L1", timeout_seconds=5)
        assert FakeClient.calls[0]["json"]["timeout_seconds"] == 5.0
        assert FakeClient.calls[0]["timeout"] == 15.0

    async def test_run_posts_without_timeout(self) -> None:
        FakeClient.responses = [FakeResponse(payload={"status": "ok", "pgid": 42})]
        result = await _dev().run("p1", "sleep 60", "L1")
        assert FakeClient.calls[0]["url"] == f"{_URL}/shared/run"
        assert FakeClient.calls[0]["json"] == {"actor": "p1", "command": "sleep 60", "lease_id": "L1"}
        assert result["pgid"] == 42

    async def test_empty_arguments_do_not_hit_the_network(self) -> None:
        dev = _dev()
        assert (await dev.acquire("  ", "p1"))["status"] == "error"
        assert (await dev.exec("p1", "", "L1"))["status"] == "error"
        assert FakeClient.calls == []


class TestErrorMapping:
    async def test_busy_409_keeps_status_and_http_status(self) -> None:
        FakeClient.responses = [
            FakeResponse(
                status_code=409,
                payload={"status": "busy", "held_by": "p2", "expires_at": "2026-12-01T00:00:00Z"},
                text="conflict",
            )
        ]
        result = await _dev().acquire("worktree:demo", "p1")
        assert result["status"] == "error"
        assert result["http_status"] == 409
        assert "409" in result["message"]
        assert "p2" in result["message"]  # 誰が握っているかは detail から読める

    async def test_forbidden_403_carries_detail(self) -> None:
        FakeClient.responses = [
            FakeResponse(status_code=403, payload={"status": "error", "message": "lease expired"}, text="forbidden")
        ]
        result = await _dev().exec("p1", "ls", "L1")
        assert result == {"status": "error", "message": "sandbox-manager: HTTP 403 lease expired", "http_status": 403}

    async def test_non_json_200_is_an_error(self) -> None:
        FakeClient.responses = [FakeResponse(payload=None, text="<html>")]
        result = await _dev().status()
        assert result["status"] == "error"
        assert "invalid response" in result["message"]

    async def test_transport_error_is_an_error(self) -> None:
        FakeClient.error = httpx.ConnectError("boom")
        result = await _dev().status()
        assert result["status"] == "error"
        assert "sandbox-manager" in result["message"]

    async def test_missing_url_or_token_is_an_error(self) -> None:
        assert "url" in (await _dev(sandbox_manager_url="").status())["message"]
        assert "token" in (await _dev(sandbox_manager_token="").status())["message"]
        assert FakeClient.calls == []


class FakeDev:
    """dev_workspace が呼ぶクライアントの差し替え。"""

    def __init__(self, result: dict[str, Any] | None = None) -> None:
        self.result = result or {"status": "ok"}
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def acquire(self, *args: Any) -> dict[str, Any]:
        self.calls.append(("acquire", args))
        return self.result

    async def release(self, *args: Any) -> dict[str, Any]:
        self.calls.append(("release", args))
        return self.result

    async def exec(self, *args: Any) -> dict[str, Any]:
        self.calls.append(("exec", args))
        return self.result

    async def run(self, *args: Any) -> dict[str, Any]:
        self.calls.append(("run", args))
        return self.result

    async def leases(self) -> dict[str, Any]:
        self.calls.append(("leases", ()))
        return self.result

    async def status(self) -> dict[str, Any]:
        self.calls.append(("status", ()))
        return self.result


def _ctx(config: ChatConfig | None) -> MagicMock:
    ctx = MagicMock()
    ctx.config = config
    return ctx


def _envelope(text: str) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(text)
    assert set(payload) >= {"ok", "data", "error"}
    return payload


class TestDevWorkspaceTool:
    async def _run(self, dev: FakeDev, **kwargs: Any) -> dict[str, Any]:
        from nous.api.mcp._tools_dev import _tool_dev_workspace

        with patch("nous.api.mcp._tools_dev.shared_dev", lambda _config: dev):
            return _envelope(await _tool_dev_workspace(_ctx(_config()), "p1", **kwargs))

    async def test_lease_uses_persona_as_actor(self) -> None:
        dev = FakeDev({"status": "ok", "lease_id": "L1"})
        payload = await self._run(dev, op="lease", resource_key="worktree:demo", ttl_seconds=60)
        assert dev.calls == [("acquire", ("worktree:demo", "p1", 60.0))]
        assert payload["ok"] is True
        assert payload["data"]["lease_id"] == "L1"

    async def test_release_exec_run_status_list(self) -> None:
        dev = FakeDev()
        await self._run(dev, op="release", lease_id="L1")
        await self._run(dev, op="exec", command="ls", lease_id="L1")
        await self._run(dev, op="run", command="make", lease_id="L1", cwd="/workspace/wt")
        await self._run(dev, op="status")
        await self._run(dev, op="list")
        assert dev.calls == [
            ("release", ("L1",)),
            ("exec", ("p1", "ls", "L1", "/workspace")),
            ("run", ("p1", "make", "L1", "/workspace/wt")),
            ("status", ()),
            ("leases", ()),
        ]

    async def test_error_result_becomes_error_envelope(self) -> None:
        dev = FakeDev({"status": "error", "message": "HTTP 409 busy", "http_status": 409})
        payload = await self._run(dev, op="lease", resource_key="worktree:demo")
        assert payload["ok"] is False
        assert payload["error"]["code"] == "DUPLICATE"
        assert payload["error"]["message"] == "HTTP 409 busy"
        assert payload["http_status"] == 409

    async def test_forbidden_maps_to_validation_error(self) -> None:
        dev = FakeDev({"status": "error", "message": "forbidden", "http_status": 403})
        payload = await self._run(dev, op="exec", command="ls", lease_id="L1")
        assert payload["error"]["code"] == "VALIDATION_ERROR"

    async def test_nonzero_exit_keeps_output_as_success(self) -> None:
        """非0終了はツールの失敗ではない。stderr を潰すとモデルが理由を見られない。"""
        dev = FakeDev(
            {
                "status": "error",
                "exit_code": 1,
                "stdout_tail": "",
                "stderr_tail": "/usr/local/bin/python: No module named pytest\n",
                "truncated": False,
            }
        )
        payload = await self._run(dev, op="exec", command="python -m pytest -q", lease_id="L1")
        assert payload["ok"] is True
        assert payload["data"]["exit_code"] == 1
        assert "No module named pytest" in payload["data"]["stderr_tail"]

    async def test_unknown_op_is_validation_error(self) -> None:
        payload = await self._run(FakeDev(), op="nope")
        assert payload["error"]["code"] == "VALIDATION_ERROR"

    async def test_unconfigured_manager_is_error_envelope(self) -> None:
        from nous.api.mcp._tools_dev import _tool_dev_workspace

        payload = _envelope(await _tool_dev_workspace(_ctx(None), "p1", op="status"))
        assert payload["ok"] is False
        assert "sandbox-manager が未設定" in payload["error"]["message"]


class TestLiveConfig:
    """ctx.config は起動時の写しなので、ファイルの値を優先する（実測で踏んだ）。"""

    def test_file_wins_over_ctx_config(self) -> None:
        from unittest.mock import MagicMock

        from nous.api.mcp._tools_dev import _live_config

        stale = MagicMock(sandbox_enabled=False)
        ctx = MagicMock()
        ctx.config = stale
        fresh = MagicMock(sandbox_enabled=True)
        with patch("nous.domain.config.chat_config.ChatConfigFileRepository") as repo:
            repo.return_value.get.return_value = fresh
            assert _live_config(ctx, "p1") is fresh

    def test_falls_back_to_ctx_config_on_failure(self) -> None:
        from unittest.mock import MagicMock

        from nous.api.mcp._tools_dev import _live_config

        ctx = MagicMock()
        with patch("nous.domain.config.chat_config.ChatConfigFileRepository") as repo:
            repo.return_value.get.side_effect = OSError("boom")
            assert _live_config(ctx, "p1") is ctx.config


class TestRegistration:
    def test_dev_workspace_is_registered_on_mcp_and_dispatch(self) -> None:
        from nous.api.mcp.tools import TOOL_DISPATCH, register_tools

        names: set[str] = set()

        def mock_tool_decorator(*args: Any, **kwargs: Any) -> Any:
            def decorator(func: Any) -> Any:
                names.add(func.__name__)
                return func

            return decorator

        mock_mcp = MagicMock()
        mock_mcp.tool = mock_tool_decorator
        register_tools(mock_mcp)
        assert "dev_workspace" not in names  # #307: 外部 MCP 面から外した
        assert "dev_workspace" in TOOL_DISPATCH  # 内部経路の実装表には残す
