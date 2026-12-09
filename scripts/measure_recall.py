"""#256 計測: 候補生成の段で何が上位に来ているかを、本番の結果から読む。

results[] は score（= vector 主体）と time_weight、memory のメタだけを返すので、
コンポーネント分解はここでは取れない。代わりに「問いの語と本文が重ならない行」が
上位に居るかを見る（= 語彙では説明できない行が候補入りしている証拠）。
"""

from __future__ import annotations

import json
import re
import statistics as st
import urllib.parse
import urllib.request

BASE = "http://172.17.0.1:26262"
QUERIES = [
    ("tech", "拡張が死んでないか"),
    ("tech", "nous のカンバンで今なにが残ってる"),
    ("neutral", "剣の使い方、まだ下手くそだよね"),
    ("neutral", "今日の天気どうだったっけ"),
    ("neutral", "この前の続きをやろう"),
    ("intimate", "昨夜のこと、覚えてる？"),
]
INTIMATE = re.compile(r"気持ちよ|快感|挿入|キス|肌|裸|身体|舐|喘|腰|胸|性的|興奮|濡れ|絶頂|行為|抱")
STOP = set(
    [
        "の",
        "が",
        "を",
        "に",
        "は",
        "で",
        "と",
        "も",
        "や",
        "か",
        "ね",
        "よ",
        "だ",
        "た",
        "て",
        "し",
        "れ",
        "さ",
        "な",
        "っ",
        "て",
        "る",
        "い",
        "う",
        "あ",
        "お",
        "こ",
        "そ",
        "っ",
        "く",
        "ま",
        "す",
        "です",
        "ます",
        "まだ",
        "どう",
        "って",
        "こと",
    ]
)


def toks(s):
    s = re.sub(r"（[^）]*）|\([^)]*\)|memory_\d+_\w+", " ", s or "")
    return {w for w in re.findall(r"[ぁ-んァ-ヶ一-龥A-Za-z0-9_]+", s) if w not in STOP and len(w) > 1}


def run(q, persona="herta", limit=30):
    url = f"{BASE}/api/search/{persona}?" + urllib.parse.urlencode({"q": q, "limit": limit})
    return json.load(urllib.request.urlopen(url, timeout=240))


report = []
for tag, q in QUERIES:
    d = run(q)
    qt = toks(q)
    rows = d.get("results", [])
    scored = []
    for i, r in enumerate(rows):
        m = r.get("memory", r)
        c = m.get("content") or ""
        ct = toks(c)
        overlap = len(qt & ct)
        scored.append(
            {
                "rank": i + 1,
                "score": r.get("score"),
                "tw": r.get("time_weight"),
                "src": r.get("source"),
                "overlap": overlap,
                "importance": m.get("importance"),
                "kind": m.get("kind"),
                "intimate": bool(INTIMATE.search(c)),
                "head": c[:60].replace("\n", " "),
            }
        )
    rep = st.mean([s["score"] or 0 for s in scored]) if scored else 0
    zero = [s for s in scored if s["overlap"] == 0]
    bridged = [s for s in scored if s["overlap"] > 0]
    intim = [s for s in scored if s["intimate"]]
    report.append(
        {
            "tag": tag,
            "q": q,
            "n": len(scored),
            "mean_score": round(rep, 4),
            "zero_overlap": len(zero),
            "intimate_rows": len(intim),
            "intimate_nonmatching_query": len([s for s in intim if tag != "intimate"]),
        }
    )
    print(f"\n=== [{tag}] {q}  n={len(scored)}  平均score={rep:.4f}  語彙一致ゼロ={len(zero)}  性的={len(intim)}")
    for s in scored[:12]:
        flag = "性的" if s["intimate"] else ("一致O" if s["overlap"] else "一致X")
        tw = s["tw"] if s["tw"] is not None else 0.0
        print(
            f"  {s['rank']:2d} {s['score']:.4f} tw={tw:.2f} imp={s['importance']} {s['src']:7s} {flag} {s['head'][:44]}"
        )
with open("/tmp/measure_recall.json", "w") as f:
    json.dump(report, f, ensure_ascii=False, indent=1)
print("\n--- 集計 ---")
for r in report:
    print(
        f"{r['q'][:28]:30s} n={r['n']:2d} 一致ゼロ={r['zero_overlap']:2d} 性的={r['intimate_rows']:2d} (問い非性的なのに性的={r['intimate_nonmatching_query']})"
    )
