#!/usr/bin/env python3
"""#396 記憶取得レイテンシ予算の実測スクリプト（1ターン 1000ms 未満の確認）。

やること:
- 本番/検証の HTTP 検索 API（GET /api/search/{persona}）を複数クエリで叩き、
  壁時計レイテンシの中央値 / p95 / 最大を出す。
- サーバー側の検索エンジン計測（GET /api/metrics/{persona}）の p50/p95 を併記する。
- `--budget-ms`（既定 1000ms）を超えたら exit 1。CI ではなくデプロイ検証で使う。

使い方::

    python3 scripts/bench_recall_budget.py --base-url http://nas:26262 --persona herta
    python3 scripts/bench_recall_budget.py --base-url http://127.0.0.1:26262 --json

`/api/search` は wiki・注入文字列・entity 層も含むフル応答なので壁時計は予算判定に
使わず参考値。判定はサーバー側の検索エンジン p95（記憶取得そのもの）で行う。
メトリクスが取れない場合は壁時計 p95 で判定する。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_QUERIES = [
    "拡張が死んでないか",
    "nous のカンバンで今なにが残ってる",
    "この前の続きをやろう",
    "昨夜のこと、覚えてる？",
    "今日の天気どうだったっけ",
    "ruri のモデルは何を使っている",
    "記憶検索の設計",
    "先週決めたこと",
    "MLX の設定",
    "Python のバージョン",
]


def _percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(ratio * (len(ordered) - 1)))))
    return ordered[idx]


def _get_json(url: str, timeout: float = 60.0) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://nas:26262")
    parser.add_argument("--persona", default="herta")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--rounds", type=int, default=2, help="全クエリを繰り返す回数（1回目は warmup として捨てる）")
    parser.add_argument("--mode", default="hybrid")
    parser.add_argument("--budget-ms", type=float, default=1000.0)
    parser.add_argument("--queries", nargs="*", default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    queries = args.queries or DEFAULT_QUERIES
    walls: list[float] = []
    errors = 0
    endpoint = base + "/api/search/" + urllib.parse.quote(args.persona)

    for r in range(max(args.rounds, 1)):
        for q in queries:
            query_string = urllib.parse.urlencode({"q": q, "limit": args.limit, "mode": args.mode})
            url = f"{endpoint}?{query_string}"
            t0 = time.perf_counter()
            try:
                _get_json(url)
            except Exception as exc:  # noqa: BLE001 - 計測ツールなので全失敗を数える
                errors += 1
                print(f"[error] {q!r}: {exc}", file=sys.stderr)
                continue
            ms = (time.perf_counter() - t0) * 1000.0
            if r > 0 or args.rounds == 1:
                walls.append(ms)

    server_metrics: dict[str, Any] = {}
    try:
        m = _get_json(f"{base}/api/metrics/{urllib.parse.quote(args.persona)}")
        server_metrics = m.get("search", {}) if isinstance(m, dict) else {}
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] metrics unavailable: {exc}", file=sys.stderr)

    wall_p50 = statistics.median(walls) if walls else 0.0
    wall_p95 = _percentile(walls, 0.95)
    wall_max = max(walls) if walls else 0.0
    engine_p50 = float(server_metrics.get("p50_ms") or 0.0)
    engine_p95 = float(server_metrics.get("p95_ms") or 0.0)

    # 判定: サーバー側の検索エンジン p95 があればそれを正とする（記憶取得そのもの）。
    judged = engine_p95 if engine_p95 > 0 else wall_p95
    judged_label = "engine_p95_ms" if engine_p95 > 0 else "wall_p95_ms"
    passed = judged < args.budget_ms

    report = {
        "base_url": base,
        "persona": args.persona,
        "mode": args.mode,
        "sample_count": len(walls),
        "errors": errors,
        "wall_ms": {"p50": round(wall_p50, 1), "p95": round(wall_p95, 1), "max": round(wall_max, 1)},
        "engine_ms": {"p50": round(engine_p50, 1), "p95": round(engine_p95, 1)},
        "budget_ms": args.budget_ms,
        "judged": judged_label,
        "judged_ms": round(judged, 1),
        "pass": passed,
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"sample={len(walls)} errors={errors} "
            f"wall p50={wall_p50:.1f} p95={wall_p95:.1f} max={wall_max:.1f} ms / "
            f"engine p50={engine_p50:.1f} p95={engine_p95:.1f} ms -> "
            f"{'PASS' if passed else 'FAIL'} ({judged_label}={judged:.1f} vs {args.budget_ms:.0f}ms)"
        )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
