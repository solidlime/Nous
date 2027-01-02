"""Regression tests for A/B/C recall, search, calibration, and LLM fallback fixes."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

if TYPE_CHECKING:
    from pathlib import Path

import numpy as np
import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from nous.application.context.vector_stack import VectorStackMixin
from nous.application.hooks.memory_extraction import _llm_config
from nous.application.memory.recall.context_loader import (
    _build_context_section,
    _score_core_memory,
    _select_reflection_insights_async,
)
from nous.application.memory.recall.injection import _DIGEST_SKIP_TAGS, _build_digest
from nous.application.memory.recall.query_context import expand_query_with_recent_turns
from nous.config.settings import Settings
from nous.domain.config.chat_config import ChatConfig
from nous.domain.memory.entities import Memory
from nous.domain.persona.state_preview import is_persona_info_fresh
from nous.domain.search.calibration import (
    CalibrationArtifact,
    calibrate_from_embeddings,
    clear_calibration_cache,
    is_stale,
    save_calibration,
)
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import get_now
from nous.infrastructure import runtime_status
from nous.infrastructure.sqlite import fts_tokenize


def _mem(
    key: str,
    content: str,
    *,
    tags: list[str] | None = None,
    importance: float = 0.8,
    updated_at: datetime | None = None,
    valid_until: datetime | None = None,
) -> Memory:
    now = updated_at or get_now()
    return Memory(
        key=key,
        content=content,
        tags=tags or [],
        importance=importance,
        created_at=now,
        updated_at=now,
        valid_until=valid_until,
    )


def _state(**overrides):
    base = dict(
        persona="herta",
        emotion="",
        emotion_intensity=0.0,
        mental_state="",
        physical_state="",
        environment="",
        relationship_status="",
        user_info={},
        persona_info={},
        persona_info_updated_at={},
    )
    base.update(overrides)
    return SimpleNamespace(**base)


class _FakeMorpheme:
    def __init__(self, surf: str) -> None:
        self._surf = surf

    def surface(self) -> str:
        return self._surf

    def part_of_speech(self) -> tuple[str, str]:
        return ("名詞", "普通名詞")

    def dictionary_form(self) -> str:
        return self._surf


class _ThreadPrivateTokenizer:
    def __init__(self, fail_once: bool = False) -> None:
        self._in_use = False
        self._lock = threading.Lock()
        self._fail_once = fail_once

    def tokenize(self, text: str) -> list[_FakeMorpheme]:
        if self._fail_once:
            self._fail_once = False
            raise RuntimeError("transient error")
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("Already borrowed")
        try:
            time.sleep(0.01)
            return [_FakeMorpheme(tok) for tok in text.split() if tok]
        finally:
            self._lock.release()


class _FakeDictionary:
    def __init__(self, dict: str) -> None:  # noqa: A002
        self.dict = dict

    def create(self) -> _ThreadPrivateTokenizer:
        return _ThreadPrivateTokenizer()


def test_sudachi_thread_local_avoids_already_borrowed_and_self_heals(tmp_path: Path, monkeypatch):
    dict_path = tmp_path / "sudachi" / fts_tokenize.SUDACHI_DICT_FILENAME
    dict_path.parent.mkdir(parents=True)
    dict_path.write_bytes(b"fake")

    monkeypatch.setenv("NOUS_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(fts_tokenize, "_tokenizer", None)
    monkeypatch.setattr(fts_tokenize, "_dictionary", None)
    monkeypatch.setattr(fts_tokenize, "_load_failed", False)
    monkeypatch.setattr(fts_tokenize, "_had_runtime_error", False)
    monkeypatch.setattr(fts_tokenize, "_thread_local", threading.local())

    import types

    fake_mod = types.SimpleNamespace(Dictionary=_FakeDictionary)
    monkeypatch.setitem(__import__("sys").modules, "sudachipy", fake_mod)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(fts_tokenize.tokenize_for_fts, f"記憶 検索 {i}") for i in range(16)]
        results = [f.result() for f in futs]
    assert all(r.startswith("記憶 検索 ") for r in results)
    snap = runtime_status.snapshot()
    assert snap["tokenizer"]["loaded"] is True
    assert snap["tokenizer"]["error"] == ""

    # Transient runtime error marks unhealthy, next success self-heals.
    flaky = _ThreadPrivateTokenizer(fail_once=True)
    monkeypatch.setattr(fts_tokenize, "_tokenizer", flaky)
    assert fts_tokenize.tokenize_for_fts("a b") == "a b"
    assert runtime_status.snapshot()["tokenizer"]["loaded"] is False
    assert fts_tokenize.tokenize_for_fts("a b") == "a b"
    assert runtime_status.snapshot()["tokenizer"]["loaded"] is True
    assert runtime_status.snapshot()["tokenizer"]["error"] == ""


def test_digest_skips_journal_todo():
    assert "journal:todo" in _DIGEST_SKIP_TAGS
    ctx = MagicMock()
    ctx.memory_service.get_recent.return_value = Success(
        [
            _mem("memory_20270101000001_1_aaaa1111", "明日のタスク", tags=["journal:todo"]),
            _mem("memory_20270101000002_1_bbbb2222", "通常の会話記憶", tags=["chat"]),
        ]
    )
    out = _build_digest(ctx, ChatConfig(persona="herta", memory_digest_count=5))
    assert "通常の会話記憶" in out
    assert "明日のタスク" not in out


def test_core_memory_project_scoring_prioritizes_project_and_identity():
    old = get_now() - timedelta(days=120)
    untagged_personal = _mem("u1", "個人の昔の雑談", tags=[], importance=1.0, updated_at=old)
    proj_mem = _mem("p1", "Nous 設計ルール", tags=["project:nous"], importance=0.8, updated_at=old)
    ident_mem = _mem("i1", "私は天才クラブ#83", tags=["identity"], importance=0.8, updated_at=old)
    s_untagged = _score_core_memory(untagged_personal, project="nous", query_text="設計")
    s_proj = _score_core_memory(proj_mem, project="nous", query_text="設計")
    s_ident = _score_core_memory(ident_mem, project="nous", query_text="設計")
    assert s_proj > s_untagged
    assert s_ident > s_untagged


@pytest.mark.asyncio
async def test_reflection_uses_calibrated_floor_and_caps_at_2_for_project(tmp_path: Path):
    clear_calibration_cache()
    cal_path = tmp_path / "calibration" / "semantic_floor.json"
    art = CalibrationArtifact(
        version=1,
        mode="percentile",
        floor=0.80,
        null_mean=0.5,
        null_std=0.1,
        sample_size=100,
        pairs=1000,
        measured_at="2027-01-01T00:00:00+00:00",
        model="m1",
        dimensions=2,
        corpus_size=100,
    )
    save_calibration(cal_path, art)

    class _Emb:
        config = SimpleNamespace(model="m1", dimensions=2)

        async def async_encode(self, text: str, *, is_query: bool = False):
            return np.array([1.0, 0.0])

        async def async_encode_batch(self, texts: list[str], *, is_query: bool = False):
            table = {
                "mid": np.array([0.65, 0.76]),
                "hi1": np.array([0.95, 0.31]),
                "hi2": np.array([0.94, 0.34]),
                "hi3": np.array([0.93, 0.36]),
            }
            return [table[t] for t in texts]

    settings = Settings(data_root=str(tmp_path))
    ctx = SimpleNamespace(_embedding=_Emb(), _vector_store=None, settings=settings, _config=ChatConfig())
    cands = [_mem("r0", "mid"), _mem("r1", "hi1"), _mem("r2", "hi2"), _mem("r3", "hi3")]
    kept_proj = await _select_reflection_insights_async(ctx, "herta", "q", cands, ChatConfig(), project="nous")
    assert kept_proj == ["hi1", "hi2"]
    kept_casual = await _select_reflection_insights_async(ctx, "herta", "q", cands, ChatConfig(), project=None)
    assert kept_casual == ["hi1", "hi2", "hi3"]


def test_expand_query_falls_back_to_assistant_and_skips_error_turns(monkeypatch):
    monkeypatch.setattr(fts_tokenize, "_get_tokenizer", lambda: None)
    now = datetime.now(UTC)
    events = [
        SimpleNamespace(
            event_type="turn.completed",
            timestamp=(now - timedelta(minutes=2)).isoformat(),
            detail=json.dumps({"user_text": "2で", "assistant_text": "⚠ OpenRouter 402 error"}),
        ),
        SimpleNamespace(
            event_type="turn.completed",
            timestamp=(now - timedelta(minutes=3)).isoformat(),
            detail=json.dumps({"user_text": "2で", "assistant_text": "semantic_floor calibration 設定を勧める"}),
        ),
    ]
    out = expand_query_with_recent_turns("進めて", events, max_terms=4)
    assert "semantic_floor" in out or "calibration" in out
    assert "openrouter" not in out


@pytest.mark.asyncio
async def test_context_note_and_carry_project_separation():
    now = get_now()
    stale_ts = now - timedelta(hours=13)
    fresh_ts = now - timedelta(hours=2)
    st = _state(
        persona_info={
            "context_note": "global note",
            "context_note:nous": "nous scoped note",
            "context_note:other": "other scoped note",
        },
        persona_info_updated_at={
            "context_note": fresh_ts,
            "context_note:nous": fresh_ts,
            "context_note:other": fresh_ts,
        },
    )
    assert is_persona_info_fresh(st, "context_note:nous", now) is True
    st_expired = _state(persona_info_updated_at={"context_note:nous": stale_ts})
    assert is_persona_info_fresh(st_expired, "context_note:nous", now) is False

    ctx = MagicMock()
    ctx.persona = "herta"
    ctx.memory_service.get_top_by_importance.return_value = Success([])
    ctx.memory_service.get_by_tag_groups.return_value = Success(
        {
            ("journal:carry",): [
                _mem(
                    "memory_20270101000010_1_aaaa1111",
                    "別PJの伝えたい",
                    tags=["journal:carry", "project:other"],
                    valid_until=now + timedelta(hours=6),
                ),
                _mem(
                    "memory_20270101000011_1_bbbb2222",
                    "nousの伝えたい",
                    tags=["journal:carry", "project:nous"],
                    valid_until=now + timedelta(hours=6),
                ),
                _mem(
                    "memory_20270101000012_1_cccc3333",
                    "共通の伝えたい",
                    tags=["journal:carry"],
                    valid_until=now + timedelta(hours=6),
                ),
            ]
        }
    )
    ctx.equipment_service.get_equipment.return_value = Success({})

    state_proj, _ = await _build_context_section(ctx, st, project="nous", query_text="作業しよう")
    assert "nous scoped note" in state_proj
    assert "global note" not in state_proj
    assert "other scoped note" not in state_proj
    assert "nousの伝えたい" in state_proj
    assert "共通の伝えたい" in state_proj
    assert "別PJの伝えたい" not in state_proj

    state_casual, _ = await _build_context_section(ctx, st, project=None, query_text="雑談しよう")
    assert "global note" in state_casual
    assert "nous scoped note" not in state_casual
    assert "other scoped note" not in state_casual


def test_search_route_filters_recent_events_by_project(monkeypatch):
    from nous.api.http.routers.memory.search import register_search_routes

    class _FakeMCP:
        def __init__(self) -> None:
            self.routes = []

        def custom_route(self, path: str, methods: list[str]):
            def _dec(fn):
                from starlette.routing import Route

                self.routes.append(Route(path, fn, methods=methods))
                return fn

            return _dec

    captured: list[str] = []

    async def _fake_search(query):
        captured.append(query.text)
        return Success([])

    class _EventRepo:
        def get_by_persona(self, persona: str, *, event_type: str, limit: int = 4):
            if event_type != "turn.completed":
                return []
            return [
                SimpleNamespace(
                    event_type="turn.completed",
                    timestamp=datetime.now(UTC).isoformat(),
                    detail=json.dumps({"project": "other", "user_text": "SECRET_OTHER_TOPIC", "assistant_text": "ok"}),
                ),
                SimpleNamespace(
                    event_type="turn.completed",
                    timestamp=datetime.now(UTC).isoformat(),
                    detail=json.dumps({"project": "nous", "user_text": "NOUS_RECALL_TOPIC", "assistant_text": "ok"}),
                ),
            ]

    fake_ctx = SimpleNamespace(
        persona="herta",
        search_engine=SimpleNamespace(search=_fake_search, set_persona=lambda _p: None),
        persona_service=SimpleNamespace(get_state=lambda _p: Success(_state())),
        memory_service=SimpleNamespace(get_recent=lambda limit=10: Success([])),
        memory_repo=None,
        _session_event_repo=_EventRepo(),
        _config=ChatConfig(persona="herta"),
        _wiki_store=None,
    )
    monkeypatch.setattr("nous.api.http.routers.memory.search._safe_get_context", lambda _p: fake_ctx)
    monkeypatch.setattr("nous.api.http.routers.memory.search._preview_persona_state", lambda _c, _p: None)
    monkeypatch.setattr(fts_tokenize, "_get_tokenizer", lambda: None)

    mcp = _FakeMCP()
    register_search_routes(mcp)
    client = TestClient(Starlette(routes=mcp.routes))
    resp = client.get("/api/search/herta?q=進めて&project=nous&inject=1&limit=3")
    assert resp.status_code == 200
    assert captured
    assert "nous_recall_topic" in captured[0].lower()
    assert "secret_other_topic" not in captured[0].lower()


def test_calibration_corpus_size_staleness_and_micro_batches(tmp_path: Path):
    legacy = CalibrationArtifact.from_dict(
        {
            "version": 1,
            "mode": "percentile",
            "floor": 0.6,
            "null_mean": 0.4,
            "null_std": 0.1,
            "sample_size": 200,
            "pairs": 100,
            "measured_at": "2027-01-01T00:00:00+00:00",
            "model": "m1",
            "dimensions": 4,
        }
    )
    assert legacy.corpus_size is None
    assert not is_stale(legacy, "m1", 4, current_corpus_size=400)
    assert is_stale(legacy, "m1", 4, current_corpus_size=500)

    art = calibrate_from_embeddings([[1.0, 0.0], [0.0, 1.0]], model="m1", dimensions=2, corpus_size=1000)
    assert art.corpus_size == 1000
    assert not is_stale(art, "m1", 2, current_corpus_size=1400)
    assert is_stale(art, "m1", 2, current_corpus_size=1600)

    db_path = tmp_path / "persona" / "herta" / "db" / "memory.sqlite"
    db_path.parent.mkdir(parents=True)
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE memories (content TEXT, lifecycle_status TEXT)")
    con.executemany(
        "INSERT INTO memories VALUES (?, 'active')",
        [(f"sample memory {i} text",) for i in range(40)],
    )
    con.commit()
    con.close()

    batch_sizes: list[int] = []

    class _FakeEmb:
        config = SimpleNamespace(model="m1", dimensions=4)

        def encode_batch(self, items: list[str], *, is_query: bool = False):
            batch_sizes.append(len(items))
            return np.ones((len(items), 4), dtype=float)

    settings = Settings(data_root=str(tmp_path))
    res = VectorStackMixin._run_semantic_floor_calibration(
        embedding=_FakeEmb(),  # type: ignore[arg-type]
        persona="herta",
        data_root=str(tmp_path),
        settings_snapshot=settings,
        force=False,
    )
    assert res["status"] == "calibrated"
    assert res["corpus_size"] == 40
    assert batch_sizes and max(batch_sizes) == 8


def test_admin_calibration_and_recalibrate_endpoints(tmp_path: Path, monkeypatch):
    from nous.api.http.routers.admin import register_admin_routes

    class _FakeMCP:
        def __init__(self) -> None:
            self.routes = []

        def custom_route(self, path: str, methods: list[str]):
            def _dec(fn):
                from starlette.routing import Route

                self.routes.append(Route(path, fn, methods=methods))
                return fn

            return _dec

    settings = Settings(data_root=str(tmp_path))
    cal_path = tmp_path / "calibration" / "semantic_floor.json"
    clear_calibration_cache()
    save_calibration(
        cal_path,
        calibrate_from_embeddings(
            [[1.0, 0.0], [0.0, 1.0]],
            model=settings.embedding.model,
            dimensions=settings.embedding.dimensions,
            corpus_size=100,
        ),
    )

    fake_ctx = SimpleNamespace(calibrate_semantic_floor=lambda *, force=True: {"status": "calibrated", "force": force})
    monkeypatch.setattr("nous.config.settings.get_settings", lambda: settings)
    monkeypatch.setattr("nous.application.use_cases.AppContextRegistry.snapshot", lambda: [("herta", fake_ctx)])
    monkeypatch.setattr(
        "nous.config.runtime_config.RuntimeConfigManager.get_effective_value",
        lambda self, cat, key: (
            ("secret-admin-key-123456", "override") if (cat, key) == ("general", "api_key") else ("", "default")
        ),
    )

    mcp = _FakeMCP()
    register_admin_routes(mcp)
    client = TestClient(Starlette(routes=mcp.routes))

    r_get = client.get("/api/settings/calibration")
    assert r_get.status_code == 200
    assert r_get.json()["calibrated"] is True
    assert r_get.json()["corpus_size"] == 100

    assert client.post("/api/settings/recalibrate").status_code == 401
    r_post = client.post(
        "/api/settings/recalibrate",
        headers={"Authorization": "Bearer secret-admin-key-123456"},
        json={"persona": "herta", "force": True},
    )
    assert r_post.status_code == 200
    assert r_post.json() == {"status": "calibrated", "force": True}


def test_hook_llm_config_fallback_cases(monkeypatch):
    from nous.domain.config.provider_config import ProviderConfig

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(
        "nous.config.runtime_config.RuntimeConfigManager.get_effective_value",
        lambda self, cat, key: ("", "default"),
    )

    # 1. Explicit enrichment key wins
    s_with_key = Settings()
    s_with_key.memory_enrichment.provider = "openrouter"
    s_with_key.memory_enrichment.model = "openai/gpt-4o-mini"
    s_with_key.memory_enrichment.base_url = "https://openrouter.ai/api/v1"
    s_with_key.memory_enrichment.api_key = "or-explicit"
    chat_openai = ChatConfig(
        persona="herta",
        provider_config=ProviderConfig(
            provider="openai", model="Orchestrator", base_url="http://nas:4000/v1", api_key="litellm-key"
        ),
    )
    cfg1 = _llm_config(s_with_key, "hello", chat_config=chat_openai)
    assert (cfg1.provider, cfg1.model, cfg1.base_url, cfg1.api_key) == (
        "openrouter",
        "openai/gpt-4o-mini",
        "https://openrouter.ai/api/v1",
        "or-explicit",
    )

    # 2. Same-provider fallback keeps enrichment model/base_url if set
    s_same = Settings()
    s_same.memory_enrichment.provider = "openai"
    s_same.memory_enrichment.model = "custom-mini"
    s_same.memory_enrichment.base_url = "http://custom/v1"
    s_same.memory_enrichment.api_key = None
    cfg2 = _llm_config(s_same, "hello", chat_config=chat_openai)
    assert (cfg2.provider, cfg2.model, cfg2.base_url, cfg2.api_key) == (
        "openai",
        "custom-mini",
        "http://custom/v1",
        "litellm-key",
    )

    # 3. Different-provider fallback swaps full 4-tuple (no cross-provider key mixing)
    s_diff = Settings()
    s_diff.memory_enrichment.provider = "openrouter"
    s_diff.memory_enrichment.model = "openai/gpt-4o-mini"
    s_diff.memory_enrichment.base_url = "https://openrouter.ai/api/v1"
    s_diff.memory_enrichment.api_key = None
    cfg3 = _llm_config(s_diff, "hello", chat_config=chat_openai)
    assert (cfg3.provider, cfg3.model, cfg3.base_url, cfg3.api_key) == (
        "openai",
        "Orchestrator",
        "http://nas:4000/v1",
        "litellm-key",
    )

    # 4. Both empty stays empty
    chat_empty = ChatConfig(persona="herta", provider_config=ProviderConfig(provider="openai", api_key=None))
    cfg4 = _llm_config(s_diff, "hello", chat_config=chat_empty)
    assert cfg4.api_key == ""

    # 5. Cross-provider fallback with empty chat base_url must NOT leak enrich.base_url
    chat_sdk_default = ChatConfig(
        persona="herta",
        provider_config=ProviderConfig(provider="openai", model="gpt-4o", base_url="", api_key="oa-key"),
    )
    cfg5 = _llm_config(s_diff, "hello", chat_config=chat_sdk_default)
    assert (cfg5.provider, cfg5.model, cfg5.base_url, cfg5.api_key) == ("openai", "gpt-4o", "", "oa-key")


def test_recalibrate_force_validation_busy_and_sanitized_error(monkeypatch):
    from nous.api.http.routers.admin import register_admin_routes

    class _FakeMCP:
        def __init__(self) -> None:
            self.routes = []

        def custom_route(self, path: str, methods: list[str]):
            def _dec(fn):
                from starlette.routing import Route

                self.routes.append(Route(path, fn, methods=methods))
                return fn

            return _dec

    outcome: dict[str, object] = {"status": "calibrated", "force": False}
    seen_force: list[bool] = []

    def _fake_cal(*, force: bool = True):
        seen_force.append(force)
        return dict(outcome)

    monkeypatch.setattr(
        "nous.application.use_cases.AppContextRegistry.snapshot",
        lambda: [("herta", SimpleNamespace(calibrate_semantic_floor=_fake_cal))],
    )
    monkeypatch.setattr(
        "nous.config.runtime_config.RuntimeConfigManager.get_effective_value",
        lambda self, cat, key: ("", "default"),
    )
    mcp = _FakeMCP()
    register_admin_routes(mcp)
    client = TestClient(Starlette(routes=mcp.routes))

    assert client.post("/api/settings/recalibrate", json={"force": "invalid"}).status_code == 400
    r_false = client.post("/api/settings/recalibrate", json={"force": "false"})
    assert r_false.status_code == 200 and seen_force == [False]

    outcome.clear()
    outcome.update({"status": "busy", "error": "calibration_in_progress"})
    assert client.post("/api/settings/recalibrate", json={"force": True}).status_code == 409

    outcome.clear()
    outcome.update({"status": "error", "error": "/secret/path.sqlite"})
    r_err = client.post("/api/settings/recalibrate", json={"force": True})
    assert r_err.status_code == 500
    assert "/secret/path.sqlite" not in r_err.text


@pytest.mark.asyncio
async def test_mixed_case_project_slug_and_blank_context_note():
    from nous.application.memory.recall.injection import build_curiosity_queue

    old = get_now() - timedelta(days=90)
    proj_mixed = _mem("p1", "Nous ルール", tags=["project:Nous"], importance=0.8, updated_at=old)
    untagged = _mem("u1", "個人雑談", tags=[], importance=1.0, updated_at=old)
    assert _score_core_memory(proj_mixed, project="nous", query_text="ルール") > _score_core_memory(
        untagged, project="nous", query_text="ルール"
    )

    oq_ctx = MagicMock()
    oq_ctx.memory_service.get_by_tags.return_value = Success(
        [_mem("q1", "Nous の検索改善", tags=["open-question", "project:Nous"])]
    )
    assert "q1" in build_curiosity_queue(oq_ctx, project="nous", query_text="検索改善")

    now = get_now()
    st = _state(
        persona_info={"context_note": "有効な全体メモ", "context_note:nous": "   "},
        persona_info_updated_at={"context_note": now, "context_note:nous": now},
    )
    ctx = MagicMock()
    ctx.persona = "herta"
    ctx.memory_service.get_top_by_importance.return_value = Success([])
    ctx.memory_service.get_by_tag_groups.return_value = Success({})
    ctx.equipment_service.get_equipment.return_value = Success({})
    state_proj, _ = await _build_context_section(ctx, st, project="nous", query_text="作業")
    assert "有効な全体メモ" in state_proj
