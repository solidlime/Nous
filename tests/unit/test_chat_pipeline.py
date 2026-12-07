"""tests/unit/test_chat_pipeline.py — パイプライン各ステップのユニットテスト。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

import pytest

from nous.application.chat.events import (
    DebugInfoSSE,
    DoneSSE,
    ErrorSSE,
    TextDeltaSSE,
    ToolCallSSE,
    ToolResultSSE,
)
from nous.application.chat.pipeline.context import ChatTurnContext
from nous.application.chat.pipeline.prepare import _compute_recency_decay
from nous.domain.shared.result import Success

if TYPE_CHECKING:
    from nous.application.chat.session_store import TreeSessionWindow
    from nous.domain.config.chat_config import ChatConfig

# --- Events ---


class TestSSEEvents:
    def test_text_delta_sse(self):
        ev = TextDeltaSSE(content="hello")
        s = ev.to_sse()
        assert s.startswith("data: ")
        assert '"type": "text_delta"' in s
        assert '"hello"' in s

    def test_tool_call_sse(self):
        ev = ToolCallSSE(name="memory_create", input={"content": "x"}, id="tc1")
        s = ev.to_sse()
        assert '"type": "tool_call"' in s
        assert "memory_create" in s

    def test_tool_result_sse(self):
        ev = ToolResultSSE(name="memory_create", result={"status": "ok"}, id="tc1")
        s = ev.to_sse()
        assert '"type": "tool_result"' in s

    def test_done_sse(self):
        ev = DoneSSE()
        s = ev.to_sse()
        assert '"type": "done"' in s
        assert "completed" in s

    def test_error_sse(self):
        ev = ErrorSSE(message="oops")
        s = ev.to_sse()
        assert '"type": "error"' in s
        assert "oops" in s

    def test_debug_info_sse(self):
        ev = DebugInfoSSE(data={"key": "val"})
        s = ev.to_sse()
        assert '"type": "debug_info"' in s
        assert "val" in s


# --- ChatTurnContext ---


class TestChatTurnContext:
    def test_defaults(self):
        ctx = ChatTurnContext(session_id="s1", user_message="hello")
        assert ctx.system_prompt == ""
        assert ctx.full_response == ""
        assert ctx.tool_call_count == 0
        assert ctx.messages == []
        assert ctx.tool_calls_log == []

    def test_session_and_message_set(self):
        ctx = ChatTurnContext(session_id="abc", user_message="test message")
        assert ctx.session_id == "abc"
        assert ctx.user_message == "test message"


# --- EmotionDecay ---


class TestComputeEmotionDecay:
    def test_zero_intensity_no_decay(self):
        """Zero intensity → no decay needed, returns (emotion, 0.0)."""
        from nous.domain.persona.emotion_decay import compute_emotion_decay

        _, result = compute_emotion_decay(intensity=0.0, elapsed_hours=10)
        assert result == 0.0

    def test_decay_after_elapsed(self):
        """intensity=0.8, elapsed=48h → effective_half_life=24*0.8=19.2h."""
        from nous.domain.persona.emotion_decay import compute_emotion_decay

        _, result = compute_emotion_decay(intensity=0.8, elapsed_hours=48.0)
        assert result > 0.0
        assert result < 0.8  # decayed
        # effective_half_life = 24 * max(0.3, 0.8) = 19.2h
        # factor = 0.5^(48/19.2) = 0.5^2.5 ≈ 0.1768
        # result = 0.8 * 0.1768 ≈ 0.1414
        assert 0.13 <= result <= 0.15

    def test_no_change_for_zero_elapsed(self):
        """Zero elapsed → decay returns (emotion, 0.0)."""
        from nous.domain.persona.emotion_decay import compute_emotion_decay

        _, result = compute_emotion_decay(intensity=0.8, elapsed_hours=0)
        assert result == 0.0

    def test_high_intensity_persists_longer(self):
        """Higher intensity (0.9) decays slower than lower intensity (0.3) over same period."""
        from nous.domain.persona.emotion_decay import compute_emotion_decay

        _, high = compute_emotion_decay(intensity=0.9, elapsed_hours=48.0)
        _, low = compute_emotion_decay(intensity=0.3, elapsed_hours=48.0)
        # high: effective_half_life = 24*0.9 = 21.6h, result ≈ 0.1931
        # low:  effective_half_life = 24*0.3 = 7.2h,  result ≈ 0.0030
        assert high > low
        assert high > 0.15  # well preserved
        assert low < 0.01  # almost gone

    def test_min_cap_prevents_instant_decay(self):
        """intensity=0.05 (below cap=0.3) uses min effective_half_life to avoid vanishing instantly."""
        from nous.domain.persona.emotion_decay import compute_emotion_decay

        _, result = compute_emotion_decay(intensity=0.05, elapsed_hours=6.0)
        # Without cap: effective_half_life = 24*0.05 = 1.2h
        #   factor = 0.5^(6/1.2) = 0.5^5 = 0.03125 → result ≈ 0.0016
        # With cap: effective_half_life = 24*0.3 = 7.2h
        #   factor = 0.5^(6/7.2) ≈ 0.560 → result ≈ 0.028
        assert result > 0.01  # cap prevents near-zero result
        assert result < 0.8

    def test_custom_half_life_affects_decay_rate(self):
        """Custom half_life_hours changes decay rate proportionally."""
        from nous.domain.persona.emotion_decay import compute_emotion_decay

        # Same intensity and elapsed, different half-life
        _, fast = compute_emotion_decay(intensity=0.8, elapsed_hours=48.0, half_life_hours=12.0)
        _, slow = compute_emotion_decay(intensity=0.8, elapsed_hours=48.0, half_life_hours=48.0)
        # Shorter half-life → more decay → lower value
        assert fast < slow
        # fast: effective_half_life = 12*0.8 = 9.6h, factor = 0.5^(48/9.6) = 0.5^5 = 0.03125
        #   result = 0.8 * 0.03125 ≈ 0.025
        assert 0.02 <= fast <= 0.03
        # slow: effective_half_life = 48*0.8 = 38.4h, factor = 0.5^(48/38.4) = 0.5^1.25 ≈ 0.420
        #   result = 0.8 * 0.420 ≈ 0.336
        assert 0.30 <= slow <= 0.37

    def test_custom_half_life_via_kwarg(self):
        """Custom half_life_hours can be passed as keyword argument."""
        from nous.domain.persona.emotion_decay import compute_emotion_decay

        _, result = compute_emotion_decay(intensity=0.5, elapsed_hours=24.0, half_life_hours=6.0)
        # effective_half_life = 6 * max(0.3, 0.5) = 6 * 0.5 = 3.0h
        # factor = 0.5^(24/3) = 0.5^8 = 0.0039
        # result = 0.5 * 0.0039 ≈ 0.00195
        assert result < 0.01  # very decayed with short half-life

    def test_custom_half_life_apply_if_needed(self):
        """apply_emotion_decay_if_needed passes half_life_hours through to compute."""
        from nous.domain.persona.emotion_decay import compute_emotion_decay

        # With very long half-life, decay should be minimal
        _, long_hl = compute_emotion_decay(intensity=0.9, elapsed_hours=48.0, half_life_hours=240.0)
        # effective_half_life = 240 * 0.9 = 216h
        # factor = 0.5^(48/216) ≈ 0.851
        # result = 0.9 * 0.851 ≈ 0.766
        assert long_hl > 0.7  # well preserved
        # Compare with default (24h) — default decays much more
        _, default_hl = compute_emotion_decay(intensity=0.9, elapsed_hours=48.0)
        assert long_hl > default_hl


# --- ToolRegistry ---


class TestToolRegistry:
    def test_builtin_tools_only(self):
        from nous.application.chat.tools.registry import ToolRegistry
        from nous.infrastructure.llm.base import ToolDefinition

        tools = [ToolDefinition(name="t1", description="d1", input_schema={})]
        reg = ToolRegistry(tools, mcp_pool=None)
        assert len(reg.get_all_tools()) == 1
        assert reg.get_all_tools()[0].name == "t1"

    def test_mcp_tool_detection(self):
        from nous.application.chat.tools.registry import ToolRegistry

        reg = ToolRegistry([], mcp_pool=None)
        assert reg.is_mcp_tool("server__tool") is True
        assert reg.is_mcp_tool("memory_create") is False

    def test_truncate_result(self):
        from nous.application.chat.tools.registry import ToolRegistry

        reg = ToolRegistry([], mcp_pool=None)
        result = {"content": "x" * 10000}
        truncated = reg.truncate_result(result, max_chars=100)
        assert isinstance(truncated, dict)

    def test_truncate_result_image_base64_replaced(self):
        """content_base64 should be replaced with compact image reference."""
        from nous.application.chat.tools.registry import ToolRegistry

        reg = ToolRegistry([], mcp_pool=None)
        b64_data = "iVBORw0KGgo" + "A" * (200 * 1024)  # ~200KB base64
        result = {
            "content": "some text result",
            "content_base64": b64_data,
            "content_type": "image/png",
        }
        truncated = reg.truncate_result(result, max_chars=10000)
        # content_base64 が参照文字列に置換されている
        assert truncated["content_base64"].startswith("[image: ")
        assert "KB" in truncated["content_base64"]
        assert "image/png" in truncated["content_base64"]
        # content_type は維持
        assert truncated["content_type"] == "image/png"
        # 参照文字列はコンパクト (生base64 <> 参照でサイズ差を確認)
        assert len(truncated["content_base64"]) < 200

    def test_truncate_result_artifacts_replaced(self):
        """artifacts entries should each be replaced with image reference."""
        from nous.application.chat.tools.registry import ToolRegistry

        reg = ToolRegistry([], mcp_pool=None)
        result = {
            "stdout": "execution ok",
            "artifacts": [
                "iVBORw0KGgo" + "B" * 50000,
                "iVBORw0KGgo" + "C" * 30000,
            ],
        }
        truncated = reg.truncate_result(result, max_chars=10000)
        assert len(truncated["artifacts"]) == 2
        for ref in truncated["artifacts"]:
            assert ref.startswith("[image: ")
            assert "KB" in ref
            assert "image/png" in ref

    def test_truncate_result_both_image_fields_replaced(self):
        """Both content_base64 and artifacts are replaced."""
        from nous.application.chat.tools.registry import ToolRegistry

        reg = ToolRegistry([], mcp_pool=None)
        result = {
            "content": "has both image types",
            "content_base64": "iVBORw0KGgo" + "D" * 20000,
            "content_type": "image/jpeg",
            "artifacts": ["iVBORw0KGgo" + "E" * 10000],
        }
        truncated = reg.truncate_result(result, max_chars=10000)
        assert truncated["content_base64"].startswith("[image: ")
        assert "image/jpeg" in truncated["content_base64"]
        assert len(truncated["artifacts"]) == 1
        assert truncated["artifacts"][0].startswith("[image: ")

    def test_truncate_result_image_text_truncated(self):
        """Text part should still be truncated even when images present."""
        from nous.application.chat.tools.registry import ToolRegistry

        reg = ToolRegistry([], mcp_pool=None)
        result = {
            "content": "x" * 10000,
            "content_base64": "iVBORw0KGgo",
            "content_type": "image/png",
        }
        truncated = reg.truncate_result(result, max_chars=100)
        assert truncated["content"].endswith("... [truncated]")
        assert truncated["content_base64"].startswith("[image: ")

    def test_truncate_result_data_uri_prefix(self):
        """content_base64 with data:image/...;base64, prefix is handled."""
        from nous.application.chat.tools.registry import ToolRegistry

        reg = ToolRegistry([], mcp_pool=None)
        raw_b64 = "iVBORw0KGgo" + "F" * 10000
        data_uri = f"data:image/webp;base64,{raw_b64}"
        result = {
            "content": "data uri style",
            "content_base64": data_uri,
        }
        truncated = reg.truncate_result(result, max_chars=10000)
        assert truncated["content_base64"].startswith("[image: ")
        assert "image/webp" in truncated["content_base64"]


# ──────────────────────────────────────────────
# PrepareStep — _compute_recency_decay
# ──────────────────────────────────────────────


class TestComputeRecencyDecay:
    """Tests for _compute_recency_decay()."""

    def test_none_created_at_returns_half(self):
        """When created_at is None, return 0.5 (default half-life decay)."""
        result = _compute_recency_decay(None)
        assert result == 0.5

    def test_tz_naive_created_at(self):
        """A timezone-naive datetime should be handled (converted to UTC)."""
        naive_dt = datetime.now().replace(tzinfo=None) - timedelta(days=1)
        result = _compute_recency_decay(naive_dt)
        assert 0.0 < result < 1.0

    def test_tz_aware_created_at(self):
        """A timezone-aware datetime should work directly."""
        aware_dt = datetime.now(UTC) - timedelta(days=1)
        result = _compute_recency_decay(aware_dt)
        assert 0.0 < result < 1.0

    def test_future_date_clamps_to_zero(self):
        """Created_at in the future should result in days_elapsed=0 → exp(0)=1."""
        future = datetime.now(UTC) + timedelta(days=365)
        result = _compute_recency_decay(future)
        assert result == 1.0

    def test_recent_memory_higher_than_old(self):
        """A very recent memory should have higher recency than a very old one."""
        recent = datetime.now(UTC) - timedelta(hours=1)
        old = datetime.now(UTC) - timedelta(days=30)
        recent_decay = _compute_recency_decay(recent)
        old_decay = _compute_recency_decay(old)
        assert recent_decay > old_decay


# ──────────────────────────────────────────────
# PrepareStep — _build_context_section tier structure
# ──────────────────────────────────────────────


class TestBuildContextSectionLightMode:
    """_build_context_section should skip heavy sections in light/aggressive mode."""

    @pytest.mark.asyncio
    async def test_light_mode_skips_heavy_sections(self):
        """compress_mode='light' should skip reflection, mental model, session summary, emotion history."""
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.prepare import _build_context_section

        ctx = MagicMock()
        ctx.persona = "test"
        ctx.memory_service = MagicMock()
        ctx.persona_service = MagicMock()
        ctx.equipment_service = MagicMock()

        # State with minimal data to trigger tiers
        state = MagicMock()
        state.last_conversation_time = None
        state.emotion = None
        state.mental_state = None
        state.physical_state = None
        state.environment = None
        state.relationship_status = None
        state.user_info = {}
        state.persona_info = {}
        state.fatigue = None
        state.pain = None
        state.arousal = None

        result = "\n".join(await _build_context_section(ctx, state, compress_mode="light"))
        # 見出し・タグは廃止（レイアウトは injection.build_injection_block の責務）
        assert "【現在の状態】" not in result
        assert "<current_state>" not in result
        # Should not call emotion history
        ctx.persona_service.get_emotion_history.assert_not_called()
        # Light mode should not fetch heavy sections (reflection, mental_model, session_summary)
        for call_args in ctx.memory_service.get_by_tags.call_args_list:
            tags = call_args[0][0]
            assert "reflection" not in tags
            assert "mental_model" not in tags
            assert "session_summary" not in tags


class TestBuildContextSectionNormalMode:
    """_build_context_section should include heavy sections in auto/normal mode."""

    @pytest.mark.asyncio
    async def test_normal_mode_includes_all_sections(self):
        """compress_mode='auto' should attempt to fetch all sections."""
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.prepare import _build_context_section
        from nous.domain.shared.result import Success

        ctx = MagicMock()
        ctx.persona = "test"
        ctx.memory_service = MagicMock()
        ctx.memory_service.get_by_tags.return_value = Success([])
        ctx.persona_service = MagicMock()
        ctx.persona_service.get_emotion_history.return_value = Success([])
        ctx.equipment_service = MagicMock()
        ctx.equipment_service.get_equipment.return_value = Success({})

        state = MagicMock()
        state.last_conversation_time = None
        state.emotion = None
        state.mental_state = None
        state.physical_state = None
        state.environment = None
        state.relationship_status = None
        state.user_info = {}
        state.persona_info = {}
        state.fatigue = None
        state.pain = None
        state.arousal = None

        result = "\n".join(await _build_context_section(ctx, state, compress_mode="auto"))
        assert "身体: " in result


class TestBuildContextSectionTierContent:
    """Verify specific tier content in _build_context_section."""

    @pytest.mark.asyncio
    async def test_tier1_emotion_and_mental_state(self):
        """Tier1 should include emotion and mental state when present."""
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.prepare import _build_context_section

        ctx = MagicMock()
        ctx.persona = "test"
        ctx.memory_service = MagicMock()
        ctx.memory_service.get_by_tags.return_value = MagicMock()
        ctx.memory_service.get_by_tags.return_value.is_ok = False
        ctx.persona_service = MagicMock()
        ctx.persona_service.get_emotion_history.return_value = MagicMock()
        ctx.persona_service.get_emotion_history.return_value.is_ok = False
        ctx.equipment_service = MagicMock()
        ctx.equipment_service.get_equipment.return_value = MagicMock()
        ctx.equipment_service.get_equipment.return_value.is_ok = False

        state = MagicMock()
        state.last_conversation_time = None
        state.emotion = "喜び"
        state.emotion_intensity = 0.8
        state.physical_state = None
        state.environment = None
        state.relationship_status = None
        state.user_info = {}
        state.persona_info = {}
        state.fatigue = None
        state.pain = None
        state.arousal = None

        result = "\n".join(await _build_context_section(ctx, state))
        assert "喜び" in result
        assert "強い" in result  # intensity 0.8 > 0.6 → "強い"

    @pytest.mark.asyncio
    async def test_tier2_body_metrics_and_environment(self):
        """Tier2 should include body metrics and environment when present."""
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.prepare import _build_context_section

        ctx = MagicMock()
        ctx.persona = "test"
        ctx.memory_service = MagicMock()
        ctx.memory_service.get_by_tags.return_value = MagicMock()
        ctx.memory_service.get_by_tags.return_value.is_ok = False
        ctx.persona_service = MagicMock()
        ctx.persona_service.get_emotion_history.return_value = MagicMock()
        ctx.persona_service.get_emotion_history.return_value.is_ok = False
        ctx.equipment_service = MagicMock()
        ctx.equipment_service.get_equipment.return_value = MagicMock()
        ctx.equipment_service.get_equipment.return_value.is_ok = False

        state = MagicMock()
        state.last_conversation_time = None
        state.emotion = None
        state.mental_state = None
        state.physical_state = "少し疲れた"
        state.fatigue = 0.8
        state.pain = 0.0
        state.arousal = 0.3
        state.environment = "自室"
        state.relationship_status = None
        state.user_info = {}
        state.persona_info = {}
        state.equipped_items = None

        result = "\n".join(await _build_context_section(ctx, state))
        assert "身体:" in result
        assert "疲労" in result
        assert "自室" in result

    @pytest.mark.asyncio
    async def test_tier2_user_info_and_persona_info(self):
        """Tier2 should include user_info and persona_info."""
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.prepare import _build_context_section

        ctx = MagicMock()
        ctx.persona = "test"
        ctx.memory_service = MagicMock()
        ctx.memory_service.get_by_tags.return_value = MagicMock()
        ctx.memory_service.get_by_tags.return_value.is_ok = False
        ctx.persona_service = MagicMock()
        ctx.persona_service.get_emotion_history.return_value = MagicMock()
        ctx.persona_service.get_emotion_history.return_value.is_ok = False
        ctx.equipment_service = MagicMock()
        ctx.equipment_service.get_equipment.return_value = MagicMock()
        ctx.equipment_service.get_equipment.return_value.is_ok = False

        state = MagicMock()
        state.last_conversation_time = None
        state.emotion = None
        state.mental_state = None
        state.physical_state = None
        state.fatigue = None
        state.pain = None
        state.arousal = None
        state.environment = None
        state.relationship_status = None
        state.user_info = {"name": "Taro", "age": "30"}
        state.persona_info = {
            "role": "assistant",
            "goals": "hidden_goal",
            "handover:nous": "前回の栞",
        }

        result = "\n".join(await _build_context_section(ctx, state))
        assert "相手: Taro" in result
        assert "ペルソナ情報:" not in result  # 見出し廃止 → メモ: 1 行へ
        assert "メモ: assistant" in result
        # handover: は session_begin 専用（毎ターンの system prompt には出さない）
        assert "前回の栞" not in result
        # goals should be filtered out (in _hidden set)
        assert "hidden_goal" not in result


class TestEmotionTrendNarrative:
    """感情推移がナラティブ化されること（context_loader → build_emotion_trend_narrative）。"""

    def _make_ctx(self, records):
        from unittest.mock import MagicMock

        from nous.domain.shared.result import Failure, Success

        ctx = MagicMock()
        ctx.persona = "test"
        ctx.memory_service = MagicMock()
        ctx.memory_service.get_by_tags.return_value = Failure("not found")
        ctx.persona_service = MagicMock()
        ctx.persona_service.get_emotion_history.return_value = Success(records)
        ctx.equipment_service = MagicMock()
        ctx.equipment_service.get_equipment.return_value = Failure("not found")
        return ctx

    def _make_state(self, emotion):
        from unittest.mock import MagicMock

        state = MagicMock()
        state.last_conversation_time = None
        state.emotion = emotion
        state.emotion_intensity = 0.5
        state.mental_state = None
        state.physical_state = None
        state.environment = None
        state.relationship_status = None
        state.user_info = {}
        state.persona_info = {}
        state.fatigue = None
        state.pain = None
        state.arousal = None
        return state

    @pytest.mark.asyncio
    async def test_emotion_trend_transition_narrative(self):
        from datetime import datetime, timedelta

        from nous.application.chat.pipeline.prepare import _build_context_section
        from nous.domain.persona.entities import EmotionRecord

        records = [
            EmotionRecord(emotion="平和", timestamp=datetime.now() - timedelta(hours=3), context="通常"),
            EmotionRecord(emotion="好奇心", timestamp=datetime.now() - timedelta(hours=1), context="強"),
        ]
        ctx = self._make_ctx(records)
        state = self._make_state("喜び")  # prev(好奇心) != 喜び → 移行ナラティブ

        result = "\n".join(await _build_context_section(ctx, state))

        assert "感情の流れ:" in result
        line = [ln for ln in result.splitlines() if "感情の流れ:" in ln][0]
        assert "まず 好奇心（強）を感じ" in line
        assert "その後 喜びへ移った" in line
        assert "いまは 喜び（やや強い）が続いている。" in line
        # 矢印列は廃止
        assert " → " not in line

    @pytest.mark.asyncio
    async def test_emotion_trend_no_narrative_without_change(self):
        """前回と同じ感情・同ラベル強度ならナラティブ自体が出ない（既存挙動の維持）。"""
        from datetime import datetime, timedelta

        from nous.application.chat.pipeline.prepare import _build_context_section
        from nous.domain.persona.entities import EmotionRecord

        records = [
            EmotionRecord(emotion="喜び", timestamp=datetime.now() - timedelta(hours=3), context="通常"),
            EmotionRecord(emotion="喜び", timestamp=datetime.now() - timedelta(hours=1), context="強"),
        ]
        ctx = self._make_ctx(records)
        state = self._make_state("喜び")

        result = "\n".join(await _build_context_section(ctx, state))
        assert "感情の流れ:" not in result


class TestDecayNoteInContextSection:
    """decay_note が Tier 2（身体・環境）ブロックに出力されること。"""

    @pytest.mark.asyncio
    async def test_decay_note_appears_in_tier2(self):
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.prepare import _build_context_section
        from nous.domain.persona.entities import PersonaState

        note = "2時間の間に、joyの感情は減衰した（現在の強度: 0.4）\n3時間の経過で fatigue 40%→55% に上昇"
        state = PersonaState(persona="t", fatigue=0.55)
        result = "\n".join(await _build_context_section(MagicMock(), state, compress_mode="light", decay_note=note))
        assert "状態変化" in result and "fatigue 40%→55% に上昇" in result
        assert result.index("状態変化") < result.index("身体: ")  # 状態変化は身体計測の直前

    @pytest.mark.asyncio
    async def test_no_decay_note_no_section(self):
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.prepare import _build_context_section
        from nous.domain.persona.entities import PersonaState

        result = "\n".join(await _build_context_section(MagicMock(), PersonaState(persona="t"), compress_mode="light"))
        assert "状態変化" not in result


class TestPrepareStepBodyDecayNote:
    """PrepareStep.run: 身体減衰の前後差分が decay_note に連結されること。"""

    async def _run(self, after_fatigue):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch

        from nous.application.chat.pipeline import prepare as prepare_mod
        from nous.application.chat.pipeline.context import ChatTurnContext
        from nous.application.chat.pipeline.prepare import PrepareStep
        from nous.domain.persona.entities import PersonaState
        from nous.domain.shared.result import Success
        from nous.domain.shared.time_utils import get_now

        state = PersonaState(persona="t", fatigue=0.4, last_conversation_time=get_now() - timedelta(hours=3))

        async def body_decay(_ctx, _persona, s):
            s.fatigue = after_fatigue
            return s

        ctx = MagicMock()
        ctx.persona = "t"
        ctx.persona_service.get_context.return_value = Success(state)
        session = cast("TreeSessionWindow", SimpleNamespace(pending_memory_task=None, _messages=[]))
        turn_ctx = ChatTurnContext(session_id="s", user_message="hi")
        config = cast(
            "ChatConfig",
            SimpleNamespace(
                context_compression_mode="light",
                memory_preload_count=0,
                episode_search_enabled=False,
                show_message_timestamps=False,
                memory_digest_count=0,
            ),
        )
        note = "2時間の間に、joyの感情は減衰した（現在の強度: 0.4）"
        section: tuple[str, str] = ("", "")
        real_build = prepare_mod._build_context_section

        async def _capture(*args, **kwargs):
            nonlocal section
            section = await real_build(*args, **kwargs)
            return section

        with (
            patch("nous.api.mcp._tools_helpers._apply_emotion_decay", AsyncMock(return_value=(state, note))),
            patch("nous.api.mcp._tools_helpers._apply_body_decay", side_effect=body_decay),
            patch("nous.api.mcp._tools_helpers._apply_relationship_decay", AsyncMock(return_value="")),
            patch("nous.application.chat.pipeline.prepare._search_memories", AsyncMock(return_value=("", {}, []))),
            patch("nous.application.chat.pipeline.prepare._build_context_section", side_effect=_capture),
        ):
            await PrepareStep().run(ctx, session, turn_ctx, config)
        return section

    @pytest.mark.asyncio
    async def test_body_decay_delta_line_appended(self):
        section = "\n".join(await self._run(0.55))
        assert "3時間" in section and "fatigue 40%→55% に上昇" in section
        assert "joyの感情は減衰した" in section  # 感情ノートと連結済み

    @pytest.mark.asyncio
    async def test_no_delta_no_body_line(self):
        section = "\n".join(await self._run(0.405))  # 差分 < 0.01 → ノートなし
        assert "上昇" not in section and "40%→" not in section


class TestPrepareStepTimeContext:
    """``show_message_timestamps`` は UI の表示設定であって LLM の時計を止めない."""

    @pytest.mark.asyncio
    async def test_time_context_present_even_when_timestamps_hidden(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch

        from nous.application.chat.pipeline.context import ChatTurnContext
        from nous.application.chat.pipeline.prepare import PrepareStep
        from nous.domain.persona.entities import PersonaState
        from nous.domain.shared.result import Success
        from nous.domain.shared.time_utils import get_now

        state = PersonaState(persona="t", last_conversation_time=get_now() - timedelta(hours=3))
        ctx = MagicMock()
        ctx.persona = "t"
        ctx.persona_service.get_context.return_value = Success(state)
        session = cast("TreeSessionWindow", SimpleNamespace(pending_memory_task=None, _messages=[]))
        turn_ctx = ChatTurnContext(session_id="s", user_message="hi")
        config = cast(
            "ChatConfig",
            SimpleNamespace(
                context_compression_mode="light",
                memory_preload_count=0,
                episode_search_enabled=False,
                show_message_timestamps=False,  # ← 表示はオフでも…
                memory_digest_count=0,
            ),
        )
        with (
            patch("nous.api.mcp._tools_helpers._apply_emotion_decay", AsyncMock(return_value=(state, ""))),
            patch("nous.api.mcp._tools_helpers._apply_body_decay", AsyncMock(return_value=state)),
            patch("nous.api.mcp._tools_helpers._apply_relationship_decay", AsyncMock(return_value="")),
            patch("nous.application.chat.pipeline.prepare._search_memories", AsyncMock(return_value=("", {}, []))),
        ):
            await PrepareStep().run(ctx, session, turn_ctx, config)

        assert turn_ctx.time_context and "<" not in turn_ctx.time_context  # ← 時計は渡す（タグは注入側）


# ──────────────────────────────────────────────
# ──────────────────────────────────────────────
# サンプリング内部化 — temperature は config 固定値・top_p は送らない
# ──────────────────────────────────────────────


# ──────────────────────────────────────────────
# 揮発ブロック — [NOUS CONTEXT] 合成 user メッセージ（Part B）
# ──────────────────────────────────────────────


# ──────────────────────────────────────────────
# Reasoning — reasoning_effort propagation (R6)
# ──────────────────────────────────────────────


# ──────────────────────────────────────────────
# TA05: Timestamp Injection — show_message_timestamps
# ──────────────────────────────────────────────


# ──────────────────────────────────────────────
# PrepareStep — _build_time_context
# ──────────────────────────────────────────────


class TestBuildTimeContext:
    """_build_time_context() の出力検証"""

    def test_output_structure(self):
        """1 行ラベル（タグも内部参照注記も付けない。注入時の体裁は injection.py の責務）"""
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.prepare import _build_time_context

        state = MagicMock()
        state.last_conversation_time = None
        result = _build_time_context(state)
        import re

        assert re.fullmatch(
            r"\d{4}-\d{2}-\d{2} \d{2}:\d{2} / (月|火|水|木|金|土|日)曜日 (深夜|早朝|朝|昼|午後|夕方|夜)",
            result,
        )
        assert "<" not in result

    def test_contains_now_and_weekday(self):
        """出力に日付・時刻と曜日が含まれる"""
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.prepare import _build_time_context

        state = MagicMock()
        state.last_conversation_time = None
        result = _build_time_context(state)
        assert result.split(" / ")[0].count(":") == 1  # HH:MM
        assert any(d in result for d in ["月曜日", "火曜日", "水曜日", "木曜日", "金曜日", "土曜日", "日曜日"])

    def test_no_gap_when_no_last_conversation(self):
        """last_conversation_time が None の場合、ギャップ表示なし"""
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.prepare import _build_time_context

        state = MagicMock()
        state.last_conversation_time = None
        result = _build_time_context(state)
        assert "ぶり" not in result

    def test_gap_shows_only_above_15min(self):
        """15分未満の経過時間ではギャップ表示が出ない"""
        from datetime import timedelta
        from unittest.mock import MagicMock, patch
        from zoneinfo import ZoneInfo

        from nous.application.chat.pipeline.prepare import _build_time_context

        fixed_now = datetime(2025, 6, 15, 14, 30, 0, tzinfo=ZoneInfo("Asia/Tokyo"))
        recent_conv = fixed_now - timedelta(minutes=10)

        state2 = MagicMock()
        state2.last_conversation_time = recent_conv

        with patch("nous.application.chat.pipeline.context_loader.get_now", return_value=fixed_now):
            result = _build_time_context(state2)
        # 10min < 15min threshold → no gap
        assert "ぶり" not in result


class TestGapClassification:
    """_classify_gap() の境界値テスト"""

    def test_same_session(self):
        from nous.application.chat.pipeline.prepare import _classify_gap

        assert _classify_gap(0.0) == ""
        assert _classify_gap(0.1) == "SAME_SESSION"
        assert _classify_gap(0.24) == "SAME_SESSION"

    def test_boundary_same_to_short(self):
        from nous.application.chat.pipeline.prepare import _classify_gap

        assert _classify_gap(0.24) == "SAME_SESSION"
        assert _classify_gap(0.26) == "SHORT_BREAK"

    def test_boundary_short_to_extended(self):
        from nous.application.chat.pipeline.prepare import _classify_gap

        assert _classify_gap(2.9) == "SHORT_BREAK"
        assert _classify_gap(3.1) == "EXTENDED_BREAK"

    def test_boundary_extended_to_next_day(self):
        from nous.application.chat.pipeline.prepare import _classify_gap

        assert _classify_gap(23.9) == "EXTENDED_BREAK"
        assert _classify_gap(24.1) == "FEW_DAYS"

    def test_long_absence(self):
        from nous.application.chat.pipeline.prepare import _classify_gap

        assert _classify_gap(168) == "LONG_ABSENCE"  # 7 days → LONG_ABSENCE
        assert _classify_gap(169) == "LONG_ABSENCE"

    def test_very_long_absence(self):
        from nous.application.chat.pipeline.prepare import _classify_gap

        assert _classify_gap(720) == "VERY_LONG_ABSENCE"  # 30 days → VERY_LONG_ABSENCE
        assert _classify_gap(1000) == "VERY_LONG_ABSENCE"


class TestEmotionDecayNoteNaturalLanguage:
    """衰退通知の自然言語フォーマット検証"""

    def test_no_debug_format(self):
        """出力がデバッグログ形式（(0.80) のような数値付き）でないこと"""
        from nous.api.mcp._tools_helpers import _format_emotion_decay_note
        from nous.domain.persona.emotion_decay import EmotionDecayResult

        result = EmotionDecayResult(
            before_emotion="happy",
            before_intensity=0.80,
            after_emotion="happy",
            after_intensity=0.45,
            elapsed_hours=48.0,
        )
        note = _format_emotion_decay_note(result)
        assert "(" not in note  # no debug parenthetical format
        assert "→" not in note  # no debug arrow format
        assert "faded" not in note  # no English debug term

    def test_neutralization_uses_different_phrasing(self):
        """完全減衰時と部分減衰時で異なる表現を使う"""
        from nous.api.mcp._tools_helpers import _format_emotion_decay_note
        from nous.domain.persona.emotion_decay import EmotionDecayResult

        # 完全減衰 (after == neutral, intensity == 0)
        neutralized = EmotionDecayResult(
            before_emotion="anger",
            before_intensity=0.7,
            after_emotion="neutral",
            after_intensity=0.0,
            elapsed_hours=48.0,
        )
        note_neutral = _format_emotion_decay_note(neutralized)
        assert "消失した" in note_neutral

        # 部分減衰 (same emotion, reduced intensity)
        partial = EmotionDecayResult(
            before_emotion="joy",
            before_intensity=0.9,
            after_emotion="joy",
            after_intensity=0.3,
            elapsed_hours=24.0,
        )
        note_partial = _format_emotion_decay_note(partial)
        assert "減衰した" in note_partial
        assert "消失した" not in note_partial


# ──────────────────────────────────────────────
# Task 5: §1 digest / §2 recall query / §3 trim 順序 / task_state / tz
# ──────────────────────────────────────────────


class TestBuildRecallQuery:
    """_build_recall_query(): 直近 user 発言 最大3件結合・800字上限。"""

    def test_build_recall_query_joins_recent_user_messages(self):
        from types import SimpleNamespace

        from nous.application.chat.pipeline.prepare import _build_recall_query

        session = SimpleNamespace(
            _messages=[
                {"role": "user", "content": "u1"},
                {"role": "assistant", "content": "a1"},
                {"role": "user", "content": "u2"},
                {"role": "user", "content": "u3"},
                {"role": "user", "content": "u4"},
            ]
        )
        q = _build_recall_query(session, "u5")
        # 5件あるので古い u1, u2 は落ちる（新しい方から3件）
        assert "u1" not in q and "u2" not in q
        assert "u3" in q and "u4" in q and "u5" in q
        # 現在メッセージが履歴末尾と同じなら重複追加しない
        session2 = SimpleNamespace(_messages=[{"role": "user", "content": "u5"}])
        assert _build_recall_query(session2, "u5") == "u5"

    def test_build_recall_query_caps_at_800_chars_newest_side(self):
        from types import SimpleNamespace

        from nous.application.chat.pipeline.prepare import _build_recall_query

        big = "x" * 400
        session = SimpleNamespace(
            _messages=[
                {"role": "user", "content": big},
                {"role": "user", "content": big},
                {"role": "user", "content": big},
            ]
        )
        current = "y" * 400
        q = _build_recall_query(session, current)
        assert len(q) == 800
        # 新しい方から採用: 末尾は現在メッセージの末尾
        assert q.endswith(current[-100:])


class TestBuildDigest:
    """_build_digest(): 無効化・フォーマット・例外握り。"""

    def _ctx_with(self, memories):
        from unittest.mock import MagicMock

        ctx = MagicMock()
        ctx.memory_service.get_recent.return_value = Success(memories)
        return ctx

    def test_build_digest_returns_empty_when_disabled(self):
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.prepare import _build_digest

        config = MagicMock()
        config.memory_digest_count = 0
        assert _build_digest(MagicMock(), config) == ""

    def test_build_digest_formats_recent_memories(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.prepare import _build_digest

        mem = SimpleNamespace(key="m1", content="テスト記憶です", updated_at=datetime.now(UTC) - timedelta(hours=2))
        ctx = self._ctx_with([mem])
        digest = _build_digest(ctx, MagicMock(memory_digest_count=5))
        assert digest.startswith("- [2時間前] テスト記憶です")
        assert "h ago" not in digest

    def test_build_digest_swallows_store_failure(self):
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.prepare import _build_digest

        ctx = MagicMock()
        ctx.memory_service.get_recent.side_effect = RuntimeError("db down")
        assert _build_digest(ctx, MagicMock(memory_digest_count=5)) == ""


class TestJournalTodoInjection:
    """Tier3 への journal:todo 注入（#267: task_state から切り替え）。"""

    @pytest.mark.asyncio
    async def test_journal_todo_injected_into_tier3(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from nous.application.chat.pipeline.context_loader import _build_context_section

        ctx = MagicMock()
        ctx.persona = "test"
        ctx.memory_service = MagicMock()

        def fake_get_by_tags(tags):
            if tags == ["journal:todo"]:
                mem = SimpleNamespace(
                    key="ts1", content="Lane A 実装中", tags=["journal:todo"], created_at=datetime.now(UTC)
                )
                return Success([mem])
            return Success([])

        ctx.memory_service.get_by_tags.side_effect = fake_get_by_tags
        ctx.persona_service = MagicMock()
        ctx.persona_service.get_emotion_history.return_value = Success([])
        ctx.equipment_service = MagicMock()
        ctx.equipment_service.get_equipment.return_value = Success({})

        state = MagicMock()
        state.last_conversation_time = None
        state.emotion = None
        state.mental_state = None
        state.physical_state = None
        state.environment = None
        state.relationship_status = None
        state.user_info = {}
        state.persona_info = {}
        state.fatigue = None
        state.pain = None
        state.arousal = None

        result = "\n".join(await _build_context_section(ctx, state))
        assert "未了: Lane A 実装中" in result
        assert "Lane A 実装中" in result


# ──────────────────────────────────────────────
# BugFix: inference.py — 重複排除順序 / 継続メッセージ / max_tool_calls=0 / タイムスタンプ共有 / debug dir
# ──────────────────────────────────────────────
