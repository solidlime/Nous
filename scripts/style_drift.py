"""ペルソナの文体のドリフトを測る（計画書 12.5.6 / カード #207 §4）。

判定はしない。**材料を出すだけ**。長いセッションで口調が崩れていないかを人が読むための
道具で、``--split`` で前半と後半の指標を並べる。

    python scripts/style_drift.py herta
    python scripts/style_drift.py herta --data-root /data --split --limit 400

読むのは ``persona/{p}/db/memory.sqlite`` の ``session_events``。本人の発話は
``chat.llm_response`` の ``detail.content`` と ``turn.completed`` の ``detail.assistant_text``。
``chat.message`` は人間側なので使わない。
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any

# 文の切れ目。日本語の句点と改行だけ見る（「」の中の句点も割るが、傾向は変わらない）。
_SENTENCE_SPLIT = re.compile(r"[。！？!?]+|\n+")
# 語尾の抽出: 文末の 3 文字まで（「〜だよ」「〜でしょ」の類を拾う）。
_TAIL_LEN = 3
_FIRST_PERSON = ("私", "あたし", "僕", "俺", "わたし")
_QUOTE = re.compile(r"[「『\"](.+?)[」』\"]")


def load_utterances(db: Path, limit: int | None) -> list[str]:
    """本人の発話だけを古い順に返す。"""
    # (event_type, detail から取り出すキー) の組。prompt._utterances と同じ対応。
    # 片方だけ拾うと計測が偏るので両方読む。chat.message は人間側なので使わない。
    sources = {"chat.llm_response": "content", "turn.completed": "assistant_text"}
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT event_type, detail FROM session_events "
            "WHERE event_type IN ('chat.llm_response', 'turn.completed') ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    texts: list[str] = []
    for event_type, detail in rows:
        key = sources.get(str(event_type or ""))
        if not key:
            continue
        try:
            content = str(json.loads(detail or "{}").get(key) or "").strip()
        except (ValueError, AttributeError):
            continue
        if content:
            texts.append(content)
    return texts[-limit:] if limit else texts


def metrics(texts: list[str]) -> dict[str, Any]:
    """1 群の発話から指標を出す。空なら空の dict。"""
    sentences = [s.strip() for t in texts for s in _SENTENCE_SPLIT.split(t) if s.strip()]
    if not sentences:
        return {}
    tails = Counter(s[-_TAIL_LEN:] for s in sentences if len(s) >= _TAIL_LEN)
    pronouns = {p: sum(t.count(p) for t in texts) for p in _FIRST_PERSON}
    quoted = sum(1 for t in texts if _QUOTE.search(t))
    return {
        "発話数": len(texts),
        "文数": len(sentences),
        "文長の中央値": round(statistics.median(len(s) for s in sentences), 1),
        "一人称": {k: v for k, v in pronouns.items() if v},
        "語尾top5": tails.most_common(5),
        "引用を含む発話の率": round(quoted / len(texts), 3),
    }


def _show(label: str, m: dict[str, Any]) -> None:
    if not m:
        print(f"{label}: 発話なし")
        return
    print(f"{label}:")
    for k, v in m.items():
        print(f"  {k}: {v}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="文体のドリフトを測る（判定はしない）")
    ap.add_argument("persona")
    ap.add_argument("--data-root", default="data", help="data ディレクトリ（既定: data）")
    ap.add_argument("--limit", type=int, default=None, help="直近 N 発話だけ見る")
    ap.add_argument("--split", action="store_true", help="前半と後半を分けて出す")
    args = ap.parse_args(argv)

    db = Path(args.data_root) / "persona" / args.persona / "db" / "memory.sqlite"
    if not db.exists():
        print(f"見つからない: {db}", file=sys.stderr)
        return 1

    texts = load_utterances(db, args.limit)
    if not texts:
        print("本人の発話（chat.llm_response）が無い", file=sys.stderr)
        return 1

    if not args.split:
        _show(f"{args.persona} 全体", metrics(texts))
        return 0

    half = len(texts) // 2
    early, late = metrics(texts[:half]), metrics(texts[half:])
    _show(f"{args.persona} 前半（{half}件）", early)
    _show(f"{args.persona} 後半（{len(texts) - half}件）", late)
    if early and late:
        delta = late["文長の中央値"] - early["文長の中央値"]
        print(f"\n文長の中央値の差（後半−前半）: {delta:+.1f} 字")
        kept = {t for t, _ in early["語尾top5"]} & {t for t, _ in late["語尾top5"]}
        print(f"両方に残った語尾: {', '.join(sorted(kept)) or 'なし'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
