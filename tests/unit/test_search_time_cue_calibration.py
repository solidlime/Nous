"""Engine integration tests for time_cue promotion (#390) and calibration gate (#391)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from nous.config.settings import get_settings
from nous.domain.memory.entities import Memory
from nous.domain.search.calibration import (
    CalibrationArtifact,
    clear_calibration_cache,
    save_calibration,
)
from nous.domain.search.diagnostics import CALIBRATION_MISSING, CALIBRATION_STALE
from nous.domain.search.engine import SearchEngine, SearchQuery, invalidate_query_cache
from nous.domain.search.ranker import RRFRanker
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import get_now


def _mem(
    key: str,
    *,
    content: str | None = None,
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
    episodic_time: str | None = None,
    tags: list[str] | None = None,
) -> Memory:
    now = get_now()
    return Memory(
        key=key,
        content=content or f"content {key}",
        created_at=created_at or now,
        updated_at=updated_at or now,
        episodic_time=episodic_time,
        tags=tags or [],
    )


def _keyword(pairs: list[tuple[Memory, float]]):
    strat = MagicMock()
    strat.search.return_value = Success(pairs)
    return strat


def _semantic(pairs: list[tuple[Memory, float]]):
    strat = AsyncMock()
    strat.search.return_value = Success(pairs)
    return strat


@pytest.fixture(autouse=True)
def _clear_state():
    invalidate_query_cache()
    clear_calibration_cache()
    yield
    invalidate_query_cache()
    clear_calibration_cache()


# ---------------------------------------------------------------------------
# time_cue
# ---------------------------------------------------------------------------


class TestTimeCueEngine:
    @pytest.mark.asyncio
    async def test_promotes_outside_top_k_and_preserves_non_matching_order(self, monkeypatch) -> None:
        monkeypatch.setattr(get_settings().search, "time_cue_slots_high", 1)
        now = get_now()
        yesterday = now - timedelta(days=1)
        a = _mem("a", created_at=now - timedelta(days=30))
        b = _mem("b", created_at=now - timedelta(days=30))
        c = _mem("c", created_at=now - timedelta(days=30))
        hit = _mem("hit", created_at=yesterday)
        kw = _keyword([(a, 0.9), (b, 0.8), (c, 0.7), (hit, 0.2)])
        engine = SearchEngine(keyword_search=kw)
        query = SearchQuery(text="昨日の作業", mode="keyword", top_k=3, diagnostics=_diag(trace=True))
        result = await engine.search(query)
        assert result.is_ok
        assert isinstance(result, Success)
        keys = [r.memory.key for r in result.value]
        assert "hit" in keys
        assert keys == ["a", "b", "hit"]
        rec = [t for t in query.diagnostics.trace if t["stage"] == "time_cue"][-1]
        assert rec["matched"] == "昨日"
        assert rec["kind"] == "yesterday"
        assert rec["confidence"] == "high"
        assert rec["slots"] == 1
        assert rec["promoted"] == ["hit"]
        assert rec["applied"] is True
        assert rec["start"] and rec["end"]

    @pytest.mark.asyncio
    async def test_slots_limit_caps_promotions(self, monkeypatch) -> None:
        monkeypatch.setattr(get_settings().search, "time_cue_slots_high", 1)
        now = get_now()
        yesterday = now - timedelta(days=1)
        top_mem = [_mem(f"t{i}", created_at=now - timedelta(days=30)) for i in range(3)]
        hits = [_mem(f"h{i}", created_at=yesterday) for i in range(3)]
        pairs = [(m, 0.9 - i * 0.05) for i, m in enumerate(top_mem)]
        pairs += [(m, 0.1 - i * 0.01) for i, m in enumerate(hits)]
        engine = SearchEngine(keyword_search=_keyword(pairs))
        query = SearchQuery(text="昨日の話", mode="keyword", top_k=3, diagnostics=_diag(trace=True))
        result = await engine.search(query)
        assert result.is_ok
        assert isinstance(result, Success)
        keys = [r.memory.key for r in result.value]
        assert sum(1 for k in keys if k.startswith("h")) == 1
        assert keys.count("h0") == 1

    @pytest.mark.asyncio
    async def test_already_in_top_is_not_extra_promoted(self, monkeypatch) -> None:
        monkeypatch.setattr(get_settings().search, "time_cue_slots_high", 1)
        now = get_now()
        hit = _mem("hit", created_at=now - timedelta(days=1))
        other = _mem("other", created_at=now - timedelta(days=30))
        engine = SearchEngine(keyword_search=_keyword([(hit, 0.9), (other, 0.5)]))
        query = SearchQuery(text="昨日", mode="keyword", top_k=2, diagnostics=_diag(trace=True))
        result = await engine.search(query)
        assert result.is_ok
        assert isinstance(result, Success)
        assert [r.memory.key for r in result.value] == ["hit", "other"]
        rec = [t for t in query.diagnostics.trace if t["stage"] == "time_cue"][-1]
        assert rec["promoted"] == []
        assert rec["applied"] is True

    @pytest.mark.asyncio
    async def test_disabled_time_cue_does_not_promote(self, monkeypatch) -> None:
        monkeypatch.setattr(get_settings().search, "time_cue_enabled", False)
        now = get_now()
        a = _mem("a", created_at=now - timedelta(days=30))
        b = _mem("b", created_at=now - timedelta(days=30))
        hit = _mem("hit", created_at=now - timedelta(days=1))
        engine = SearchEngine(keyword_search=_keyword([(a, 0.9), (b, 0.8), (hit, 0.2)]))
        query = SearchQuery(text="昨日", mode="keyword", top_k=2, diagnostics=_diag(trace=True))
        result = await engine.search(query)
        assert result.is_ok
        assert isinstance(result, Success)
        assert [r.memory.key for r in result.value] == ["a", "b"]
        rec = [t for t in query.diagnostics.trace if t["stage"] == "time_cue"][-1]
        assert rec["applied"] is False

    @pytest.mark.asyncio
    async def test_episodic_time_has_priority_over_created_at(self, monkeypatch) -> None:
        monkeypatch.setattr(get_settings().search, "time_cue_slots_high", 1)
        now = get_now()
        yesterday = now - timedelta(days=1)
        old = _mem("old", created_at=now - timedelta(days=30))
        # created_at は古いが episodic_time が昨日 → 一致扱い。
        hit = _mem(
            "hit",
            created_at=now - timedelta(days=30),
            episodic_time=yesterday.isoformat(),
        )
        engine = SearchEngine(keyword_search=_keyword([(old, 0.9), (hit, 0.2)]))
        result = await engine.search(SearchQuery(text="昨日", mode="keyword", top_k=1))
        assert result.is_ok
        assert isinstance(result, Success)
        assert [r.memory.key for r in result.value] == ["hit"]

    @pytest.mark.asyncio
    async def test_invalid_episodic_time_falls_back_to_created_at(self, monkeypatch) -> None:
        monkeypatch.setattr(get_settings().search, "time_cue_slots_high", 1)
        now = get_now()
        old = _mem("old", created_at=now - timedelta(days=30))
        hit = _mem(
            "hit",
            created_at=now - timedelta(days=1),
            episodic_time="not-a-date",
        )
        engine = SearchEngine(keyword_search=_keyword([(old, 0.9), (hit, 0.2)]))
        result = await engine.search(SearchQuery(text="昨日", mode="keyword", top_k=1))
        assert result.is_ok
        assert isinstance(result, Success)
        assert [r.memory.key for r in result.value] == ["hit"]

    @pytest.mark.asyncio
    async def test_tie_order_is_deterministic(self, monkeypatch) -> None:
        monkeypatch.setattr(get_settings().search, "time_cue_slots_high", 1)
        now = get_now()
        a = _mem("a", created_at=now - timedelta(days=30))
        b = _mem("b", created_at=now - timedelta(days=30))
        hit = _mem("hit", created_at=now - timedelta(days=1))
        engine = SearchEngine(keyword_search=_keyword([(a, 0.5), (b, 0.5), (hit, 0.1)]))
        result = await engine.search(SearchQuery(text="昨日", mode="keyword", top_k=2))
        assert result.is_ok
        assert isinstance(result, Success)
        assert [r.memory.key for r in result.value] == ["a", "hit"]


# ---------------------------------------------------------------------------
# calibration gate
# ---------------------------------------------------------------------------


def _diag(trace: bool = False):
    from nous.domain.search.diagnostics import SearchDiagnostics

    return SearchDiagnostics(trace_enabled=trace)


def _write_artifact(tmp_path, **overrides: Any) -> tuple[str, CalibrationArtifact]:
    settings = get_settings()
    base: dict[str, Any] = dict(
        version=1,
        mode="percentile",
        floor=0.5,
        null_mean=0.1,
        null_std=0.1,
        sample_size=10,
        pairs=100,
        measured_at="2025-01-01T00:00:00+00:00",
        model=settings.embedding.model,
        dimensions=settings.embedding.dimensions,
    )
    base.update(overrides)
    art = CalibrationArtifact(**base)
    path = tmp_path / "semantic_floor.json"
    save_calibration(path, art)
    return str(path), art


class TestCalibrationGate:
    @pytest.mark.asyncio
    async def test_floor_drops_low_semantic_candidates_and_records_trace(self, tmp_path, monkeypatch) -> None:
        path, art = _write_artifact(tmp_path, floor=0.5)
        monkeypatch.setattr(get_settings().search, "semantic_floor_calibration_path", path)
        high = _mem("high")
        low = _mem("low")
        engine = SearchEngine(
            keyword_search=_keyword([]),
            semantic_search=_semantic([(high, 0.9), (low, 0.3)]),
        )
        query = SearchQuery(text="hello", mode="semantic", top_k=5, diagnostics=_diag(trace=True))
        result = await engine.search(query)
        assert result.is_ok
        assert isinstance(result, Success)
        assert [r.memory.key for r in result.value] == ["high"]
        assert query.diagnostics.advisories == []
        rec = [t for t in query.diagnostics.trace if t["stage"] == "calibration"][-1]
        assert rec == {
            "stage": "calibration",
            "enabled": True,
            "mode": art.mode,
            "floor": art.floor,
            "rejected_count": 1,
            "kept_count": 1,
            "artifact_model": art.model,
        }

    @pytest.mark.asyncio
    async def test_hybrid_filters_only_semantic_arm(self, tmp_path, monkeypatch) -> None:
        path, _ = _write_artifact(tmp_path, floor=0.5)
        monkeypatch.setattr(get_settings().search, "semantic_floor_calibration_path", path)
        kw_mem = _mem("kw")
        sem_high = _mem("sem_high")
        sem_low = _mem("sem_low")
        engine = SearchEngine(
            keyword_search=_keyword([(kw_mem, 0.4)]),
            semantic_search=_semantic([(sem_high, 0.9), (sem_low, 0.2)]),
            ranker=RRFRanker(),
        )
        result = await engine.search(SearchQuery(text="hello", mode="hybrid", top_k=5))
        assert result.is_ok
        assert isinstance(result, Success)
        keys = {r.memory.key for r in result.value}
        assert keys == {"kw", "sem_high"}

    @pytest.mark.asyncio
    async def test_missing_artifact_passes_through_with_info_advisory(self, tmp_path, monkeypatch) -> None:
        missing = tmp_path / "missing.json"
        monkeypatch.setattr(get_settings().search, "semantic_floor_calibration_path", str(missing))
        m1, m2 = _mem("m1"), _mem("m2")
        engine = SearchEngine(
            keyword_search=_keyword([]),
            semantic_search=_semantic([(m1, 0.9), (m2, 0.1)]),
        )
        query = SearchQuery(text="hello", mode="semantic", top_k=5, diagnostics=_diag(trace=True))
        result = await engine.search(query)
        assert result.is_ok
        assert isinstance(result, Success)
        assert [r.memory.key for r in result.value] == ["m1", "m2"]
        adv = [a for a in query.diagnostics.advisories if a.code == CALIBRATION_MISSING]
        assert len(adv) == 1
        assert adv[0].severity == "info"
        rec = [t for t in query.diagnostics.trace if t["stage"] == "calibration"][-1]
        assert rec["enabled"] is True
        assert rec["floor"] is None
        assert rec["kept_count"] == 2
        assert rec["rejected_count"] == 0

    @pytest.mark.asyncio
    async def test_stale_artifact_disables_gate_with_warn_advisory(self, tmp_path, monkeypatch) -> None:
        path, art = _write_artifact(tmp_path, floor=0.5, model="old-model")
        monkeypatch.setattr(get_settings().search, "semantic_floor_calibration_path", path)
        m1, m2 = _mem("m1"), _mem("m2")
        engine = SearchEngine(
            keyword_search=_keyword([]),
            semantic_search=_semantic([(m1, 0.9), (m2, 0.1)]),
        )
        query = SearchQuery(text="hello", mode="semantic", top_k=5, diagnostics=_diag(trace=True))
        result = await engine.search(query)
        assert result.is_ok
        assert isinstance(result, Success)
        assert [r.memory.key for r in result.value] == ["m1", "m2"]
        adv = [a for a in query.diagnostics.advisories if a.code == CALIBRATION_STALE]
        assert len(adv) == 1
        rec = [t for t in query.diagnostics.trace if t["stage"] == "calibration"][-1]
        assert rec["rejected_count"] == 0
        assert rec["kept_count"] == 2
        assert rec["artifact_model"] == "old-model"

    @pytest.mark.asyncio
    async def test_stale_dimensions_disables_gate(self, tmp_path, monkeypatch) -> None:
        path, _ = _write_artifact(tmp_path, dimensions=(get_settings().embedding.dimensions or 0) + 1)
        monkeypatch.setattr(get_settings().search, "semantic_floor_calibration_path", path)
        m = _mem("m")
        engine = SearchEngine(keyword_search=_keyword([]), semantic_search=_semantic([(m, 0.1)]))
        query = SearchQuery(text="hello", mode="semantic", diagnostics=_diag())
        result = await engine.search(query)
        assert result.is_ok
        assert isinstance(result, Success)
        assert any(a.code == CALIBRATION_STALE for a in query.diagnostics.advisories)

    @pytest.mark.asyncio
    async def test_keyword_only_mode_never_applies_calibration(self, tmp_path, monkeypatch) -> None:
        path, _ = _write_artifact(tmp_path, floor=0.5)
        monkeypatch.setattr(get_settings().search, "semantic_floor_calibration_path", path)
        m = _mem("m")
        engine = SearchEngine(keyword_search=_keyword([(m, 0.1)]), semantic_search=_semantic([]))
        query = SearchQuery(text="hello", mode="keyword", diagnostics=_diag(trace=True))
        result = await engine.search(query)
        assert result.is_ok
        assert isinstance(result, Success)
        assert [r.memory.key for r in result.value] == ["m"]
        # other advisories (e.g. missing Sudachi dictionary in CI) are unrelated to calibration
        assert not [a for a in query.diagnostics.advisories if a.code in (CALIBRATION_MISSING, CALIBRATION_STALE)]
        assert not [t for t in query.diagnostics.trace if t["stage"] == "calibration"]

    @pytest.mark.asyncio
    async def test_disabled_calibration_skips_gate_and_advisory(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(get_settings().search, "semantic_floor_enabled", False)
        monkeypatch.setattr(get_settings().search, "semantic_floor_calibration_path", str(tmp_path / "missing.json"))
        m1, m2 = _mem("m1"), _mem("m2")
        engine = SearchEngine(
            keyword_search=_keyword([]),
            semantic_search=_semantic([(m1, 0.9), (m2, 0.1)]),
        )
        query = SearchQuery(text="hello", mode="semantic", diagnostics=_diag(trace=True))
        result = await engine.search(query)
        assert result.is_ok
        assert isinstance(result, Success)
        assert [r.memory.key for r in result.value] == ["m1", "m2"]
        assert query.diagnostics.advisories == []
        rec = [t for t in query.diagnostics.trace if t["stage"] == "calibration"][-1]
        assert rec["enabled"] is False

    @pytest.mark.asyncio
    async def test_trace_disabled_records_nothing(self, tmp_path, monkeypatch) -> None:
        path, _ = _write_artifact(tmp_path, floor=0.5)
        monkeypatch.setattr(get_settings().search, "semantic_floor_calibration_path", path)
        m = _mem("m")
        engine = SearchEngine(keyword_search=_keyword([]), semantic_search=_semantic([(m, 0.9)]))
        query = SearchQuery(text="hello", mode="semantic")
        await engine.search(query)
        assert query.diagnostics.trace == []
