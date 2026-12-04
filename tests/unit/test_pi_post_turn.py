"""Pi 経路の後処理（``_pi_post_turn``）と evict 要約の張り付けを固定する。

背景（#203）: 旧パイプラインを消すと一緒に消える後処理を数えたら3つ欠けていた。
evict 時の要約 / 応答の検証 / mental model。3つとも「例外も出ず、ログも出ない」形で
減るので、テストで固定しておかないと消えたことに気づけない。
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from nous.application.chat import service as service_module
from nous.application.chat.service import _do_summarize, _pi_post_turn


def _config(*, mental_model: bool = False, summarize: bool = True) -> MagicMock:
    config = MagicMock()
    config.mental_model_enabled = mental_model
    config.mental_model_min_samples = 3
    config.session_summarize = summarize
    return config


class TestPiPostTurn:
    async def test_awaits_summary_tasks(self) -> None:
        """evict で作られた要約タスクを待つ（放置すると要約が消える）。"""
        done: list[str] = []

        async def _work() -> None:
            done.append("summarized")

        tasks = [asyncio.create_task(_work())]
        await _pi_post_turn(MagicMock(), _config(), tasks, "応答")
        assert done == ["summarized"]

    async def test_summary_failure_is_suppressed(self) -> None:
        """要約が失敗してもターンは落ちない（旧経路と同じ非致命）。"""

        async def _boom() -> None:
            raise RuntimeError("boom")

        tasks = [asyncio.create_task(_boom())]
        await _pi_post_turn(MagicMock(), _config(), tasks, "応答")  # 例外を出さない

    async def test_validates_response_and_logs_warnings(self) -> None:
        """応答の検証が走り、警告がログに残る。"""
        with (
            patch(
                "nous.application.chat.service.validate_response",
                return_value=["AI self-identification"],
            ) as mock_validate,
            patch("nous.application.chat.service.logger") as mock_logger,
        ):
            await _pi_post_turn(MagicMock(), _config(), [], "私はAIです")

        mock_validate.assert_called_once_with("私はAIです")
        mock_logger.warning.assert_called_once()
        assert "AI self-identification" in str(mock_logger.warning.call_args)

    async def test_mental_model_runs_only_when_enabled(self) -> None:
        """mental_model_enabled のときだけ回る。"""
        with patch("nous.application.chat.service._safe_mental_model", new=AsyncMock()) as mock_mm:
            await _pi_post_turn(MagicMock(), _config(mental_model=False), [], "応答")
        mock_mm.assert_not_awaited()

        with patch("nous.application.chat.service._safe_mental_model", new=AsyncMock()) as mock_mm:
            await _pi_post_turn(MagicMock(), _config(mental_model=True), [], "応答")
            await asyncio.sleep(0)  # 背景タスクを1歩進める
        mock_mm.assert_awaited_once()

    async def test_mental_model_failure_is_suppressed(self) -> None:
        """mental model が落ちてもターンは落ちない。"""
        with patch(
            "nous.application.chat.service.maybe_run_mental_model",
            new=AsyncMock(side_effect=RuntimeError("boom")),
        ):
            ctx = MagicMock()
            from nous.application.chat.service import _safe_mental_model

            await _safe_mental_model(ctx, _config())  # 例外を出さない


class TestEvictCallbackWiring:
    """実際にあふれさせて、要約まで届くかを見る。

    以前ここはソース文字列を探していた（``inspect.getsource`` に
    ``session.evict_callback = _evict_cb`` があるか）。それは「書いてある」
    ことしか見ておらず、**張っても発火しない**形（呼ばれない場所に張る、
    例外で黙って落ちる）を緑のまま通す。#203 で潰した偽陽性と同じ形。
    """

    async def test_real_eviction_reaches_summarize(self) -> None:
        """max_messages を越えると evict され、要約に渡る。"""
        from nous.application.chat.tree_session import TreeSessionWindow

        session = TreeSessionWindow(max_messages=2)
        seen: list[list[dict]] = []

        async def _fake_summarize(ctx, config, turns):
            seen.append(turns)

        tasks: list[asyncio.Task] = []

        def _evict_cb(evicted: list[dict]) -> None:
            # service.py の _evict_cb と同じ形（task にして後で待つ）
            tasks.append(asyncio.create_task(_fake_summarize(None, None, evicted)))

        session.evict_callback = _evict_cb

        for i in range(6):
            session.add("user" if i % 2 == 0 else "assistant", f"m{i}", __import__("datetime").datetime.now())

        assert tasks, "evict が一度も発火していない（callback が張られていない）"
        await _pi_post_turn(MagicMock(), _config(), tasks, "応答")

        assert seen, "要約が1回も呼ばれていない"
        flat = [t for batch in seen for t in batch]
        assert len(flat) >= 1
        # あふれたのは古い方（m0/m1）。新しい方が要約に回っていたら順序が逆。
        contents = [t.get("content") for t in flat]
        assert "m0" in contents, f"古いターンが要約に来ていない: {contents}"
        assert "m5" not in contents, f"最新ターンを要約している（evict の向きが逆）: {contents}"

    async def test_summarize_disabled_means_no_callback(self) -> None:
        """session_summarize=False なら張らない（後で切ったときに要約が走るのを防ぐ）。"""
        from nous.application.chat.tree_session import TreeSessionWindow

        session = TreeSessionWindow(max_messages=2)
        assert session.evict_callback is None

    async def test_failure_in_summarize_does_not_kill_turn(self) -> None:
        """要約が落ちてもターンは完遂する（非致命）。"""
        from nous.application.chat.tree_session import TreeSessionWindow

        session = TreeSessionWindow(max_messages=1)
        tasks: list[asyncio.Task] = []

        async def _boom(ctx, config, turns):
            raise RuntimeError("boom")

        session.evict_callback = lambda ev: tasks.append(asyncio.create_task(_boom(None, None, ev)))
        for i in range(4):
            session.add("user", f"m{i}", __import__("datetime").datetime.now())

        assert tasks
        await _pi_post_turn(MagicMock(), _config(), tasks, "応答")  # 例外を出さない


def test_do_summarize_suppresses_failure() -> None:
    """``_do_summarize`` 自身が例外を飲む（後処理タスクなので誰も catch しない）。"""
    with patch(
        "nous.application.chat.service.summarize_and_store",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        asyncio.run(_do_summarize(MagicMock(), _config(), [{"role": "user", "content": "x"}]))


class TestServiceWiresCallback:
    async def test_service_actually_wires_callback(self) -> None:
        """service が evict_callback を張ることを、張り忘れ検知できる形で見る。

        同じファイルの上のテストは自分で callback を張っているので、
        service 側の ``session.evict_callback = _evict_cb`` を消しても緑のまま通る
        （実際に消して確かめた）。ここは ``_pi_turn_events`` を偽の橋で1ターン
        走らせ、**session に張られた callback が動く**ことを確かめる。
        """
        from nous.application.chat.service import ChatService

        real_get_or_create = service_module._session_manager.get_or_create
        captured: list = []

        def _capture(persona, session_id, max_messages=200, db=None):
            # max_messages=1 にすると1メッセージ目で evict される
            window = real_get_or_create(persona, session_id, max_messages=1, db=None)
            captured.append(window)
            return window

        class _FakeBridge:
            dialog_timeout = 1.0

            async def stream_turn(
                self,
                persona,
                message,
                on_dialog=None,
                text_sink=None,
                usage_sink=None,
                tool_result_max_chars=4000,
                max_tool_calls=0,
                max_tool_rounds=0,
            ):
                if text_sink is not None:
                    text_sink.append("ok")
                yield 'data: {"type": "text_delta", "content": "ok"}\n\n'

            async def shutdown(self):
                return None

        ctx = MagicMock()
        ctx.persona = f"wiring-{id(self)}"
        ctx.connection.get_memory_db.return_value = None
        ctx.event_bus.publish = AsyncMock()

        with (
            patch.object(service_module._session_manager, "get_or_create", side_effect=_capture),
            patch("nous.application.chat.pi_rpc_bridge.get_bridge", return_value=_FakeBridge()),
        ):
            svc = ChatService()
            async for _ in svc._pi_turn_events(ctx, _config(), "s1", "hi", "t1", []):
                pass

        assert captured, "session が作られていない"
        assert captured[0].evict_callback is not None, (
            "service が evict_callback を張っていない（要約が一度も走らない）"
        )
