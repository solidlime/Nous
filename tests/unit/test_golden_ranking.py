"""Golden ranking test (縮小版, #392).

固定コーパス×固定クエリで top 順位とスコアを golden JSON と比較する。
許容差は golden の "tolerance"（既定 1e-3）で ABS 比較する。

golden 再生成手順:
  REGENERATE_GOLDEN=1 /root/workspace/Nous/.venv/bin/python -m pytest tests/unit/test_golden_ranking.py -q
  （または python tests/unit/test_golden_ranking.py）
シナリオ追加は tests/fixtures/golden_ranking.json の scenarios に定義を足し、再生成する。
"""

from __future__ import annotations

import asyncio
import difflib
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pytest  # noqa: E402

from nous.config.settings import get_settings  # noqa: E402
from nous.domain.memory.entities import Memory  # noqa: E402
from nous.domain.search.calibration import clear_calibration_cache, save_calibration  # noqa: E402
from nous.domain.search.engine import SearchEngine, SearchQuery, invalidate_query_cache  # noqa: E402
from nous.domain.search.ranker import RRFRanker  # noqa: E402
from nous.domain.shared.result import Success  # noqa: E402
from nous.domain.shared.time_utils import get_now  # noqa: E402

DEFAULT_GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden_ranking.json"

DEFAULT_SCENARIOS = [
    {
        "name": "keyword_match",
        "description": "keyword arm の単純 RRF 順位",
        "query": {"text": "alpha", "mode": "hybrid", "top_k": 3, "recency_weight": 0.0},
        "corpus": [
            {"key": "k1", "content": "alpha one", "tags": [], "time": "fixed"},
            {"key": "k2", "content": "alpha two", "tags": [], "time": "fixed"},
            {"key": "k3", "content": "alpha three", "tags": [], "time": "fixed"},
        ],
        "keyword": [["k1", 0.9], ["k2", 0.5], ["k3", 0.2]],
        "semantic": [],
    },
    {
        "name": "tag_filter",
        "description": "tag post-filter 後の順位",
        "query": {
            "text": "beta",
            "mode": "keyword",
            "top_k": 5,
            "tags": ["project:nous"],
            "recency_weight": 0.0,
        },
        "corpus": [
            {"key": "t1", "content": "beta tagged", "tags": ["project:nous"], "time": "fixed"},
            {"key": "t2", "content": "beta other", "tags": ["misc"], "time": "fixed"},
            {"key": "t3", "content": "beta tagged 2", "tags": ["project:nous"], "time": "fixed"},
        ],
        "keyword": [["t1", 0.9], ["t2", 0.8], ["t3", 0.5]],
        "semantic": [],
    },
    {
        "name": "time_cue_promotion",
        "description": "昨日の記憶を top_k 外から 1 席昇格（非該当順は保持）",
        "query": {"text": "昨日のガンマ", "mode": "keyword", "top_k": 2, "recency_weight": 0.0},
        "corpus": [
            {"key": "old1", "content": "gamma a", "tags": [], "time": "old"},
            {"key": "old2", "content": "gamma b", "tags": [], "time": "old"},
            {"key": "hit", "content": "gamma c", "tags": [], "time": "yesterday"},
        ],
        "keyword": [["old1", 0.9], ["old2", 0.8], ["hit", 0.2]],
        "semantic": [],
    },
    {
        "name": "calibration_floor",
        "description": "calibration floor 未満の semantic 候補を落とす",
        "query": {"text": "hello", "mode": "semantic", "top_k": 5, "recency_weight": 0.0},
        "corpus": [
            {"key": "s1", "content": "hello 1", "tags": [], "time": "fixed"},
            {"key": "s2", "content": "hello 2", "tags": [], "time": "fixed"},
            {"key": "s3", "content": "hello 3", "tags": [], "time": "fixed"},
        ],
        "keyword": [],
        "semantic": [["s1", 0.9], ["s2", 0.6], ["s3", 0.2]],
        "calibration": {
            "mode": "percentile",
            "floor": 0.5,
            "model": "golden-model",
            "dimensions": 2,
        },
        "settings": {
            "search": {},
            "embedding": {"model": "golden-model", "dimensions": 2},
        },
    },
]


class _FixedKeywordStrategy:
    def __init__(self, pairs: list[tuple[Memory, float]]) -> None:
        self._pairs = pairs

    def search(self, query, limit=10, date_from=None, date_to=None, tags=None) -> Success:
        return Success(list(self._pairs))


class _FixedSemanticStrategy:
    persona = "default"

    def __init__(self, pairs: list[tuple[Memory, float]]) -> None:
        self._pairs = pairs

    async def search(self, query, limit=10, date_from=None, date_to=None) -> Success:
        return Success(list(self._pairs))


@contextmanager
def _patched_settings(overrides: dict[str, dict[str, object]]):
    settings = get_settings()
    saved: list[tuple[object, str, object]] = []
    try:
        for section, values in overrides.items():
            target = getattr(settings, section)
            for attr, value in values.items():
                saved.append((target, attr, getattr(target, attr)))
                setattr(target, attr, value)
        yield
    finally:
        for target, attr, value in reversed(saved):
            setattr(target, attr, value)


def _build_memory(entry: dict, now: datetime) -> Memory:
    time_spec = entry.get("time", "fixed")
    if time_spec == "yesterday":
        created = now - timedelta(days=1)
    elif time_spec == "old":
        created = now - timedelta(days=40)
    else:
        created = datetime(2025, 1, 1, 0, 0, 0, tzinfo=UTC)
    return Memory(
        key=entry["key"],
        content=entry["content"],
        created_at=created,
        updated_at=created,
        tags=list(entry.get("tags", [])),
    )


async def _run_scenario(scenario: dict, work_dir: Path) -> list[dict]:
    now = get_now()
    memories = {e["key"]: _build_memory(e, now) for e in scenario["corpus"]}
    keyword_pairs = [(memories[k], float(s)) for k, s in scenario.get("keyword", [])]
    semantic_spec = scenario.get("semantic", [])
    semantic_pairs = [(memories[k], float(s)) for k, s in semantic_spec]
    query_cfg = scenario["query"]

    overrides = {k: dict(v) for k, v in scenario.get("settings", {}).items()}
    calib = scenario.get("calibration")
    if calib is not None:
        calib_path = work_dir / f"{scenario['name']}_calibration.json"
        from nous.domain.search.calibration import CalibrationArtifact

        artifact = CalibrationArtifact(
            version=1,
            mode=calib["mode"],
            floor=float(calib["floor"]),
            null_mean=0.1,
            null_std=0.1,
            sample_size=10,
            pairs=100,
            measured_at="2025-01-01T00:00:00+00:00",
            model=calib["model"],
            dimensions=calib["dimensions"],
        )
        save_calibration(calib_path, artifact)
        overrides.setdefault("search", {})["semantic_floor_calibration_path"] = str(calib_path)

    invalidate_query_cache()
    clear_calibration_cache()
    with _patched_settings(overrides):
        engine = SearchEngine(
            keyword_search=_FixedKeywordStrategy(keyword_pairs),
            semantic_search=_FixedSemanticStrategy(semantic_pairs) if semantic_spec else None,
            ranker=RRFRanker(),
        )
        query = SearchQuery(
            text=query_cfg["text"],
            mode=query_cfg.get("mode", "hybrid"),
            top_k=query_cfg.get("top_k", 5),
            tags=query_cfg.get("tags"),
            recency_weight=query_cfg.get("recency_weight", 0.0),
        )
        result = await engine.search(query)
        assert isinstance(result, Success)
        out = [{"key": r.memory.key, "score": round(r.score, 6)} for r in result.value]
    clear_calibration_cache()
    return out


def regenerate_golden(path: Path = DEFAULT_GOLDEN) -> None:
    """golden JSON の expected を現在の実装出力で更新する。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("scenarios"):
        data["scenarios"] = DEFAULT_SCENARIOS
    with tempfile.TemporaryDirectory(prefix="nous-golden-") as tmp:
        for scenario in data["scenarios"]:
            scenario["expected"] = asyncio.run(_run_scenario(scenario, Path(tmp)))
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _format_lines(rows: list[dict]) -> list[str]:
    return [f"{row['key']} {row['score']:.6f}" for row in rows]


@pytest.mark.asyncio
async def test_golden_ranking(tmp_path: Path) -> None:
    if os.environ.get("REGENERATE_GOLDEN") == "1":
        regenerate_golden()
    data = json.loads(DEFAULT_GOLDEN.read_text(encoding="utf-8"))
    tolerance = float(data.get("tolerance", 1e-3))
    assert len(data["scenarios"]) >= 4

    for scenario in data["scenarios"]:
        expected = scenario["expected"]
        actual = await _run_scenario(scenario, tmp_path)
        exp_keys = [row["key"] for row in expected]
        act_keys = [row["key"] for row in actual]
        scores_ok = len(expected) == len(actual) and all(
            abs(float(e["score"]) - float(a["score"])) <= tolerance for e, a in zip(expected, actual, strict=False)
        )
        if exp_keys == act_keys and scores_ok:
            continue
        diff = "\n".join(
            difflib.unified_diff(
                _format_lines(expected),
                _format_lines(actual),
                fromfile=f"golden:{scenario['name']}:expected",
                tofile=f"golden:{scenario['name']}:actual",
                lineterm="",
            )
        )
        pytest.fail(f"golden mismatch scenario={scenario['name']} tolerance={tolerance}\n{diff}")


if __name__ == "__main__":
    if DEFAULT_GOLDEN.exists():
        regenerate_golden()
    else:
        DEFAULT_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        DEFAULT_GOLDEN.write_text(
            json.dumps(
                {"version": 1, "tolerance": 1e-3, "scenarios": DEFAULT_SCENARIOS},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        regenerate_golden()
    print(f"regenerated {DEFAULT_GOLDEN}")
