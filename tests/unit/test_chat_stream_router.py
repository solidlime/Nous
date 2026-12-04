"""Router tests: POST /api/chat/{persona} → 202 + hub, GET /{persona}/events SSE."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nous.api.http.routers.chat.chat_stream import (
    _parse_last_seq,
    chat_endpoint,
    chat_event_stream,
    chat_events_epoch,
)
from nous.application.chat.service import get_turn_hub
from nous.application.chat.turn_hub import TurnHub
from nous.domain.config.chat_config import ChatConfig


@pytest.fixture(autouse=True)
def _fresh_hub(monkeypatch):
    """TurnHub シングルトンをテスト毎に交換（状態リーク防止）。"""
    import nous.application.chat.service as svc

    hub = TurnHub()
    monkeypatch.setattr(svc, "_turn_hub", hub)
    yield


def _fake_request(body: dict):
    req = MagicMock()
    req.json = AsyncMock(return_value=body)
    return req


def _patch_resolver(persona: str = "test_persona", ctx=None):
    ctx = ctx or MagicMock()
    ctx.persona = persona
    return (
        patch("nous.api.http.routers.chat.chat_stream._resolve_persona_from_request", return_value=persona),
        patch("nous.api.http.routers.chat.chat_stream._safe_get_context", return_value=ctx),
        ctx,
    )


def _fake_chat(events: list[str]):
    """`turn_events` を差し替える。

    `chat`（旧パイプライン）ではなくここを patch する: この経路は `chat_turn` →
    `turn_events` で、バックエンドの選択がどちらに転んでも通る唯一の関所。
    `chat` を patch していると、旧経路を消した日にこのテストが道連れになる
    （実際に #203 の削除試運転で2本落ちた）。
    """

    def fake_turn_events(self, ctx, config, session_id, user_message, **kwargs):
        async def gen():
            for e in events:
                yield e

        return gen()

    return fake_turn_events


class TestChatPostEndpoint:
    @pytest.mark.asyncio
    async def test_post_returns_202_with_turn_id(self):
        from nous.application.chat.service import ChatService

        events = [
            'data: {"type": "text_delta", "content": "ok"}\n\n',
            'data: {"type": "done", "message": "ok"}\n\n',
        ]
        p1, p2, ctx = _patch_resolver()
        req = _fake_request({"message": "hello", "session_id": "main"})
        hub = get_turn_hub()
        with (
            p1,
            p2,
            patch("nous.api.http.routers.chat.chat_stream.ChatConfigFileRepository") as mock_repo_cls,
            patch("nous.api.http.routers.media.tts.kickoff_caption_task"),
            patch.object(ChatService, "turn_events", _fake_chat(events)),
        ):
            mock_repo_cls.return_value.get.return_value = ChatConfig(persona="test_persona")
            resp = await chat_endpoint(req)
            assert resp.status_code == 202
            body = json.loads(bytes(resp.body))
            assert body["turn_id"]
            # タスクが完遂してバッファに done が積まれる
            for _ in range(50):
                await asyncio.sleep(0)
                if any('"done"' in sse for _, sse in hub.snapshot_after("test_persona", 0)):
                    break
        assert any('"done"' in sse for _, sse in hub.snapshot_after("test_persona", 0))

    @pytest.mark.asyncio
    async def test_post_while_busy_returns_409(self):
        from nous.application.chat.service import ChatService

        def slow_turn_events(self, ctx, config, session_id, user_message, **kwargs):
            async def gen():
                await asyncio.sleep(10)
                yield 'data: {"type": "done"}\n\n'

            return gen()

        p1, p2, _ctx = _patch_resolver()
        req = _fake_request({"message": "hello"})
        with (
            p1,
            p2,
            patch("nous.api.http.routers.chat.chat_stream.ChatConfigFileRepository") as mock_repo_cls,
            patch("nous.api.http.routers.media.tts.kickoff_caption_task"),
            patch.object(ChatService, "turn_events", slow_turn_events),
        ):
            mock_repo_cls.return_value.get.return_value = ChatConfig(persona="test_persona")
            resp1 = await chat_endpoint(req)
            assert resp1.status_code == 202
            resp2 = await chat_endpoint(_fake_request({"message": "again"}))
            assert resp2.status_code == 409
            assert json.loads(bytes(resp2.body))["detail"] == "turn already running"
        get_turn_hub().end_turn("test_persona")

    @pytest.mark.asyncio
    async def test_post_persona_not_found_404(self):
        with (
            patch("nous.api.http.routers.chat.chat_stream._resolve_persona_from_request", return_value="ghost"),
            patch("nous.api.http.routers.chat.chat_stream._safe_get_context", return_value=None),
        ):
            resp = await chat_endpoint(_fake_request({"message": "hi"}))
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_post_empty_message_400(self):
        p1, p2, _ctx = _patch_resolver()
        with p1, p2:
            resp = await chat_endpoint(_fake_request({"message": "   "}))
        assert resp.status_code == 400


class TestChatEventsStream:
    @pytest.mark.asyncio
    async def test_replay_then_live_with_seq_ids(self):
        hub = get_turn_hub()
        hub.publish("test_persona", 'data: {"type": "text_delta", "content": "a"}\n\n')
        hub.publish("test_persona", 'data: {"type": "text_delta", "content": "b"}\n\n')
        q = hub.subscribe("test_persona")
        try:
            req = MagicMock()
            req.is_disconnected = AsyncMock(return_value=False)
            gen = chat_event_stream(req, "test_persona", last_seq=0)

            # リプレイ2件
            item1 = await asyncio.wait_for(gen.__anext__(), timeout=2)
            item2 = await asyncio.wait_for(gen.__anext__(), timeout=2)
            assert item1 == f'id: {hub.epoch}:1\ndata: {{"type": "text_delta", "content": "a"}}\n\n'
            assert item2.startswith(f"id: {hub.epoch}:2\n")

            # ライブ push
            hub.publish("test_persona", 'data: {"type": "done"}\n\n')
            item3 = await asyncio.wait_for(gen.__anext__(), timeout=2)
            assert item3.startswith(f"id: {hub.epoch}:3\n")
            assert '"done"' in item3

            await gen.aclose()
        finally:
            hub.unsubscribe("test_persona", q)

    @pytest.mark.asyncio
    async def test_replay_skips_consumed_seq(self):
        hub = get_turn_hub()
        hub.publish("test_persona", "e1")
        hub.publish("test_persona", "e2")
        q = hub.subscribe("test_persona")
        try:
            req = MagicMock()
            req.is_disconnected = AsyncMock(return_value=False)
            gen = chat_event_stream(req, "test_persona", last_seq=1)
            item = await asyncio.wait_for(gen.__anext__(), timeout=2)
            assert item.startswith(f"id: {hub.epoch}:2\n")
            await gen.aclose()
        finally:
            hub.unsubscribe("test_persona", q)

    @pytest.mark.asyncio
    async def test_live_duplicate_seq_is_skipped(self):
        """リプレイ済み seq がライブ側に流入しても再配信されない。"""
        hub = get_turn_hub()
        hub.publish("test_persona", "old")  # seq1
        req = MagicMock()
        req.is_disconnected = AsyncMock(return_value=False)
        gen = chat_event_stream(req, "test_persona", last_seq=0)
        replayed = await asyncio.wait_for(gen.__anext__(), timeout=2)
        assert replayed.startswith(f"id: {hub.epoch}:1\n")
        # gen 内部 queue にリプレイ済み seq を再投入（競合の再現）
        # _subscribers は (queue, loop) の tuple（worker スレッド配送対応のため）
        inner = hub._subscribers["test_persona"][-1][0]
        inner.put_nowait((1, "old"))
        hub.publish("test_persona", "live")  # seq2 — 積んだ重複の後ろに積まれる
        item = await asyncio.wait_for(gen.__anext__(), timeout=2)
        assert item.startswith(f"id: {hub.epoch}:2\n")
        assert "live" in item
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(gen.__anext__(), timeout=0.5)
        await gen.aclose()

    @pytest.mark.asyncio
    async def test_aclose_unsubscribes(self):
        hub = get_turn_hub()
        hub.publish("test_persona", "x")  # seq1 — subscribe 前なのでリプレイ対象外 (last_seq=1)
        req = MagicMock()
        req.is_disconnected = AsyncMock(return_value=False)
        gen = chat_event_stream(req, "test_persona", last_seq=1)
        hub.publish("test_persona", "y")  # seq2 ライブ
        item = await asyncio.wait_for(gen.__anext__(), timeout=2)
        assert item.startswith(f"id: {hub.epoch}:2\n")
        count_with_sub = len(hub._subscribers["test_persona"])
        await gen.aclose()
        assert len(hub._subscribers["test_persona"]) == count_with_sub - 1


class TestEpochBaseline:
    """SSE id は "<epoch>:<seq>" — サーバー再起動検出（freeze 回復）の基盤。"""

    @pytest.mark.asyncio
    async def test_events_epoch_endpoint_returns_hub_epoch(self):
        hub = get_turn_hub()
        p1, p2, _ctx = _patch_resolver()
        with p1, p2:
            resp = await chat_events_epoch(MagicMock())
        assert resp.status_code == 200
        assert json.loads(bytes(resp.body)) == {"epoch": hub.epoch}

    @pytest.mark.asyncio
    async def test_events_epoch_404_for_unknown_persona(self):
        with (
            patch("nous.api.http.routers.chat.chat_stream._resolve_persona_from_request", return_value="ghost"),
            patch("nous.api.http.routers.chat.chat_stream._safe_get_context", return_value=None),
        ):
            resp = await chat_events_epoch(MagicMock())
        assert resp.status_code == 404

    def test_last_seq_with_current_epoch_honored(self):
        hub = get_turn_hub()
        assert _parse_last_seq(f"{hub.epoch}:1", hub) == 1

    def test_last_seq_with_stale_epoch_replays_from_start(self):
        # サーバー再起動後の古い基線 — 全 ring を再生して基線を作り直させる
        assert _parse_last_seq("deadbeef0000:9", get_turn_hub()) == 0

    def test_bare_numeric_last_seq_still_honored(self):
        # 旧形式（素の seq）からの移行互換
        assert _parse_last_seq("1", get_turn_hub()) == 1
        assert _parse_last_seq("42", get_turn_hub()) == 42

    def test_garbage_last_seq_replays_from_start(self):
        assert _parse_last_seq("not-a-number", get_turn_hub()) == 0
        assert _parse_last_seq("", get_turn_hub()) == 0
        assert _parse_last_seq(None, get_turn_hub()) == 0


class TestDialogReplayFilter:
    """回答済み・タイムアウト済みの dialog_request を再生しない。

    実機(2026-12-01)で発現: 再読込すると、もう答えたダイアログが
    「応答待ち」として全部積まれ、押しても 404 になり解決不能になった。
    UI 側の answered 集合はページ内でしか効かないので、サーバーが落とす。
    """

    @pytest.mark.asyncio
    async def test_pending_dialog_is_replayed(self):
        hub = get_turn_hub()
        hub.publish_synthetic("test_persona", {"type": "dialog_request", "id": "d1", "method": "select"})
        q = hub.subscribe("test_persona")
        bridge = MagicMock()
        bridge.is_dialog_pending.return_value = True
        try:
            with patch("nous.application.chat.pi_rpc_bridge.get_bridge", return_value=bridge):
                req = MagicMock()
                req.is_disconnected = AsyncMock(return_value=False)
                gen = chat_event_stream(req, "test_persona", last_seq=0)
                item = await asyncio.wait_for(gen.__anext__(), timeout=2)
                assert "dialog_request" in item
                await gen.aclose()
        finally:
            hub.unsubscribe("test_persona", q)

    @pytest.mark.asyncio
    async def test_answered_dialog_is_not_replayed(self):
        hub = get_turn_hub()
        hub.publish_synthetic("test_persona", {"type": "dialog_request", "id": "d1", "method": "select"})
        hub.publish("test_persona", 'data: {"type": "done"}\n\n')
        q = hub.subscribe("test_persona")
        bridge = MagicMock()
        bridge.is_dialog_pending.return_value = False
        try:
            with patch("nous.application.chat.pi_rpc_bridge.get_bridge", return_value=bridge):
                req = MagicMock()
                req.is_disconnected = AsyncMock(return_value=False)
                gen = chat_event_stream(req, "test_persona", last_seq=0)
                item = await asyncio.wait_for(gen.__anext__(), timeout=2)
                assert "dialog_request" not in item
                assert '"done"' in item
                await gen.aclose()
        finally:
            hub.unsubscribe("test_persona", q)
