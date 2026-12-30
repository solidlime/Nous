from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from nous.application.chat import SessionManager
from nous.application.chat.events import _sse_encode as _sse
from nous.application.chat.session_store import TreeSessionWindow
from nous.domain.config.chat_config import ChatConfig

# ─────────────────────────────────────────────────────────────
# TreeSessionWindow tests (migrated from SessionWindow)
# ─────────────────────────────────────────────────────────────


class TestTreeSessionWindow:
    def test_initial_empty(self):
        win = TreeSessionWindow(max_messages=6)
        assert len(win) == 0

    def test_add_and_retrieve(self):
        win = TreeSessionWindow(max_messages=4)
        win.add("user", "hello")
        win.add("assistant", "hi there")
        assert len(win) == 2

    def test_max_messages_eviction(self):
        win = TreeSessionWindow(max_messages=4)
        for i in range(6):
            win.add("user" if i % 2 == 0 else "assistant", f"msg{i}")
        assert len(win) == 4

    def test_get_labeled_messages_returns_llm_messages(self):
        win = TreeSessionWindow(max_messages=6)
        ts = datetime(2025, 1, 1, 12, 0, 0)
        win.add("user", "test message", ts)
        now = datetime(2025, 1, 1, 13, 0, 0)
        msgs = win.get_labeled_messages(now)
        assert len(msgs) == 1
        assert msgs[0].role == "user"
        assert msgs[0].content == "test message"
        assert msgs[0].time_label == "1h ago"

    def test_labeled_messages_recent(self):
        win = TreeSessionWindow(max_messages=6)
        now = datetime(2025, 3, 1, 10, 0, 0)
        win.add("user", "just now message", now)
        msgs = win.get_labeled_messages(now)
        assert msgs[0].time_label == "just now"

    def test_add_persists_immediately(self):
        """add() 直後に DB から読み取れる（ブラウザ切断セーフ・batch_size ゲート撤去）。"""
        import json
        import sqlite3

        db = sqlite3.connect(":memory:")
        db.execute("""
            CREATE TABLE IF NOT EXISTS chat_sessions (
                persona TEXT NOT NULL, session_id TEXT NOT NULL,
                messages TEXT NOT NULL DEFAULT '[]', timestamps TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL, PRIMARY KEY (persona, session_id))
        """)
        db.commit()

        win = TreeSessionWindow(max_messages=20, batch_size=10)  # batch_size=10 > 1 message
        win.attach_db(db, "test_persona", "test_session")
        win.add("user", "hello")  # 1 メッセージでも即 persist される

        row = db.execute(
            "SELECT messages FROM chat_sessions WHERE persona=? AND session_id=?",
            ("test_persona", "test_session"),
        ).fetchone()
        assert row is not None, "add() 直後に DB から読み取れること（flush 不要）"
        data = json.loads(row[0])
        assert data["nodes"][0]["role"] == "user"
        assert data["nodes"][0]["content"] == "hello"

        # flush() は冪等な上書きとして機能し続ける
        win.flush()
        row_after = db.execute(
            "SELECT messages FROM chat_sessions WHERE persona=? AND session_id=?",
            ("test_persona", "test_session"),
        ).fetchone()
        assert row_after is not None
        assert len(json.loads(row_after[0])["nodes"]) == 1


# ─────────────────────────────────────────────────────────────
# TreeSessionWindow 新機能 tests
# ─────────────────────────────────────────────────────────────


class TestTreeSessionWindowNew:
    """TreeSessionWindow の新機能テスト"""

    def test_add_returns_msg_id(self):
        """add() は UUID 文字列を返す"""
        win = TreeSessionWindow()
        msg_id = win.add("user", "hello")
        assert isinstance(msg_id, str)
        assert len(msg_id) > 30  # UUID

    def test_get_active_path_returns_correct_order(self):
        """get_active_path() は追加順のパスを返す"""
        win = TreeSessionWindow()
        win.add("user", "hello")
        win.add("assistant", "hi")
        path = win.get_active_path()
        assert len(path) == 2
        assert path[0]["role"] == "user"
        assert path[1]["role"] == "assistant"

    def test_edit_message_updates_content(self):
        """edit_message() は content を更新する"""
        win = TreeSessionWindow()
        msg_id = win.add("user", "hello")
        updated = win.edit_message(msg_id, "hello world")
        assert updated is not None
        assert updated["content"] == "hello world"

    def test_edit_message_returns_none_for_unknown_id(self):
        """存在しないIDでは None を返す"""
        win = TreeSessionWindow()
        result = win.edit_message("nonexistent", "test")
        assert result is None

    def test_rollback_to_changes_active_leaf_only(self):
        """rollback_to() は active_leaf_id のみ変更し、ノードは保持する"""
        win = TreeSessionWindow()
        uid = win.add("user", "hello")
        win.add("assistant", "hi")
        result = win.rollback_to(uid)
        assert result is not None
        assert result["new_active_leaf_id"] == uid
        assert len(win.get_active_path()) == 1
        # assistant ノードはまだ存在する
        assert win.get_message_by_id(result["old_active_leaf_id"]) is not None

    def test_get_labeled_messages_uses_active_path(self):
        """get_labeled_messages() は active_path を使う"""
        win = TreeSessionWindow()
        ts = datetime(2025, 1, 1, 12, 0, 0)
        win.add("user", "hello", ts)
        now = datetime(2025, 1, 1, 13, 0, 0)
        msgs = win.get_labeled_messages(now)
        assert len(msgs) == 1
        assert msgs[0].role == "user"
        assert msgs[0].content == "hello"

    def test_flush_persists_tree_format(self):
        """flush() で新JSON形式（root_id, active_leaf_id, nodes）が保存される"""
        import json
        import sqlite3

        db = sqlite3.connect(":memory:")
        db.execute("""
            CREATE TABLE IF NOT EXISTS chat_sessions (
                persona TEXT NOT NULL, session_id TEXT NOT NULL,
                messages TEXT NOT NULL DEFAULT '[]',
                timestamps TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (persona, session_id))
        """)
        db.commit()
        win = TreeSessionWindow(max_messages=20, batch_size=100)
        win.attach_db(db, "test", "s1")
        win.add("user", "hello")
        win.flush()
        row = db.execute(
            "SELECT messages FROM chat_sessions WHERE persona=? AND session_id=?",
            ("test", "s1"),
        ).fetchone()
        assert row is not None
        data = json.loads(row[0])
        assert "root_id" in data
        assert "active_leaf_id" in data
        assert "nodes" in data

    def test_from_db_migrates_old_flat_format(self):
        """旧フラット配列形式を from_db() が自動マイグレーションする"""
        import json
        import sqlite3

        db = sqlite3.connect(":memory:")
        db.execute("""
            CREATE TABLE IF NOT EXISTS chat_sessions (
                persona TEXT NOT NULL, session_id TEXT NOT NULL,
                messages TEXT NOT NULL DEFAULT '[]',
                timestamps TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (persona, session_id))
        """)
        db.commit()
        # 旧形式データ
        old_messages = json.dumps([{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}])
        old_timestamps = json.dumps(["2025-01-01T12:00:00", "2025-01-01T12:01:00"])
        db.execute(
            "INSERT INTO chat_sessions VALUES (?, ?, ?, ?, ?)",
            ("test", "s1", old_messages, old_timestamps, "2025-01-01T12:00:00"),
        )
        db.commit()

        win = TreeSessionWindow.from_db(db, "test", "s1")
        assert win is not None
        path = win.get_active_path()
        assert len(path) == 2
        # 全ノードが UUID を持つ
        for node in path:
            assert "id" in node
            assert len(node["id"]) > 30
        # parent_id がチェーンされている
        assert path[0]["parent_id"] is None
        assert path[1]["parent_id"] == path[0]["id"]

    def test_max_messages_eviction(self):
        """max_messages 超過時に古いノードが evict される"""
        win = TreeSessionWindow(max_messages=4)
        for i in range(6):
            win.add("user" if i % 2 == 0 else "assistant", f"msg{i}")
        assert win.get_message_count() <= 4

    # ── Bug #3: segments 編集対応 ─────────────────────────────

    def test_edit_message_updates_segments_text(self):
        """edit_message() は text セグメントの content も更新する"""
        win = TreeSessionWindow()
        segments = [
            {"type": "tool_call", "name": "search", "input": {"q": "test"}},
            {"type": "text", "content": "old result"},
        ]
        msg_id = win.add("assistant", "old result", segments=segments)
        updated = win.edit_message(msg_id, "new result")
        assert updated is not None
        assert updated["content"] == "new result"
        # segments 内の text も更新されている
        segs = updated.get("segments", [])
        text_segs = [s for s in segs if s.get("type") == "text"]
        assert len(text_segs) == 1
        assert text_segs[0]["content"] == "new result"
        # tool_call セグメントは更新されていない
        tool_segs = [s for s in segs if s.get("type") == "tool_call"]
        assert tool_segs[0]["input"]["q"] == "test"

    def test_edit_message_no_segments_still_works(self):
        """segments なし edit_message() は従来通り動作する"""
        win = TreeSessionWindow()
        msg_id = win.add("user", "hello")
        updated = win.edit_message(msg_id, "world")
        assert updated is not None
        assert updated["content"] == "world"
        assert "segments" not in updated

    def test_edit_message_segments_no_text_type(self):
        """text タイプがない segments では content のみ更新される"""
        win = TreeSessionWindow()
        segments = [{"type": "tool_call", "name": "search", "input": {}}]
        msg_id = win.add("assistant", "result", segments=segments)
        updated = win.edit_message(msg_id, "new result")
        assert updated is not None
        assert updated["content"] == "new result"
        segs = updated.get("segments", [])
        text_segs = [s for s in segs if s.get("type") == "text"]
        assert len(text_segs) == 0  # text がないので変わらない

    # ── Bug #4: 楽観的ロック ──────────────────────────────────

    def test_version_starts_at_zero(self):
        win = TreeSessionWindow()
        assert win.get_version() == 0

    def test_version_increments_on_edit(self):
        win = TreeSessionWindow()
        msg_id = win.add("user", "hello")
        v1 = win.get_version()
        win.edit_message(msg_id, "world")
        assert win.get_version() == v1 + 1

    def test_version_increments_on_delete(self):
        win = TreeSessionWindow()
        aid = win.add("assistant", "msg")
        v1 = win.get_version()
        win.delete_message(aid)
        assert win.get_version() == v1 + 1

    def test_version_increments_on_rollback(self):
        win = TreeSessionWindow()
        uid = win.add("user", "hello")
        win.add("assistant", "hi")
        v1 = win.get_version()
        win.rollback_to(uid)
        assert win.get_version() == v1 + 1

    def test_version_persisted_and_restored(self):
        """version は永続化され、from_db() で復元される"""
        import sqlite3

        db = sqlite3.connect(":memory:")
        db.execute("""
            CREATE TABLE IF NOT EXISTS chat_sessions (
                persona TEXT NOT NULL, session_id TEXT NOT NULL,
                messages TEXT NOT NULL DEFAULT '[]',
                timestamps TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (persona, session_id))
        """)
        db.commit()

        win = TreeSessionWindow()
        win.attach_db(db, "test", "s1")
        win.add("user", "hello")
        win.edit_message(list(win._nodes.keys())[0], "world")  # version → 1
        win.delete_message(list(win._nodes.keys())[0])  # version → 2 (全部消える)
        win.add("user", "again")
        v_saved = win.get_version()
        win.flush()

        loaded = TreeSessionWindow.from_db(db, "test", "s1")
        assert loaded is not None
        assert loaded.get_version() == v_saved

    def test_old_data_without_version_gets_zero(self):
        """version がない旧データは from_db() で version=0 になる"""
        import json
        import sqlite3

        db = sqlite3.connect(":memory:")
        db.execute("""
            CREATE TABLE IF NOT EXISTS chat_sessions (
                persona TEXT NOT NULL, session_id TEXT NOT NULL,
                messages TEXT NOT NULL DEFAULT '[]',
                timestamps TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (persona, session_id))
        """)
        db.commit()

        # version なしの新形式データ
        data = {
            "root_id": None,
            "active_leaf_id": None,
            "nodes": [],
        }
        db.execute(
            "INSERT INTO chat_sessions VALUES (?, ?, ?, ?, ?)",
            ("test", "s1", json.dumps(data), "[]", "2025-01-01T12:00:00"),
        )
        db.commit()

        loaded = TreeSessionWindow.from_db(db, "test", "s1")
        assert loaded is not None
        assert loaded.get_version() == 0


# ─────────────────────────────────────────────────────────────
# SessionManager tests
# ─────────────────────────────────────────────────────────────


class TestSessionManager:
    def test_creates_new_session(self):
        mgr = SessionManager(max_sessions=10)
        win = mgr.get_or_create("persona1", "session1", max_messages=6)
        assert isinstance(win, TreeSessionWindow)

    def test_returns_same_session(self):
        mgr = SessionManager(max_sessions=10)
        win1 = mgr.get_or_create("persona1", "session1")
        win2 = mgr.get_or_create("persona1", "session1")
        assert win1 is win2

    def test_different_persona_different_session(self):
        mgr = SessionManager(max_sessions=10)
        win1 = mgr.get_or_create("persona1", "session1")
        win2 = mgr.get_or_create("persona2", "session1")
        assert win1 is not win2

    def test_lru_eviction(self):
        mgr = SessionManager(max_sessions=2)
        mgr.get_or_create("p1", "s1")
        mgr.get_or_create("p2", "s2")
        mgr.get_or_create("p3", "s3")  # p1/s1 should be evicted
        assert ("p1", "s1") not in mgr._sessions
        assert ("p2", "s2") in mgr._sessions
        assert ("p3", "s3") in mgr._sessions

    def test_clear_removes_session(self):
        mgr = SessionManager(max_sessions=10)
        mgr.get_or_create("p1", "s1")
        mgr.clear("p1", "s1")
        assert ("p1", "s1") not in mgr._sessions

    def test_clear_nonexistent_is_noop(self):
        mgr = SessionManager(max_sessions=10)
        mgr.clear("nonexistent", "session")  # should not raise


# ─────────────────────────────────────────────────────────────
# ChatConfig tests
# ─────────────────────────────────────────────────────────────


class TestChatConfig:
    def test_defaults(self):
        cfg = ChatConfig(persona="test")
        assert cfg.provider == "anthropic"
        assert cfg.model == ""
        assert cfg.temperature == 0.7
        assert cfg.max_tokens == 8192

    def test_sampling_internally_fixed(self):
        # 2026-11-22: temperature / max_tokens は内部既定固定（保存値・入力は落ちる）
        cfg = ChatConfig(persona="test", temperature=5.0, max_tokens=99999)
        assert cfg.temperature == 0.7
        assert cfg.max_tokens == 8192

    def test_tool_calls_clamped(self):
        cfg = ChatConfig(persona="test", max_tool_calls=500)
        assert cfg.max_tool_calls == 100

    def test_get_effective_model_default(self):
        cfg = ChatConfig(persona="test", provider="anthropic", model="")
        assert cfg.get_effective_model() == "claude-opus-4-5"

    def test_get_effective_model_custom(self):
        cfg = ChatConfig(persona="test", provider="anthropic", model="claude-3-haiku-20240307")
        assert cfg.get_effective_model() == "claude-3-haiku-20240307"

    def test_get_effective_base_url_openrouter(self):
        cfg = ChatConfig(persona="test", provider="openrouter", base_url="")
        assert cfg.get_effective_base_url() == "https://openrouter.ai/api/v1"

    def test_get_effective_api_key_stored(self):
        cfg = ChatConfig(persona="test", api_key="sk-abc123")
        assert cfg.get_effective_api_key() == "sk-abc123"

    def test_get_effective_api_key_from_env(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "env-key-123")
        cfg = ChatConfig(persona="test", provider="anthropic", api_key=None)
        assert cfg.get_effective_api_key() == "env-key-123"

    def test_is_configured_with_key(self):
        cfg = ChatConfig(persona="test", api_key="sk-test")
        assert cfg.is_configured() is True

    def test_is_not_configured_without_key(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        cfg = ChatConfig(persona="test", api_key="")
        assert cfg.is_configured() is False

    def test_to_safe_dict_masks_key(self):
        cfg = ChatConfig(persona="test", api_key="sk-secret-key-12345")
        d = cfg.to_safe_dict()
        assert "secret" not in d["api_key"]
        assert d["api_key"].endswith("****")
        assert d["is_configured"] is True

    def test_to_safe_dict_empty_key(self):
        cfg = ChatConfig(persona="test", api_key="")
        d = cfg.to_safe_dict()
        assert d["api_key"] == ""
        assert d["is_configured"] is False

    def test_to_safe_dict_masks_all_subconfig_api_keys(self):
        cfg = ChatConfig(
            persona="test",
            api_key="sk-main-secret-1234",
            brain_llm_api_key="sk-brain-secret-5678",
            item_llm_api_key="sk-item-secret-9012",
            image_caption_api_key="sk-caption-secret-3456",
        )
        d = cfg.to_safe_dict()
        for key in ("api_key", "brain_llm_api_key", "item_llm_api_key", "image_caption_api_key"):
            assert "secret" not in d[key], f"{key} leaked secret in to_safe_dict()"
            assert d[key].endswith("****"), f"{key} was not masked"

    @pytest.mark.asyncio
    async def test_do_save_chat_config_ignores_masked_subconfig_api_keys(self, tmp_path, monkeypatch):
        from types import SimpleNamespace

        from nous.api.http.routers.persona import persona_settings as chat_management
        from nous.domain.config.chat_config import ChatConfigFileRepository

        monkeypatch.setattr(chat_management, "get_settings", lambda: SimpleNamespace(data_root=str(tmp_path)))
        repo = ChatConfigFileRepository(str(tmp_path))
        repo.save(
            ChatConfig(
                persona="test",
                api_key="sk-main-real-key",
                brain_llm_api_key="sk-brain-real-key",
                item_llm_api_key="sk-item-real-key",
                image_caption_api_key="sk-caption-real-key",
            )
        )
        # UI が to_safe_dict() のマスク値 ("sk-b****") をそのまま送り返しても実キーを上書きしない
        saved = await chat_management._do_save_chat_config(
            "test",
            None,
            {
                "api_key": "sk-m****",
                "brain_llm_api_key": "sk-b****",
                "item_llm_api_key": "sk-i****",
                "image_caption_api_key": "sk-c****",
            },
        )
        reloaded = repo.get("test")
        assert reloaded.api_key == "sk-main-real-key"
        assert reloaded.brain_llm_api_key == "sk-brain-real-key"
        assert reloaded.item_llm_api_key == "sk-item-real-key"
        assert reloaded.image_caption_api_key == "sk-caption-real-key"
        assert saved["brain_llm_api_key"] == "sk-b****"

        # フィールド未指定（dedicated OFF 等）でも既存値は保持される
        await chat_management._do_save_chat_config("test", None, {"model": "gpt-4o"})
        reloaded2 = repo.get("test")
        assert reloaded2.brain_llm_api_key == "sk-brain-real-key"

        # 空文字 "" を明示送信した場合はクリアされ、api_key は env 既定へフォールバックする
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env-fallback-key")
        cleared = await chat_management._do_save_chat_config(
            "test",
            None,
            {
                "api_key": "",
                "brain_llm_api_key": "",
                "item_llm_api_key": "",
                "image_caption_api_key": "",
            },
        )
        reloaded3 = repo.get("test")
        assert reloaded3.api_key is None
        assert reloaded3.get_effective_api_key() == "sk-env-fallback-key"
        assert reloaded3.brain_llm_api_key == ""
        assert reloaded3.item_llm_api_key == ""
        assert reloaded3.image_caption_api_key == ""
        assert cleared["brain_llm_api_key"] == ""

    @pytest.mark.asyncio
    async def test_mcp_servers_headers_masked_and_preserved_on_save(self, tmp_path, monkeypatch):
        from types import SimpleNamespace

        from nous.api.http.routers.persona import persona_settings as chat_management
        from nous.domain.config.chat_config import ChatConfigFileRepository

        monkeypatch.setattr(chat_management, "get_settings", lambda: SimpleNamespace(data_root=str(tmp_path)))
        repo = ChatConfigFileRepository(str(tmp_path))
        repo.save(
            ChatConfig(
                persona="test",
                mcp_servers=[
                    {
                        "name": "hub",
                        "url": "http://hub/mcp",
                        "headers": {
                            "Authorization": "Bearer secret-hub-token-999",
                            "X-Custom": "public-value",
                        },
                    }
                ],
            )
        )
        safe = await chat_management._do_get_chat_config("test", None)
        hdrs = safe["mcp_servers"][0]["headers"]
        assert "secret-hub-token" not in hdrs["Authorization"]
        assert hdrs["Authorization"].endswith("****")
        assert hdrs["X-Custom"] == "public-value"

        # UI がマスク済みの mcp_servers をそのまま送り返しても実トークンは維持される（ヘッダ名の大文字小文字が変わっても復元）
        mutated = [
            {
                "name": "hub",
                "url": "http://hub/mcp",
                "headers": {"authorization": hdrs["Authorization"], "X-Custom": "public-value"},
            }
        ]
        await chat_management._do_save_chat_config("test", None, {"mcp_servers": mutated})
        reloaded = repo.get("test")
        assert reloaded.mcp_servers[0]["headers"]["authorization"] == "Bearer secret-hub-token-999"

        # サーバ名を改名して保存しても url 一致でトークンが復元される
        renamed = [
            {
                "name": "myhub",
                "url": "http://hub/mcp",
                "headers": {"Authorization": hdrs["Authorization"], "X-Custom": "public-value"},
            }
        ]
        await chat_management._do_save_chat_config("test", None, {"mcp_servers": renamed})
        reloaded2 = repo.get("test")
        assert reloaded2.mcp_servers[0]["name"] == "myhub"
        assert reloaded2.mcp_servers[0]["headers"]["Authorization"] == "Bearer secret-hub-token-999"

    @pytest.fixture
    def mcp_repo(self, tmp_path, monkeypatch):
        """実トークン入りの mcp_servers を持つ persona を作り、保存先を tmp に向ける。"""
        from types import SimpleNamespace

        from nous.api.http.routers.persona import persona_settings as chat_management
        from nous.domain.config.chat_config import ChatConfigFileRepository

        monkeypatch.setattr(chat_management, "get_settings", lambda: SimpleNamespace(data_root=str(tmp_path)))
        repo = ChatConfigFileRepository(str(tmp_path))
        repo.save(
            ChatConfig(
                persona="test",
                mcp_servers=[
                    {
                        "name": "hub",
                        "url": "http://hub/mcp",
                        "headers": {"Authorization": "Bearer secret-hub-token-999", "X-Custom": "public-value"},
                    }
                ],
            )
        )
        return repo, chat_management

    @pytest.mark.asyncio
    async def test_mcp_servers_rejects_masked_header_without_source(self, mcp_repo):
        """復元元（同名・同 url）が無いサーバーにマスク値を書いたら保存させない。"""
        repo, chat_management = mcp_repo
        with pytest.raises(chat_management.MaskedHeaderError):
            await chat_management._do_save_chat_config(
                "test",
                None,
                {
                    "mcp_servers": [
                        {"name": "other", "url": "http://other/mcp", "headers": {"Authorization": "Bear****"}}
                    ]
                },
            )
        # 失敗時は既存設定がそのまま（マスク文字列で潰れていない）
        assert repo.get("test").mcp_servers[0]["headers"]["Authorization"] == "Bearer secret-hub-token-999"

    @pytest.mark.asyncio
    async def test_mcp_servers_treats_removed_secret_keys_as_keep(self, mcp_repo):
        """秘匿ヘッダーを落とした payload は削除ではなく保持（鍵は失われない）。"""
        from nous.domain.config.chat_config import ChatConfig

        repo, chat_management = mcp_repo
        repo.save(
            ChatConfig(
                persona="test",
                mcp_servers=[
                    {
                        "name": "hub",
                        "url": "http://hub/mcp",
                        "headers": {"Authorization": "Bearer secret-hub-token-999", "X-Api-Key": "hub-api-key-777"},
                    }
                ],
            )
        )
        await chat_management._do_save_chat_config(
            "test",
            None,
            {"mcp_servers": [{"name": "hub", "url": "http://hub/mcp", "headers": {"X-Custom": "public"}}]},
        )
        saved = repo.get("test").mcp_servers[0]["headers"]
        assert saved["Authorization"] == "Bearer secret-hub-token-999"
        assert saved["X-Api-Key"] == "hub-api-key-777"
        assert saved["X-Custom"] == "public"

    @pytest.mark.asyncio
    async def test_mcp_servers_takes_non_mask_shaped_star_value_as_real(self, mcp_repo):
        """マスク形でない Bear*** は実値として扱う（星の数が足りない実鍵を弾かない）。"""
        repo, chat_management = mcp_repo
        await chat_management._do_save_chat_config(
            "test",
            None,
            {"mcp_servers": [{"name": "hub", "url": "http://hub/mcp", "headers": {"Authorization": "Bear***"}}]},
        )
        assert repo.get("test").mcp_servers[0]["headers"]["Authorization"] == "Bear***"

    @pytest.mark.asyncio
    async def test_mcp_servers_allows_server_removal_and_public_header_edits(self, mcp_repo):
        """過剰拒否しない: サーバー丸ごとの削除と、秘匿でないヘッダーの編集は通る。"""
        repo, chat_management = mcp_repo
        await chat_management._do_save_chat_config(
            "test",
            None,
            {
                "mcp_servers": [
                    {
                        "name": "hub",
                        "url": "http://hub/mcp",
                        "headers": {"authorization": "Bear****", "X-Custom": "changed"},
                    }
                ]
            },
        )
        saved = repo.get("test").mcp_servers[0]["headers"]
        assert saved["authorization"] == "Bearer secret-hub-token-999"
        assert saved["X-Custom"] == "changed"

        await chat_management._do_save_chat_config("test", None, {"mcp_servers": []})
        assert repo.get("test").mcp_servers == []

    @pytest.mark.asyncio
    async def test_mcp_servers_keeps_headers_when_omitted(self, mcp_repo):
        """headers を丸ごと省略した保存は全ヘッダーを保持する。"""
        repo, chat_management = mcp_repo
        await chat_management._do_save_chat_config(
            "test", None, {"mcp_servers": [{"name": "hub", "url": "http://hub/mcp"}]}
        )
        # 秘匿ヘッダーだけが保持される（非秘匿は payload に無いので消える）
        assert repo.get("test").mcp_servers[0]["headers"]["Authorization"] == "Bearer secret-hub-token-999"

    @pytest.mark.asyncio
    async def test_mcp_servers_rejects_empty_secret_header_value(self, mcp_repo):
        """空文字での秘匿ヘッダー上書きは鍵が消えるので拒否する。"""
        _, chat_management = mcp_repo
        with pytest.raises(chat_management.MaskedHeaderError, match="(?i)authorization"):
            await chat_management._do_save_chat_config(
                "test",
                None,
                {"mcp_servers": [{"name": "hub", "url": "http://hub/mcp", "headers": {"Authorization": ""}}]},
            )

    @pytest.mark.asyncio
    async def test_mcp_servers_keeps_non_secret_masked_looking_value(self, mcp_repo):
        """非秘匿ヘッダーの * 付きの値は据え置き扱いにせず、秘匿は完全一致でのみ復元する。"""
        repo, chat_management = mcp_repo
        await chat_management._do_save_chat_config(
            "test",
            None,
            {
                "mcp_servers": [
                    {
                        "name": "hub",
                        "url": "http://hub/mcp",
                        "headers": {"Authorization": "Bear****", "X-Custom": "public****"},
                    }
                ]
            },
        )
        saved = repo.get("test").mcp_servers[0]["headers"]
        assert saved["Authorization"] == "Bearer secret-hub-token-999"
        assert saved["X-Custom"] == "public****"

    @pytest.mark.asyncio
    async def test_mcp_servers_rejects_ambiguous_url_match(self, mcp_repo):
        """同一 url に 2 台あるとき、改名した側の鍵を他方の鍵へ化けさせない。"""
        from nous.domain.config.chat_config import ChatConfig

        repo, chat_management = mcp_repo
        repo.save(
            ChatConfig(
                persona="test",
                mcp_servers=[
                    {
                        "name": "hub",
                        "url": "http://hub/mcp",
                        "headers": {"Authorization": "Bearer secret-hub-token-999"},
                    },
                    {
                        "name": "hub2",
                        "url": "http://hub/mcp",
                        "headers": {"Authorization": "Bearer secret-hub2-token-888"},
                    },
                ],
            )
        )
        safe = await chat_management._do_get_chat_config("test", None)
        masked = safe["mcp_servers"][1]["headers"]["Authorization"]
        with pytest.raises(chat_management.MaskedHeaderError):
            await chat_management._do_save_chat_config(
                "test",
                None,
                {
                    "mcp_servers": [
                        {
                            "name": "hub",
                            "url": "http://hub/mcp",
                            "headers": {"Authorization": "Bearer secret-hub-token-999"},
                        },
                        {"name": "hub3", "url": "http://hub/mcp", "headers": {"Authorization": masked}},
                    ]
                },
            )

    @pytest.mark.asyncio
    async def test_mcp_servers_rejects_url_change_with_masked_secret(self, mcp_repo):
        """同名のまま url を変えた保存で旧鍵を引き継がない。"""
        _, chat_management = mcp_repo
        safe = await chat_management._do_get_chat_config("test", None)
        masked = safe["mcp_servers"][0]["headers"]["Authorization"]
        with pytest.raises(chat_management.MaskedHeaderError):
            await chat_management._do_save_chat_config(
                "test",
                None,
                {"mcp_servers": [{"name": "hub", "url": "http://hub2/mcp", "headers": {"Authorization": masked}}]},
            )

    @pytest.mark.asyncio
    async def test_mcp_servers_keeps_secret_when_header_key_omitted(self, mcp_repo):
        """秘匿ヘッダーのキーを省略した保存は保持（既存の実値がそのまま残る）。"""
        repo, chat_management = mcp_repo
        await chat_management._do_save_chat_config(
            "test",
            None,
            {"mcp_servers": [{"name": "hub", "url": "http://hub/mcp", "headers": {"X-Custom": "changed"}}]},
        )
        saved = repo.get("test").mcp_servers[0]["headers"]
        assert saved["Authorization"] == "Bearer secret-hub-token-999"
        assert saved["X-Custom"] == "changed"

    @pytest.mark.asyncio
    async def test_mcp_servers_treats_null_secret_value_as_keep(self, mcp_repo):
        """値が null なら保持。UI が未編集のヘッダーを null で送っても鍵は消えない。"""
        repo, chat_management = mcp_repo
        await chat_management._do_save_chat_config(
            "test",
            None,
            {"mcp_servers": [{"name": "hub", "url": "http://hub/mcp", "headers": {"Authorization": None}}]},
        )
        assert repo.get("test").mcp_servers[0]["headers"]["Authorization"] == "Bearer secret-hub-token-999"

    @pytest.mark.asyncio
    async def test_mcp_servers_rejects_stale_mask_and_hints_at_set(self, mcp_repo):
        """交換後に古い GET のマスクを送ると古い鍵で上書きされうる。 $set を促して拒否する。"""
        _, chat_management = mcp_repo
        with pytest.raises(chat_management.MaskedHeaderError, match=r"\$set"):
            await chat_management._do_save_chat_config(
                "test",
                None,
                {"mcp_servers": [{"name": "hub", "url": "http://hub/mcp", "headers": {"Authorization": "Xeno****"}}]},
            )

    @pytest.mark.asyncio
    async def test_mcp_servers_accepts_explicit_set_of_mask_shaped_value(self, mcp_repo):
        """$set はマスク形でも実値として採用する（実鍵が **** で終わる場合の逃げ道）。"""
        repo, chat_management = mcp_repo
        await chat_management._do_save_chat_config(
            "test",
            None,
            {
                "mcp_servers": [
                    {"name": "hub", "url": "http://hub/mcp", "headers": {"Authorization": {"$set": "abc****"}}}
                ]
            },
        )
        assert repo.get("test").mcp_servers[0]["headers"]["Authorization"] == "abc****"

    @pytest.mark.asyncio
    async def test_mcp_servers_rejects_set_of_current_mask(self, mcp_repo):
        """$set に現在のマスクそのものを送ると、旧い GET の値で実鍵を潰す。"""
        repo, chat_management = mcp_repo
        with pytest.raises(chat_management.MaskedHeaderError, match="マスクそのもの"):
            await chat_management._do_save_chat_config(
                "test",
                None,
                {
                    "mcp_servers": [
                        {"name": "hub", "url": "http://hub/mcp", "headers": {"Authorization": {"$set": "Bear****"}}}
                    ]
                },
            )
        assert repo.get("test").mcp_servers[0]["headers"]["Authorization"] == "Bearer secret-hub-token-999"

    @pytest.mark.asyncio
    async def test_mcp_servers_rejects_case_duplicate_secret_headers(self, mcp_repo):
        """大文字小文字だけ違う秘匿ヘッダーが併存すると片方が消えるので拒否する。"""
        _, chat_management = mcp_repo
        with pytest.raises(chat_management.MaskedHeaderError, match="重複"):
            await chat_management._do_save_chat_config(
                "test",
                None,
                {
                    "mcp_servers": [
                        {
                            "name": "hub",
                            "url": "http://hub/mcp",
                            "headers": {"Authorization": "Bearer new-token", "authorization": "Bearer other-token"},
                        }
                    ]
                },
            )

    @pytest.mark.asyncio
    async def test_mcp_servers_duplicate_servers_require_explicit_values(self, mcp_repo):
        """同名・同 url の既存 2 件では保持の相手が決められないので拒否し、全実値の保存は通す。"""
        from nous.domain.config.chat_config import ChatConfig

        repo, chat_management = mcp_repo
        repo.save(
            ChatConfig(
                persona="test",
                mcp_servers=[
                    {"name": "dup", "url": "http://dup/mcp", "headers": {"Authorization": "Bearer dup1-token"}},
                    {"name": "dup", "url": "http://dup/mcp", "headers": {"Authorization": "Bearer dup2-token"}},
                ],
            )
        )
        with pytest.raises(chat_management.MaskedHeaderError, match="複数"):
            await chat_management._do_save_chat_config(
                "test",
                None,
                {
                    "mcp_servers": [
                        {"name": "dup", "url": "http://dup/mcp", "headers": {"Authorization": "Bearer dup1-token"}},
                        {"name": "dup", "url": "http://dup/mcp", "headers": {"Authorization": None}},
                    ]
                },
            )
        # 全実値（交換）なら復元元が要らないので通る（過剰拒否しない）
        await chat_management._do_save_chat_config(
            "test",
            None,
            {
                "mcp_servers": [
                    {"name": "dup", "url": "http://dup/mcp", "headers": {"Authorization": "Bearer dup1-token"}},
                    {"name": "dup", "url": "http://dup/mcp", "headers": {"Authorization": "Bearer new-token"}},
                ]
            },
        )
        saved = repo.get("test").mcp_servers
        assert saved[0]["headers"]["Authorization"] == "Bearer dup1-token"
        assert saved[1]["headers"]["Authorization"] == "Bearer new-token"

    @pytest.mark.asyncio
    async def test_save_chat_config_returns_400_for_lost_secret_header(self, mcp_repo):
        """HTTP 層が理由付きの 400 を返す（「Invalid config」に潰れない）。"""
        import json
        from unittest.mock import AsyncMock, MagicMock, patch

        _, chat_management = mcp_repo
        request = MagicMock()
        request.json = AsyncMock(
            return_value={"mcp_servers": [{"name": "hub", "url": "http://hub/mcp", "headers": {"Authorization": ""}}]}
        )
        with patch.object(chat_management, "_resolve_request", return_value=("test", MagicMock())):
            resp = await chat_management.save_chat_config(request)
        assert resp.status_code == 400
        message = json.loads(resp.body)["error"]["message"]
        assert "authorization" in message.lower()


# ─────────────────────────────────────────────────────────────
# _sse helper tests
# ─────────────────────────────────────────────────────────────


class TestSseHelper:
    def test_format(self):
        result = _sse("text_delta", {"content": "hello"})
        assert result.startswith("data: ")
        assert result.endswith("\n\n")

    def test_json_content(self):
        import json

        result = _sse("done", {"message": "completed"})
        payload = json.loads(result[6:].strip())
        assert payload["type"] == "done"
        assert payload["message"] == "completed"

    def test_unicode_preserved(self):
        result = _sse("text_delta", {"content": "日本語テスト"})
        assert "日本語テスト" in result


# ─────────────────────────────────────────────────────────────
# ChatService basic tests (with mocked LLM provider)
# ─────────────────────────────────────────────────────────────


# ─────────────────────────────────────────────────────────────


# ─────────────────────────────────────────────────────────────
# Chat tab control tests
# ─────────────────────────────────────────────────────────────


# ─────────────────────────────────────────────────────────────
# ChatService.chat_turn (E3 server-side turn hub)
# ─────────────────────────────────────────────────────────────


class TestChatTurn:
    @pytest.fixture(autouse=True)
    def _fresh_hub(self, monkeypatch):
        """TurnHub シングルトンをテスト毎に交換（状態リーク防止）。"""
        import nous.application.chat.service as svc
        from nous.application.chat.turn_hub import TurnHub

        hub = TurnHub()
        monkeypatch.setattr(svc, "_turn_hub", hub)
        self._hub = hub
        yield

    def _make_ctx(self):
        ctx = MagicMock()
        ctx.persona = "test_persona"
        return ctx

    @pytest.mark.asyncio
    async def test_returns_turn_id_and_publishes_events(self):
        import asyncio

        from nous.application.chat.service import ChatService, get_turn_hub
        from nous.domain.config.chat_config import ChatConfig

        hub = get_turn_hub()
        q = hub.subscribe("test_persona")
        try:
            service = ChatService()

            def fake_turn_events(self, ctx, config, session_id, user_message, **kwargs):
                # `chat`（旧パイプライン）ではなくここを差し替える。この経路は
                # `chat_turn` → `turn_events` で、旧経路を消しても残る関所。
                async def gen():
                    yield 'data: {"type": "text_delta", "content": "hi"}\n\n'
                    yield 'data: {"type": "done", "message": ""}\n\n'

                return gen()

            ctx = self._make_ctx()
            cfg = ChatConfig(persona="test_persona")
            with patch.object(ChatService, "turn_events", fake_turn_events):
                turn_id = await service.chat_turn(ctx, cfg, "hello", "main")
                assert isinstance(turn_id, str) and turn_id
                for _ in range(50):
                    await asyncio.sleep(0)
                    if len(hub.snapshot_after("test_persona", 0)) >= 3:
                        break
            events = [sse for _, sse in hub.snapshot_after("test_persona", 0)]
            assert '"turn_started"' in events[0]
            assert '"text_delta"' in events[1]
            assert '"done"' in events[2]
            # タスク完遂で end_turn → 再 begin 可能
            assert hub.begin_turn("test_persona") is not None
        finally:
            hub.unsubscribe("test_persona", q)

    @pytest.mark.asyncio
    async def test_busy_raises_turn_busy_error(self):
        import pytest

        from nous.application.chat.service import ChatService, TurnBusyError, get_turn_hub
        from nous.domain.config.chat_config import ChatConfig

        hub = get_turn_hub()
        assert hub.begin_turn("test_persona") is not None
        try:
            service = ChatService()
            with pytest.raises(TurnBusyError):
                await service.chat_turn(self._make_ctx(), ChatConfig(persona="test_persona"), "hello", "main")
        finally:
            hub.end_turn("test_persona")

    @pytest.mark.asyncio
    async def test_exception_publishes_error_and_ends_turn(self):
        import asyncio

        from nous.application.chat.service import ChatService, get_turn_hub
        from nous.domain.config.chat_config import ChatConfig

        hub = get_turn_hub()
        service = ChatService()

        def fake_turn_events(self, ctx, config, session_id, user_message, **kwargs):
            # `chat`（旧パイプライン）ではなく `turn_events` を差し替える。
            # ここは `chat_turn` → `turn_events` の生きた経路で、旧経路の削除で死なない。
            async def gen():
                yield 'data: {"type": "text_delta", "content": "x"}\n\n'
                raise RuntimeError("boom")

            return gen()

        ctx = self._make_ctx()
        cfg = ChatConfig(persona="test_persona")
        with patch.object(ChatService, "turn_events", fake_turn_events):
            await service.chat_turn(ctx, cfg, "hello", "main")
            for _ in range(50):
                await asyncio.sleep(0)
                events = [sse for _, sse in hub.snapshot_after("test_persona", 0)]
                if any('"error"' in e for e in events):
                    break
        events = [sse for _, sse in hub.snapshot_after("test_persona", 0)]
        assert any('"error"' in e for e in events)
        # 例外でも end_turn されている
        assert hub.begin_turn("test_persona") is not None

    @pytest.mark.asyncio
    async def test_turn_started_contains_user_message_and_session(self):
        import asyncio

        from nous.application.chat.service import ChatService, get_turn_hub
        from nous.domain.config.chat_config import ChatConfig

        hub = get_turn_hub()
        service = ChatService()

        def fake_turn_events(self, ctx, config, session_id, user_message, **kwargs):
            async def gen():
                yield 'data: {"type": "done", "message": ""}\n\n'

            return gen()

        ctx = self._make_ctx()
        cfg = ChatConfig(persona="test_persona")
        with patch.object(ChatService, "turn_events", fake_turn_events):
            await service.chat_turn(ctx, cfg, "こんにちは", "sess9")
            for _ in range(50):
                await asyncio.sleep(0)
                events2 = [sse for _, sse in hub.snapshot_after("test_persona", 0)]
                if '"turn_started"' in "".join(events2):
                    break
        events2 = [sse for _, sse in hub.snapshot_after("test_persona", 0)]
        import json

        started = json.loads(next(e for e in events2 if '"turn_started"' in e)[6:].strip())
        assert started["user_message"] == "こんにちは"
        assert started["session_id"] == "sess9"


# ─────────────────────────────────────────────────────────────
# Tool-only turn fallback (empty text + tool calls → non-empty save)
# ─────────────────────────────────────────────────────────────
