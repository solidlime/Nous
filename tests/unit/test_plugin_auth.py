"""Unit tests for Plugin API authentication.

Verifies that the ``POST /api/events/ingest`` endpoint enforces
the ``PluginConfig`` security policy:
- Default (disabled) → 403
- Enabled without api_key → 500
- Enabled + wrong/missing key → 401
- Enabled + valid key → 200
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from starlette.testclient import TestClient

from nous.config.settings import PluginConfig, Settings
from nous.main import MemoryFastMCP

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_settings(plugin: PluginConfig | None = None) -> Settings:
    """Create Settings with the given PluginConfig (or default)."""
    s = Settings(plugin=plugin or PluginConfig())
    s.cors.allowed_origins = ["*"]
    return s


def _make_app(settings: Settings | None = None) -> TestClient:
    """Build a minimal app with events routes and return a TestClient."""
    if settings is None:
        settings = _make_settings()

    from nous.api.http.routers.chat.events import register_events_routes

    mcp = MemoryFastMCP("test")

    register_events_routes(mcp)

    # Patch get_settings so the app creation uses our fixture
    import nous.main as main_mod

    original_getter = main_mod.get_settings
    main_mod.get_settings = lambda: settings  # type: ignore[method-assign]
    try:
        app = mcp.streamable_http_app()
        return TestClient(app)
    finally:
        main_mod.get_settings = original_getter


def _mock_context(persona: str, settings: Settings) -> MagicMock:
    """Build a mock AppContext with the given settings."""
    ctx = MagicMock()
    ctx.settings = settings
    ctx.connection.get_memory_db.return_value = MagicMock()
    ctx.event_bus = MagicMock()
    return ctx


def _valid_body(persona: str = "herta-test") -> dict:
    return {
        "session_id": "sess_001",
        "persona": persona,
        "events": [
            {"type": "tool_call", "summary": "test event"},
        ],
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestPluginAuthCommon:
    """Shared fixture: mock _safe_get_context to return a context with
    the given PluginConfig so we can test auth logic without needing
    the full AppContextRegistry."""

    @pytest.fixture
    def settings(self) -> Settings:
        """Override in subclasses with desired PluginConfig."""
        return _make_settings()

    @pytest.fixture
    def client(self, settings: Settings) -> TestClient:
        return _make_app(settings)

    def _post(self, client: TestClient, headers: dict | None = None):
        with patch(
            "nous.api.http.routers.chat.events._safe_get_context",
            return_value=_mock_context("herta-test", client._settings),  # noqa
        ):
            return client.post(
                "/api/events/ingest",
                json=_valid_body(),
                headers=headers or {},
            )


class TestPluginAuthDisabled:
    """Plugin API disabled by default — all requests rejected."""

    def test_default_disabled_returns_403(self):
        """Default PluginConfig (enabled=False) → 403."""
        # Use a mock context with default (disabled) settings
        settings = _make_settings()
        client = _make_app(settings)
        with patch(
            "nous.api.http.routers.chat.events._safe_get_context",
            return_value=_mock_context("herta-test", settings),
        ):
            resp = client.post("/api/events/ingest", json=_valid_body())
        assert resp.status_code == 403
        body = resp.json()
        assert "disabled" in body.get("error", "").lower()


class TestPluginAuthEnabledNoKey:
    """Enabled but no api_key → misconfiguration error."""

    PLUGIN = PluginConfig(enabled=True, api_key="")

    def test_enabled_no_key_returns_500(self):
        """PluginConfig(enabled=True, api_key="") → 500."""
        settings = _make_settings(plugin=self.PLUGIN)
        client = _make_app(settings)
        with patch(
            "nous.api.http.routers.chat.events._safe_get_context",
            return_value=_mock_context("herta-test", settings),
        ):
            resp = client.post("/api/events/ingest", json=_valid_body())
        assert resp.status_code == 500
        body = resp.json()
        assert "misconfigured" in body.get("error", "").lower()


class TestPluginAuthValidKey:
    """Plugin enabled with valid key — auth required."""

    PLUGIN = PluginConfig(enabled=True, api_key="secr3t-k3y")

    @pytest.fixture
    def settings_with_plugin(self) -> Settings:
        return _make_settings(plugin=self.PLUGIN)

    def _do_request(self, headers: dict | None = None):
        settings = _make_settings(plugin=self.PLUGIN)
        client = _make_app(settings)
        with patch(
            "nous.api.http.routers.chat.events._safe_get_context",
            return_value=_mock_context("herta-test", settings),
        ):
            return client.post("/api/events/ingest", json=_valid_body(), headers=headers or {})

    def test_missing_auth_header_returns_401(self):
        """No Authorization header → 401."""
        resp = self._do_request()
        assert resp.status_code == 401
        body = resp.json()
        assert "authorization" in body.get("error", "").lower()

    def test_wrong_key_returns_401(self):
        """Wrong Bearer token → 401."""
        resp = self._do_request(headers={"Authorization": "Bearer wrong-key"})
        assert resp.status_code == 401
        body = resp.json()
        assert "invalid" in body.get("error", "").lower()

    def test_correct_key_returns_200(self):
        """Valid Bearer token → 200 (if persona context exists)."""
        resp = self._do_request(headers={"Authorization": "Bearer secr3t-k3y"})
        assert resp.status_code == 200
        body = resp.json()
        assert body.get("status") == "ok"

    def test_non_bearer_auth_returns_401(self):
        """Authorization header without Bearer scheme → 401."""
        resp = self._do_request(headers={"Authorization": "Basic dXNlcjpwYXNz"})
        assert resp.status_code == 401


class TestPluginAuthSettings:
    """PluginConfig model defaults and env integration."""

    def test_plugin_config_defaults(self):
        """PluginConfig default: enabled=False, api_key=""."""
        cfg = PluginConfig()
        assert cfg.enabled is False
        assert cfg.api_key == ""

    def test_settings_plugin_defaults(self):
        """Settings().plugin defaults to disabled。

        cwd/.env の有無に依存させない (_env_file=None) — repo .env に NOUS_PLUGIN__API_KEY が
        あっても (pi nous-events 用)、コード既定は無効のまま。
        """
        s = Settings(_env_file=None)
        assert s.plugin.enabled is False
        assert s.plugin.api_key == ""


class TestSelfAuthRoutesUnderStrictMode:
    """kanban #182: strict モード(general.api_key 非空)で plugin 平面が死なないこと。

    Authorization は1本しかなく、middleware は general 鍵を、route は plugin 鍵を
    検査する。両方を直列にすると plugin 経路が構造的に 401 になるため、
    自己認証ルートは middleware の鍵検査から外してある。
    """

    PLUGIN_KEY = "p" * 32
    GENERAL_KEY = "g" * 32

    def _client(self, monkeypatch):
        # strict 化: middleware が解決する general 鍵を非空にする。
        # `resolve_persona` は同一モジュール内で `_resolve_api_key` を呼ぶので、
        # モジュール属性を差し替えれば効く（RCM ごと差し替えると実体化で落ちる）。
        general_key = self.GENERAL_KEY
        monkeypatch.setattr(
            "nous.api.mcp.middleware._resolve_api_key",
            lambda _explicit=None: general_key,
        )
        settings = _make_settings(plugin=PluginConfig(enabled=True, api_key=self.PLUGIN_KEY))
        return _make_app(settings), settings

    def _post(self, client, settings, headers):
        with patch(
            "nous.api.http.routers.chat.events._safe_get_context",
            return_value=_mock_context("herta-test", settings),
        ):
            return client.post("/api/events/ingest", json=_valid_body(), headers=headers)

    def test_plugin_key_accepted_for_self_auth_route(self, monkeypatch):
        """strict + plugin 鍵 → 200（middleware が general 鍵を要求しない）。"""
        client, settings = self._client(monkeypatch)
        resp = self._post(client, settings, {"Authorization": f"Bearer {self.PLUGIN_KEY}"})
        assert resp.status_code == 200

    def test_general_key_does_not_open_plugin_plane(self, monkeypatch):
        """strict + general 鍵 → 401。平面が溶けていないことの証明（選択肢 B の拒否）。"""
        client, settings = self._client(monkeypatch)
        resp = self._post(client, settings, {"Authorization": f"Bearer {self.GENERAL_KEY}"})
        assert resp.status_code == 401
        assert "invalid" in resp.json().get("error", "").lower()

    def test_missing_key_still_401(self, monkeypatch):
        client, settings = self._client(monkeypatch)
        assert self._post(client, settings, {}).status_code == 401

    def test_non_self_auth_path_still_requires_general_key(self, monkeypatch):
        """除外していないパスでは従来通り general 鍵が必要（除外が広がっていない）。"""
        client, _settings = self._client(monkeypatch)
        resp = client.get("/api/events/herta-test", headers={"Authorization": f"Bearer {self.PLUGIN_KEY}"})
        assert resp.status_code == 401


class TestSelfAuthPathMatcher:
    """除外リストの形。前方一致にすると配下の無ゲートルートが無言で除外される。"""

    def test_exact_ingest_only(self):
        from nous.api.mcp.middleware import is_self_authenticated

        assert is_self_authenticated("/api/events/ingest")
        # 同じ prefix でも SSE は除外しない（?token= 認証・ルート側ゲート無し）
        assert not is_self_authenticated("/api/events/herta")
        assert not is_self_authenticated("/api/events/ingest/extra")

    def test_wiki_run_matches_persona_only(self):
        from nous.api.mcp.middleware import is_self_authenticated

        assert is_self_authenticated("/api/wiki/run/herta")
        assert is_self_authenticated("/api/wiki/run/herta-test")
        assert not is_self_authenticated("/api/wiki/run/")
        assert not is_self_authenticated("/api/wiki/run/herta/extra")
        assert not is_self_authenticated("/api/wiki/herta")
