"""Phase 13: 返答生成プロンプトに挿入された記憶の捕捉（prompt_inject）の unit test。

対象:
- ``wiring_events`` に ``prompt_inject`` / ``decision_hop`` kind が登録される。
- 注入確定点（``search.py:_emit_prompt_inject``）が、挿入した記憶 1 件 = 1 イベントを
  emit する（``source`` = key、``meta`` = persona/injection_id、``request_id`` は載せない）。
  旧 ``PromptBuildStep`` は #203 で消えた（Pi 経路は注入を search API で組み立てる）。
- ``PrepareStep`` の Episode fallback が文字列と構造化記録を一致させる。
- ``PostProcessStep`` の SSE ``retrieved`` が挿入集合のみになる（嘘を描かない）。
- バッファ枯渇時に decision 系 per-candidate が per-hop サマリへ畳まれ、連鎖の頭が消えない。
"""

from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nous.api.http.routers.memory.search import _emit_prompt_inject
from nous.application.chat.pipeline.context import ChatTurnContext
from nous.domain.memory import wiring_events
from nous.domain.shared.result import Success

if TYPE_CHECKING:
    from nous.application.chat.session_store import TreeSessionWindow
    from nous.domain.config.chat_config import ChatConfig


@pytest.fixture(autouse=True)
def _clean_buffer():
    wiring_events.clear()
    yield
    wiring_events.clear()


# ---------------------------------------------------------------------------
# (1) kind 登録
# ---------------------------------------------------------------------------


def test_new_kinds_registered() -> None:
    assert "prompt_inject" in wiring_events.WIRING_KINDS
    assert "decision_hop" in wiring_events.WIRING_KINDS
    assert wiring_events.emit("prompt_inject", source="m1", meta={"persona": "p", "turn_id": "t"}) is True


# ---------------------------------------------------------------------------
# (2) 挿入確定点での捕捉（PromptBuildStep）
# ---------------------------------------------------------------------------


def _inserted(keys: list[str]) -> set[str]:
    """挿入確定点が受け取るのは描画した行の key 集合（Admission.keys）。"""
    return set(keys)


def test_prompt_inject_emitted_per_inserted_memory() -> None:
    _emit_prompt_inject("herta", "turn-1", _inserted(["m1", "m2"]))

    events = [e for e in wiring_events.snapshot_after(0) if e["kind"] == "prompt_inject"]
    assert sorted(e["source"] for e in events) == ["m1", "m2"]
    for e in events:
        assert e["meta"]["persona"] == "herta"
        assert e["meta"]["turn_id"] == "turn-1"
        # 挿入は検索の合成結果なので request_id に還元できない。
        assert "request_id" not in e["meta"]
        # origin は書かない（note/episode の合成で行単位でしか分からない）。
        assert "origin" not in e["meta"]
    # 同じ 1 回の注入で入った記憶は同じ injection_id を持つ。
    assert len({e["meta"]["injection_id"] for e in events}) == 1


def test_prompt_inject_absent_when_no_memory_inserted() -> None:
    _emit_prompt_inject("herta", "turn-2", [])
    assert [e for e in wiring_events.snapshot_after(0) if e["kind"] == "prompt_inject"] == []


def test_prompt_inject_targets_are_distinct_per_injection() -> None:
    """別々の組み立ては別の injection_id になる（同じ値だと 2 回を 1 回と数える）。"""
    _emit_prompt_inject("herta", "", _inserted(["m1"]))
    _emit_prompt_inject("herta", "", _inserted(["m2"]))

    events = [e for e in wiring_events.snapshot_after(0) if e["kind"] == "prompt_inject"]
    assert len({e["meta"]["injection_id"] for e in events}) == 2


# ---------------------------------------------------------------------------
# (3) Episode の構造化追記（PrepareStep）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_prepare_records_episodes_structurally() -> None:
    from nous.application.chat.pipeline import prepare as prepare_mod
    from nous.application.chat.pipeline.prepare import PrepareStep
    from nous.domain.persona.entities import PersonaState

    async def _fake_search(_ctx, _user, _last, _config, **kwargs):
        return "note-line", {"results": []}, []

    async def _fake_episodes(_ctx, _query, top_k=3):
        return [
            {"topic": "t1", "summary": "s1", "content": "c1", "episode_id": "e1"},
            {"topic": "t2", "summary": "s2", "content": "c2", "episode_id": ""},
        ]

    state = PersonaState(persona="t")
    ctx = MagicMock()
    ctx.persona = "t"
    ctx.persona_service.get_context.return_value = Success(state)
    session = cast(
        "TreeSessionWindow", SimpleNamespace(pending_memory_task=None, _messages=[], _injected_memory_keys=set())
    )
    config = cast(
        "ChatConfig",
        SimpleNamespace(
            context_compression_mode="light",
            memory_preload_count=3,
            episode_search_enabled=True,
            show_message_timestamps=False,
            memory_digest_count=0,
        ),
    )
    turn_ctx = ChatTurnContext(session_id="s", user_message="hi", turn_id="turn-1")
    with (
        patch.object(prepare_mod, "_search_memories", _fake_search),
        patch.object(prepare_mod, "_build_context_section", AsyncMock(return_value=("", ""))),
        patch.object(prepare_mod, "_search_episodes", _fake_episodes),
        nullcontext(),
    ):
        await PrepareStep().run(ctx, session, turn_ctx, config)

    assert turn_ctx.related_memories.count("[Recent Episodes]") == 1
    assert [e["key"] for e in turn_ctx.episodes_objects] == ["episode:e1", "episode:t2"]
    # 文字列（related_memories）の episode 行数と構造化記録が一致する。
    episode_lines = [ln for ln in turn_ctx.related_memories.splitlines() if ln.startswith("  [")]
    assert len(episode_lines) == len(turn_ctx.episodes_objects) == 2


@pytest.mark.asyncio
async def test_episode_fallback_counts_adopted_rows_not_raw_top() -> None:
    """fallback の判定は採用行（memories_objects）で数える。

    debug の results（admission 前の全 top）で数えると、全行が採否で落ちたターンでも
    「preload 分そろった」と誤認して episode を引かない。
    """
    from datetime import UTC, datetime

    from nous.application.chat.pipeline import prepare as prepare_mod
    from nous.application.chat.pipeline.prepare import PrepareStep
    from nous.domain.memory.entities import Memory
    from nous.domain.persona.entities import PersonaState

    now = datetime.now(UTC)
    adopted = Memory(key="only", content="c", created_at=now, updated_at=now)
    raw = [{"content": f"r{i}", "importance": 0.5, "score": 0.5, "cosine": 0.5, "structural": 0.0} for i in range(3)]

    async def _fake_search(_ctx, _user, _last, _config, **kwargs):
        return "note-line", {"results": raw}, [adopted]

    async def _fake_episodes(_ctx, _query, top_k=3):
        return [{"topic": "t1", "summary": "s1", "content": "c1", "episode_id": "e1"}]

    ctx = MagicMock()
    ctx.persona = "t"
    ctx.persona_service.get_context.return_value = Success(PersonaState(persona="t"))
    session = cast(
        "TreeSessionWindow", SimpleNamespace(pending_memory_task=None, _messages=[], _injected_memory_keys=set())
    )
    config = cast(
        "ChatConfig",
        SimpleNamespace(
            context_compression_mode="light",
            memory_preload_count=3,
            episode_search_enabled=True,
            show_message_timestamps=False,
            memory_digest_count=0,
        ),
    )
    turn_ctx = ChatTurnContext(session_id="s", user_message="hi", turn_id="turn-1")
    with (
        patch.object(prepare_mod, "_search_memories", _fake_search),
        patch.object(prepare_mod, "_build_context_section", AsyncMock(return_value=("", "", set()))),
        patch.object(prepare_mod, "_search_episodes", _fake_episodes),
    ):
        await PrepareStep().run(ctx, session, turn_ctx, config)

    # 採用 1 件 < preload 3 件 → fallback が走る（raw 3 件で数えると走らない）。
    assert [e["key"] for e in turn_ctx.episodes_objects] == ["episode:e1"]


# ---------------------------------------------------------------------------
# (4) SSE retrieved を挿入集合に固定（PostProcessStep）
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# (5) per-hop 集約
# ---------------------------------------------------------------------------


def test_decision_events_aggregate_under_pressure() -> None:
    cap = wiring_events.WIRING_BUFFER_SIZE
    for i in range(cap + 200):
        wiring_events.emit(
            "decision_pass",
            source=f"m{i}",
            weight=0.9,
            meta={"persona": "p", "request_id": "r1", "turn_id": "t1", "hop": 1, "jev": 0.9},
        )

    # 連鎖の頭が落ちていない（per-hop 集約で空きを作る）。
    assert wiring_events._dropped_from_head == 0
    hops = [e for e in wiring_events.snapshot_after(0) if e["kind"] == "decision_hop"]
    assert hops, "expected per-hop decision summary"
    # 集約前の候補明細は復元できる。
    keys = {c["source"] for e in hops for c in e["meta"]["passed"]}
    assert "m0" in keys
    assert sum(e["meta"]["count"] for e in hops) > 0


def test_non_decision_flood_still_counts_drops() -> None:
    # 集約対象外（link_fire）は従来どおり頭から落ちて計器が進む。
    cap = wiring_events.WIRING_BUFFER_SIZE
    for i in range(cap + 3):
        wiring_events.emit("link_fire", source=f"s{i}")
    assert wiring_events._dropped_from_head == 3
