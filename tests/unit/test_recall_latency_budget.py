"""#396 記憶取得レイテンシ予算（1ターン 1000ms 未満）の回帰ガード。

実モデル/実 DB の速度は環境依存なので、ここでは新機能（time_cue / calibration /
alias / block reach / diagnostics）が検索 1 回あたりに積む *純 Python のオーバー
ヘッド* を測る。バックエンドは即答のフェイク。実機の計測は
``scripts/bench_recall_budget.py`` を使う。
"""

from __future__ import annotations

import statistics
import time
from datetime import UTC, datetime, timedelta

import pytest

from nous.domain.memory.entities import Memory
from nous.domain.search.engine import SearchEngine, SearchQuery
from nous.domain.search.policy import RankPolicy
from nous.domain.search.ranker import RRFRanker
from nous.domain.shared.result import Success

# 30 候補・top_k=8 の hybrid 検索を 25 回。実測は数 ms 程度、CI の負荷揺らぎを
# 吸収して 250ms を上限にする（1 ターンの予算 1000ms を超える回帰だけを捕まえる）。
N_CANDIDATES = 30
N_ROUNDS = 25
BUDGET_MS = 250.0


def _memories(now: datetime) -> list[Memory]:
    out: list[Memory] = []
    for i in range(N_CANDIDATES):
        created = now - timedelta(days=i % 5, hours=i % 7)
        out.append(
            Memory(
                key=f"k{i:02d}",
                content=f"昨日の話の続き {i} " + ("長い本文。" * 40),
                created_at=created,
                updated_at=created,
                tags=["journal"],
            )
        )
    return out


class _Keyword:
    def __init__(self, memories: list[Memory]) -> None:
        self._pairs = [(m, 1.0 - i * 0.01) for i, m in enumerate(memories)]

    def search(self, query, limit=10, date_from=None, date_to=None, tags=None):
        return Success(list(self._pairs)[:limit])


class _Semantic:
    persona = "herta"

    def __init__(self, memories: list[Memory]) -> None:
        self._pairs = [(m, 0.9 - i * 0.01) for i, m in enumerate(memories)]

    async def search(self, query, limit=10, date_from=None, date_to=None):
        return Success(list(self._pairs)[:limit])


@pytest.mark.asyncio
async def test_hybrid_recall_overhead_stays_within_budget():
    memories = _memories(datetime.now(UTC))
    engine = SearchEngine(
        keyword_search=_Keyword(memories),
        semantic_search=_Semantic(memories),
        ranker=RRFRanker(),
    )
    policy = RankPolicy.from_weight_args(
        importance_weight=0.0, recency_weight=0.05, vector_weight=1.0, keyword_weight=1.0
    )

    async def run_once() -> float:
        query = SearchQuery(
            text="昨日の話を覚えてる？",
            mode="hybrid",
            top_k=8,
            rank_policy=policy,
        )
        t0 = time.perf_counter()
        result = await engine.search(query)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert isinstance(result, Success) and result.value
        return elapsed_ms

    await run_once()  # warmup（cache/calibration の初回読み込みを除外）
    samples = [await run_once() for _ in range(N_ROUNDS)]
    p95 = sorted(samples)[int(round(0.95 * (len(samples) - 1)))]
    median = statistics.median(samples)
    assert p95 < BUDGET_MS, f"recall overhead p95={p95:.1f}ms median={median:.1f}ms exceeds {BUDGET_MS}ms"
