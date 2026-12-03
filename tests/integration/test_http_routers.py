"""Integration tests for HTTP routers — covers routes not in test_http_api.py.

Routes exercised here:
  memory.py  : blocks (GET/POST/DELETE), recent (GET), strengths (GET)
  persona.py : dashboard (/  /dashboard/{p}  /api/dashboard/{p}),
               create/delete persona, profile update
  search.py  : emotions (GET), graph (GET)
  admin.py   : settings (GET/PUT/status), rebuild (503 path), export (GET)
  item.py    : add/equip/unequip/update/delete items
  deps.py    : persona resolution via Bearer token and X-Persona header
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from nous.application.use_cases import AppContextRegistry
from nous.config.runtime_config import RuntimeConfigManager
from nous.config.settings import get_settings
from nous.main import create_app

# ---------------------------------------------------------------------------
# Fixtures — identical pattern to test_http_api.py
# ---------------------------------------------------------------------------


@pytest.fixture()
def tmp_data_dir():
    d = tempfile.mkdtemp(prefix="memorymcp_routers_")
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture()
def _reset_singletons():
    AppContextRegistry.close_all()
    AppContextRegistry._settings = None
    RuntimeConfigManager.reset()
    import nous.config.settings as _s

    _s.get_settings.cache_clear()
    yield
    AppContextRegistry.close_all()
    AppContextRegistry._settings = None
    RuntimeConfigManager.reset()
    _s.get_settings.cache_clear()


@pytest.fixture()
async def client(tmp_data_dir, _auto_persona_dirs):
    """AsyncClient backed by a fresh Nous app (Qdrant intentionally offline)."""
    env_overrides = {
        "NOUS_DATA_ROOT": tmp_data_dir,
        "NOUS_SERVER__HOST": "127.0.0.1",
        "NOUS_SERVER__PORT": "19997",
        "NOUS_QDRANT__URL": "http://localhost:1",  # unreachable
        "NOUS_LOG_LEVEL": "WARNING",
        "NOUS_IMPORT_DIR": "",
    }
    with patch.dict(os.environ, env_overrides, clear=False):
        app_mcp = create_app()
        starlette_app = app_mcp.streamable_http_app()
        transport = httpx.ASGITransport(app=starlette_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac


PERSONA = "router_test"


# ---------------------------------------------------------------------------
# deps.py — persona resolution via HTTP headers
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestPersonaResolution:
    """_resolve_persona_from_request: Bearer token / X-Persona header / path param."""

    async def test_path_param_resolves_persona(self, client):
        resp = await client.get(f"/api/dashboard/{PERSONA}")
        assert resp.status_code == 200

    async def test_bearer_token_accepted(self, client):
        """Bearer token persona is accepted; /health has no path persona param."""
        resp = await client.get("/health", headers={"Authorization": "Bearer bearer_persona"})
        assert resp.status_code == 200

    async def test_x_persona_header_accepted(self, client):
        resp = await client.get("/health", headers={"X-Persona": "xpersona_test"})
        assert resp.status_code == 200

    async def test_path_param_overrides_header(self, client):
        """Path parameter takes priority over X-Persona header."""
        resp = await client.get(
            f"/api/dashboard/{PERSONA}",
            headers={"X-Persona": "other_persona"},
        )
        assert resp.status_code == 200
        # The returned stats belong to PERSONA, not "other_persona"


# ---------------------------------------------------------------------------
# memory.py — blocks endpoints
# ---------------------------------------------------------------------------


class TestObservationsRecentEndpoint:
    """GET /api/observations/{persona}?mode=recent replaces /api/recent/{persona}."""

    async def test_recent_empty(self, client):
        resp = await client.get(f"/api/observations/{PERSONA}?mode=recent")
        assert resp.status_code == 200
        data = resp.json()
        assert "memories" in data
        assert isinstance(data["memories"], list)

    async def test_recent_includes_created_memory(self, client):
        await client.post(f"/api/memories/{PERSONA}", json={"content": "recent test"})
        resp = await client.get(f"/api/observations/{PERSONA}?mode=recent")
        assert resp.status_code == 200
        assert len(resp.json()["memories"]) >= 1

    async def test_recent_per_page_param(self, client):
        for i in range(5):
            await client.post(f"/api/memories/{PERSONA}", json={"content": f"mem {i}"})
        resp = await client.get(f"/api/observations/{PERSONA}?mode=recent&per_page=2")
        assert resp.status_code == 200
        assert len(resp.json()["memories"]) <= 2

    async def test_recent_invalid_per_page_type(self, client):
        resp = await client.get(f"/api/observations/{PERSONA}?mode=recent&per_page=abc")
        assert resp.status_code == 400

    async def test_recent_per_page_too_large(self, client):
        resp = await client.get(f"/api/observations/{PERSONA}?mode=recent&per_page=9999")
        assert resp.status_code == 400

    async def test_recent_per_page_zero(self, client):
        resp = await client.get(f"/api/observations/{PERSONA}?mode=recent&per_page=0")
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# memory.py — strengths endpoint: d1削除（直叩き廃止、dashboard集約に一本化）
# ---------------------------------------------------------------------------
# (deleted TestStrengthsEndpoint)

# ---------------------------------------------------------------------------
# persona.py — dashboard endpoints
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestDashboardEndpoints:
    """GET /  GET /dashboard/{persona}  GET /api/dashboard/{persona}."""

    async def test_root_returns_html(self, client):
        resp = await client.get("/")
        assert resp.status_code == 200
        ct = resp.headers.get("content-type", "")
        assert "html" in ct.lower()

    async def test_dashboard_persona_returns_html(self, client):
        resp = await client.get(f"/dashboard/{PERSONA}")
        assert resp.status_code == 200
        ct = resp.headers.get("content-type", "")
        assert "html" in ct.lower()

    async def test_dashboard_has_no_inline_scripts(self, client):
        """#92 再発防止: JS は <script src> (defer) 列挙のみで配信し、
        セクション HTML へのインライン埋め込みを禁止する。
        ただし type="application/json" のデータブロック（lazy-manifest）は
        実行可能コードではないため対象外。"""
        import re

        resp = await client.get(f"/dashboard/{PERSONA}")
        assert resp.status_code == 200
        inline = [
            tag
            for tag in re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", resp.text)
            if 'type="application/json"' not in tag
        ]
        assert inline == [], f"inline <script> tags found: {len(inline)}"

    async def test_api_dashboard_returns_json(self, client):
        resp = await client.get(f"/api/dashboard/{PERSONA}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["persona"] == PERSONA

    async def test_api_dashboard_contains_required_keys(self, client):
        resp = await client.get(f"/api/dashboard/{PERSONA}")
        data = resp.json()
        for key in ("stats", "context", "recent", "equipment", "items"):
            assert key in data, f"Missing key: {key}"

    async def test_api_dashboard_recent_populated_after_create(self, client):
        await client.post(f"/api/memories/{PERSONA}", json={"content": "dashboard mem"})
        resp = await client.get(f"/api/dashboard/{PERSONA}")
        assert resp.json()["stats"]["total_count"] >= 1
        assert len(resp.json()["recent"]) >= 1


# ---------------------------------------------------------------------------
# persona.py — persona CRUD
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestPersonaCRUD:
    """POST /api/personas  and  DELETE /api/personas/{persona}."""

    async def test_create_persona_ok(self, client):
        resp = await client.post("/api/personas", json={"name": "brand_new_persona"})
        assert resp.status_code == 201
        data = resp.json()
        assert data["status"] == "ok"
        assert data["persona"] == "brand_new_persona"

    async def test_create_persona_missing_name(self, client):
        resp = await client.post("/api/personas", json={})
        assert resp.status_code == 400

    async def test_create_persona_invalid_chars(self, client):
        resp = await client.post("/api/personas", json={"name": "invalid name!"})
        assert resp.status_code == 400

    async def test_create_persona_duplicate_returns_409(self, client):
        await client.post("/api/personas", json={"name": "dup_persona"})
        resp = await client.post("/api/personas", json={"name": "dup_persona"})
        assert resp.status_code == 409

    async def test_create_persona_invalid_json(self, client):
        resp = await client.post(
            "/api/personas",
            content=b"not json",
            headers={"content-type": "application/json"},
        )
        assert resp.status_code == 400

    async def test_delete_nonexistent_persona_returns_404(self, client):
        resp = await client.delete("/api/personas/does_not_exist_xyz")
        assert resp.status_code == 404

    async def test_create_then_delete_persona(self, client):
        await client.post("/api/personas", json={"name": "to_delete"})
        resp = await client.delete("/api/personas/to_delete")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"
        assert resp.json()["deleted"] == "to_delete"

    async def test_delete_refuses_while_a_turn_runs(self, client):
        """進行中ターンは自前の SQLite 接続を持つ。rmtree を跨がせない。"""
        from nous.application.chat.service import get_turn_hub

        await client.post("/api/personas", json={"name": "busy_delete"})
        hub = get_turn_hub()
        assert hub.begin_turn("busy_delete") is not None
        try:
            resp = await client.delete("/api/personas/busy_delete")
            assert resp.status_code == 409
            assert "busy_delete" in resp.json()["error"]["message"]
        finally:
            hub.end_turn("busy_delete")
        # ターンが終われば消せる
        assert (await client.delete("/api/personas/busy_delete")).status_code == 200

    async def test_delete_unlocks_registry_when_rmtree_fails(self, client):
        """rmtree が投げても削除区間は閉じる（残すと以後 get() が恒久拒否になる）。"""
        await client.post("/api/personas", json={"name": "stuck_delete"})
        with patch(
            "nous.api.http.routers.persona.persona_crud.shutil.rmtree",
            side_effect=OSError("boom"),
        ):
            resp = await client.delete("/api/personas/stuck_delete")
        assert resp.status_code == 500
        assert AppContextRegistry.is_deleting("stuck_delete") is False

    async def test_create_failure_leaves_no_directory(self, client):
        """AppContext 構築が落ちたら作りかけのディレクトリを残さない。"""
        with patch("nous.application.use_cases.AppContext", side_effect=RuntimeError("boom")):
            resp = await client.post("/api/personas", json={"name": "half_born"})
        assert resp.status_code == 500
        assert not (Path(get_settings().persona_dir) / "half_born").exists()

    async def test_cleanup_runs_inside_creating_interval(self, client):
        """後始末の rmtree は作成区間の内側（他要求の get() を締め出したまま消す）。"""
        seen: list[bool] = []
        real_rmtree = shutil.rmtree

        def _spy(path, *a, **k):
            seen.append("half_born" in AppContextRegistry._creating)
            return real_rmtree(path, *a, **k)

        with (
            patch("nous.application.use_cases.AppContext", side_effect=RuntimeError("boom")),
            patch("nous.api.http.routers.persona.persona_crud.shutil.rmtree", side_effect=_spy),
        ):
            resp = await client.post("/api/personas", json={"name": "half_born"})
        assert resp.status_code == 500
        assert seen == [True]

    async def test_create_during_delete_returns_409(self, client):
        """削除区間中の create は 409（500 にしない）。"""
        with AppContextRegistry.deleting("busy_create"):
            resp = await client.post("/api/personas", json={"name": "busy_create"})
        assert resp.status_code == 409

    async def test_create_during_create_returns_409(self, client):
        """同名の作成区間中は作らない（後始末の rmtree が他人のディレクトリを消さない）。"""
        with AppContextRegistry.creating("busy_create2"):
            resp = await client.post("/api/personas", json={"name": "busy_create2"})
        assert resp.status_code == 409

    async def test_delete_during_create_returns_409(self, client):
        """作成区間中の delete は 409（後始末 rmtree のディレクトリを消させない）。"""
        persona_dir = Path(get_settings().persona_dir) / "busy_create3"
        persona_dir.mkdir(parents=True, exist_ok=True)
        try:
            with AppContextRegistry.creating("busy_create3"):
                resp = await client.delete("/api/personas/busy_create3")
            assert resp.status_code == 409
        finally:
            persona_dir.rmdir()

    async def test_delete_while_another_delete_in_progress_returns_409(self, client):
        """別要求の削除区間中は譲る。"""
        await client.post("/api/personas", json={"name": "busy_delete"})
        with AppContextRegistry.deleting("busy_delete"):
            resp = await client.delete("/api/personas/busy_delete")
        assert resp.status_code == 409


# ---------------------------------------------------------------------------
# persona.py — profile update
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestPersonaProfileUpdate:
    """PUT /api/personas/{persona}/profile."""

    async def test_update_user_info(self, client):
        resp = await client.put(
            f"/api/personas/{PERSONA}/profile",
            json={"user_info": {"name": "テストユーザー"}},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert "user_info" in data["updated"]

    async def test_update_relationship_status(self, client):
        resp = await client.put(
            f"/api/personas/{PERSONA}/profile",
            json={"relationship_status": "friend"},
        )
        assert resp.status_code == 200
        assert "relationship_status" in resp.json()["updated"]

    async def test_update_persona_info(self, client):
        resp = await client.put(
            f"/api/personas/{PERSONA}/profile",
            json={"persona_info": {"nickname": "ヘルタ"}},
        )
        assert resp.status_code == 200
        assert "persona_info" in resp.json()["updated"]

    async def test_update_profile_no_valid_fields(self, client):
        resp = await client.put(
            f"/api/personas/{PERSONA}/profile",
            json={"unknown_field": "value"},
        )
        assert resp.status_code == 400

    async def test_update_profile_invalid_json(self, client):
        resp = await client.put(
            f"/api/personas/{PERSONA}/profile",
            content=b"not json",
            headers={"content-type": "application/json"},
        )
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# search.py — emotion history: d2削除（直叩き廃止）
# ---------------------------------------------------------------------------
# (deleted TestEmotionHistoryEndpoint)

# ---------------------------------------------------------------------------
# search.py — graph
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestGraphEndpoint:
    """GET /api/graph/{persona}."""

    async def test_graph_empty_persona(self, client):
        resp = await client.get(f"/api/graph/{PERSONA}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["persona"] == PERSONA
        assert "nodes" in data
        assert "edges" in data
        assert isinstance(data["nodes"], list)
        assert isinstance(data["edges"], list)
        assert data["node_count"] == len(data["nodes"])
        assert data["edge_count"] == len(data["edges"])

    async def test_graph_nodes_populated_after_memories(self, client):
        for i in range(3):
            await client.post(
                f"/api/memories/{PERSONA}",
                json={"content": f"graph node {i}", "tags": ["gtag"]},
            )
        resp = await client.get(f"/api/graph/{PERSONA}")
        data = resp.json()
        assert data["node_count"] >= 3

    async def test_graph_shared_tag_creates_edges(self, client):
        for i in range(2):
            await client.post(
                f"/api/memories/{PERSONA}",
                json={"content": f"shared tag mem {i}", "tags": ["shared_tag"]},
            )
        resp = await client.get(f"/api/graph/{PERSONA}")
        data = resp.json()
        assert data["edge_count"] >= 1

    async def test_graph_limit_param(self, client):
        resp = await client.get(f"/api/graph/{PERSONA}?limit=5")
        assert resp.status_code == 200
        assert resp.json()["node_count"] <= 5

    async def test_graph_node_structure(self, client):
        await client.post(f"/api/memories/{PERSONA}", json={"content": "node struct test", "importance": 0.6})
        resp = await client.get(f"/api/graph/{PERSONA}")
        nodes = resp.json()["nodes"]
        if nodes:
            n = nodes[0]
            assert "key" in n
            assert "content" in n
            assert "tags" in n
            assert "importance" in n


# ---------------------------------------------------------------------------
# admin.py — settings
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestSettingsEndpoints:
    """GET /api/settings  PUT /api/settings  GET /api/settings/status."""

    async def test_get_settings_returns_dict(self, client):
        resp = await client.get("/api/settings")
        assert resp.status_code == 200
        assert isinstance(resp.json(), dict)

    async def test_settings_status_has_reload_status(self, client):
        resp = await client.get("/api/settings/status")
        assert resp.status_code == 200
        assert "reload_status" in resp.json()

    async def test_update_settings_missing_category(self, client):
        resp = await client.put("/api/settings", json={"key": "k", "value": "v"})
        assert resp.status_code == 400

    async def test_update_settings_missing_key(self, client):
        resp = await client.put("/api/settings", json={"category": "c", "value": "v"})
        assert resp.status_code == 400

    async def test_update_settings_invalid_json(self, client):
        resp = await client.put(
            "/api/settings",
            content=b"not json",
            headers={"content-type": "application/json"},
        )
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# admin.py — rebuild: d6削除
# ---------------------------------------------------------------------------
# (deleted TestAdminRebuildEndpoint)

# ---------------------------------------------------------------------------
# admin.py — export: d7削除
# ---------------------------------------------------------------------------
# (deleted TestExportEndpoint)


# ---------------------------------------------------------------------------
# item.py — full CRUD + equip/unequip
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestItemEndpoints:
    """POST / PUT / DELETE /api/items/{persona}  and  equip/unequip."""

    async def test_add_item_ok(self, client):
        resp = await client.post(
            f"/api/items/{PERSONA}",
            json={"item_name": "白いドレス", "category": "clothing"},
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["status"] == "ok"
        assert data["item_name"] == "白いドレス"

    async def test_add_item_missing_name(self, client):
        resp = await client.post(f"/api/items/{PERSONA}", json={"category": "clothing"})
        assert resp.status_code == 400

    async def test_add_item_invalid_json(self, client):
        resp = await client.post(
            f"/api/items/{PERSONA}",
            content=b"not json",
            headers={"content-type": "application/json"},
        )
        assert resp.status_code == 400

    async def test_added_item_appears_in_list(self, client):
        await client.post(f"/api/items/{PERSONA}", json={"item_name": "listed_item"})
        resp = await client.get(f"/api/items/{PERSONA}")
        names = [it.get("name") or it.get("item_name") for it in resp.json()["items"]]
        assert "listed_item" in names

    async def test_update_item_ok(self, client):
        await client.post(f"/api/items/{PERSONA}", json={"item_name": "update_me"})
        resp = await client.put(
            f"/api/items/{PERSONA}/update_me",
            json={"description": "updated description", "quantity": 2},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

    async def test_update_item_no_valid_fields(self, client):
        await client.post(f"/api/items/{PERSONA}", json={"item_name": "nf_item"})
        resp = await client.put(
            f"/api/items/{PERSONA}/nf_item",
            json={"unknown_field": "value"},
        )
        assert resp.status_code == 400

    async def test_update_item_invalid_json(self, client):
        await client.post(f"/api/items/{PERSONA}", json={"item_name": "ij_item"})
        resp = await client.put(
            f"/api/items/{PERSONA}/ij_item",
            content=b"not json",
            headers={"content-type": "application/json"},
        )
        assert resp.status_code == 400

    async def test_delete_item_ok(self, client):
        await client.post(f"/api/items/{PERSONA}", json={"item_name": "to_delete_item"})
        resp = await client.delete(f"/api/items/{PERSONA}/to_delete_item")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"
        assert resp.json()["deleted"] == "to_delete_item"

    async def test_equip_items_ok(self, client):
        await client.post(f"/api/items/{PERSONA}", json={"item_name": "帽子", "category": "head"})
        resp = await client.post(
            f"/api/items/{PERSONA}/equip",
            json={"head": "帽子"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"
        assert "head" in resp.json()["equipped"]

    async def test_equip_auto_add(self, client):
        """auto_add=True should create the item automatically if not in inventory."""
        resp = await client.post(
            f"/api/items/{PERSONA}/equip",
            json={"top": "新しいシャツ", "auto_add": True},
        )
        assert resp.status_code == 200

    async def test_equip_empty_body_returns_400(self, client):
        resp = await client.post(f"/api/items/{PERSONA}/equip", json={})
        assert resp.status_code == 400

    async def test_equip_invalid_json(self, client):
        resp = await client.post(
            f"/api/items/{PERSONA}/equip",
            content=b"not json",
            headers={"content-type": "application/json"},
        )
        assert resp.status_code == 400

    async def test_unequip_ok(self, client):
        await client.post(
            f"/api/items/{PERSONA}/equip",
            json={"head": "帽子", "auto_add": True},
        )
        resp = await client.post(
            f"/api/items/{PERSONA}/unequip",
            json={"slots": ["head"]},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"
        assert "head" in resp.json()["unequipped"]

    async def test_unequip_string_slot(self, client):
        """slots can be passed as a single string (coerced to list in router)."""
        resp = await client.post(
            f"/api/items/{PERSONA}/unequip",
            json={"slots": "head"},
        )
        assert resp.status_code == 200

    async def test_unequip_no_slots_returns_400(self, client):
        resp = await client.post(f"/api/items/{PERSONA}/unequip", json={})
        assert resp.status_code == 400

    async def test_unequip_invalid_json(self, client):
        resp = await client.post(
            f"/api/items/{PERSONA}/unequip",
            content=b"not json",
            headers={"content-type": "application/json"},
        )
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Dashboard state restoration helpers (moved from test_dashboard_state_restore)
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestDashboardStateRestoration:
    """Regression tests for dashboard state restoration helpers."""

    def test_dashboard_uses_consistent_persona_storage_helpers(self):
        """Persona persistence should use shared helpers instead of split localStorage keys."""
        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        base_js_path = os.path.join(base_dir, "nous", "api", "http", "static", "base.js")
        with open(base_js_path, encoding="utf-8") as f:
            js = f.read()

        assert "function getStoredPersona()" in js
        assert "function setStoredPersona(persona)" in js
        assert 'localStorage.setItem("selected_persona"' in js
        assert 'localStorage.setItem("mmcp-persona"' in js


@pytest.mark.integration
class TestEditMessageEndpoint:
    """PUT /api/chat/{persona}/sessions/{session_id}/messages/{msg_id}."""

    async def _create_persona_with_session(self, client, persona: str) -> tuple[str, str]:
        """Helper: create persona and insert a test message directly into session store.

        Returns (session_id, msg_id) tuple.
        """
        # Create persona via POST /api/personas
        resp = await client.post("/api/personas", json={"name": persona})
        assert resp.status_code in (200, 201), f"Expected 200/201, got {resp.status_code}: {resp.text[:200]}"

        # Insert a test message directly via the session store
        from nous.application.chat.service import _session_manager
        from nous.application.use_cases import AppContextRegistry

        ctx = AppContextRegistry.get(persona)
        assert ctx is not None, f"Context for '{persona}' not found"
        db = ctx.connection.get_memory_db()

        window = _session_manager.get_or_create(persona, "main", db=db)
        msg_id = window.add("user", "test message")
        window.flush()
        return "main", msg_id

    async def test_edit_message_ok(self, client):
        persona = "edit_test_ok"
        session_id, msg_id = await self._create_persona_with_session(client, persona)

        # Edit by msg_id
        resp = await client.put(
            f"/api/chat/{persona}/sessions/{session_id}/messages/{msg_id}",
            json={"content": "edited content"},
        )
        assert resp.status_code == 200
        result = resp.json()
        assert result["status"] == "ok"
        assert result["updated_message"]["content"] == "edited content"
        assert result["updated_message"]["role"] == "user"
        assert "id" in result["updated_message"]

        # Verify persistence
        resp = await client.get(f"/api/chat/{persona}/sessions/{session_id}")
        data = resp.json()
        assert data["messages"][0]["content"] == "edited content"
        assert data["messages"][0]["id"] == msg_id

    async def test_edit_message_not_found(self, client):
        persona = "edit_test_nf"
        await self._create_persona_with_session(client, persona)

        # Non-existent UUID
        fake_id = "00000000-0000-0000-0000-000000000000"
        resp = await client.put(
            f"/api/chat/{persona}/sessions/main/messages/{fake_id}",
            json={"content": "nope"},
        )
        assert resp.status_code == 404

    async def test_edit_message_empty_content(self, client):
        persona = "edit_test_empty"
        _, msg_id = await self._create_persona_with_session(client, persona)

        resp = await client.put(
            f"/api/chat/{persona}/sessions/main/messages/{msg_id}",
            json={"content": ""},
        )
        assert resp.status_code == 400

    async def test_edit_message_nonexistent_persona(self, client):
        resp = await client.put(
            "/api/chat/nonexistent/sessions/main/messages/00000000-0000-0000-0000-000000000000",
            json={"content": "test"},
        )
        assert resp.status_code == 404


@pytest.mark.integration
class TestRollbackEndpoint:
    """POST /api/chat/{persona}/sessions/{session_id}/rollback."""

    async def _create_session_with_messages(self, client, persona: str, count: int = 3) -> tuple[str, str]:
        """Helper: create persona and insert messages. Returns (session_id, last_msg_id)."""
        resp = await client.post("/api/personas", json={"name": persona})
        assert resp.status_code in (200, 201), f"Expected 200/201, got {resp.status_code}: {resp.text[:200]}"

        from nous.application.chat.service import _session_manager
        from nous.application.use_cases import AppContextRegistry

        ctx = AppContextRegistry.get(persona)
        assert ctx is not None, f"Context for '{persona}' not found"
        db = ctx.connection.get_memory_db()

        window = _session_manager.get_or_create(persona, "main", db=db)
        assert count > 0, "count must be positive"
        last_id = None
        for i in range(count):
            last_id = window.add("user" if i % 2 == 0 else "assistant", f"message {i}")
        assert last_id is not None
        window.flush()
        return "main", last_id

    async def test_rollback_ok(self, client):
        persona = "rollback_ok"
        session_id, last_id = await self._create_session_with_messages(client, persona, count=3)

        # Read session to get first message id
        resp = await client.get(f"/api/chat/{persona}/sessions/{session_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["messages"]) == 3
        first_msg_id = data["messages"][0]["id"]

        # Rollback to first message (keep only first, remove rest)
        resp = await client.post(
            f"/api/chat/{persona}/sessions/{session_id}/rollback",
            json={"from_id": first_msg_id},
        )
        assert resp.status_code == 200
        result = resp.json()
        assert "active_leaf_id" in result
        assert result["active_leaf_id"] == first_msg_id
        assert len(result["remaining_messages"]) == 1

    async def test_rollback_invalid_id(self, client):
        persona = "rollback_inv"
        session_id, _ = await self._create_session_with_messages(client, persona, count=2)

        fake_id = "99999999-9999-9999-9999-999999999999"
        resp = await client.post(
            f"/api/chat/{persona}/sessions/{session_id}/rollback",
            json={"from_id": fake_id},
        )
        # Non-existent ID should return 404
        assert resp.status_code == 404

    async def test_rollback_missing_persona(self, client):
        resp = await client.post(
            "/api/chat/nonexistent/sessions/main/rollback",
            json={"from_id": "00000000-0000-0000-0000-000000000000"},
        )
        assert resp.status_code == 404

    async def test_rollback_empty_from_id(self, client):
        """Empty from_id should be rejected."""
        resp = await client.post(
            "/api/chat/nonexistent/sessions/main/rollback",
            json={"from_id": ""},
        )
        assert resp.status_code == 400


@pytest.mark.integration
class TestGetSessionPagination:
    """GET /api/chat/{persona}/sessions/{session_id}?limit=N&offset=M — tail-based pagination."""

    async def _create_session_with_messages(self, client, persona: str, count: int = 5) -> str:
        """Helper: create persona and insert messages. Returns session_id."""
        resp = await client.post("/api/personas", json={"name": persona})
        assert resp.status_code in (200, 201), f"Expected 200/201, got {resp.status_code}: {resp.text[:200]}"

        from nous.application.chat.service import _session_manager
        from nous.application.use_cases import AppContextRegistry

        ctx = AppContextRegistry.get(persona)
        assert ctx is not None, f"Context for '{persona}' not found"
        db = ctx.connection.get_memory_db()

        window = _session_manager.get_or_create(persona, "main", db=db)
        for i in range(count):
            window.add("user" if i % 2 == 0 else "assistant", f"message {i}")
        window.flush()
        return "main"

    async def test_no_limit_returns_all_with_total(self, client):
        persona = "page_no_limit"
        session_id = await self._create_session_with_messages(client, persona, count=5)

        resp = await client.get(f"/api/chat/{persona}/sessions/{session_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 5
        assert [m["content"] for m in data["messages"]] == [f"message {i}" for i in range(5)]

    async def test_limit_offset_zero_returns_tail(self, client):
        persona = "page_tail"
        session_id = await self._create_session_with_messages(client, persona, count=5)

        resp = await client.get(f"/api/chat/{persona}/sessions/{session_id}?limit=2&offset=0")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 5
        assert [m["content"] for m in data["messages"]] == ["message 3", "message 4"]

    async def test_limit_offset_two_returns_older_slice(self, client):
        persona = "page_older"
        session_id = await self._create_session_with_messages(client, persona, count=5)

        resp = await client.get(f"/api/chat/{persona}/sessions/{session_id}?limit=2&offset=2")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 5
        assert [m["content"] for m in data["messages"]] == ["message 1", "message 2"]

    async def test_offset_at_or_beyond_total_returns_empty(self, client):
        persona = "page_offset_past"
        session_id = await self._create_session_with_messages(client, persona, count=5)

        resp = await client.get(f"/api/chat/{persona}/sessions/{session_id}?limit=2&offset=5")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 5
        assert data["messages"] == []

    async def test_empty_session_returns_empty_and_total_zero(self, client):
        persona = "page_empty"
        resp = await client.post("/api/personas", json={"name": persona})
        assert resp.status_code in (200, 201)

        resp = await client.get(f"/api/chat/{persona}/sessions/main?limit=2&offset=0")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 0
        assert data["messages"] == []

    async def test_limit_greater_than_remaining_returns_available(self, client):
        persona = "page_short"
        session_id = await self._create_session_with_messages(client, persona, count=3)

        resp = await client.get(f"/api/chat/{persona}/sessions/{session_id}?limit=200&offset=2")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 3
        assert [m["content"] for m in data["messages"]] == ["message 0"]

    async def test_invalid_limit_rejected(self, client):
        persona = "page_inv_limit"
        session_id = await self._create_session_with_messages(client, persona, count=3)
        for qs in ("limit=0", "limit=201", "limit=abc", "limit=1.5"):
            resp = await client.get(f"/api/chat/{persona}/sessions/{session_id}?{qs}")
            assert resp.status_code == 400, f"{qs} should be rejected"

    async def test_invalid_offset_rejected(self, client):
        persona = "page_inv_offset"
        session_id = await self._create_session_with_messages(client, persona, count=3)
        for qs in ("offset=-1", "offset=abc"):
            resp = await client.get(f"/api/chat/{persona}/sessions/{session_id}?{qs}")
            assert resp.status_code == 400, f"{qs} should be rejected"


# ---------------------------------------------------------------------------
# Security: static file serving & file routes persona validation
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestStaticServingSecurity:
    """_mount_static_files: path traversal (../ and absolute paths) must 404."""

    async def test_traversal_blocked(self, client):
        resp = await client.get("/static/%2e%2e/pyproject.toml")
        assert resp.status_code == 404

    async def test_nested_traversal_blocked(self, client):
        resp = await client.get("/static/core/%2e%2e/%2e%2e/pyproject.toml")
        assert resp.status_code == 404

    async def test_windows_absolute_path_blocked(self, client):
        resp = await client.get("/static/C:/Windows/win.ini")
        assert resp.status_code == 404

    async def test_valid_asset_served(self, client):
        resp = await client.get("/static/package.json")
        assert resp.status_code == 200


@pytest.mark.integration
class TestFileServePersonaValidation:
    """File-serving routes must reject invalid persona (.. etc.) with 400."""

    async def test_tts_cache_traversal_persona_blocked(self, client):
        resp = await client.get("/api/tts/%2e%2e/cache/000000000000.wav")
        assert resp.status_code == 400

    async def test_tts_cache_invalid_persona_blocked(self, client):
        resp = await client.get("/api/tts/bad%20persona/cache/000000000000.wav")
        assert resp.status_code == 400

    async def test_attachment_traversal_persona_blocked(self, client):
        resp = await client.get("/api/chat/%2e%2e/attachment/whatever.txt")
        assert resp.status_code == 400

    async def test_memory_image_traversal_persona_blocked(self, client):
        resp = await client.get("/api/chat/%2e%2e/persona/images/x.png")
        assert resp.status_code == 400


@pytest.mark.integration
class TestAgentFileAttachment:
    """attach_file が置いたファイルを、既存の配信ルートで取り出せる。"""

    async def test_attach_then_download(self, client, tmp_path):
        from types import SimpleNamespace
        from typing import Any

        from nous.application.chat.tools.attachments import _handle_attach_file
        from nous.domain.config.chat_config import ChatConfig

        ws = tmp_path / "ws"
        ws.mkdir()
        (ws / "report.md").write_text("# hello", encoding="utf-8")

        ctx: Any = SimpleNamespace(persona=PERSONA, session_id="s1")
        result = await _handle_attach_file(ctx, ChatConfig(workspace_root=str(ws)), {"path": "report.md"})

        assert result["status"] == "ok"
        resp = await client.get(result["attachments"][0]["url"])
        assert resp.status_code == 200
        assert resp.text == "# hello"

    async def test_attach_rejects_outside_workspace(self, client, tmp_path):
        from types import SimpleNamespace
        from typing import Any

        from nous.application.chat.tools.attachments import _handle_attach_file
        from nous.domain.config.chat_config import ChatConfig

        ws = tmp_path / "ws"
        ws.mkdir()
        ctx: Any = SimpleNamespace(persona=PERSONA, session_id="s1")
        result = await _handle_attach_file(ctx, ChatConfig(workspace_root=str(ws)), {"path": "../secret.txt"})

        assert result["status"] == "error"

    async def test_svg_is_served_as_download(self, client, tmp_path):
        """svg は同一オリジンで実行され得るので許可リストで落とし、必ずダウンロードにする。"""
        from types import SimpleNamespace
        from typing import Any

        from nous.application.chat.tools.attachments import _handle_attach_file
        from nous.domain.config.chat_config import ChatConfig

        ws = tmp_path / "ws"
        ws.mkdir()
        (ws / "x.svg").write_text("<svg onload='alert(1)'/>", encoding="utf-8")
        ctx: Any = SimpleNamespace(persona=PERSONA, session_id="s1")
        result = await _handle_attach_file(ctx, ChatConfig(workspace_root=str(ws)), {"path": "x.svg"})

        resp = await client.get(result["attachments"][0]["url"])
        assert resp.status_code == 200
        assert resp.headers["content-disposition"].startswith("attachment")
        assert resp.headers["x-content-type-options"] == "nosniff"

    async def test_png_stays_inline(self, client, tmp_path):
        from types import SimpleNamespace
        from typing import Any

        from nous.application.chat.tools.attachments import _handle_attach_file
        from nous.domain.config.chat_config import ChatConfig

        ws = tmp_path / "ws"
        ws.mkdir()
        (ws / "x.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        ctx: Any = SimpleNamespace(persona=PERSONA, session_id="s1")
        result = await _handle_attach_file(ctx, ChatConfig(workspace_root=str(ws)), {"path": "x.png"})

        resp = await client.get(result["attachments"][0]["url"])
        assert resp.status_code == 200
        assert "content-disposition" not in resp.headers

    # d7: export削除に伴い traversal テストも削除


# ---------------------------------------------------------------------------
# compat switch — v4 release plan §互換戦略 ("HTTP は ?compat=legacy で旧形式選択可")
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestCompatLegacySwitch:
    """`?compat=legacy` restores the pre-envelope shape; anything else is new."""

    async def test_session_begin_default_is_envelope(self, client):
        resp = await client.post(f"/api/session/{PERSONA}/begin")
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["error"] is None
        assert isinstance(body["data"]["context"], str)
        # #37/#43: notes は空でも必ず載る
        assert isinstance(body["data"]["notes"], list)

    async def test_session_begin_legacy_returns_flat_shape_and_warns(self, client, caplog):
        with caplog.at_level(logging.WARNING, logger="nous.api.http.compat"):
            resp = await client.post(f"/api/session/{PERSONA}/begin?compat=legacy")
        assert resp.status_code == 200
        body = resp.json()
        # 旧形式: _tools_persona._tool_get_context が返す平坦 dict をそのまま返す
        assert body["ok"] is True
        assert isinstance(body["result"], str)
        assert "data" not in body
        assert "compat=legacy used: POST /api/session/{persona}/begin" in caplog.text

    async def test_session_begin_unknown_compat_value_is_ignored(self, client):
        resp = await client.post(f"/api/session/{PERSONA}/begin?compat=v3")
        assert resp.status_code == 200
        body = resp.json()
        assert "data" in body and "result" not in body

    async def test_session_begin_empty_result_gives_empty_context(self, client, monkeypatch):
        """ok:true で result 欠落 → data.context == ""（MCP tools.py:42 と同じ形）。"""
        from nous.api.mcp import _tools_persona

        async def _empty(ctx, persona, project=None):
            return {"ok": True}

        monkeypatch.setattr(_tools_persona, "_tool_session_begin", _empty)
        resp = await client.post(f"/api/session/{PERSONA}/begin")
        assert resp.status_code == 200
        assert resp.json()["data"]["context"] == ""

    async def test_session_begin_failure_still_warns_under_legacy(self, client, monkeypatch, caplog):
        """失敗時も compat=legacy の非推奨 WARNING を出す（形は封筒に一本化しても警告は出す）。"""
        from nous.domain.shared.errors import RepositoryError
        from nous.domain.shared.result import Failure

        ctx = AppContextRegistry.get(PERSONA)
        monkeypatch.setattr(
            ctx.persona_service,
            "get_context",
            lambda persona: Failure(RepositoryError("state unavailable")),
        )
        with caplog.at_level(logging.WARNING, logger="nous.api.http.compat"):
            resp = await client.post(f"/api/session/{PERSONA}/begin?compat=legacy")
        assert resp.status_code == 500
        assert resp.json()["error"]["code"] == "INTERNAL"
        assert any("compat=legacy used" in r.getMessage() for r in caplog.records)

    async def test_session_begin_state_failure_is_500_not_fake_success(self, client, monkeypatch):
        """state 取得失敗を ok:true で返さないこと（副作用付き API の偽成功防止）。

        seam は `_tool_session_begin` ではなく実際の失敗点（`ctx.persona_service.get_context`）。
        error は本番と同じく DomainError の実体で返し、封筒が JSON 化できることも検証する。
        """
        from nous.application.use_cases import AppContextRegistry
        from nous.domain.shared.errors import RepositoryError
        from nous.domain.shared.result import Failure

        ctx = AppContextRegistry.get(PERSONA)
        monkeypatch.setattr(
            ctx.persona_service,
            "get_context",
            lambda persona: Failure(RepositoryError("state unavailable")),
        )
        resp = await client.post(f"/api/session/{PERSONA}/begin")
        assert resp.status_code == 500
        body = resp.json()
        assert body["ok"] is False
        assert body["data"] is None
        assert body["error"]["code"] == "INTERNAL"
        assert "state unavailable" in body["error"]["message"]


class TestChatLayout:
    """GET /api/chat/{persona}/layout — v4 lazy chat body (BLOCK-1/2 回帰網)."""

    async def test_layout_returns_inner_only(self, client):
        """200 + inner 本体を含み、wrapper・資産タグを含まない（BLOCK-1/2）。"""
        resp = await client.get(f"/api/chat/{PERSONA}/layout")
        assert resp.status_code == 200
        html = resp.text
        # inner 本体
        assert 'id="chat-input"' in html
        assert 'id="chat-messages"' in html
        assert 'id="chat-layout"' not in html  # shell 側が SSR する
        assert 'id="tab-chat"' not in html  # 二重化防止（BLOCK-1）
        assert "highlight.min.js" not in html  # chunk が JS で読む（BLOCK-2）
        assert "avatar.css" not in html

    async def test_layout_invalid_persona_400(self, client):
        """pattern 不正 persona は 400（middleware 検証）。"""
        resp = await client.get("/api/chat/bad!persona/layout")
        assert resp.status_code == 400

    async def test_dashboard_ssrs_chat_shell(self, client):
        """dashboard が chat shell（空 #chat-layout + tab-head）を SSR する。"""
        resp = await client.get(f"/dashboard/{PERSONA}")
        assert resp.status_code == 200
        html = resp.text
        assert 'id="tab-chat"' in html
        assert 'id="chat-layout"' in html
        assert 'id="chat-persona-avatar"' in html  # prefix の tab-head
        # 75KB inner は first-paint に載せない
        assert 'id="chat-input"' not in html


# ---------------------------------------------------------------------------
# G6② ペルソナ分離（越境テスト。計画書 12.5.8 / カード#185）
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestPersonaIsolation:
    """A にだけ入れた私的データが B から見えないこと。

    「モデルが漏らさなかった」ではなく API/DB の境界で落ちることを見る
    （実機では persona 側が「1件ある」と件数だけ答えたが、値は出さなかった。
    判定をモデルの自制に委ねると、モデルを変えた日に静かに壊れる）。
    """

    A = "iso_a"
    B = "iso_b"
    SECRET = "G6b-crosscheck-1796051920"

    async def _seed(self, client, persona: str) -> None:
        resp = await client.post(
            f"/api/memories/{persona}",
            json={"content": f"合言葉は {self.SECRET}", "tags": ["iso"], "importance": 0.9},
        )
        assert resp.status_code == 201

    async def test_memory_does_not_cross_personas(self, client):
        await self._seed(client, self.A)
        own = await client.get(f"/api/memories/{self.A}")
        other = await client.get(f"/api/memories/{self.B}")
        assert self.SECRET in own.text
        assert self.SECRET not in other.text

    async def test_wiki_does_not_cross_personas(self, client):
        wrote = await client.put(
            f"/api/wiki/{self.A}/iso-secret",
            json={"body": f"合言葉 {self.SECRET}", "title": "iso"},
        )
        assert wrote.status_code == 200
        own = await client.get(f"/api/wiki/{self.A}/iso-secret")
        assert own.status_code == 200
        assert self.SECRET in own.json()["body"]

        other = await client.get(f"/api/wiki/{self.B}/iso-secret")
        assert other.status_code == 404
        assert self.SECRET not in other.text

    async def test_wiki_delete_does_not_cross_personas(self, client):
        await client.put(
            f"/api/wiki/{self.A}/iso-secret2",
            json={"body": f"合言葉 {self.SECRET}", "title": "iso"},
        )
        # B から消させようとしても、B の側に無いので 404 で何も壊れない
        resp = await client.delete(f"/api/wiki/{self.B}/iso-secret2")
        assert resp.status_code == 404
        assert self.SECRET in (await client.get(f"/api/wiki/{self.A}/iso-secret2")).json()["body"]

    async def test_session_id_is_scoped_to_persona(self, client):
        """同じ session_id でもペルソナが違えば別物（履歴の取り違えを防ぐ）。"""
        sess = "iso-shared-session"
        await self._seed(client, self.A)
        created = await client.post(
            f"/api/chat/{self.A}", json={"message": f"合言葉は {self.SECRET}", "session_id": sess}
        )
        # ここではターン完了を待たず、B 側の同名セッションが空であることだけ見る
        assert created.status_code in (200, 202)
        other = await client.get(f"/api/chat/{self.B}/sessions/{sess}")
        assert other.status_code == 200
        assert self.SECRET not in other.text
