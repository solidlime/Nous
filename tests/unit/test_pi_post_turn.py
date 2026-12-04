"""Pi 経路の後処理（``_pi_post_turn``）と evict 要約の張り付けを固定する。

背景（#203）: 旧パイプラインを消すと一緒に消える後処理を数えたら3つ欠けていた。
evict 時の要約 / 応答の検証 / mental model。3つとも「例外も出ず、ログも出ない」形で
減るので、テストで固定しておかないと消えたことに気づけない。
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nous.application.chat.service import _pi_post_turn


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
    async def test_session_gets_evict_callback_when_summarize_enabled(self) -> None:
        """session_summarize が真なら、セッションに evict_callback が張られる。

        張り付けを忘れると、あふれたターンが要約されないまま消える。
        ここは ``_pi_turn_events`` の冒頭 3 行なので、関数全体を回さずに
        ソースの形で固定する（ターン1回を組み立てるのが重いため）。
        """
        import inspect

        from nous.application.chat import service

        src = inspect.getsource(service.ChatService._pi_turn_events)
        assert "if config.session_summarize:" in src
        assert "session.evict_callback = _evict_cb" in src
        assert "_do_summarize" in src


@pytest.mark.parametrize(
    "marker",
    [
        "session.evict_callback = _evict_cb",
        "await _pi_post_turn(ctx, config, _summary_tasks, full_response)",
    ],
)
def test_wiring_lines_present(marker: str) -> None:
    """配線の実体が消えていないこと（リファクタで落ちたら気づく）。"""
    import inspect

    from nous.application.chat import service

    assert marker in inspect.getsource(service.ChatService._pi_turn_events)
