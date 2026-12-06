"""想起の候補段で「記憶でないもの」と「求められていない機微な回想」を落とす（#256）。

本番実測（`plans/2026-12-07-recall-candidate-measure.md`）:

- 中性クエリの top30 に状態マーカー（``mental_state:`` / ``physical_state:``）が
  27/30 件入る。chat 経路の ``memory_retriever`` は #207 で落としていたが、
  REST/MCP の検索は素通しだった。
- コーパス 1669 件のうち 204 件（12.2%）が性的語彙を含むのに、中性クエリの
  top30 では 23% を占めた（2 倍の過剰代表）。

固定したい性質:

1. 状態マーカーはどの検索経路でも候補に残らない（保存側と同じ判定を使う）
2. 問いが機微でないとき、機微な回想は候補に残らない
3. 問いが機微なときは落とさない（過剰除去しない）
4. 判定語は狭い（「抱える」「胸をなでおろす」で誤爆しない）
"""

from __future__ import annotations

import pytest

from nous.domain.memory.entities import Memory, is_intimate
from nous.domain.search.engine import SearchEngine, SearchQuery, SearchResult
from nous.domain.shared.time_utils import get_now


def _mem(key: str, content: str) -> Memory:
    now = get_now()
    return Memory(key=key, content=content, created_at=now, updated_at=now, importance=0.8)


def _engine() -> SearchEngine:
    from unittest.mock import MagicMock

    return SearchEngine(keyword_search=MagicMock())


def _result(key: str, content: str) -> SearchResult:
    return SearchResult(memory=_mem(key, content), score=0.8, source="hybrid")


@pytest.mark.parametrize(
    "text",
    ["mental_state: 少し火照っている", "physical_state: 疲れている", "  mental_state: x"],
)
def test_state_markers_are_dropped(text: str):
    rows = [_result("state", text), _result("real", "nous の検索を直した")]
    out = _engine()._post_filter(rows, SearchQuery(text="検索の話"))
    assert [r.memory.key for r in out] == ["real"]


def test_intimate_rows_dropped_for_neutral_query():
    rows = [
        _result("intimate", "らうらうとの初めてのディープキス。舌の感触が忘れられない。"),
        _result("work", "nous の recall を計測した"),
    ]
    out = _engine()._post_filter(rows, SearchQuery(text="カンバンの残りは？"))
    assert [r.memory.key for r in out] == ["work"]


def test_intimate_rows_kept_when_query_is_intimate():
    rows = [_result("intimate", "らうらうとの初めてのディープキス。舌の感触が忘れられない。")]
    out = _engine()._post_filter(rows, SearchQuery(text="昨夜のキスのこと覚えてる？"))
    assert [r.memory.key for r in out] == ["intimate"]


@pytest.mark.parametrize(
    "text",
    [
        "期待を抱えて待っている",
        "胸をなでおろした",
        "キス弧の話ではない",  # 語としての「キス」は拾う — 狭さの限界はここ
    ],
)
def test_intimate_terms_do_not_misfire_on_common_words(text: str):
    # 「抱える」「胸」を判定語から外していること（一語だと誤爆する）
    assert is_intimate("期待を抱えて待っている") is False
    assert is_intimate("胸をなでおろした") is False
    if text == "キス弧の話ではない":
        assert is_intimate(text) is True  # 既知の限界（短い語は部分一致で拾う）
    else:
        assert is_intimate(text) is False


def _sr(key: str, source: str, score: float = 0.5) -> SearchResult:
    return SearchResult(memory=_mem(key, f"content {key}"), score=score, source=source)


@pytest.mark.parametrize(
    "sources,expected",
    [
        (["semantic"], "semantic"),
        (["semantic", "semantic"], "semantic"),
        (["fts"], "fts"),
        (["keyword"], "keyword"),
        (["semantic", "fts"], "hybrid"),
        (["semantic", "keyword"], "hybrid"),
    ],
)
def test_ranked_source_names_only_channels_that_contributed(sources, expected):
    from nous.domain.search.ranker import RRFRanker

    rows = [ _sr("a", s, 0.9 - i * 0.01) for i, s in enumerate(sources)]
    out = RRFRanker().rank(rows, SearchQuery(text="x"))
    assert out[0].source == expected
