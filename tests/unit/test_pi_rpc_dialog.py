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

    def test_child_env_carries_persona(self, tmp_path) -> None:
        bridge = PiRpcBridge(PiRpcConfig(agent_dir=str(tmp_path)))
        env = bridge._child_env("herta")  # type: ignore[attr-defined]
        assert env["NOUS_PERSONA"] == "herta"
        assert env["PI_CODING_AGENT_DIR"] == str(tmp_path / "herta")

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
