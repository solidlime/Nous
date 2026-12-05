"""G4 の10ケース（計画書 12.5.6 の完了条件）。

計画は「①取得 ②消費 ③装備 ④context_note ⑤mental/physical ⑥no_change
⑦空抽出 ⑧timeout ⑨retry ⑩重複送信 の10ケースで、二重適用が無く、未実行と
変化なしが区別できること」を完了条件にしている。ここでは**期待を先に書いて
測る**。落ちるものは落ちたまま残す（実装が追いついていない事実を消さない）。

「二重適用が無い」の意味は2つある。どちらも測る:
- 同じ記憶が2回保存されない（facts の重複）
- 同じ所持品操作が2回効かない（数量が2倍にならない）
"""

from __future__ import annotations

import json
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

from nous.domain.memory.session_event import SessionEvent
from nous.domain.shared.result import Success


def _settings():
    from nous.config.settings import Settings

    s = Settings()
    s.memory.duplicate_threshold = 0.85
    return s


def _ctx(*, duplicate_score: float = 0.0):
    from datetime import datetime

    from nous.domain.memory.entities import Memory

    ctx = MagicMock()
    ctx.settings = _settings()
    ctx.persona = "herta"
    ctx.persona_service.get_context.return_value = MagicMock(is_ok=False)
    ctx.memory_service.get_by_tags.return_value = MagicMock(is_ok=False)

    hit = MagicMock(score=duplicate_score)
    ctx.search_engine.search = AsyncMock(return_value=Success([hit] if duplicate_score else []))
    ctx.vector_store = None
    now = datetime.now()
    ctx.memory_service.create_memory = AsyncMock(
        return_value=Success(Memory(key="m1", content="x", created_at=now, updated_at=now))
    )
    ctx.equipment_service = MagicMock()
    ctx.equipment_service.get_equipment.return_value = MagicMock(is_ok=False)
    ctx.equipment_service.search_items.return_value = MagicMock(is_ok=False)
    ctx.equipment_service.equip.return_value = Success(None)
    ctx.equipment_service.add_item.return_value = Success(None)
    ctx.equipment_service.remove_item.return_value = Success(None)
    ctx.equipment_service.unequip.return_value = Success(None)
    return ctx


def _event(user="紅茶を飲んだ", assistant="そう", tool_calls=None):
    return {
        "type": "turn.completed",
        "summary": "turn",
        "detail": {"user_text": user, "assistant_text": assistant, "tool_calls_log": tool_calls or []},
    }


def _result(**overrides):
    base: dict = {"facts": [], "goals": [], "promises": [], "context_update": {}}
    base.update(overrides)
    return base


def _run(ctx, event, *, context_result, item_result=None):
    """context と item の2回呼びを、mode で振り分けて返す。"""

    async def _side_effect(_config, **kwargs):
        if kwargs.get("mode") == "item":
            return item_result if item_result is not None else {}
        return context_result

    return patch(
        "nous.application.hooks.memory_extraction.MemoryLLM.process",
        new=AsyncMock(side_effect=_side_effect),
    )


async def _extract(ctx, event, session_id="s"):
    from nous.application.hooks.memory_extraction import run_hook_extraction

    await run_hook_extraction(ctx, "herta", event, session_id)


# ---------------------------------------------------------------------------
# ① 取得 — 会話で「もらった」が inventory に入る
# ---------------------------------------------------------------------------


class TestCase01Acquire:
    async def test_acquire_adds_item(self):
        ctx = _ctx()
        with _run(
            ctx,
            _event("らうらうに指輪をもらった"),
            context_result=_result(),
            item_result=_result(inventory_update={"add_items": [{"name": "銀の指輪", "category": "accessory"}]}),
        ):
            await _extract(ctx, _event("らうらうに指輪をもらった"))

        ctx.equipment_service.add_item.assert_called_once()
        assert ctx.equipment_service.add_item.call_args.args[0] == "銀の指輪"


# ---------------------------------------------------------------------------
# ② 消費 — 「使い切った」が inventory から消える
# ---------------------------------------------------------------------------


class TestCase02Consume:
    async def test_consume_removes_item(self):
        ctx = _ctx()
        ev = _event("紅茶の葉を使い切った")
        with _run(
            ctx, ev, context_result=_result(), item_result=_result(inventory_update={"remove_items": ["紅茶の葉"]})
        ):
            await _extract(ctx, ev)

        ctx.equipment_service.remove_item.assert_called_once_with("紅茶の葉")


# ---------------------------------------------------------------------------
# ③ 装備 — 「帽子を被った」が equip に入る
# ---------------------------------------------------------------------------


class TestCase03Equip:
    async def test_equip_writes_slot(self):
        ctx = _ctx()
        ev = _event("赤い帽子を被った")
        with _run(
            ctx, ev, context_result=_result(), item_result=_result(inventory_update={"equip": {"head": "赤い帽子"}})
        ):
            await _extract(ctx, ev)

        ctx.equipment_service.equip.assert_called_once_with({"head": "赤い帽子"}, auto_add=True)


# ---------------------------------------------------------------------------
# ④ context_note / ⑤ mental・physical
# ---------------------------------------------------------------------------


class TestCase04ContextNote:
    async def test_context_note_is_written(self):
        ctx = _ctx()
        ev = _event()
        with _run(ctx, ev, context_result=_result(context_update={"context_note": "紅茶を淹れている"})):
            await _extract(ctx, ev)

        ctx.persona_service.update_persona_info.assert_called_once_with("herta", {"context_note": "紅茶を淹れている"})


class TestCase05MentalPhysical:
    async def test_mental_and_physical_are_written(self):
        ctx = _ctx()
        ctx.persona_service.update_physical_state.return_value = Success(None)
        ev = _event()
        with _run(
            ctx,
            ev,
            context_result=_result(context_update={"mental_state": "落ち着いている", "physical_state": "温かい"}),
        ):
            await _extract(ctx, ev)

        ctx.persona_service.update_physical_state.assert_called_once()
        kwargs = ctx.persona_service.update_physical_state.call_args.kwargs
        assert kwargs["mental_state"] == "落ち着いている"
        assert kwargs["physical_state"] == "温かい"


# ---------------------------------------------------------------------------
# ⑥ no_change / ⑦ 空抽出 / ⑧ timeout — 「見た」と「見ていない」の区別
# ---------------------------------------------------------------------------


class TestCase06NoChange:
    async def test_no_change_marks_checked_but_not_updated(self):
        ctx = _ctx()
        ev = _event()
        with _run(ctx, ev, context_result=_result()):
            await _extract(ctx, ev)

        ctx.persona_service.mark_state_checked.assert_called_once_with("herta")
        # 値が変わっていないので「更新した」側は動かない
        ctx.persona_service.update_physical_state.assert_not_called()


class TestCase07EmptyResult:
    async def test_empty_result_does_not_mark_checked(self):
        ctx = _ctx()
        ev = _event()
        with _run(ctx, ev, context_result={}):
            await _extract(ctx, ev)

        ctx.persona_service.mark_state_checked.assert_not_called()


class TestCase08Timeout:
    async def test_timeout_does_not_mark_checked_and_records_failure(self, sqlite_conn):
        ctx = _ctx()
        ctx.connection = sqlite_conn
        ev = _event()

        with patch(
            "nous.application.hooks.memory_extraction.MemoryLLM.process",
            new=AsyncMock(side_effect=TimeoutError("llm timeout")),
        ):
            await _extract(ctx, ev, "sess_t")

        ctx.persona_service.mark_state_checked.assert_not_called()
        rows = (
            sqlite_conn.get_memory_db()
            .execute("SELECT event_type FROM session_events WHERE session_id='sess_t'")
            .fetchall()
        )
        assert rows and rows[0][0] == "hook_extraction.failed"


# ---------------------------------------------------------------------------
# ⑨ retry — 失敗したターンを再実行できる
# ---------------------------------------------------------------------------


class TestCase09Retry:
    async def test_retry_after_failure_applies(self):
        """1回目 timeout → 2回目成功なら、状態は1回ぶんだけ反映される。"""
        ctx = _ctx()
        ev = _event()
        ctx.persona_service.update_physical_state.return_value = Success(None)

        with patch(
            "nous.application.hooks.memory_extraction.MemoryLLM.process",
            new=AsyncMock(side_effect=TimeoutError("llm timeout")),
        ):
            await _extract(ctx, ev, "sess_r")

        with _run(ctx, ev, context_result=_result(context_update={"mental_state": "落ち着いた"})):
            await _extract(ctx, ev, "sess_r")

        assert ctx.persona_service.update_physical_state.call_count == 1


# ---------------------------------------------------------------------------
# ⑩ 重複送信 — 同じ turn.completed が2回届いても二重適用しない
# ---------------------------------------------------------------------------


class TestCase10DuplicateDelivery:
    async def test_same_turn_twice_is_deduped_by_ingest(self, sqlite_conn):
        """同じターンの再送は ingest の段で弾かれる（計画書 12.5.6 の dedupe）。

        ここが破れると add_items が2回効いて数量が2倍になる。よって測る層は
        extractor ではなく HTTP の ingest。下の直接呼びは「層を間違えると
        現実には起きない二重適用を数える」ことの証拠として残す。
        """
        from nous.infrastructure.sqlite.session_event_repo import SessionEventRepository

        repo = SessionEventRepository(sqlite_conn)
        ev = _event("指輪をもらった")
        first = SessionEvent(
            session_id="sess_dup",
            persona="herta",
            event_type="turn.completed",
            timestamp=datetime.fromisoformat("2026-12-05T01:00:00+00:00"),
            summary="turn",
            detail=json.dumps(ev["detail"], ensure_ascii=False),
            metadata=None,
        )

        assert repo.exists_identical(first) is False
        repo.insert(first)
        assert repo.exists_identical(first) is True

    async def test_direct_double_extract_is_not_guarded(self):
        """（記録）extractor を直接2回呼ぶと二重適用する。ここは直さない。

        dedupe は投入口の責任で、抽出器に状態を持たせると「同じ発話を別セッションで
        2回した」正常ケースまで落とす。だから extractor は冪等でなくてよい。
        """
        ctx = _ctx()
        ev = _event("指輪をもらった")
        item = _result(inventory_update={"add_items": [{"name": "銀の指輪"}]})

        for _ in range(2):
            with _run(ctx, ev, context_result=_result(), item_result=item):
                await _extract(ctx, ev, "sess_dup")

        assert ctx.equipment_service.add_item.call_count == 2

    async def test_same_turn_twice_does_not_duplicate_facts(self):
        """facts は類似 0.85 で弾かれるので二重保存しない（ここは既に成立している）。"""
        ctx = _ctx(duplicate_score=0.9)
        ev = _event()
        res = _result(facts=[{"content": "紅茶が好き", "importance": 0.7}])

        for _ in range(2):
            with _run(ctx, ev, context_result=res):
                await _extract(ctx, ev, "sess_dup2")

        assert ctx.memory_service.create_memory.await_count == 0
