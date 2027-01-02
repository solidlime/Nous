"""リフレクション記憶の検索降格と注入フィルタ（無関係想起対策）。

reflection タグ付き記憶は主題不定の抽象文 (importance 高め) で、通常検索に
無選別混入する。MemGPT archival 分離相当の対処:
① 複合スコアの reflection ペナルティ係数——適用は SearchEngine の RankPolicy 段
   （真の recall 経路）に移設: ``tests/unit/test_search_rank_policy.py``。
   caller（memory_retriever）は config 値から RankPolicy を組み立てて渡すだけ。
② 無条件注入に相対閾値フィルタ (max_sim - margin AND floor)。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from nous.domain.config.chat_config import ChatConfig
from nous.domain.memory.entities import Memory
from nous.domain.shared.result import Success
from nous.domain.shared.time_utils import get_now


def _mem(
    key: str,
    content: str,
    tags: list[str] | None = None,
    importance: float = 0.9,
    created_at=None,
) -> Memory:
    now = created_at if created_at is not None else get_now()
    return Memory(
        key=key,
        content=content,
        created_at=now,
        updated_at=now,
        importance=importance,
        tags=tags or [],
    )


def _state() -> SimpleNamespace:
    return SimpleNamespace(
        persona="herta",
        emotion="",
        emotion_intensity=0.0,
        mental_state="",
        physical_state="",
        environment="",
        relationship_status="",
        user_info={},
        persona_info={},
    )


def _ctx_with_reflections(reflections: list[Memory], vecs: dict, config) -> MagicMock:
    """context_loader 用 ctx: reflection タグのみ返し、埋め込みは固定ベクトル辞書。"""
    ctx = MagicMock()
    ctx.connection.get_memory_db.side_effect = Exception("no db in unit test")

    def _by_tags(tags):
        if "reflection" in tags:
            return Success(reflections)
        return Success([])

    ctx.memory_service.get_by_tags = MagicMock(side_effect=_by_tags)
    ctx._embedding = MagicMock()
    ctx._embedding.encode = MagicMock(side_effect=lambda text, is_query=False: vecs[text])
    ctx._config = config
    return ctx


class TestReflectionPenaltyConfig:
    def test_penalty_clamped_01_to_1(self):
        from nous.domain.config.session_config import SessionConfig

        assert SessionConfig(reflection_retrieval_penalty=0.05).reflection_retrieval_penalty == 0.1
        assert SessionConfig(reflection_retrieval_penalty=2.0).reflection_retrieval_penalty == 1.0

    def test_similarity_threshold_clamped_0_to_1(self):
        from nous.domain.config.session_config import SessionConfig

        assert SessionConfig(reflection_injection_min_similarity=-0.1).reflection_injection_min_similarity == 0.0
        assert SessionConfig(reflection_injection_min_similarity=1.5).reflection_injection_min_similarity == 1.0

    def test_injection_margin_clamped_0_to_1(self):
        from nous.domain.config.session_config import SessionConfig

        assert SessionConfig(reflection_injection_margin=-0.5).reflection_injection_margin == 0.0
        assert SessionConfig(reflection_injection_margin=2.0).reflection_injection_margin == 1.0
        assert SessionConfig().reflection_injection_margin == 0.08


class TestReflectionInjectionSimilarity:
    @pytest.mark.asyncio
    async def test_low_similarity_reflection_dropped(self):
        """類似度が閾値未満の reflection は注入から落ち、高いものは残る。"""
        from nous.application.memory.recall.context_loader import _build_context_section

        refs = [_mem("r1", "related"), _mem("r2", "unrelated")]
        vecs = {
            "ユーザーの発言": np.array([1.0, 0.0]),
            "related": np.array([1.0, 0.0]),
            "unrelated": np.array([0.0, 1.0]),
        }
        ctx = _ctx_with_reflections(refs, vecs, ChatConfig())
        turn_ctx = SimpleNamespace(session_id="t", user_message="ユーザーの発言")
        section = "\n".join(await _build_context_section(ctx, _state(), turn_ctx))
        assert "related" in section
        assert "unrelated" not in section

    @pytest.mark.asyncio
    async def test_zero_threshold_keeps_all(self):
        """閾値 0.0 → 無効（現行動作: 全 reflection 注入、埋め込みを呼ばない）。"""
        from nous.application.memory.recall.context_loader import _build_context_section

        refs = [_mem("r1", "related"), _mem("r2", "unrelated")]
        vecs: dict = {}
        ctx = _ctx_with_reflections(refs, vecs, ChatConfig(reflection_injection_min_similarity=0.0))
        turn_ctx = SimpleNamespace(session_id="t", user_message="ユーザーの発言")
        section = "\n".join(await _build_context_section(ctx, _state(), turn_ctx))
        assert "related" in section
        assert "unrelated" in section
        assert not ctx._embedding.encode.called

    @pytest.mark.asyncio
    async def test_no_embedding_fails_open(self):
        """埋め込みモデル無し → 現行動作（fail-open、全部注入）。"""
        from nous.application.memory.recall.context_loader import _build_context_section

        refs = [_mem("r1", "related"), _mem("r2", "unrelated")]
        ctx = _ctx_with_reflections(refs, {}, ChatConfig())
        ctx._embedding = None
        turn_ctx = SimpleNamespace(session_id="t", user_message="ユーザーの発言")
        section = "\n".join(await _build_context_section(ctx, _state(), turn_ctx))
        assert "related" in section
        assert "unrelated" in section


class TestReflectionInjectionMargin:
    """相対閾値: sim >= (max_sim - margin) AND sim >= floor。

    絶対コサインでは関連 (0.82-0.92) / 無関係 (0.73-0.84) の分布が重なるため、
    候補集合内の最大値との差で分離する。
    """

    def _vecs(self) -> dict:
        return {
            "ユーザーの発言": np.array([1.0, 0.0]),
            "best": np.array([0.9, 0.1]),  # cos 0.9
            "middle": np.array([0.8, 0.2]),  # cos 0.8
            "weak": np.array([0.5, 0.5]),  # cos 0.5
        }

    @pytest.mark.asyncio
    async def test_relative_margin_drops_second_tier(self):
        """floor は超えるが max-0.08 未満の候補は落とす。"""
        from nous.application.memory.recall.context_loader import _build_context_section

        refs = [_mem("r1", "best"), _mem("r2", "middle"), _mem("r3", "weak")]
        ctx = _ctx_with_reflections(refs, self._vecs(), ChatConfig(reflection_injection_margin=0.08))
        turn_ctx = SimpleNamespace(session_id="t", user_message="ユーザーの発言")
        section = "\n".join(await _build_context_section(ctx, _state(), turn_ctx))
        assert "best" in section
        # middle (0.8) は floor 0.45 以上だが max-0.08=0.82 未満 → 落ちる
        assert "middle" not in section
        assert "weak" not in section

    @pytest.mark.asyncio
    async def test_margin_1_ignores_relative_gate(self):
        """margin=1.0 → 相対ゲート無効、floor のみ効く。"""
        from nous.application.memory.recall.context_loader import _build_context_section

        refs = [_mem("r1", "best"), _mem("r2", "middle"), _mem("r3", "weak")]
        ctx = _ctx_with_reflections(refs, self._vecs(), ChatConfig(reflection_injection_margin=1.0))
        turn_ctx = SimpleNamespace(session_id="t", user_message="ユーザーの発言")
        section = "\n".join(await _build_context_section(ctx, _state(), turn_ctx))
        assert "best" in section
        assert "middle" in section
        assert "weak" in section

    @pytest.mark.asyncio
    async def test_single_candidate_floor_only(self):
        """候補1件は相対比較が自明に真 → floor のみ（旧絶対閾値と同一挙動）。"""
        from nous.application.memory.recall.context_loader import _build_context_section

        refs = [_mem("r1", "middle")]
        ctx = _ctx_with_reflections(refs, self._vecs(), ChatConfig(reflection_injection_margin=0.08))
        turn_ctx = SimpleNamespace(session_id="t", user_message="ユーザーの発言")
        section = "\n".join(await _build_context_section(ctx, _state(), turn_ctx))
        assert "middle" in section  # 0.8 >= floor 0.45 かつ max=自分 → 残る


class TestPerRequestConfigWins:
    """per-request ChatConfig が ctx（Registry キャッシュ）の config より優先されること。

    ``AppContext._config`` は persona の AppContext 生成時に 1 回だけ読まれる。UI で
    ``reflection_injection_*`` を変えても、チャットが毎リクエスト読む ChatConfig を
    読み手に渡さない限り再起動まで反映されなかった（初期化時の焼き込み）。
    """

    def test_threshold_helpers_prefer_argument(self):
        from nous.application.memory.recall.context_loader import (
            _reflection_injection_margin,
            _reflection_similarity_threshold,
        )

        ctx = SimpleNamespace(_config=ChatConfig())  # 既定 0.45 / 0.08
        cfg = ChatConfig(reflection_injection_min_similarity=0.7, reflection_injection_margin=0.2)
        assert _reflection_similarity_threshold(ctx, cfg) == 0.7
        assert _reflection_injection_margin(ctx, cfg) == 0.2
        # 後方互換: 引数省略時は従来どおり ctx の config
        assert _reflection_similarity_threshold(ctx) == 0.45
        assert _reflection_injection_margin(ctx) == 0.08

    @pytest.mark.asyncio
    async def test_section_honours_argument_config(self):
        from nous.application.memory.recall.context_loader import _build_context_section

        refs = [_mem("r1", "related"), _mem("r2", "unrelated")]
        vecs = {
            "ユーザーの発言": np.array([1.0, 0.0]),
            "related": np.array([1.0, 0.0]),
            "unrelated": np.array([0.0, 1.0]),
        }
        # ctx 側は 0.9（無関係側は落ちる設定）、引数側は 0.0（フィルタ無効 = embed せず先頭3件）
        ctx = _ctx_with_reflections(refs, vecs, ChatConfig(reflection_injection_min_similarity=0.9))
        turn_ctx = SimpleNamespace(session_id="t", user_message="ユーザーの発言")
        section = "\n".join(
            await _build_context_section(
                ctx, _state(), turn_ctx, config=ChatConfig(reflection_injection_min_similarity=0.0)
            )
        )
        assert "related" in section
        assert "unrelated" in section
        assert not ctx._embedding.encode.called


class _AsyncFakeEmbedding:
    def __init__(self, vecs: dict[str, np.ndarray], *, model: str = "m1", dimensions: int | None = 2):
        self.vecs = vecs
        self.config = SimpleNamespace(model=model, dimensions=dimensions)
        self.async_encode_calls: list[tuple[str, bool]] = []
        self.async_batch_calls: list[tuple[list[str], bool]] = []

    async def async_encode(self, text: str, *, is_query: bool = False) -> np.ndarray:
        self.async_encode_calls.append((text, is_query))
        return self.vecs[text]

    async def async_encode_batch(self, texts: list[str], *, is_query: bool = False) -> list[np.ndarray]:
        self.async_batch_calls.append((list(texts), is_query))
        return [self.vecs[t] for t in texts]


class _AsyncFakeVectorStore:
    def __init__(self, result):
        self.result = result
        self.calls: list[tuple[str, list[str]]] = []

    async def retrieve_vectors(self, persona: str, keys: list[str]):
        self.calls.append((persona, list(keys)))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class TestReflectionInjectionAsync:
    @pytest.mark.asyncio
    async def test_qdrant_hit_skips_document_encoding(self):
        from nous.application.memory.recall.context_loader import _select_reflection_insights_async

        refs = [_mem("r1", "related"), _mem("r2", "unrelated")]
        emb = _AsyncFakeEmbedding({"q": np.array([1.0, 0.0])})
        vs = _AsyncFakeVectorStore(Success({"r1": np.array([1.0, 0.0]), "r2": np.array([0.0, 1.0])}))
        ctx = SimpleNamespace(_embedding=emb, _vector_store=vs, _config=ChatConfig())

        kept = await _select_reflection_insights_async(ctx, "herta", "q", refs, ChatConfig())

        assert kept == ["related"]
        assert emb.async_encode_calls == [("q", True)]
        assert emb.async_batch_calls == []
        assert vs.calls == [("herta", ["r1", "r2"])]

    @pytest.mark.asyncio
    async def test_partial_miss_encodes_only_missing_and_caches(self):
        from nous.application.memory.recall.context_loader import _select_reflection_insights_async

        refs = [_mem("r1", "from_qdrant"), _mem("r2", "missing_a"), _mem("r3", "missing_a")]
        emb = _AsyncFakeEmbedding(
            {
                "q": np.array([1.0, 0.0]),
                "missing_a": np.array([0.95, 0.0]),
            }
        )
        vs = _AsyncFakeVectorStore(Success({"r1": np.array([1.0, 0.0])}))
        ctx = SimpleNamespace(_embedding=emb, _vector_store=vs, _config=ChatConfig())

        first = await _select_reflection_insights_async(ctx, "herta", "q", refs, ChatConfig())
        second = await _select_reflection_insights_async(ctx, "herta", "q", refs, ChatConfig())

        assert first == ["from_qdrant", "missing_a", "missing_a"]
        assert second == ["from_qdrant", "missing_a", "missing_a"]
        assert emb.async_batch_calls == [(["missing_a"], False)]

    @pytest.mark.asyncio
    async def test_dimension_mismatch_falls_back_to_encoding(self):
        from nous.application.memory.recall.context_loader import _select_reflection_insights_async

        refs = [_mem("r1", "bad_dim")]
        emb = _AsyncFakeEmbedding({"q": np.array([1.0, 0.0]), "bad_dim": np.array([1.0, 0.0])})
        vs = _AsyncFakeVectorStore(Success({"r1": np.array([1.0, 0.0, 0.0])}))
        ctx = SimpleNamespace(_embedding=emb, _vector_store=vs, _config=ChatConfig())

        kept = await _select_reflection_insights_async(ctx, "herta", "q", refs, ChatConfig())

        assert kept == ["bad_dim"]
        assert emb.async_batch_calls == [(["bad_dim"], False)]

    @pytest.mark.asyncio
    async def test_qdrant_failure_or_exception_falls_back_to_batch_encode(self):
        from nous.application.memory.recall.context_loader import _select_reflection_insights_async
        from nous.domain.shared.result import Failure

        refs = [_mem("r1", "related"), _mem("r2", "unrelated")]
        for err_result in (Failure("down"), RuntimeError("boom")):
            emb = _AsyncFakeEmbedding(
                {
                    "q": np.array([1.0, 0.0]),
                    "related": np.array([1.0, 0.0]),
                    "unrelated": np.array([0.0, 1.0]),
                }
            )
            vs = _AsyncFakeVectorStore(err_result)
            ctx = SimpleNamespace(_embedding=emb, _vector_store=vs, _config=ChatConfig())

            kept = await _select_reflection_insights_async(ctx, "herta", "q", refs, ChatConfig())

            assert kept == ["related"]
            assert emb.async_batch_calls == [(["related", "unrelated"], False)]

    @pytest.mark.asyncio
    async def test_model_or_dim_change_invalidates_reflection_cache(self):
        from nous.application.memory.recall.context_loader import _select_reflection_insights_async

        refs = [_mem("r1", "cached_item")]
        emb = _AsyncFakeEmbedding(
            {"q": np.array([1.0, 0.0]), "cached_item": np.array([1.0, 0.0])}, model="m1", dimensions=2
        )
        vs = _AsyncFakeVectorStore(Success({}))
        ctx = SimpleNamespace(_embedding=emb, _vector_store=vs, _config=ChatConfig())

        await _select_reflection_insights_async(ctx, "herta", "q", refs, ChatConfig())
        emb.config.model = "m2"
        await _select_reflection_insights_async(ctx, "herta", "q", refs, ChatConfig())
        emb.config.dimensions = 3
        emb.vecs["q"] = np.array([1.0, 0.0, 0.0])
        emb.vecs["cached_item"] = np.array([1.0, 0.0, 0.0])
        await _select_reflection_insights_async(ctx, "herta", "q", refs, ChatConfig())

        assert len(emb.async_batch_calls) == 3
