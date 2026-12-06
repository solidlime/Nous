"""想起の構造シグナル（S7-3 #207）の unit test。

汎用クエリで auto_captured の断片が上位に来る問題に対し、記憶が元々持つ構造
（topic / 人物 / 時刻）を composite に加算し、低 importance の断片を減点する。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from nous.application.chat.pipeline.memory_retriever import _search_memories, _structural_score
from nous.domain.config.chat_config import ChatConfig
from nous.domain.memory.entities import Memory
from nous.domain.search.engine import SearchResult
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import get_now

NOW = get_now()


def _mem(
    key: str,
    *,
    tags: list[str] | None = None,
    people: list[str] | None = None,
    episodic_time: str | datetime | None = None,
    importance: float = 0.9,
    source_type: str = "user_stated",
) -> Memory:
    return Memory(
        key=key,
        content=f"content-{key}",
        created_at=NOW,
        updated_at=NOW,
        importance=importance,
        tags=tags or [],
        episodic_time=episodic_time.isoformat() if isinstance(episodic_time, datetime) else episodic_time,
        episodic_people=json.dumps(people, ensure_ascii=False) if people is not None else None,
        source_type=source_type,
    )


def _score(mem: Memory, *, peer: str | None = None, project_tags: set[str] | None = None, now=None) -> float:
    return _structural_score(mem, peer=peer, project_tags=project_tags or set(), now=now or NOW)


class TestStructuralSignals:
    def test_all_three_signals_hit_is_1(self):
        mem = _mem(
            "m",
            tags=["project:nous"],
            people=["madam"],
            episodic_time=(NOW - timedelta(hours=1)).isoformat(),
        )
        assert _score(mem, peer="madam", project_tags={"project:nous"}) == pytest.approx(1.0)

    def test_no_signal_is_0(self):
        assert _score(_mem("m"), peer="madam", project_tags={"project:nous"}) == 0.0

    def test_topic_only(self):
        mem = _mem("m", tags=["project:nous", "misc"])
        assert _score(mem, project_tags={"project:nous"}) == pytest.approx(1 / 3)

    def test_people_only(self):
        mem = _mem("m", people=["madam"])
        assert _score(mem, peer="madam") == pytest.approx(1 / 3)

    def test_time_only(self):
        mem = _mem("m", episodic_time=(NOW - timedelta(hours=1)).isoformat())
        assert _score(mem) == pytest.approx(1 / 3)

    def test_peer_absent_from_people_is_0(self):
        mem = _mem("m", people=["someone"])
        assert _score(mem, peer="madam") == 0.0

    def test_people_none_is_0(self):
        assert _score(_mem("m"), peer="madam") == 0.0

    def test_time_none_is_0(self):
        assert _score(_mem("m")) == 0.0

    def test_time_exactly_2h_is_full(self):
        mem = _mem("m", episodic_time=(NOW - timedelta(hours=2)).isoformat())
        assert _score(mem) == pytest.approx(1 / 3)

    def test_time_decays_linearly(self):
        """±2h=1.0 / 7h=0.5 / 12h=0.0。"""
        for hours, expected in ((7, 0.5), (12, 0.0), (13, 0.0)):
            mem = _mem("m", episodic_time=(NOW - timedelta(hours=hours)).isoformat())
            assert _score(mem) == pytest.approx(expected / 3, abs=1e-9), hours

    def test_broken_time_is_0_not_raise(self):
        assert _score(_mem("m", episodic_time="not-a-date")) == 0.0

    def test_naive_time_does_not_raise(self):
        naive = NOW.replace(tzinfo=None) - timedelta(hours=1)
        assert _score(_mem("m", episodic_time=naive)) == pytest.approx(1 / 3)


def _ctx(hits: list[SearchResult], *, task_tags: list[str]) -> MagicMock:
    ctx = MagicMock()
    ctx.user_id = "madam"
    ctx.search_engine.search = AsyncMock(return_value=Success(hits))
    ctx.memory_service.get_by_tags = MagicMock(
        return_value=Success([_mem("ts", tags=["task_state", *task_tags], importance=0.6)])
    )
    return ctx


class TestSearchMemoriesReorder:
    """断片（auto_captured + 低 importance）が落ち、構造の合う記憶が上がる。"""

    def _hits(self) -> list[SearchResult]:
        frag = _mem("frag", importance=0.2)
        frag.source_type = "auto_captured"  # 旧データ由来の断片値（schema 外）
        plain = _mem("plain", importance=0.9)
        struct = _mem(
            "struct",
            tags=["project:nous"],
            people=["madam"],
            episodic_time=(NOW - timedelta(hours=1)).isoformat(),
        )
        return [
            SearchResult(memory=frag, score=0.88, source="hybrid", cosine=0.95, admission_cosine=0.95),
            SearchResult(memory=plain, score=0.79, source="hybrid", cosine=0.80, admission_cosine=0.80),
            SearchResult(memory=struct, score=0.70, source="hybrid", cosine=0.78, admission_cosine=0.78),
        ]

    @pytest.mark.asyncio
    async def test_fragment_drops_and_structural_memory_rises(self):
        ctx = _ctx(self._hits(), task_tags=["project:nous"])
        _f, debug, mems = await _search_memories(ctx, "覚えてること話して", None, ChatConfig(), top_k=2)
        # adjusted: struct 0.70+0.15*1.0=0.85 / plain 0.79 / frag 0.88-0.10=0.78
        assert [m.key for m in mems] == ["struct", "plain"]
        assert {r["content"]: r["structural"] for r in debug["results"]} == {
            "content-struct": pytest.approx(1.0),
            "content-plain": pytest.approx(0.0),
        }

    @pytest.mark.asyncio
    async def test_zero_weights_keep_old_order(self):
        """重み 0 で完全に旧挙動（composite の score 順）。"""
        ctx = _ctx(self._hits(), task_tags=["project:nous"])
        config = ChatConfig(retrieval_structural_weight=0.0, retrieval_fragment_penalty=0.0)
        _f, _d, mems = await _search_memories(ctx, "覚えてること話して", None, config, top_k=2)
        assert [m.key for m in mems] == ["frag", "plain"]


class TestStateMarkersDoNotFlood:
    """``mental_state:`` 等の一時状態マーカーが想起の上位を占有しない。

    実データ（本番 herta 2,329件）で「私のことどう思ってるの」に対し top8 が
    全部 mental_state になった。内容が似通うのでベクトル類似で上に来るが、
    想起に値するのは中身（何があったか）であって、その瞬間の状態ではない。
    現在の心境は context_loader が別経路で注入する。
    """

    def _hits(self) -> list[SearchResult]:
        marker = _mem("marker", importance=0.6)
        marker.content = "mental_state: 照れと興奮で少し混乱している"
        real = _mem("real", importance=0.9)
        real.content = "らうらうと夜の約束を交わした"
        return [
            SearchResult(memory=marker, score=0.88, source="hybrid", cosine=0.88, admission_cosine=0.88),
            SearchResult(memory=real, score=0.80, source="hybrid", cosine=0.80, admission_cosine=0.80),
        ]

    @pytest.mark.asyncio
    async def test_state_marker_dropped_from_candidates(self):
        """マーカーは候補から外れる（実測: 候補17件中16件がマーカーだった）。"""
        ctx = _ctx(self._hits(), task_tags=[])
        _f, _d, mems = await _search_memories(ctx, "私のことどう思ってるの", None, ChatConfig(), top_k=2)
        assert [m.key for m in mems] == ["real"]

    @pytest.mark.asyncio
    async def test_switch_off_keeps_old_order(self):
        """設定で外せる（旧挙動に戻せる）。"""
        ctx = _ctx(self._hits(), task_tags=[])
        config = ChatConfig(retrieval_drop_state_markers=False)
        _f, _d, mems = await _search_memories(ctx, "私のことどう思ってるの", None, config, top_k=2)
        assert [m.key for m in mems] == ["marker", "real"]
