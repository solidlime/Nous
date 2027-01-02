"""Track ③: [NOUS CONTEXT] 注入の人間化 test。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from nous.application.memory.recall.context_loader import (
    _build_context_section,
    _build_time_context,
    _score_core_memory,
)
from nous.application.memory.recall.injection import build_injection_block
from nous.domain.config.chat_config import ChatConfig
from nous.domain.persona.body import format_body_narrative
from nous.domain.persona.entities import PersonaState
from nous.domain.shared.result import Success

PERSONA = "herta"


def _config(**kwargs) -> ChatConfig:
    return ChatConfig(persona=PERSONA, system_prompt="あなたは{persona}", enabled_skills=[], **kwargs)


def _make_state():
    state = MagicMock()
    state.emotion = None
    state.last_conversation_time = None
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


def _ctx_with_tops(tops):
    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx.memory_service = MagicMock()
    ctx.memory_service.get_top_by_importance.return_value = Success(tops)
    ctx.memory_service.get_by_tags.return_value = Success([])
    ctx.persona_service = MagicMock()
    ctx.persona_service.get_emotion_history.return_value = Success([])
    ctx.equipment_service = MagicMock()
    ctx.equipment_service.get_equipment.return_value = Success({})
    return ctx


def _mem(content, *, importance=0.5, tags=(), updated_at=None, created_at=None, access_count=0):
    return SimpleNamespace(
        key="k",
        content=content,
        importance=importance,
        tags=list(tags),
        updated_at=updated_at,
        created_at=created_at,
        access_count=access_count,
    )


@pytest.mark.asyncio
async def test_core_memory_demotes_intimate_and_unrelated_on_project_turn():
    now = datetime.now(tz=UTC)
    candidates = [
        _mem("キスした夜の記憶", importance=0.95, tags=["relationship"]),
        _mem("別プロジェクトの作業", importance=0.9, tags=["project:other"]),
        _mem("nous の新しい話", importance=0.5, tags=["project:nous"], updated_at=now, access_count=0),
        _mem("nous のよく引く話", importance=0.5, tags=["project:nous"], updated_at=now, access_count=5),
        _mem("nous の古い話", importance=0.5, tags=["project:nous"], updated_at=now - timedelta(days=30)),
    ]
    state_body, core_body = await _build_context_section(
        _ctx_with_tops(candidates), _make_state(), project="nous", query_text="今日の作業は？"
    )
    assert "キスした夜の記憶" not in core_body
    assert "別プロジェクトの作業" not in core_body
    assert "nous のよく引く話" in core_body
    assert "nous の新しい話" in core_body
    assert "nous の古い話" in core_body
    # アクセス多めが先頭、古い話は新しい話より後
    assert core_body.index("nous のよく引く話") < core_body.index("nous の新しい話")
    assert core_body.index("nous の新しい話") < core_body.index("nous の古い話")


@pytest.mark.asyncio
async def test_build_injection_passes_query_to_reflection_filter():
    """Pi 経路（turn_ctx=None）でも検索クエリが reflection 類似フィルタへ届く。"""
    from nous.api.http.routers.memory import search as search_mod

    queries: list[str] = []

    class _Embedding:
        def encode(self, text, is_query=False):
            if is_query:
                queries.append(text)
            return [1.0, 0.0]

    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx.memory_service = MagicMock()
    ctx.memory_service.get_recent.return_value = Success([])
    ctx.memory_service.get_top_by_importance.return_value = Success([])
    ctx.memory_service.get_by_tags.side_effect = lambda tags, *a, **k: (
        Success([_mem("りんごの味の洞察")]) if "reflection" in tags else Success([])
    )
    ctx.persona_service = MagicMock()
    ctx.persona_service.get_context.return_value = Success(PersonaState(persona=PERSONA))
    ctx.persona_service.get_emotion_history.return_value = Success([])
    ctx.equipment_service = MagicMock()
    ctx.equipment_service.get_equipment.return_value = Success({})
    ctx._embedding = _Embedding()

    injection = await search_mod._build_injection(ctx, PERSONA, [], [], _config(), query="りんごの味はどうだった？")
    assert queries == ["りんごの味はどうだった？"]
    assert "りんごの味の洞察" in injection


def test_recent_memory_filters_automation_noise_and_keeps_conversation():
    now = datetime.now(tz=UTC)
    rows = [
        SimpleNamespace(key="q1", content="未解決の問い", updated_at=now, tags=["open-question"]),
        SimpleNamespace(key="a1", content="監査ログ", updated_at=now, tags=["audit"]),
        SimpleNamespace(key="c1", content="自動チェック", updated_at=now, tags=["auto_check"]),
        SimpleNamespace(key="u1", content="未検証の話", updated_at=now, tags=["unverified"]),
        SimpleNamespace(key="t1", content="ツール実行", updated_at=now, tags=["tool_log"]),
        SimpleNamespace(key="s1", content="セッション要約", updated_at=now, tags=["session_summary"]),
        SimpleNamespace(key="p1", content="[auto] 自動生成", updated_at=now, tags=[]),
        SimpleNamespace(key="p2", content="hook_extraction: 抽出", updated_at=now, tags=[]),
        SimpleNamespace(key="p3", content="未検証: 前の話", updated_at=now, tags=[]),
        SimpleNamespace(key="ok", content="普通の会話の記憶", updated_at=now, tags=["project:nous"]),
    ]
    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx._session_event_repo = None
    ctx.memory_service.get_recent.return_value = Success(rows)

    block = build_injection_block(
        ctx,
        time_context="",
        state_raw={},
        context_section=("", ""),
        memories="",
        config=_config(memory_digest_count=20),
    )
    assert "普通の会話の記憶" in block
    for noisy in (
        "未解決の問い",
        "監査ログ",
        "自動チェック",
        "未検証の話",
        "ツール実行",
        "セッション要約",
        "[auto]",
        "hook_extraction",
        "未検証:",
    ):
        assert noisy not in block


def test_format_body_narrative_sensory_phrases_capped_at_three_without_kakusei():
    state = PersonaState(persona=PERSONA, pain=0.7, fatigue=0.8, warmth=0.8, arousal=0.8, heart_rate=0.8)
    text = format_body_narrative(state)
    assert text == "強い痛みがある、かなり疲れて体が重い、体が火照っている"
    assert "覚醒" not in text
    assert "%" not in text

    mild = PersonaState(persona=PERSONA, pain=0.0, fatigue=0.4, warmth=0.5, arousal=0.5, heart_rate=0.7)
    mild_text = format_body_narrative(mild)
    assert "うっすら疲れがある" in mild_text
    assert "やや高ぶっている" in mild_text
    assert "少し鼓動が早い" in mild_text
    assert "覚醒" not in mild_text


def test_format_body_narrative_healthy_and_unset():
    healthy = PersonaState(persona=PERSONA, pain=0.0, fatigue=0.1, warmth=0.5, arousal=0.1, heart_rate=0.4)
    assert format_body_narrative(healthy) == "落ち着いている"
    assert "%" not in format_body_narrative(healthy)
    assert format_body_narrative(PersonaState(persona=PERSONA)) == ""
    assert format_body_narrative(None) == ""


def test_build_time_context_merges_gap_and_drift_reason():
    from nous.domain.shared.time_utils import get_now

    state = SimpleNamespace(
        last_conversation_time=get_now() - timedelta(hours=2),
        environment="書斎",
    )
    line = _build_time_context(state, drift_reason="ラウンジへ移った")
    assert "\n" not in line
    assert "ぶり" in line
    assert "（空白のあいだに書斎へ移っていた: ラウンジへ移った）" in line


def test_score_core_memory_elevates_query_match():
    now = datetime.now(tz=UTC)
    relevant = _mem("Docker Compose の設定メモ", importance=0.5, updated_at=now, created_at=now)
    irrelevant = _mem("天気の話", importance=0.5, updated_at=now, created_at=now)
    rel_score = _score_core_memory(relevant, project=None, query_text="Docker Compose")
    irr_score = _score_core_memory(irrelevant, project=None, query_text="Docker Compose")
    assert rel_score > irr_score


@pytest.mark.asyncio
async def test_core_memory_blocks_extended_intimate_terms_and_other_project_strictly():
    now = datetime.now(tz=UTC)
    tops = [
        _mem("孕んじゃうかもしれないと言われた", importance=1.0, updated_at=now),
        _mem("子を授かることも受け入れた", importance=1.0, updated_at=now),
        _mem("別PJの重大バグ", importance=1.0, tags=["project:other"], updated_at=now),
        _mem("nous の設計指針", importance=0.5, tags=["project:nous"], updated_at=now),
    ]
    todo_rows = [
        SimpleNamespace(
            key="t_other",
            content="別PJの未了タスク",
            tags=["journal:todo", "project:other"],
            created_at=now,
            updated_at=now,
        ),
        SimpleNamespace(
            key="t_nous",
            content="nous の未了タスク",
            tags=["journal:todo", "project:nous"],
            created_at=now,
            updated_at=now,
        ),
    ]
    ctx = _ctx_with_tops(tops)
    ctx.memory_service.get_by_tags.side_effect = lambda tags, *a, **k: (
        Success(todo_rows) if "journal:todo" in tags else Success([])
    )
    _, core_proj = await _build_context_section(ctx, _make_state(), project="nous", query_text="検索精度を上げたい")
    assert "孕んじゃう" not in core_proj
    assert "子を授かる" not in core_proj
    assert "別PJの重大バグ" not in core_proj
    assert "nous の設計指針" in core_proj
    assert "別PJの未了タスク" not in core_proj
    assert "nous の未了タスク" in core_proj

    _, core_casual = await _build_context_section(ctx, _make_state(), project=None, query_text="こんにちは")
    assert "孕んじゃう" not in core_casual
    assert "子を授かる" not in core_casual

    # Figurative technical usage must NOT trigger is_intimate().
    from nous.models.memory import is_intimate

    assert not is_intimate("この設計はデータ損失のリスクを孕んでいる")
    assert not is_intimate("矛盾を孕んだ仕様を解消する")

    # reflection and mental_model also enforce project/intimate scoping.
    ref_other = SimpleNamespace(
        key="memory_20270102000001_000001_11111111",
        content="別PJの洞察",
        tags=["reflection", "project:other"],
        created_at=now,
        updated_at=now,
    )
    mm_intimate = SimpleNamespace(
        key="memory_20270102000001_000002_22222222",
        content="子を授かる癖メモ",
        tags=["mental_model", "abstracted"],
        created_at=now,
        updated_at=now,
    )
    ctx.memory_service.get_by_tags.side_effect = lambda tags, *a, **k: (
        Success([ref_other])
        if "reflection" in tags
        else Success([mm_intimate])
        if "mental_model" in tags
        else Success([])
    )
    _, core_scoped = await _build_context_section(ctx, _make_state(), project="nous", query_text="検索精度を上げたい")
    assert "別PJの洞察" not in core_scoped
    assert "子を授かる癖メモ" not in core_scoped


@pytest.mark.asyncio
async def test_core_memory_dedups_near_identical_reflection_and_mental_model_and_collapses_newlines():
    now = datetime.now(tz=UTC)
    shared = "退屈な雑務を人形に任せ、自分は面白い探索だけを手がけるという役割分担は好奇心を最優先する設計原則だ。"
    ref_row = SimpleNamespace(
        key="memory_20260914124803_740610_11111111",
        content=shared + "\n補足行。",
        tags=["reflection"],
        created_at=now,
        updated_at=now,
    )
    mm_row = SimpleNamespace(
        key="memory_20260914124803_740610_22222222",
        content="私：" + shared,
        tags=["mental_model", "abstracted"],
        created_at=now,
        updated_at=now,
    )
    ctx = _ctx_with_tops([])
    ctx.memory_service.get_by_tags.side_effect = lambda tags, *a, **k: (
        Success([ref_row]) if "reflection" in tags else Success([mm_row]) if "mental_model" in tags else Success([])
    )
    _, core = await _build_context_section(ctx, _make_state(), project="nous", query_text="")
    assert core.count("退屈な雑務を人形に任せ") == 1
    assert "洞察:" in core
    assert "癖:" not in core
    assert "\n補足行" not in core


@pytest.mark.asyncio
async def test_equipment_omitted_on_project_tech_query_and_included_for_casual_or_outfit_query():
    ctx = _ctx_with_tops([])
    ctx.equipment_service.get_equipment.return_value = Success({"top": "黒いベビードール"})

    tech_state, _ = await _build_context_section(ctx, _make_state(), project="nous", query_text="検索精度を上げたい")
    assert "装備:" not in tech_state

    outfit_state, _ = await _build_context_section(ctx, _make_state(), project="nous", query_text="今日の衣装は何？")
    assert "装備: top=黒いベビードール" in outfit_state

    casual_state, _ = await _build_context_section(ctx, _make_state(), project=None, query_text="雑談しよう")
    assert "装備: top=黒いベビードール" in casual_state
