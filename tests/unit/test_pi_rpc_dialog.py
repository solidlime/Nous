"""Pi RPC ブリッジのダイアログ応答 / バックエンド分岐のテスト（実プロセスは起こさない）。"""

from __future__ import annotations

import asyncio
import json

import pytest

from nous.application.chat.pi_rpc_bridge import DialogResponse, PiRpcBridge, PiRpcConfig, _Session
from nous.application.chat.service import _chat_backend


def _fake_session(dialogs: dict, exited: bool = False) -> _Session:
    """proc を持たない _Session。プロセス系の属性は使わないテスト専用の足場。"""
    sess = object.__new__(_Session)
    sess.dialogs = dialogs
    sess.settled = asyncio.Event()
    sess.exited = exited
    return sess


class TestDialogResponsePayload:
    def test_select_returns_value(self):
        payload = DialogResponse(value="yes").to_payload("r1", "select")
        assert payload == {"type": "extension_ui_response", "id": "r1", "value": "yes"}

    def test_input_and_editor_return_value(self):
        for method in ("input", "editor"):
            assert DialogResponse(value="txt").to_payload("r1", method)["value"] == "txt"

    def test_confirm_returns_only_confirmed(self):
        payload = DialogResponse(confirmed=True).to_payload("r1", "confirm")
        assert payload == {"type": "extension_ui_response", "id": "r1", "confirmed": True}
        assert "cancelled" not in payload

    def test_cancelled_returns_cancelled(self):
        payload = DialogResponse.cancel().to_payload("r1", "select")
        assert payload == {"type": "extension_ui_response", "id": "r1", "cancelled": True}


class TestSubmitDialog:
    @pytest.mark.asyncio
    async def test_no_session_returns_false(self):
        bridge = PiRpcBridge()
        assert await bridge.submit_dialog("ghost", "r1", DialogResponse.cancel()) is False

    @pytest.mark.asyncio
    async def test_exited_session_returns_false(self):
        fut = asyncio.get_running_loop().create_future()
        bridge = PiRpcBridge()
        bridge._sessions["p1"] = _fake_session({"r1": fut}, exited=True)
        assert await bridge.submit_dialog("p1", "r1", DialogResponse.cancel()) is False
        assert not fut.done()

    @pytest.mark.asyncio
    async def test_resolves_pending_future(self):
        fut = asyncio.get_running_loop().create_future()
        bridge = PiRpcBridge()
        bridge._sessions["p1"] = _fake_session({"r1": fut})
        response = DialogResponse(value="ok")
        assert await bridge.submit_dialog("p1", "r1", response) is True
        assert fut.done()
        assert fut.result() is response

    @pytest.mark.asyncio
    async def test_done_future_returns_false(self):
        fut = asyncio.get_running_loop().create_future()
        fut.set_result(DialogResponse.cancel())
        bridge = PiRpcBridge()
        bridge._sessions["p1"] = _fake_session({"r1": fut})
        assert await bridge.submit_dialog("p1", "r1", DialogResponse(value="late")) is False
        assert fut.result().cancelled is True


class TestChatBackend:
    def test_default_is_legacy(self, monkeypatch):
        monkeypatch.delenv("NOUS_CHAT_BACKEND", raising=False)
        assert _chat_backend() == "legacy"

    def test_env_selects_pi(self, monkeypatch):
        monkeypatch.setenv("NOUS_CHAT_BACKEND", "pi")
        assert _chat_backend() == "pi"


class _FakeProc:
    """stdout に固定の JSONL を流し、stdin への書き込みを記録する足場。

    本物の StreamReader は使わない（EOF を流さずに「agent_settled で終わる」を
    検証したいので、readline が最後に無限ブロックする挙動を再現する）。
    """

    def __init__(self, lines: list[dict]) -> None:
        self._lines = [json.dumps(x).encode() + b"\n" for x in lines]
        self.stdin = self
        self.stdout = self
        self.written: list[dict] = []
        self.returncode = None

    def write(self, data: bytes) -> None:
        self.written.append(json.loads(data))

    async def drain(self) -> None:
        return None

    async def readline(self) -> bytes:
        if self._lines:
            return self._lines.pop(0)
        # EOF を返さない = プロセスは生きている。終端を取りこぼすとここで止まる。
        await asyncio.Event().wait()
        return b""


def _bridge_with(lines: list[dict]) -> tuple[PiRpcBridge, _Session]:
    bridge = PiRpcBridge(PiRpcConfig(command=("pi",), turn_timeout=5.0))
    sess = object.__new__(_Session)
    sess.proc = _FakeProc(lines)  # type: ignore[assignment]
    sess.dialogs = {}
    sess.settled = asyncio.Event()
    sess.exited = False
    bridge._sessions["p1"] = sess
    return bridge, sess


class TestStreamTurnTerminator:
    @pytest.mark.asyncio
    async def test_agent_settled_ends_turn_without_eof(self):
        """agent_settled が来たら EOF を待たずにターンが終わる（無いと turn_timeout まで吊る）。"""
        bridge, sess = _bridge_with(
            [
                {"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "OK"}},
                {"type": "agent_settled"},
            ]
        )
        text: list[str] = []
        sse: list[str] = []

        async def _run() -> None:
            async for chunk in bridge.stream_turn("p1", "hi", text_sink=text):
                sse.append(chunk)

        await asyncio.wait_for(_run(), timeout=2.0)
        assert "".join(text) == "OK"
        assert any('"type": "text_delta"' in s for s in sse)
        # ターン終端はエラーでもタイムアウトでもない
        assert not any('"type": "error"' in s for s in sse)
        assert sess.exited is False

    @pytest.mark.asyncio
    async def test_prompt_rejection_ends_turn_without_agent_settled(self):
        """受理拒否もターン終端。これを見ないと turn_timeout まで吊る（実測）。

        認証の無い agentDir だと Pi は `agent_settled` を送らず、`response` に
        success:false を入れて黙る。読む側がそのまま待つと既定 600 秒無反応。
        本番で pi へ切り替えた直後に「チャットが応答しない」になる形。
        """
        bridge, sess = _bridge_with(
            [
                {
                    "id": "1",
                    "type": "response",
                    "command": "prompt",
                    "success": False,
                    "error": "No API key found for the selected model.\n\nUse /login ...",
                },
                # このあと agent_settled は来ない（実測）。_FakeProc は
                # 行が尽きたら無限にブロックするので、break しないとここで固まる。
            ]
        )
        sse: list[str] = []

        async def _run() -> None:
            async for chunk in bridge.stream_turn("p1", "hi"):
                sse.append(chunk)

        # タイムアウトを使い切らずに戻ること自体が主眼（2 秒で十分）。
        await asyncio.wait_for(_run(), timeout=2.0)
        errors = [s for s in sse if '"type": "error"' in s]
        assert len(errors) == 1
        assert "No API key found for the selected model." in errors[0]
        # 案内文まで吹き出しに出さない
        assert "Use /login" not in errors[0]
        # セッションは生かしたまま（次ターンで同じプロセスを使い回す。実測で残留なし）
        assert sess.exited is False


class TestPersonaAgentDir:
    """17.7: ペルソナごとに agentDir を分け、sessions だけを分ける。"""

    def test_per_persona_dir_gets_shared_symlinks(self, tmp_path) -> None:
        import os

        base = tmp_path / "agent"
        base.mkdir()
        (base / "settings.json").write_text("{}")
        (base / "models.json").write_text("{}")
        (base / "auth.json").write_text("{}")
        bridge = PiRpcBridge(PiRpcConfig(agent_dir=str(base)))

        first = bridge._persona_agent_dir("herta")  # type: ignore[attr-defined]
        second = bridge._persona_agent_dir("nous")  # type: ignore[attr-defined]

        assert first == str(base / "herta") and second == str(base / "nous")
        assert (base / "herta" / "sessions").is_dir()
        # 設定は共有(symlink)、sessions は別ディレクトリ
        assert os.path.islink(base / "herta" / "settings.json")
        assert os.path.realpath(base / "herta" / "sessions") != os.path.realpath(base / "nous" / "sessions")

    def test_child_env_carries_persona(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._plugin_api_key", lambda: "")
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._general_api_key", lambda: "")
        bridge = PiRpcBridge(PiRpcConfig(agent_dir=str(tmp_path)))
        env = bridge._child_env("herta")  # type: ignore[attr-defined]
        assert env["NOUS_PERSONA"] == "herta"
        assert env["PI_CODING_AGENT_DIR"] == str(tmp_path / "herta")

    def test_child_env_carries_both_keys(self, monkeypatch) -> None:
        """plugin(ingest) と general(MCP/検索) は別ゲート。両方 env で渡す。"""
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._plugin_api_key", lambda: "p" * 8)
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._general_api_key", lambda: "g" * 8)
        env = PiRpcBridge(PiRpcConfig())._child_env("herta")  # type: ignore[attr-defined]
        assert env["NOUS_PLUGIN__API_KEY"] == "p" * 8
        assert env["NOUS_API_KEY"] == "g" * 8

    def test_child_env_overwrites_inherited_keys(self, monkeypatch) -> None:
        """親 env の古い鍵を継承させない（回転後に旧鍵を送り続ける事故を防ぐ）。"""
        monkeypatch.setenv("NOUS_PLUGIN__API_KEY", "stale-plugin")
        monkeypatch.setenv("NOUS_API_KEY", "stale-general")
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._plugin_api_key", lambda: "")
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._general_api_key", lambda: "new-general")
        env = PiRpcBridge(PiRpcConfig())._child_env("herta")  # type: ignore[attr-defined]
        # 空でも明示的に空で上書き（キー自体は消さない = 継承を断つ）
        assert env["NOUS_PLUGIN__API_KEY"] == ""
        assert env["NOUS_API_KEY"] == "new-general"

    def test_plugin_key_reads_settings_not_overrides(self, monkeypatch) -> None:
        """ゲート(events.py)は settings.plugin.api_key を見る。RCM を先に読むと
        hot_reload=False の窓で 401 になるので、同じ対象を読むこと。"""
        from types import SimpleNamespace

        from nous.application.chat import pi_rpc_bridge

        monkeypatch.setattr(
            "nous.config.settings.get_settings",
            lambda: SimpleNamespace(plugin=SimpleNamespace(api_key="s" * 10)),
        )
        assert pi_rpc_bridge._plugin_api_key() == "s" * 10

    def test_general_key_comes_from_overrides(self, monkeypatch) -> None:
        """general.api_key は hot_reload=True。middleware と同じ RCM 経路で読む。"""
        from nous.application.chat import pi_rpc_bridge

        class _Rcm:
            def get_effective_value(self, category: str, key: str) -> tuple:
                assert (category, key) == ("general", "api_key")
                return ("o" * 12, "override")

        monkeypatch.setattr("nous.config.runtime_config.RuntimeConfigManager", _Rcm)
        assert pi_rpc_bridge._general_api_key() == "o" * 12

    def test_missing_plugin_key_warns_once(self, monkeypatch, caplog) -> None:
        """空鍵で spawn すると拡張は ingest を無言で止める。運用で見えるよう 1 回だけ INFO。"""
        import logging

        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._plugin_api_key", lambda: "")
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._general_api_key", lambda: "")
        bridge = PiRpcBridge(PiRpcConfig())
        # 2 体目は別ペルソナで呼ぶ（「1回だけ」がペルソナに依らないことを固定する）
        with caplog.at_level(logging.INFO, logger="nous.application.chat.pi_rpc_bridge"):
            bridge._child_env("herta")  # type: ignore[attr-defined]
            bridge._child_env("ruan_mei")  # type: ignore[attr-defined]
        hits = [r for r in caplog.records if "plugin.api_key 未設定" in r.getMessage()]
        assert len(hits) == 1

    def test_key_lookup_failure_is_empty(self, monkeypatch) -> None:

        from nous.application.chat import pi_rpc_bridge

        def _boom(*_a, **_kw):
            raise RuntimeError("nope")

        monkeypatch.setattr("nous.config.settings.get_settings", _boom)
        monkeypatch.setattr("nous.config.runtime_config.RuntimeConfigManager", _boom)
        assert pi_rpc_bridge._plugin_api_key() == ""
        assert pi_rpc_bridge._general_api_key() == ""

    def test_seeds_baked_extensions_into_mounted_dir(self, tmp_path, monkeypatch) -> None:
        """イメージの拡張は agentDir と別の場所に焼かれる(既定 /home/nous/.pi/agent)。
        NOUS_PI_AGENT_DIR がホストマウントだとそのままでは読まれないので、起動時に同期する。"""
        seed = tmp_path / "seed"
        (seed / "extensions").mkdir(parents=True)
        (seed / "extensions" / "nous-events.ts").write_text("// v1")
        base = tmp_path / "agent"
        base.mkdir()
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge.SEED_AGENT_DIR", str(seed))
        bridge = PiRpcBridge(PiRpcConfig(agent_dir=str(base)))

        bridge._persona_agent_dir("herta")  # type: ignore[attr-defined]
        seeded = base / "extensions" / "nous-events.ts"
        assert seeded.read_text() == "// v1"

        # イメージ更新 = 拡張更新。凍結させない(「拡張が読まれない」と同じ無言の乖離になる)
        (seed / "extensions" / "nous-events.ts").write_text("// v2")
        bridge._persona_agent_dir("herta")  # type: ignore[attr-defined]
        assert seeded.read_text() == "// v2"

        # 同内容なら書き直さない(mtime 不変・冪等)
        stamp = seeded.stat().st_mtime_ns
        bridge._persona_agent_dir("herta")  # type: ignore[attr-defined]
        assert seeded.stat().st_mtime_ns == stamp

    def test_seed_ignores_non_extension_files(self, tmp_path, monkeypatch) -> None:
        """pi の isExtensionFile は .ts/.js のみ。ずらすと読まれない死にファイルが残る。"""
        seed = tmp_path / "seed"
        (seed / "extensions").mkdir(parents=True)
        (seed / "extensions" / "nous-events.ts").write_text("// ok")
        (seed / "extensions" / "_selfcheck.mjs").write_text("// dev only")
        (seed / "extensions" / "README.md").write_text("// docs")
        base = tmp_path / "agent"
        base.mkdir()
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge.SEED_AGENT_DIR", str(seed))
        PiRpcBridge(PiRpcConfig(agent_dir=str(base)))._persona_agent_dir("herta")  # type: ignore[attr-defined]
        assert sorted(p.name for p in (base / "extensions").iterdir()) == ["nous-events.ts"]

    def test_seed_repairs_corrupt_copy(self, tmp_path, monkeypatch) -> None:
        seed = tmp_path / "seed"
        (seed / "extensions").mkdir(parents=True)
        (seed / "extensions" / "nous-events.ts").write_text("// good")
        base = tmp_path / "agent"
        (base / "extensions").mkdir(parents=True)
        (base / "extensions" / "nous-events.ts").write_text("// trunc")
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge.SEED_AGENT_DIR", str(seed))
        PiRpcBridge(PiRpcConfig(agent_dir=str(base)))._persona_agent_dir("herta")  # type: ignore[attr-defined]
        assert (base / "extensions" / "nous-events.ts").read_text() == "// good"
        assert not (base / "extensions" / "nous-events.ts.tmp").exists()

    def test_seed_missing_source_warns(self, tmp_path, monkeypatch, caplog) -> None:
        """ソース欠落は無言で返さない(「拡張が無い」が見えないのが今回の事故)。"""
        import logging

        base = tmp_path / "agent"
        base.mkdir()
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge.SEED_AGENT_DIR", str(tmp_path / "nope"))
        with caplog.at_level(logging.WARNING, logger="nous.application.chat.pi_rpc_bridge"):
            PiRpcBridge(PiRpcConfig(agent_dir=str(base)))._persona_agent_dir("herta")  # type: ignore[attr-defined]
        assert any("pi seed source missing" in r.getMessage() for r in caplog.records)

    def test_seed_skipped_when_agent_dir_is_the_seed(self, tmp_path, monkeypatch) -> None:
        seed = tmp_path / "seed"
        (seed / "extensions").mkdir(parents=True)
        (seed / "extensions" / "nous-events.ts").write_text("// baked")
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge.SEED_AGENT_DIR", str(seed))
        bridge = PiRpcBridge(PiRpcConfig(agent_dir=str(seed)))
        bridge._persona_agent_dir("herta")  # type: ignore[attr-defined]
        assert (seed / "extensions" / "nous-events.ts").read_text() == "// baked"

    def test_extensions_and_nous_json_are_shared(self, tmp_path) -> None:
        import os

        base = tmp_path / "agent"
        (base / "extensions").mkdir(parents=True)
        (base / "extensions" / "nous-events.ts").write_text("// stub")
        (base / "nous.json").write_text("{}")
        bridge = PiRpcBridge(PiRpcConfig(agent_dir=str(base)))

        persona_dir = bridge._persona_agent_dir("herta")  # type: ignore[attr-defined]

        ext = os.path.join(persona_dir, "extensions")
        assert os.path.islink(ext) and os.path.isdir(ext)
        assert os.path.exists(os.path.join(ext, "nous-events.ts"))
        assert os.path.islink(os.path.join(persona_dir, "nous.json"))


class TestAgentYamlReachesPi:
    """カード #186: agent.yaml を編集して再起動するとプロンプト・モデル・ロールが反映される。"""

    def _install(self, tmp_path, monkeypatch, yaml_body: str):
        from types import SimpleNamespace

        from nous.domain.config.agent_yaml import agent_yaml_path

        data_root = tmp_path / "data"
        monkeypatch.setattr("nous.config.settings.get_settings", lambda: SimpleNamespace(data_root=str(data_root)))
        path = agent_yaml_path(data_root, "herta")
        path.parent.mkdir(parents=True)
        path.write_text(yaml_body, encoding="utf-8")
        base = tmp_path / "agent"
        base.mkdir()
        return PiRpcBridge(PiRpcConfig(agent_dir=str(base))), base

    def test_system_prompt_is_written_to_append_system_md(self, tmp_path, monkeypatch) -> None:
        """Pi が読むのはファイル。置換(SYSTEM.md)ではなく追記(APPEND_SYSTEM.md)に書く。"""
        bridge, base = self._install(
            tmp_path, monkeypatch, "id: herta\nrole: 観測者\nsystem_prompt: |\n  あなたはヘルタ。\n"
        )
        env = bridge._child_env("herta")  # type: ignore[attr-defined]
        written = (base / "herta" / "APPEND_SYSTEM.md").read_text(encoding="utf-8")
        assert written.startswith("あなたはヘルタ。")
        assert not (base / "herta" / "SYSTEM.md").exists()
        assert not (base / "herta" / "APPEND_SYSTEM.md.tmp").exists()
        assert env["PI_CODING_AGENT_DIR"] == str(base / "herta")

    def test_static_blocks_follow_the_persona_prompt(self, tmp_path, monkeypatch) -> None:
        """#228: ペルソナ文のあとに優先順位とキャラ厳守が続く。"""
        from nous.application.chat.prompt_blocks import CHARACTER_ADHERENCE_BLOCK, PRECEDENCE_BLOCK

        bridge, base = self._install(
            tmp_path, monkeypatch, "id: herta\nname: ヘルタ\nsystem_prompt: |\n  あなたはヘルタ。\n"
        )
        bridge._child_env("herta")  # type: ignore[attr-defined]
        written = (base / "herta" / "APPEND_SYSTEM.md").read_text(encoding="utf-8")
        assert PRECEDENCE_BLOCK in written
        assert CHARACTER_ADHERENCE_BLOCK.format(persona="ヘルタ") in written
        # ペルソナ名は name、無ければ id に落ちる(空の人格名を書かない)
        assert "あなたはヘルタ。" in written

    def test_prompt_edit_is_picked_up_on_restart(self, tmp_path, monkeypatch) -> None:
        """YAML を直して再起動 = 次の spawn で反映される(完了条件)。"""
        from nous.domain.config.agent_yaml import agent_yaml_path

        bridge, base = self._install(tmp_path, monkeypatch, "id: herta\nsystem_prompt: 旧\n")
        bridge._child_env("herta")  # type: ignore[attr-defined]
        assert (base / "herta" / "APPEND_SYSTEM.md").read_text(encoding="utf-8").startswith("旧")

        agent_yaml_path(tmp_path / "data", "herta").write_text("id: herta\nsystem_prompt: 新\n", encoding="utf-8")
        bridge._child_env("herta")  # type: ignore[attr-defined]
        assert (base / "herta" / "APPEND_SYSTEM.md").read_text(encoding="utf-8").startswith("新")

    def test_empty_prompt_writes_nothing(self, tmp_path, monkeypatch) -> None:
        bridge, base = self._install(tmp_path, monkeypatch, "id: herta\nrole: 観測者\n")
        bridge._child_env("herta")  # type: ignore[attr-defined]
        assert not (base / "herta" / "APPEND_SYSTEM.md").exists()

    def test_model_becomes_set_model_command(self, tmp_path, monkeypatch) -> None:
        bridge, _ = self._install(tmp_path, monkeypatch, "id: herta\nmodel: litellm/Fixer\n")
        assert bridge._agent_model_command("herta") == {  # type: ignore[attr-defined]
            "type": "set_model",
            "provider": "litellm",
            "modelId": "Fixer",
        }

    def test_model_without_provider_is_not_guessed(self, tmp_path, monkeypatch, caplog) -> None:
        """provider が無い値は送らない(推測で別の provider を選ばない)。"""
        import logging

        bridge, _ = self._install(tmp_path, monkeypatch, "id: herta\nmodel: Fixer\n")
        with caplog.at_level(logging.WARNING, logger="nous.application.chat.pi_rpc_bridge"):
            assert bridge._agent_model_command("herta") is None  # type: ignore[attr-defined]
        assert any("provider/id" in r.getMessage() for r in caplog.records)

    def test_no_yaml_means_no_command(self, tmp_path, monkeypatch) -> None:
        from types import SimpleNamespace

        monkeypatch.setattr("nous.config.settings.get_settings", lambda: SimpleNamespace(data_root=str(tmp_path)))
        bridge = PiRpcBridge(PiRpcConfig(agent_dir=str(tmp_path / "agent")))
        assert bridge._agent_model_command("herta") is None  # type: ignore[attr-defined]


class TestChildEnvIngestTarget:
    """拡張の ingest 先を「このサーバ」に固定する。

    未設定だと拡張の既定 `http://nas:26262/api/events/ingest` へ送る。あれは
    本番ホスト名で、`nas` は開発機でも解決できてしまうため、テスト用に別ポートで
    立てたサーバの会話が**本番の記憶に書かれる**（無言で通る）。実機で踏んだ。
    """

    def test_hook_url_points_at_this_server(self, monkeypatch) -> None:
        from types import SimpleNamespace

        monkeypatch.setattr(
            "nous.config.settings.get_settings",
            lambda: SimpleNamespace(server=SimpleNamespace(port=26501)),
        )
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._plugin_api_key", lambda: "")
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._general_api_key", lambda: "")
        env = PiRpcBridge(PiRpcConfig())._child_env("herta")  # type: ignore[attr-defined]
        assert env["NOUS_HOOK_URL"] == "http://127.0.0.1:26501/api/events/ingest"

    def test_hook_url_overrides_inherited_value(self, monkeypatch) -> None:
        """親 env の値（本番 URL など）を継承させない。"""
        from types import SimpleNamespace

        monkeypatch.setenv("NOUS_HOOK_URL", "http://nas:26262/api/events/ingest")
        monkeypatch.setattr(
            "nous.config.settings.get_settings",
            lambda: SimpleNamespace(server=SimpleNamespace(port=9999)),
        )
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._plugin_api_key", lambda: "")
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._general_api_key", lambda: "")
        env = PiRpcBridge(PiRpcConfig())._child_env("herta")  # type: ignore[attr-defined]
        assert env["NOUS_HOOK_URL"] == "http://127.0.0.1:9999/api/events/ingest"

    def test_no_hook_url_when_port_unknown(self, monkeypatch) -> None:
        """ポートが読めないときはキーを足さない（誤った宛先を書くより既定に任せる）。"""
        monkeypatch.setattr(
            "nous.config.settings.get_settings",
            lambda: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._plugin_api_key", lambda: "")
        monkeypatch.setattr("nous.application.chat.pi_rpc_bridge._general_api_key", lambda: "")
        env = PiRpcBridge(PiRpcConfig())._child_env("herta")  # type: ignore[attr-defined]
        assert "NOUS_HOOK_URL" not in env


class TestPromptRejection:
    """`response` の success:false を無視すると、毎ターン turn_timeout まで吊る。

    実測（2026-12-04）: 認証の無い agentDir だと Pi は `agent_settled` を送らず、
    `response` に success:false と理由を入れて黙る。ブリッジがそれを捨てていたので
    画面には何も出ず、既定 600 秒まで無反応だった。本番で pi へ切り替えた直後に
    「チャットが応答しない」になる形がこれ。
    """

    async def test_rejection_becomes_error_sse(self):
        bridge = PiRpcBridge(PiRpcConfig())
        sess = _fake_session({})
        evt = {
            "id": "1",
            "type": "response",
            "command": "prompt",
            "success": False,
            "error": "No API key found for the selected model.\n\nUse /login ...",
        }
        out = await bridge._handle_event("p", sess, evt, None)
        assert len(out) == 1
        assert '"type": "error"' in out[0]
        # 最初の 1 行だけ出す（スタックや案内文を吹き出しに出さない）。
        assert "No API key found for the selected model." in out[0]
        assert "Use /login" not in out[0]

    async def test_successful_response_yields_nothing(self):
        bridge = PiRpcBridge(PiRpcConfig())
        sess = _fake_session({})
        evt = {"id": "1", "type": "response", "command": "prompt", "success": True}
        assert await bridge._handle_event("p", sess, evt, None) == []

    async def test_rejection_without_message_has_fallback(self):
        bridge = PiRpcBridge(PiRpcConfig())
        sess = _fake_session({})
        evt = {"id": "1", "type": "response", "command": "prompt", "success": False}
        out = await bridge._handle_event("p", sess, evt, None)
        assert len(out) == 1
        assert "error" in out[0]
