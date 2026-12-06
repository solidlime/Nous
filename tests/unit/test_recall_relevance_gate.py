"""recalled_memory の採否（#256 v2）— 根拠の来歴だけで決める。

採否の根拠は admission_cosine / admission_lexical（**元の問い（hop 1）で測った値**）だけ。
composite の score（importance/構造の加点入り）も、生の cosine（hop ごとに問いが変わる）も
根拠にしない。根拠が無い行は棄却する — 欠測を一致に読み替えない。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from nous.application.chat.pipeline.injection import admit_memories, build_injection_block, format_memory_lines
from nous.domain.config.chat_config import ChatConfig
from nous.domain.memory.entities import Memory
from nous.domain.search.engine import SearchEngine, SearchQuery, invalidate_query_cache
from nous.domain.search.judge import JudgeVerdict
from nous.domain.search.models import SearchResult
from nous.domain.search.policy import RankPolicy
from nous.domain.search.ranker import RRFRanker
from nous.domain.shared.result import Success


def _mem(key: str, *, importance: float = 0.5) -> Memory:
    now = datetime.now(UTC) - timedelta(hours=1)
    return Memory(key=key, content=f"内容-{key}", created_at=now, updated_at=now, importance=importance)


def _row(
    key: str,
    *,
    score: float = 0.5,
    cosine: float | None = None,
    lexical_score: float | None = None,
    admission_cosine: float | None = None,
    admission_lexical: float | None = None,
    importance: float = 0.5,
    source: str = "semantic",
) -> SearchResult:
    """実物の SearchResult（dict モックにしない — 属性名のドリフトを検出するため）。"""
    return SearchResult(
        memory=_mem(key, importance=importance),
        score=score,
        source=source,
        cosine=cosine,
        lexical_score=lexical_score,
        admission_cosine=admission_cosine,
        admission_lexical=admission_lexical,
    )


def _keys(text: str) -> list[str]:
    return [line.rsplit("（", 1)[-1].rstrip("）") for line in text.splitlines() if line.startswith("- ")]


# ---------------------------------------------------------------------------
# 採否（1 関数）
# ---------------------------------------------------------------------------


def test_high_importance_low_cosine_is_dropped():
    """不具合の再現: importance 1.0 で composite が高くても、根拠が無ければ落とす。"""
    rows = [
        _row("noise", score=0.45, admission_cosine=0.05, importance=1.0),
        _row("hit", score=0.42, admission_cosine=0.78),
    ]
    admission = admit_memories(rows, min_relevance=0.75)
    assert [r.memory.key for r in admission.rows] == ["hit"]
    assert admission.keys == {"hit"}
    assert admission.rejected == 1


def test_measured_related_floor_value_survives():
    """受け入れ(4): 実測の related 最小 0.7536 は床 0.75 で落ちない。"""
    admission = admit_memories([_row("related", admission_cosine=0.7536)], min_relevance=0.75)
    assert admission.keys == {"related"}


def test_unrelated_but_high_cosine_still_passes():
    """既知の限界: 本番実測で related の最小 0.7536 < unrelated の最大 0.8238。

    cosine 単体では分離できないため、0.75 を越えた無関係候補は注入される。
    ここを直すにはクエリ側か coverage 側の改善が要る（#256 の残作業）。
    """
    admission = admit_memories([_row("unrelated", score=0.9, admission_cosine=0.8238)], min_relevance=0.75)
    assert admission.keys == {"unrelated"}


def test_lexical_evidence_passes_without_cosine():
    """cosine が無くても語一致（admission_lexical > 0）は根拠になる。"""
    admission = admit_memories([_row("k", score=0.4, admission_lexical=0.5)], min_relevance=0.75)
    assert admission.keys == {"k"}


# ---------------------------------------------------------------------------
# 実経路: engine が根拠を書くのは hop 1 だけ
# ---------------------------------------------------------------------------


def _policy_engine(ranker=None) -> SearchEngine:
    """encoder / vector_retriever を持たない engine（根拠を測れない状況も再現できる）。"""
    kw = MagicMock()
    kw.search.return_value = Success([])
    return SearchEngine(keyword_search=kw, ranker=ranker)


@pytest.mark.asyncio
async def test_apply_rank_policy_writes_evidence_only_at_hop1():
    """hop 1: 計測値が admission_* に載る。未計測は 0.0 ではなく None のまま（R1）。"""
    engine = _policy_engine()
    candidates = [
        _row("sem", cosine=0.81, source="semantic"),
        _row("kw", lexical_score=0.7, source="keyword"),
    ]
    out = await engine._apply_rank_policy(candidates, SearchQuery(text="q", rank_policy=RankPolicy()), hop=1)

    by_key = {r.memory.key: r for r in out}
    assert by_key["sem"].admission_cosine == pytest.approx(0.81)
    assert by_key["sem"].admission_lexical is None
    assert by_key["kw"].admission_lexical == pytest.approx(0.7)
    assert by_key["kw"].admission_cosine is None
    # 未計測を 0.0 と書かない（0.0 は「測って一致ゼロ」と区別できない）。
    assert by_key["kw"].cosine is None


@pytest.mark.asyncio
async def test_apply_rank_policy_hop2_keeps_written_evidence_and_leaves_new_rows_none():
    """hop 2: hop 1 で埋まった行は値を保ち、初出候補は None のまま（orig の mutation 経路）。"""
    engine = _policy_engine()
    query = SearchQuery(text="q", rank_policy=RankPolicy())
    hop1 = [_row("a", cosine=0.9, source="semantic")]
    await engine._apply_rank_policy(hop1, query, hop=1)
    assert hop1[0].admission_cosine == pytest.approx(0.9)  # accumulated が保持する orig

    fresh = _row("b", cosine=0.95, source="semantic")
    out = await engine._apply_rank_policy([hop1[0], fresh], query, hop=2)

    by_key = {r.memory.key: r for r in out}
    assert by_key["a"].admission_cosine == pytest.approx(0.9)
    assert by_key["b"].admission_cosine is None
    assert by_key["b"].cosine == pytest.approx(0.95)


@pytest.mark.asyncio
async def test_unmeasurable_evidence_is_rejected_downstream():
    """エンコーダ未ロード相当（rel を測れない）→ admission は None → 注入側で棄却。"""
    engine = _policy_engine()
    out = await engine._apply_rank_policy(
        [_row("sem", source="semantic")], SearchQuery(text="q", rank_policy=RankPolicy()), hop=1
    )
    assert out[0].admission_cosine is None
    assert admit_memories(out, min_relevance=0.75).keys == set()


def test_missing_evidence_is_dropped():
    """根拠が両方 None の行は落とす（床なしでも同じ）。"""
    rows = [_row("k", score=0.9)]
    assert admit_memories(rows, min_relevance=0.75).keys == set()
    assert admit_memories(rows, min_relevance=None).keys == set()


# ---------------------------------------------------------------------------
# 床の有無
# ---------------------------------------------------------------------------


def test_min_relevance_none_does_not_reject_by_cosine():
    """受け入れ(6): min_relevance 未指定は余弦で棄却しない（低 cosine でも残す）。"""
    admission = admit_memories([_row("k", admission_cosine=0.05)], min_relevance=None)
    assert admission.keys == {"k"}


def test_min_relevance_zero_means_no_floor():
    """設定値 0 は床なし（偽値で潰さない）。"""
    admission = admit_memories([_row("k", admission_cosine=0.0)], min_relevance=0)
    assert admission.keys == {"k"}


# ---------------------------------------------------------------------------
# 重複除去と 1:1（文字列 ↔ rows）
# ---------------------------------------------------------------------------


def test_exclude_keys_removes_rows_before_formatting():
    rows = [_row("dup", admission_cosine=0.9), _row("fresh", admission_cosine=0.9)]
    admission = admit_memories(rows, exclude_keys=frozenset({"dup"}))
    assert admission.keys == {"fresh"}
    assert [r.memory.key for r in admission.rows] == ["fresh"]


def test_format_memory_lines_returns_rows_matching_lines():
    """既存契約: (text, memories_list) が 1:1。注入済み key は描画した行だけ追記する。"""
    rows = [
        _row("keep", admission_cosine=0.9),
        _row("drop", admission_cosine=0.1),
    ]
    injected: set[str] = set()
    text, memories = format_memory_lines(rows, injected_keys=injected, min_relevance=0.75)
    assert _keys(text) == [m.key for m in memories]
    assert [m.key for m in memories] == ["keep"]
    assert injected == {"keep"}


# ---------------------------------------------------------------------------
# ranker 併合（根拠の max）
# ---------------------------------------------------------------------------


def test_ranker_merge_winner_holds_evidence_from_both_sources():
    """受け入れ(2): 同じ key が semantic（cosine 0.50・score 低）と keyword
    （lexical 0.8・score 高）に分かれていても、併合後の勝者は両方の根拠を持つ。"""
    semantic = _row("m1", score=0.4, cosine=0.50, admission_cosine=0.50, source="semantic")
    keyword = _row("m1", score=0.9, lexical_score=0.8, admission_lexical=0.8, source="keyword")
    merged = RRFRanker(k=60).rank([semantic, keyword], SearchQuery(text="q"))

    assert len(merged) == 1
    assert merged[0].admission_cosine == pytest.approx(0.50)
    assert merged[0].admission_lexical == pytest.approx(0.8)


def test_ranker_merge_maxes_cosine_and_lexical_onto_winner():
    """R3: group 内の cosine / lexical_score も max で勝者に載せる。

    RRF は rank_policy より先に走る（engine 実測）ので admission の max だけでは
    根拠が勝者に届かない。計測値そのものを併合して勝者に載せる。
    """
    semantic = _row("m1", score=0.4, cosine=0.50, source="semantic")
    keyword = _row("m1", score=0.9, lexical_score=0.8, source="keyword")
    merged = RRFRanker(k=60).rank([semantic, keyword], SearchQuery(text="q"))

    assert merged[0].cosine == pytest.approx(0.50)
    assert merged[0].lexical_score == pytest.approx(0.8)


def test_keyword_evidenced_row_admitted_below_cosine_floor():
    """keyword 由来の根拠だけで cosine 0.50 < 床 0.75 の行が採用される。"""
    row = _row(
        "kw",
        score=0.3,
        lexical_score=0.8,
        admission_cosine=0.50,
        admission_lexical=0.8,
        source="hybrid",
    )
    admission = admit_memories([row], min_relevance=0.75)
    assert admission.keys == {"kw"}


# ---------------------------------------------------------------------------
# R3: 順序の実測（2 hop 実経路）— RRF が先か rank_policy が先か
# ---------------------------------------------------------------------------


class _SpyRRF(RRFRanker):
    """RRF 呼び出し時点の admission を記録する（順序の実測用）。"""

    def __init__(self) -> None:
        super().__init__(k=60)
        self.seen: list[list[tuple[str, float | None, float | None]]] = []

    def rank(self, results, query):
        self.seen.append([(r.memory.key, r.admission_cosine, r.admission_lexical) for r in results])
        return super().rank(results, query)


class _ZeroSufficiencyJudge:
    """sufficiency 0.0 で必ず hop 2 を走らせ、採否は全採用（fail-open 側）。"""

    async def judge(self, query_text, candidates, model=None):
        return JudgeVerdict(verdicts={c["key"]: 1.0 for c in candidates}, sufficiency=0.0)


@pytest.mark.asyncio
async def test_two_hop_keeps_hop1_evidence_after_rrf_merge():
    """hop 1 の高 cosine 行が hop 2 の併合を経ても admission を保つ。

    同時に RRF の入力 admission を記録し、RRF → rank_policy の順であることを実測する。
    """
    invalidate_query_cache()
    m_high = _mem("high")
    m_new = _mem("new")

    sem = MagicMock()
    # hop 2 の問いは hop 1 の本文を `\n` で連結した合成クエリ（_synth_next_query）。
    sem.search = AsyncMock(side_effect=lambda text, **_: Success([(m_new, 0.95)] if "\n" in text else [(m_high, 0.85)]))
    kw = MagicMock()
    kw.search.return_value = Success([(m_high, 0.4)])

    spy = _SpyRRF()
    engine = SearchEngine(keyword_search=kw, semantic_search=sem, ranker=spy, decision_judge=_ZeroSufficiencyJudge())

    result = await engine.search(
        SearchQuery(
            text="元の問い",
            top_k=5,
            rank_policy=RankPolicy(),
            decision_enabled=True,
            decision_threshold=0.55,
            max_hops=2,
        )
    )
    assert isinstance(result, Success)
    by_key = {r.memory.key: r for r in result.value}
    assert by_key["high"].admission_cosine == pytest.approx(0.85)
    assert by_key["new"].admission_cosine is None

    # 順序の実測: hop 1 の RRF 入力は両方 admission=None（= rank_policy はまだ走っていない）。
    assert spy.seen[0] == [("high", None, None), ("high", None, None)]
    # hop 2 の RRF も admission=None の行しか見ない（hop 1 の根拠は RRF を通らない）。
    assert {row[1:] for row in spy.seen[1]} == {(None, None)}
    assert "new" in {row[0] for row in spy.seen[1]}


@pytest.mark.asyncio
async def test_hop2_cache_provenance_excludes_hop1_and_hop2_expansion_keys():
    """hop を跨いで来歴を共有しない（hop 2 の cache に元の問いの key を刻まない）。

    hop 2 の書き換えクエリの取得結果が hop 1 の集合に混ざると、_cache_put が汚染済みの
    集合を hop 2 の cache に刻み、後で同じテキストを単発 smart で引いた時に展開由来の
    行が admission を通る。ここでは _admission_cache → _retrieve_candidates の復元経路も
    実際に通す（cache の SearchResult を素に戻してから引く）。
    """
    from dataclasses import replace

    from nous.domain.search.cache import _admission_cache, _query_cache

    invalidate_query_cache()
    m_hop1 = _mem("hop1")
    m_orig2 = _mem("hop2_orig")
    m_exp2 = _mem("hop2_exp")
    newline = chr(10)  # _synth_next_query の区切り
    seen: list[str] = []

    async def _semantic(text, **_kwargs):
        seen.append(text)
        if newline in text:  # hop 2 の書き換え問い（_synth_next_query）
            return Success([(m_orig2, 0.82)])
        if text == "内容-hop1":  # hop 2 の展開サブクエリだけが当てる行
            return Success([(m_exp2, 0.9)])
        return Success([(m_hop1, 0.85)])

    kw = MagicMock()
    kw.search.return_value = Success([])
    sem = MagicMock()
    sem.search = _semantic
    engine = SearchEngine(keyword_search=kw, semantic_search=sem, ranker=RRFRanker(), decision_judge=_ZeroSufficiencyJudge())

    query = SearchQuery(
        text="元の問い",
        top_k=5,
        mode="smart",
        rank_policy=RankPolicy(),
        decision_enabled=True,
        decision_threshold=0.55,
        max_hops=2,
    )
    result = await engine.search(query)
    assert isinstance(result, Success)

    synth = [t for t in seen if newline in t][0]
    hop2_key = engine._query_cache_key(replace(query, text=synth), "smart")
    assert hop2_key is not None
    assert hop2_key in _query_cache
    # hop 1 にしか無い key も hop 2 展開にしか無い key も刻まれていない。
    assert _admission_cache[hop2_key] == {"hop2_orig"}

    # 復元経路（_admission_cache → _retrieve_candidates）: cache の行を素に戻してから引く。
    cached_results = _query_cache[hop2_key][1]
    for r in cached_results:
        r.admission_cosine = None
        r.admission_lexical = None
    probe: set[str] = set()
    restored = await engine._retrieve_candidates(replace(query, text=synth), "smart", None, None, probe)
    assert isinstance(restored, Success)
    assert probe == {"hop2_orig"}
    assert all(r.admission_cosine is None for r in restored.value)  # 復元前の素の状態

    finalized = await engine._apply_rank_policy(
        restored.value, replace(query, text=synth), admission_keys=probe
    )
    by_key = {r.memory.key: r for r in finalized}
    assert by_key["hop2_orig"].admission_cosine == pytest.approx(0.82)
    assert by_key["hop2_exp"].admission_cosine is None


# ---------------------------------------------------------------------------
# 描画側の重複除去（digest / core_memory）
# ---------------------------------------------------------------------------


def _ctx_with_recent(memories: list[Memory]) -> MagicMock:
    ctx = MagicMock()
    ctx.persona = "herta"
    ctx._session_event_repo = None
    ctx.memory_service.get_recent.return_value = Success(memories)
    return ctx


def test_recalled_rows_drop_digest_and_core_duplicates_but_keep_them_there():
    """受け入れ(3) の unit 側: digest / core に描画済みの key は recalled_memory に出ない。"""
    ctx = _ctx_with_recent([_mem("digest")])
    block, admission = build_injection_block(
        ctx,
        time_context="",
        state_raw={},
        context_section=("", "重要: 常時の記憶（core）", {"core"}),
        recalled_rows=[
            _row("digest", admission_cosine=0.9),
            _row("core", admission_cosine=0.9),
            _row("fresh", admission_cosine=0.9),
        ],
        config=ChatConfig(memory_digest_count=5),
    )
    recent = block.split("<recent_memory>\n", 1)[1].split("\n</recent_memory>", 1)[0]
    core = block.split("<core_memory>\n", 1)[1].split("\n</core_memory>", 1)[0]
    recalled = block.split("<recalled_memory>\n", 1)[1].split("\n</recalled_memory>", 1)[0]

    assert "（digest）" in recent
    assert "（core）" in core
    assert "（digest）" not in recalled
    assert "（core）" not in recalled
    assert "（fresh）" in recalled
    # 描画した行だけが admission に残る（件数の根拠）。
    assert admission.keys == {"fresh"}


def test_all_empty_returns_empty_block_and_empty_admission():
    ctx = _ctx_with_recent([])
    block, admission = build_injection_block(
        ctx,
        time_context="",
        state_raw={},
        context_section=("", "", set()),
        recalled_rows=[],
        config=ChatConfig(memory_digest_count=0),
    )
    assert block == ""
    assert admission.keys == set()


# ---------------------------------------------------------------------------
# 経路: 手動検索は床なし / inject だけ床が効く
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_inject_flag_controls_floor(monkeypatch):
    """受け入れ(5): inject=False（手動検索）は従来どおり全行、inject=True は床が効く。"""
    from nous.api.http.routers.memory import search as search_mod
    from nous.domain.persona.entities import PersonaState

    ctx = _ctx_with_recent([])
    state = PersonaState(persona="herta")
    ctx.persona_service.get_context.return_value = Success(state)

    def _result(key: str, admission_cosine: float):
        memory = _mem(key)
        return SimpleNamespace(memory=memory, score=1.0, admission_cosine=admission_cosine, admission_lexical=None)

    async def _no_context(*args, **kwargs):
        return ("", "", set())

    monkeypatch.setattr("nous.application.chat.pipeline.context_loader._build_context_section", _no_context)

    rows = [_result("hit", 0.9), _result("low", 0.1)]
    config = ChatConfig(memory_min_score=0.0)

    manual = await search_mod._build_injection(ctx, "herta", rows, [], config, inject=False)
    assert "内容-hit" in manual and "内容-low" in manual

    recalled = await search_mod._build_injection(ctx, "herta", rows, [], config, inject=True)
    assert "内容-hit" in recalled
    assert "内容-low" not in recalled


@pytest.mark.asyncio
async def test_floor_dropped_rows_reach_neither_body_nor_events(monkeypatch):
    """memory_min_relevance で落ちた行は注入本文にも prompt_inject にも出ない。"""
    from nous.api.http.routers.memory import search as search_mod
    from nous.domain.memory import wiring_events
    from nous.domain.persona.entities import PersonaState

    ctx = _ctx_with_recent([])
    ctx.persona_service.get_context.return_value = Success(PersonaState(persona="herta"))

    async def _no_context(*args, **kwargs):
        return ("", "", set())

    monkeypatch.setattr("nous.application.chat.pipeline.context_loader._build_context_section", _no_context)

    def _result(key: str, admission_cosine: float):
        return SimpleNamespace(
            memory=_mem(key), score=1.0, admission_cosine=admission_cosine, admission_lexical=None
        )

    wiring_events.clear()
    recalled = await search_mod._build_injection(
        ctx, "herta", [_result("hit", 0.9), _result("low", 0.1)], [], ChatConfig(memory_min_score=0.0), inject=True
    )

    assert "内容-low" not in recalled
    assert [e["source"] for e in wiring_events.snapshot_after(0) if e["kind"] == "prompt_inject"] == ["hit"]


# ---------------------------------------------------------------------------
# chat 経路: 根拠なしは棄却（自動解除フォールバックを復活させない）
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# smart 経路: 展開サブクエリ由来の行は根拠を持たない
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_smart_search_writes_evidence_only_for_original_query_rows():
    """smart: 展開由来の行は admission を持たず、元の問い由来の行は持つ（全滅させない）。"""
    invalidate_query_cache()
    m_orig = _mem("orig")
    m_exp = _mem("expanded")

    async def _semantic(text, **_kwargs):
        # 元の問い（区切り文字を含む）と展開サブクエリで別の記憶を返す。
        return Success([(m_orig, 0.85)] if "、" in text else [(m_exp, 0.9)])

    kw = MagicMock()
    kw.search.return_value = Success([])
    sem = MagicMock()
    sem.search = _semantic
    engine = SearchEngine(keyword_search=kw, semantic_search=sem, ranker=RRFRanker())

    result = await engine.search(SearchQuery(text="元の問い、展開用の語", top_k=5, mode="smart", rank_policy=RankPolicy()))

    assert isinstance(result, Success)
    by_key = {r.memory.key: r for r in result.value}
    assert by_key["orig"].admission_cosine == pytest.approx(0.85)
    assert by_key["expanded"].admission_cosine is None
    assert by_key["expanded"].admission_lexical is None
    # 元の問いで得た行は残る（smart を理由に全滅させない）。
    assert admit_memories(result.value, min_relevance=0.75).keys == {"orig"}


@pytest.mark.asyncio
async def test_smart_search_admission_survives_cache_hit():
    """cache hit でも根拠の来歴は復元される（展開由来の行に根拠が付かない）。"""
    invalidate_query_cache()
    m_orig = _mem("orig")
    m_exp = _mem("expanded")

    async def _semantic(text, **_kwargs):
        return Success([(m_orig, 0.85)] if "、" in text else [(m_exp, 0.9)])

    kw = MagicMock()
    kw.search.return_value = Success([])
    sem = MagicMock()
    sem.search = _semantic
    engine = SearchEngine(keyword_search=kw, semantic_search=sem, ranker=RRFRanker())
    query = SearchQuery(text="元の問い、展開用の語", top_k=5, mode="smart", rank_policy=RankPolicy())

    await engine.search(query)
    result = await engine.search(query)  # 2 回目は cache hit（strategy 出力を再利用）

    assert isinstance(result, Success)
    by_key = {r.memory.key: r for r in result.value}
    assert by_key["orig"].admission_cosine == pytest.approx(0.85)
    assert by_key["expanded"].admission_cosine is None


# ---------------------------------------------------------------------------
# ranker の素通し（作り直しで根拠を落とさない）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ranker_name", ["topic", "emotion"])
def test_ranker_rebuild_keeps_evidence(ranker_name, monkeypatch):
    """TopicAffinity / EmotionRecallBias が SearchResult を作り直しても admission を保つ。"""
    from nous.domain.search import ranker as ranker_mod

    row = _row("k", score=0.5, cosine=0.5, admission_cosine=0.9, admission_lexical=0.7)
    query = SearchQuery(text="決めた")
    if ranker_name == "topic":
        monkeypatch.setattr("nous.domain.memory.type_classifier.classify", lambda *_a, **_k: "decision")
        ranker = ranker_mod.TopicAffinityRanker()
    else:
        ranker = ranker_mod.EmotionRecallBiasRanker()
        ranker.persona_state = SimpleNamespace(valence=0.8)

    out = ranker.rank([row], query)

    assert len(out) == 1
    assert out[0].admission_cosine == pytest.approx(0.9)
    assert out[0].admission_lexical == pytest.approx(0.7)


# ---------------------------------------------------------------------------
# 件数の出所は採用行（related_memories と memories_objects の 1:1）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_retriever_debug_results_match_adopted_rows():
    """debug の results（= memories_raw の出所）は採用行だけを数える。"""
    from nous.application.chat.pipeline.memory_retriever import _search_memories

    ctx = MagicMock()
    ctx.search_engine.search = AsyncMock(
        return_value=Success(
            [
                _row("hit", score=0.5, admission_cosine=0.78),
                _row("noise", score=0.45, admission_cosine=0.05),
            ]
        )
    )
    text, dbg, mems = await _search_memories(ctx, "q", None, ChatConfig(), top_k=5)

    assert [m.key for m in mems] == ["hit"]
    # 文字列と構造化記録は 1:1（context.py の契約）。
    assert _keys(text) == [m.key for m in mems]
    # 件数の根拠は採用行 — admission 前の全 top を数えない。
    assert len(dbg["results"]) == len(mems)


@pytest.mark.asyncio
async def test_retriever_drops_rows_without_evidence():
    """全行が根拠欠測でもゲートを自動解除しない（欠測は一致ではない）。"""
    from nous.application.chat.pipeline.memory_retriever import _search_memories

    ctx = MagicMock()
    ctx.search_engine.search = AsyncMock(return_value=Success([_row("a", score=0.9), _row("b", score=0.8)]))
    text, _dbg, mems = await _search_memories(ctx, "q", None, ChatConfig(), top_k=5)
    assert text == ""
    assert mems == []


@pytest.mark.asyncio
async def test_retriever_keeps_rows_with_evidence():
    from nous.application.chat.pipeline.memory_retriever import _search_memories

    ctx = MagicMock()
    ctx.search_engine.search = AsyncMock(
        return_value=Success(
            [
                _row("hit", score=0.5, admission_cosine=0.78),
                _row("noise", score=0.45, admission_cosine=0.05, importance=1.0),
            ]
        )
    )
    _text, _dbg, mems = await _search_memories(ctx, "q", None, ChatConfig(), top_k=5)
    assert [m.key for m in mems] == ["hit"]
