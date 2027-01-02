#!/usr/bin/env python3
"""Read-only live recall accuracy and latency evaluation against GET /api/search/{persona}.

Always sends ``inject=0&trace=1`` so it never emits ``prompt_inject`` events or
mutates persona/memory state. Uses stdlib only.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

EVAL_QUERIES: tuple[dict[str, str | None], ...] = (
    # Bucket 1: project=nous technical queries
    {"bucket": "project_tech", "q": "検索精度を上げたい", "project": "nous"},
    {"bucket": "project_tech", "q": "nousのwiki編纂の仕組み", "project": "nous"},
    {"bucket": "project_tech", "q": "Qdrant ベクトル検索", "project": "nous"},
    {"bucket": "project_tech", "q": "記憶検索の高速化", "project": "nous"},
    {"bucket": "project_tech", "q": "Portainer デプロイ手順", "project": "nous"},
    {"bucket": "project_tech", "q": "Sudachi FTS トークナイズ", "project": "nous"},
    # Bucket 2: short follow-up queries with project=nous
    {"bucket": "short_followup", "q": "いいね。検索精度もあげられそう？", "project": "nous"},
    {"bucket": "short_followup", "q": "Wikiの仕様どうなってる？", "project": "nous"},
    {"bucket": "short_followup", "q": "テスト通った？", "project": "nous"},
    {"bucket": "short_followup", "q": "進めて", "project": "nous"},
    # Bucket 3: conversational Japanese with auxiliaries / non-independent verbs
    {"bucket": "conversational_aux", "q": "設定を見直したい", "project": "nous"},
    {"bucket": "conversational_aux", "q": "記憶の仕組みを知りたい", "project": "nous"},
    {"bucket": "conversational_aux", "q": "これ直せるかな", "project": "nous"},
    {"bucket": "conversational_aux", "q": "拡張が死んでないか", "project": "nous"},
    # Bucket 4: unrelated / casual queries (no project)
    {"bucket": "unrelated", "q": "今日の夕飯カレーにしようかな", "project": None},
    {"bucket": "unrelated", "q": "明日雨降るかな", "project": None},
    {"bucket": "unrelated", "q": "おすすめの紅茶ある？", "project": None},
    {"bucket": "unrelated", "q": "コーヒー淹れたい", "project": None},
    {"bucket": "unrelated", "q": "駅前のパン屋さん行こうかな", "project": None},
    {"bucket": "unrelated", "q": "猫の寝顔がかわいい", "project": None},
)

_MEM_KEY_RE = re.compile(r"memory_\d{14}_\d+_[0-9a-z]+")


def _extract_block(injection: str, tag: str) -> list[str]:
    match = re.search(rf"\n<{tag}>\n(.*?)\n</{tag}>", injection, re.S)
    if not match:
        return []
    return [line for line in match.group(1).strip().splitlines() if line.strip()]


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))
    return ordered[idx]


def _run_one(
    base_url: str,
    persona: str,
    entry: dict[str, str | None],
    *,
    limit: int,
    rerank: str,
    include_graph: str | None,
    timeout: float,
) -> dict[str, Any]:
    params: dict[str, str] = {
        "q": str(entry["q"]),
        "limit": str(limit),
        "inject": "0",
        "trace": "1",
    }
    if entry.get("project"):
        params["project"] = str(entry["project"])
    if rerank in ("0", "1"):
        params["rerank"] = rerank
    if include_graph in ("0", "1"):
        params["include_graph"] = include_graph
    url = f"{base_url.rstrip('/')}/api/search/{urllib.parse.quote(persona)}?{urllib.parse.urlencode(params)}"
    t0 = time.perf_counter()
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        raw = resp.read()
    latency_ms = (time.perf_counter() - t0) * 1000.0
    data = json.loads(raw)

    trace_map = {t.get("stage"): t for t in data.get("trace", []) if isinstance(t, dict)}
    degraded = data.get("degraded") or []
    cal_missing = any(isinstance(d, dict) and d.get("code") == "calibration_missing" for d in degraded)
    wiki = data.get("wiki") or []
    wiki_sat = sum(1 for w in wiki if isinstance(w, dict) and float(w.get("score") or 0.0) >= 0.9999)
    results = data.get("results") or []
    injection = str(data.get("injection") or "")
    rec_lines = _extract_block(injection, "recalled_memory")
    wiki_lines = _extract_block(injection, "wiki")
    api_top1_key = ((results[0].get("memory") or {}).get("key") if results else None) or None
    inj_top1_keys = _MEM_KEY_RE.findall(rec_lines[0]) if rec_lines else []
    inj_top1_key = inj_top1_keys[0] if inj_top1_keys else None
    rerank_trace = trace_map.get("rerank") or {}

    return {
        "bucket": entry["bucket"],
        "q": entry["q"],
        "project": entry.get("project"),
        "latency_ms": round(latency_ms, 1),
        "payload_bytes": len(raw),
        "kw_candidates": int((trace_map.get("keyword") or {}).get("candidates") or 0),
        "sem_candidates": int((trace_map.get("semantic") or {}).get("candidates") or 0),
        "calibration_missing": cal_missing,
        "calibration_floor": (trace_map.get("calibration") or {}).get("floor"),
        "rerank_applied": bool(rerank_trace.get("applied")),
        "rerank_elapsed_ms": rerank_trace.get("elapsed_ms"),
        "result_count": len(results),
        "api_top1_key": api_top1_key,
        "api_top1_score": results[0].get("score") if results else None,
        "api_top1_preview": ((results[0].get("memory") or {}).get("content") or "")[:80] if results else "",
        "inj_top1_key": inj_top1_key,
        "api_vs_injection_top1_match": (
            api_top1_key == inj_top1_key if (api_top1_key is not None and inj_top1_key is not None) else None
        ),
        "recalled_injection_lines": len(rec_lines),
        "wiki_count": len(wiki),
        "wiki_saturated_1_0": wiki_sat,
        "wiki_top1_slug": wiki[0].get("slug") if wiki else None,
        "wiki_top1_score": wiki[0].get("score") if wiki else None,
        "wiki_injection_lines": len(wiki_lines),
        "edges_count": len(data.get("edges") or []),
    }


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    latencies = [float(r["latency_ms"]) for r in rows]
    sizes = [int(r["payload_bytes"]) for r in rows]
    sem = [int(r["sem_candidates"]) for r in rows]
    unrelated = [r for r in rows if r["bucket"] == "unrelated"]
    comparable = [r["api_vs_injection_top1_match"] for r in rows if r["api_vs_injection_top1_match"] is not None]
    rerank_ms = [float(r["rerank_elapsed_ms"]) for r in rows if r.get("rerank_elapsed_ms") is not None]
    return {
        "queries": len(rows),
        "latency_p50_ms": round(statistics.median(latencies), 1) if latencies else 0.0,
        "latency_p95_ms": round(_p95(latencies), 1) if latencies else 0.0,
        "latency_max_ms": round(max(latencies), 1) if latencies else 0.0,
        "payload_mean_bytes": round(statistics.mean(sizes), 1) if sizes else 0.0,
        "payload_max_bytes": max(sizes) if sizes else 0,
        "sem_candidates_mean": round(statistics.mean(sem), 2) if sem else 0.0,
        "calibration_missing_count": sum(1 for r in rows if r["calibration_missing"]),
        "wiki_saturated_1_0_count": sum(int(r["wiki_saturated_1_0"]) for r in rows),
        "unrelated_recalled_lines_total": sum(int(r["recalled_injection_lines"]) for r in unrelated),
        "unrelated_recalled_queries": sum(1 for r in unrelated if int(r["recalled_injection_lines"]) > 0),
        "unrelated_wiki_lines_total": sum(int(r["wiki_injection_lines"]) for r in unrelated),
        "unrelated_wiki_queries": sum(1 for r in unrelated if int(r["wiki_injection_lines"]) > 0),
        "api_vs_injection_top1_match_rate": (
            round(sum(1 for x in comparable if x) / len(comparable), 3) if comparable else None
        ),
        "api_vs_injection_compared": len(comparable),
        "rerank_applied_count": sum(1 for r in rows if r["rerank_applied"]),
        "rerank_elapsed_mean_ms": round(statistics.mean(rerank_ms), 1) if rerank_ms else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://nas:26262")
    parser.add_argument("--persona", default="herta")
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--rerank", choices=("auto", "0", "1"), default="auto")
    parser.add_argument("--include-graph", choices=("auto", "0", "1"), default="auto")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    include_graph = None if args.include_graph == "auto" else args.include_graph
    rows: list[dict[str, Any]] = []
    for entry in EVAL_QUERIES:
        rows.append(
            _run_one(
                args.base_url,
                args.persona,
                dict(entry),
                limit=args.limit,
                rerank=args.rerank,
                include_graph=include_graph,
                timeout=args.timeout,
            )
        )
    summary = _summarize(rows)
    payload = {
        "base_url": args.base_url,
        "persona": args.persona,
        "limit": args.limit,
        "rerank": args.rerank,
        "include_graph": args.include_graph,
        "summary": summary,
        "rows": rows,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
