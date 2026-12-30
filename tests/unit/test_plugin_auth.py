"""Unit tests for Plugin API authentication.

Verifies that the ``POST /api/events/ingest`` endpoint enforces
the ``PluginConfig`` security policy:
- Default (disabled) → 403
- Enabled without api_key → 500
- Enabled + wrong/missing key → 401
- Enabled + valid key → 200
"""

from __future__ import annotations

import asyncio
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
    # TestClient は Origin を付けないので CORS は実質使われないが、
    # 既定の allowlist がテストの Origin を弾くのを避けるため広げる（テスト専用）。
    s.cors.allowed_origins = ["http://127.0.0.1:26262", "http://localhost:26262"]
    return s


def _make_app(settings: Settings | None = None) -> TestClient:
    """Build a minimal app with events routes and return a TestClient."""
    if settings is None:
        settings = _make_settings()

    from nous.api.http.routers.events_ingest import register_events_ingest_routes

    mcp = MemoryFastMCP("test")

    register_events_ingest_routes(mcp)

    # Patch get_settings so the app creation uses our fixture
    import nous.main as main_mod

    original_getter = main_mod.get_settings
    main_mod.get_settings = lambda: settings  # type: ignore[assignment]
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


class TestPluginAuthDisabled:
    """Plugin API disabled by default — all requests rejected."""

    def test_default_disabled_returns_403(self):
        """Default PluginConfig (enabled=False) → 403."""
        # Use a mock context with default (disabled) settings
        settings = _make_settings()
        client = _make_app(settings)
        with (
            patch("nous.api.http.plugin_auth.get_settings", return_value=settings),
            patch(
                "nous.api.http.routers.events_ingest._safe_get_context",
                return_value=_mock_context("herta-test", settings),
            ),
        ):
            resp = client.post("/api/events/ingest", json=_valid_body())
        assert resp.status_code == 403
        body = resp.json()
        assert "disabled" in body.get("error", {}).get("message", "").lower()


class TestPluginAuthEnabledNoKey:
    """Enabled but no api_key → misconfiguration error."""

    PLUGIN = PluginConfig(enabled=True, api_key="")

    def test_enabled_no_key_returns_500(self):
        """PluginConfig(enabled=True, api_key="") → 500."""
        settings = _make_settings(plugin=self.PLUGIN)
        client = _make_app(settings)
        with (
            patch("nous.api.http.plugin_auth.get_settings", return_value=settings),
            patch(
                "nous.api.http.routers.events_ingest._safe_get_context",
                return_value=_mock_context("herta-test", settings),
            ),
        ):
            resp = client.post("/api/events/ingest", json=_valid_body())
        assert resp.status_code == 500
        body = resp.json()
        assert "misconfigured" in body.get("error", {}).get("message", "").lower()


class TestPluginAuthValidKey:
    """Plugin enabled with valid key — auth required."""

    PLUGIN = PluginConfig(enabled=True, api_key="secr3t-k3y")

    @pytest.fixture
    def settings_with_plugin(self) -> Settings:
        return _make_settings(plugin=self.PLUGIN)

    def _do_request(self, headers: dict | None = None):
        settings = _make_settings(plugin=self.PLUGIN)
        client = _make_app(settings)
        with (
            patch("nous.api.http.plugin_auth.get_settings", return_value=settings),
            patch(
                "nous.api.http.routers.events_ingest._safe_get_context",
                return_value=_mock_context("herta-test", settings),
            ),
        ):
            return client.post("/api/events/ingest", json=_valid_body(), headers=headers or {})

    def test_missing_auth_header_returns_401(self):
        """No Authorization header → 401."""
        resp = self._do_request()
        assert resp.status_code == 401
        body = resp.json()
        assert "authorization" in body.get("error", {}).get("message", "").lower()

    def test_wrong_key_returns_401(self):
        """Wrong Bearer token → 401."""
        resp = self._do_request(headers={"Authorization": "Bearer wrong-key"})
        assert resp.status_code == 401
        body = resp.json()
        assert "invalid" in body.get("error", {}).get("message", "").lower()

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
        # _env_file は pydantic-settings の実行時 KW（生成型に無い）ので型検査だけ黙らせる
        s = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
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
        with (
            patch("nous.api.http.plugin_auth.get_settings", return_value=settings),
            patch(
                "nous.api.http.routers.events_ingest._safe_get_context",
                return_value=_mock_context("herta-test", settings),
            ),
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
        assert "invalid" in resp.json().get("error", {}).get("message", "").lower()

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


class TestPublicHealth:
    """strict モードで /health を 401 にすると healthcheck が永久に落ちる。"""

    def test_health_is_not_middleware_gated(self, monkeypatch):
        from nous.api.mcp.middleware import PersonaMiddleware

        monkeypatch.setenv("NOUS_API_KEY", "k")
        seen: list[int] = []

        async def app(scope, receive, send):
            seen.append(1)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        middleware = PersonaMiddleware(app)
        sent: list[dict] = []

        async def send(msg):
            sent.append(msg)

        scope = {"type": "http", "path": "/health", "headers": [], "query_string": b""}

        async def receive():
            return {"type": "http.request", "body": b""}

        import asyncio

        asyncio.run(middleware(scope, receive, send))
        assert seen == [1], sent
        assert sent[0]["status"] == 200, sent

    def test_wiki_run_matches_persona_only(self):
        from nous.api.mcp.middleware import is_self_authenticated

        assert is_self_authenticated("/api/wiki/run/herta")
        assert is_self_authenticated("/api/wiki/run/herta-test")
        assert not is_self_authenticated("/api/wiki/run/")
        assert not is_self_authenticated("/api/wiki/run/herta/extra")
        assert not is_self_authenticated("/api/wiki/herta")


class TestNoPersonaOracle:
    """kanban #183: 資格情報なしで persona の存在を判定できないこと。

    以前は persona 解決(404)が認証より先だったため、無資格の呼び出しが
    404 / 401 / 403 / 500 の差で「そのペルソナが居るか」「plugin が有効か」を
    読み取れた。順序を 認証 → persona 解決 に固定する。
    """

    PLUGIN = PluginConfig(enabled=True, api_key="k" * 32)

    def _client(self):
        return _make_app(_make_settings(plugin=self.PLUGIN)), _make_settings(plugin=self.PLUGIN)

    def test_missing_persona_without_key_is_401(self):
        """persona 不在 + 鍵なし → 401（404 を返して存在を漏らさない）。"""
        client, settings = self._client()
        with (
            patch("nous.api.http.routers.events_ingest._safe_get_context", return_value=None),
            patch("nous.api.http.plugin_auth.get_settings", return_value=settings),
        ):
            resp = client.post("/api/events/ingest", json=_valid_body("ghost"), headers={})
        assert resp.status_code == 401

    def test_missing_persona_with_wrong_key_is_401(self):
        client, settings = self._client()
        with (
            patch("nous.api.http.routers.events_ingest._safe_get_context", return_value=None),
            patch("nous.api.http.plugin_auth.get_settings", return_value=settings),
        ):
            resp = client.post(
                "/api/events/ingest", json=_valid_body("ghost"), headers={"Authorization": "Bearer wrong"}
            )
        assert resp.status_code == 401

    def test_missing_persona_with_valid_key_is_404(self):
        """鍵が正しければ 404（順序が 認証 → persona 解決 になっている証拠）。"""
        client, settings = self._client()
        with (
            patch("nous.api.http.routers.events_ingest._safe_get_context", return_value=None),
            patch("nous.api.http.plugin_auth.get_settings", return_value=settings),
        ):
            resp = client.post(
                "/api/events/ingest",
                json=_valid_body("ghost"),
                headers={"Authorization": f"Bearer {'k' * 32}"},
            )
        assert resp.status_code == 404

    def test_plugin_disabled_leaks_nothing_about_persona(self):
        """plugin 無効なら、persona が居ても居なくても同じ 403。"""
        disabled = PluginConfig(enabled=False, api_key="")
        settings = _make_settings(plugin=disabled)
        client = _make_app(settings)
        codes = []
        for ctx in (None, _mock_context("herta-test", settings)):
            with (
                patch("nous.api.http.routers.events_ingest._safe_get_context", return_value=ctx),
                patch("nous.api.http.plugin_auth.get_settings", return_value=settings),
            ):
                codes.append(client.post("/api/events/ingest", json=_valid_body(), headers={}).status_code)
        assert codes == [403, 403]


class TestGateRunsBeforeAnyPersonaWork:
    """kanban #183 / レビュー🔴: 無認証の呼び出しは persona に一切触れない。

    `_safe_get_context` は AppContext の遅延構築（DB 接続）と、404 時の
    スタックトレース付き警告を伴う。ゲートが後だと、鍵を持たない呼び出しが
    応答時間とログからペルソナの存在を読める（タイミング/ログのオラクル）。
    """

    PLUGIN = PluginConfig(enabled=True, api_key="k" * 32)

    @pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}], ids=["no-key", "wrong-key"])
    def test_unauthorized_never_resolves_persona(self, headers):
        settings = _make_settings(plugin=self.PLUGIN)
        client = _make_app(settings)
        with (
            patch("nous.api.http.plugin_auth.get_settings", return_value=settings),
            patch("nous.api.http.routers.events_ingest._safe_get_context") as resolver,
        ):
            resp = client.post("/api/events/ingest", json=_valid_body("herta-test"), headers=headers)
        assert resp.status_code == 401
        resolver.assert_not_called()

    def test_unauthorized_body_is_not_parsed(self):
        """body を読む前に弾く（無認証で任意サイズの JSON をパースさせない）。"""
        settings = _make_settings(plugin=self.PLUGIN)
        client = _make_app(settings)
        with (
            patch("nous.api.http.plugin_auth.get_settings", return_value=settings),
            patch("nous.api.http.routers.events_ingest._safe_get_context") as resolver,
        ):
            resp = client.post(
                "/api/events/ingest",
                content=b"{not json at all" * 100,
                headers={"content-type": "application/json"},
            )
        # 401（400 = body を読んだ証拠、にならないこと）
        assert resp.status_code == 401
        resolver.assert_not_called()

    def test_authorized_still_resolves_persona(self):
        """正しい鍵なら従来どおり persona を解決する（ゲートが素通りさせる）。"""
        settings = _make_settings(plugin=self.PLUGIN)
        client = _make_app(settings)
        with (
            patch("nous.api.http.plugin_auth.get_settings", return_value=settings),
            patch("nous.api.http.routers.events_ingest._safe_get_context", return_value=None) as resolver,
        ):
            resp = client.post(
                "/api/events/ingest",
                json=_valid_body("herta-test"),
                headers={"Authorization": f"Bearer {'k' * 32}"},
            )
        assert resp.status_code == 404
        resolver.assert_called_once()


class TestWikiGateRunsBeforePersona:
    """wiki 側も同じ不変条件（ゲートがハンドラ先頭）。"""

    PLUGIN = PluginConfig(enabled=True, api_key="k" * 32)

    def test_unauthorized_wiki_run_does_not_touch_persona(self):
        from nous.api.http.routers.memory.wiki import register_wiki_routes
        from tests.unit.test_wiki_router import _FakeMcp, _request

        mcp = _FakeMcp()
        register_wiki_routes(mcp)
        route = mcp.route("/api/wiki/run/{persona}", "POST")
        settings = _make_settings(plugin=self.PLUGIN)
        with (
            patch("nous.api.http.plugin_auth.get_settings", return_value=settings),
            patch("nous.api.http.routers.memory.wiki._safe_get_context") as resolver,
        ):
            resp = asyncio.run(route(_request(auth="Bearer wrong")))
        assert resp.status_code == 401
        resolver.assert_not_called()
