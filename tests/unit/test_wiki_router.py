"""wiki 手動トリガ API（POST /api/wiki/run/{persona}）の認証・状態判定の検証。"""

from __future__ import annotations

from collections.abc import Callable  # noqa: TC003  (実行時に型注釈で使う)
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from nous.api.http.routers.memory.wiki import register_wiki_routes


class _FakeMcp:
    """path × method で handler を記録する（同一 path に GET と PUT が同居するため）。"""

    def __init__(self) -> None:
        # handler は async/sync の両方があるので Any で持つ（呼び出し側が await する）
        self.routes: dict[tuple[str, str], Callable[..., Any]] = {}

    def custom_route(self, path, methods=None):
        methods = [m.upper() for m in (methods or ["GET"])]

        def deco(fn):
            for method in methods:
                self.routes[(path, method)] = fn
            return fn

        return deco

    def route(self, path, method="GET"):
        return self.routes[(path, method)]


@pytest.fixture
def route():
    mcp = _FakeMcp()
    register_wiki_routes(mcp)
    return mcp.route("/api/wiki/run/{persona}", "POST")


def _settings(plugin_enabled=True, api_key="k"):
    """ctx が取れないときゲートが読むプロセス設定（create_app が焼くのと同じ値）。"""
    settings = MagicMock()
    settings.plugin.enabled = plugin_enabled
    settings.plugin.api_key = api_key
    return settings


def _ctx(plugin_enabled=True, api_key="k", wiki_enabled=True):
    ctx = MagicMock()
    ctx.settings.plugin.enabled = plugin_enabled
    ctx.settings.plugin.api_key = api_key
    ctx.settings.wiki.enabled = wiki_enabled
    return ctx


@contextmanager
def _ctx_patches(ctx):
    """ctx とゲート設定を同時に差し替える（ゲートは persona 非依存で get_settings を読む）。"""
    settings = MagicMock()
    settings.plugin.enabled = ctx.settings.plugin.enabled
    settings.plugin.api_key = ctx.settings.plugin.api_key
    with (
        patch("nous.api.http.plugin_auth.get_settings", return_value=settings),
        patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx),
    ):
        yield


def _request(persona="herta", auth="Bearer k"):
    req = MagicMock()
    req.path_params = {"persona": persona}
    req.headers = {"authorization": auth} if auth else {}
    return req


class TestWikiRunAuth:
    @pytest.mark.asyncio
    async def test_missing_context_404_after_auth(self, route):
        """鍵が通った後で persona 不在なら 404（順序: 認証 → persona 解決）。"""
        with (
            patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=None),
            patch("nous.api.http.plugin_auth.get_settings", return_value=_settings()),
        ):
            resp = await route(_request())
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_missing_context_without_key_is_401_not_404(self, route):
        """資格情報なしでは persona の有無を漏らさない（404 オラクル封じ）。"""
        with (
            patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=None),
            patch("nous.api.http.plugin_auth.get_settings", return_value=_settings()),
        ):
            resp = await route(_request(auth=""))
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_plugin_disabled_403(self, route):
        with _ctx_patches(_ctx(plugin_enabled=False)):
            resp = await route(_request())
        assert resp.status_code == 403

    @pytest.mark.asyncio
    async def test_missing_key_401(self, route):
        with _ctx_patches(_ctx()):
            resp = await route(_request(auth=""))
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_wrong_key_401(self, route):
        with _ctx_patches(_ctx()):
            resp = await route(_request(auth="Bearer wrong"))
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_wiki_disabled_409(self, route):
        with _ctx_patches(_ctx(wiki_enabled=False)):
            resp = await route(_request())
        assert resp.status_code == 409

    @pytest.mark.asyncio
    async def test_accepted_202_and_thread_started(self, route):
        ctx = _ctx()
        thread = MagicMock()
        with (
            _ctx_patches(ctx),
            patch("nous.api.http.routers.memory.wiki.threading.Thread", return_value=thread) as thr,
        ):
            resp = await route(_request())
        assert resp.status_code == 202
        assert thr.call_args.kwargs["daemon"] is True
        thread.start.assert_called_once()


# ---------------------------------------------------------------------------
# GET /api/wiki/{persona}  と /api/wiki/{persona}/{slug:path}（ダッシュボード閲覧）
# ---------------------------------------------------------------------------


@pytest.fixture
def read_routes(tmp_path):
    mcp = _FakeMcp()
    register_wiki_routes(mcp)
    ctx = _ctx()
    ctx.settings.data_root = str(tmp_path)
    return mcp, ctx


def _write_page(tmp_path, persona="herta", slug="project-nous", title="Nous", body="本文", sources=("m1",), tags=()):
    from nous.infrastructure.wiki.store import WikiStore

    store = WikiStore(tmp_path, persona)
    result = store.write_page(slug=slug, title=title, body=body, project="nous", sources=sources, tags=tags)
    assert result.is_ok, result
    return store


def _get_request(persona="herta", slug=None, q=None):
    req = MagicMock()
    req.path_params = {"persona": persona} if slug is None else {"persona": persona, "slug": slug}
    req.headers = {}
    req.query_params = {"q": q} if q is not None else {}
    return req


class TestWikiReadApi:
    @pytest.mark.asyncio
    async def test_list_unknown_persona_404(self, read_routes):
        mcp, _ = read_routes
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=None):
            resp = await mcp.route("/api/wiki/{persona}", "GET")(_get_request())
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_list_empty(self, read_routes):
        mcp, ctx = read_routes
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}", "GET")(_get_request())
        assert resp.status_code == 200
        import json

        payload = json.loads(bytes(resp.body))
        assert payload == {"persona": "herta", "q": "", "pages": []}

    @pytest.mark.asyncio
    async def test_list_returns_page_meta(self, read_routes):
        mcp, ctx = read_routes
        _write_page(tmp_path=ctx.settings.data_root)
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}", "GET")(_get_request())
        import json

        page = json.loads(bytes(resp.body))["pages"][0]
        assert page["slug"] == "project-nous"
        assert page["title"] == "Nous"
        assert page["sources"] == ["m1"]
        assert page["category"] == "project"
        assert "updated" in page

    @pytest.mark.asyncio
    async def test_page_returns_body(self, read_routes):
        mcp, ctx = read_routes
        _write_page(tmp_path=ctx.settings.data_root)
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}/{slug:path}", "GET")(_get_request(slug="project-nous"))
        assert resp.status_code == 200
        import json

        payload = json.loads(bytes(resp.body))
        assert payload["slug"] == "project-nous"
        assert "本文" in payload["body"]

    @pytest.mark.asyncio
    async def test_page_missing_404(self, read_routes):
        mcp, ctx = read_routes
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}/{slug:path}", "GET")(_get_request(slug="nope"))
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_page_traversal_404(self, read_routes):
        mcp, ctx = read_routes
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}/{slug:path}", "GET")(_get_request(slug="../secrets"))
        assert resp.status_code == 404


def test_dashboard_renders_wiki_tab():
    """SPA に Wiki タブ・パネル・JS が配線されている（回帰ガード）。"""
    from nous.api.http.dashboard import render_dashboard

    html = render_dashboard("herta")
    assert 'data-tab="wiki"' in html
    assert 'id="tab-wiki"' in html
    assert "/static/features/wiki.js" in html


def test_dashboard_nav_wiring_is_complete():
    """#93: nav の data-tab 集合 == パネル id 集合、全ボタンに loader。

    タブ定義の真実の源は dashboard.py の tabs リスト。セクション側の
    id="tab-*" は手書きのままなので、ここがずれると #91 型の
    （永久スケルトン／内容上書き）に戻る——この不変条件で固定する。
    """
    import re

    from nous.api.http.dashboard import render_dashboard

    html = render_dashboard("herta")
    nav_tabs = re.findall(r'class="tab-btn[^"]*"[^>]*data-tab="([^"]+)"', html)
    assert nav_tabs, "nav buttons not rendered"
    # S5 (#184): 5 top-level tabs, two of them parents owning sub-tabs. A parent
    # has no panel of its own, so "every button loads itself" became
    # "every *leaf* button has a loader; every parent names its first child".
    top_btns = re.findall(r'<button class="tab-btn[^"]*"[^>]*data-tab="[^"]+"[^>]*>', html)
    parents = [b for b in top_btns if "data-subtab" not in b and "data-first-child" in b]
    leaves = [b for b in top_btns if "data-subtab" in b]
    assert len(parents) == 2, f"expected 2 parent tabs, got {len(parents)}"
    assert len(leaves) == 8, f"expected 8 sub-tabs, got {len(leaves)}"
    for btn in parents:
        m = re.search(r'data-first-child="([^"]+)"', btn)
        assert m is not None, f"parent without first-child: {btn}"
        first = m.group(1)
        assert f'data-tab="{first}"' in html, f"parent points at missing child: {first}"
    for btn in leaves:
        assert "data-loader=" in btn, f"leaf button without loader: {btn}"
    panel_ids = set(re.findall(r'id="tab-([^"]+)"', html))
    assert panel_ids == set(nav_tabs), f"nav/panel drift: nav={sorted(nav_tabs)} panels={sorted(panel_ids)}"
    # SSR 'active' is authored in two places (nav first tab / its first child
    # panel) — keep both pointing at the same view.
    m0 = re.search(r'data-first-child="([^"]+)"', parents[0])
    assert m0 is not None, "first parent has no data-first-child"
    first_child = m0.group(1)
    active_nav = re.findall(r'class="tab-btn active"[^>]*data-tab="([^"]+)"', html)
    active_panel = re.findall(r'id="tab-([^"]+)" class="sub-panel active"', html)
    # Two buttons are active by design: the parent tab and its first child.
    # switchTab() re-applies exactly this pair, so SSR and runtime agree.
    assert set(active_nav) == {parents[0].split('data-tab="')[1].split('"')[0], first_child}, (
        f"active nav drift: {active_nav} vs parent+{first_child}"
    )
    assert active_panel == [first_child], f"active panel drift: {active_panel} vs {first_child}"
    # #93: attributes the JS side reads must survive render — self-managed
    # markers and loader args come from the same dashboard.py source.
    sm_tabs = re.findall(r'data-tab="([^"]+)"[^>]*data-self-managed', html)
    assert sm_tabs, "no self-managed markers rendered"
    assert 'data-loader-args="[true]"' in html, "activity loaderArgs [true] missing from SSR"
    # loader-args appears exactly once (activity), on a self-managed tab
    args_tabs = re.findall(r'data-tab="([^"]+)"[^>]*data-loader-args', html)
    assert args_tabs == ["activity"], f"unexpected loaderArgs tabs: {args_tabs}"
    assert "activity" in sm_tabs, "activity must be self-managed"


# ---------------------------------------------------------------------------
# PUT /api/wiki/{persona}/{slug:path} — ダッシュボードからの手書き保存
# ---------------------------------------------------------------------------


def _put_request(persona="herta", slug="project-nous", payload=None):
    req = MagicMock()
    req.path_params = {"persona": persona, "slug": slug}
    req.headers = {}
    req.method = "PUT"

    async def _json():
        return payload if payload is not None else {}

    req.json = _json
    return req


class TestWikiSaveApi:
    @pytest.mark.asyncio
    async def test_missing_persona_404(self, read_routes):
        mcp, _ = read_routes
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=None):
            resp = await mcp.route("/api/wiki/{persona}/{slug:path}", "PUT")(_put_request())
        assert resp.status_code in (404, 405)

    @pytest.mark.asyncio
    async def test_body_required_400(self, read_routes):
        mcp, ctx = read_routes
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}/{slug:path}", "PUT")(_put_request(payload={"title": "x"}))
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_saves_page_and_schedules_vector_sync(self, read_routes):
        import asyncio as _asyncio
        import json as _json

        mcp, ctx = read_routes
        _write_page(tmp_path=ctx.settings.data_root, sources=("m1", "m2"))
        calls = []

        async def _fake_sync(settings, persona, slug, title, body):
            calls.append((persona, slug, title, body))

        with (
            patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx),
            patch("nous.api.http.routers.memory.wiki.async_sync_page", _fake_sync),
        ):
            resp = await mcp.route("/api/wiki/{persona}/{slug:path}", "PUT")(
                _put_request(payload={"title": "直した題名", "body": "誤字を直した本文"})
            )
            assert resp.status_code == 200
            await _asyncio.sleep(0)  # create_task を 1 周回す

        page = _json.loads(bytes(resp.body))
        assert "manual" not in page
        assert page["title"] == "直した題名"
        assert page["sources"] == ["m1", "m2"]

        from nous.domain.shared.result import Success
        from nous.infrastructure.wiki.store import WikiStore

        result = WikiStore(ctx.settings.data_root, "herta").read_page("project-nous")
        assert isinstance(result, Success), result
        assert result.value.body == "誤字を直した本文"
        raw = (
            WikiStore(ctx.settings.data_root, "herta")
            .wiki_dir()
            .joinpath("project-nous.md")
            .read_text(encoding="utf-8")
        )
        assert "manual" not in raw
        assert calls == [("herta", "project-nous", "直した題名", "誤字を直した本文")]

    async def test_put_preserves_tags(self, read_routes):
        """GUI 保存で tags が消えない（journal タグで一括参照できる前提を守る）。"""
        mcp, ctx = read_routes
        _write_page(tmp_path=ctx.settings.data_root, tags=("journal", "2026-11"))

        async def _fake_sync(*_a, **_k):
            return None

        with (
            patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx),
            patch("nous.api.http.routers.memory.wiki.async_sync_page", _fake_sync),
        ):
            resp = await mcp.route("/api/wiki/{persona}/{slug:path}", "PUT")(
                _put_request(payload={"body": "編集した本文"})
            )
        assert resp.status_code == 200

        from nous.domain.shared.result import Success
        from nous.infrastructure.wiki.store import WikiStore

        result = WikiStore(ctx.settings.data_root, "herta").read_page("project-nous")
        assert isinstance(result, Success), result
        assert result.value.tags == ("journal", "2026-11")

    @pytest.mark.asyncio
    async def test_traversal_rejected(self, read_routes):
        mcp, ctx = read_routes
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}/{slug:path}", "PUT")(
                _put_request(slug="../evil", payload={"body": "x"})
            )
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# DELETE /api/wiki/{persona}/{slug:path} — ダッシュボードからの削除
# ---------------------------------------------------------------------------


def _delete_request(persona="herta", slug="project-nous"):
    req = MagicMock()
    req.path_params = {"persona": persona, "slug": slug}
    req.headers = {}
    req.method = "DELETE"
    return req


class TestWikiDeleteApi:
    @pytest.mark.asyncio
    async def test_missing_persona_404(self, read_routes):
        mcp, _ = read_routes
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=None):
            resp = await mcp.route("/api/wiki/{persona}/{slug:path}", "DELETE")(_delete_request())
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_missing_page_404(self, read_routes):
        """無い slug を 200 で返さない（呼び出し側が「消えた」と誤認する）。"""
        mcp, ctx = read_routes
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}/{slug:path}", "DELETE")(_delete_request(slug="no-such-page"))
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_deletes_page_and_drops_vector(self, read_routes):
        import asyncio as _asyncio
        import json as _json

        mcp, ctx = read_routes
        _write_page(tmp_path=ctx.settings.data_root)
        dropped = []

        async def _fake_drop(settings, persona, slug):
            dropped.append((persona, slug))

        with (
            patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx),
            patch("nous.api.http.routers.memory.wiki.async_drop_page", _fake_drop),
        ):
            resp = await mcp.route("/api/wiki/{persona}/{slug:path}", "DELETE")(_delete_request())
            assert resp.status_code == 200
            await _asyncio.sleep(0)

        payload = _json.loads(bytes(resp.body))
        assert payload == {"slug": "project-nous", "deleted": True, "title": "Nous"}
        assert dropped == [("herta", "project-nous")]

        from nous.infrastructure.wiki.store import WikiStore

        assert WikiStore(ctx.settings.data_root, "herta").read_page("project-nous").is_ok is False

    @pytest.mark.asyncio
    async def test_delete_index_is_rejected(self, read_routes):
        """index は生成物。消させない。"""
        mcp, ctx = read_routes
        _write_page(tmp_path=ctx.settings.data_root)
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}/{slug:path}", "DELETE")(_delete_request(slug="index"))
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_traversal_rejected(self, read_routes):
        mcp, ctx = read_routes
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}/{slug:path}", "DELETE")(_delete_request(slug="../evil"))
        assert resp.status_code == 404


def test_dashboard_renders_delete_button():
    """削除ボタンが Wiki タブに描画される（配線の回帰ガード）。"""
    from nous.api.http.sections.wiki import render_wiki_tab

    html = render_wiki_tab()
    assert 'id="wiki-btn-delete"' in html


# ---------------------------------------------------------------------------
# GET /api/wiki/{persona}?q= — ダッシュボードの検索
# ---------------------------------------------------------------------------


class TestWikiSearchApi:
    @pytest.mark.asyncio
    async def test_q_matches_title_and_body(self, read_routes):
        import json

        mcp, ctx = read_routes
        _write_page(tmp_path=ctx.settings.data_root, slug="project-nous", title="Nous 概要", body="索引の話")
        _write_page(
            tmp_path=ctx.settings.data_root,
            slug="journal-2026-11-09",
            title="日記",
            body="今日は索引を直した",
            tags=("journal",),
        )
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}", "GET")(_get_request(q="索引"))
        payload = json.loads(bytes(resp.body))
        slugs = {p["slug"] for p in payload["pages"]}
        assert slugs == {"project-nous", "journal-2026-11-09"}
        assert payload["q"] == "索引"
        by_slug = {p["slug"]: p for p in payload["pages"]}
        assert by_slug["journal-2026-11-09"]["body_hits"] == 1
        assert by_slug["journal-2026-11-09"]["category"] == "journal"

    @pytest.mark.asyncio
    async def test_q_without_match_returns_empty(self, read_routes):
        import json

        mcp, ctx = read_routes
        _write_page(tmp_path=ctx.settings.data_root)
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}", "GET")(_get_request(q="存在しない語"))
        assert resp.status_code == 200
        assert json.loads(bytes(resp.body))["pages"] == []

    @pytest.mark.asyncio
    async def test_regex_metachars_do_not_500(self, read_routes):
        """ユーザー入力を正規表現として解釈しない（'(' だけで 500 にならない）。"""
        mcp, ctx = read_routes
        _write_page(tmp_path=ctx.settings.data_root, body="正規表現の ( を本文に入れた")
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}", "GET")(_get_request(q="("))
        assert resp.status_code == 200

    @pytest.mark.asyncio
    async def test_blank_q_returns_all(self, read_routes):
        import json

        mcp, ctx = read_routes
        _write_page(tmp_path=ctx.settings.data_root)
        with patch("nous.api.http.routers.memory.wiki._safe_get_context", return_value=ctx):
            resp = await mcp.route("/api/wiki/{persona}", "GET")(_get_request(q="   "))
        assert len(json.loads(bytes(resp.body))["pages"]) == 1


def test_dashboard_renders_search_box():
    from nous.api.http.sections.wiki import render_wiki_tab

    assert 'id="wiki-search"' in render_wiki_tab()
