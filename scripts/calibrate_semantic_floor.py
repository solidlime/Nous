#!/usr/bin/env python3
"""semantic floor の calibration artifact を実データの埋め込みから作成する。

SQLite の既存記憶本文をサンプルし、埋め込みモデルでベクトル化して null 分布
（無関係な2記憶のコサイン）から floor を算出し、既定では
``{data_root}/calibration/semantic_floor.json`` に保存する。

モデル・DB 依存は実行時まで遅延 import（--help と import は依存なしで通る）。

使い方:
  python scripts/calibrate_semantic_floor.py --help
  python scripts/calibrate_semantic_floor.py --persona default --limit 500
  python scripts/calibrate_semantic_floor.py --mode zscore --z 3.0 --seed 0
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nous.domain.search.calibration import (  # noqa: E402
    DEFAULT_MODES,
    calibrate_from_embeddings,
    default_calibration_path,
    save_calibration,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="実データの埋め込みから semantic floor calibration artifact を作成・保存する。",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--persona", default="default", help="サンプル元のペルソナ名")
    parser.add_argument(
        "--db", default=None, help="SQLite DB パス（未指定は {data_root}/persona/<persona>/db/memory.sqlite）"
    )
    parser.add_argument("--limit", type=int, default=1000, help="取得する記憶本文の最大件数")
    parser.add_argument("--mode", choices=DEFAULT_MODES, default="percentile", help="floor 算出モード")
    parser.add_argument("--percentile", type=float, default=95.0, help="percentile モードの分位点")
    parser.add_argument("--z", type=float, default=3.0, help="zscore モードの z 係数")
    parser.add_argument("--max-pairs", type=int, default=4096, help="null 分布のサンプルペア数上限")
    parser.add_argument("--seed", type=int, default=0, help="ペアサンプリング乱数 seed（決定的）")
    parser.add_argument(
        "--asymmetric",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="query×document の非対称分布で較正する（--no-asymmetric で doc×doc）",
    )
    parser.add_argument(
        "--model", default=None, help="artifact に記録する埋め込みモデル名（既定は settings.embedding.model）"
    )
    parser.add_argument("--dimensions", type=int, default=None, help="artifact に記録する次元（既定は実ベクトル次元）")
    parser.add_argument("--output", default=None, help="artifact 保存先（既定は default_calibration_path）")
    return parser


def _load_texts(db_path: Path, limit: int) -> list[str]:
    if not db_path.exists():
        raise SystemExit(f"SQLite DB が見つからない: {db_path}")
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT content FROM memories WHERE content IS NOT NULL AND content != '' ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        con.close()
    return [row[0] for row in rows if isinstance(row[0], str) and row[0].strip()]


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    from nous.config.settings import get_settings

    settings = get_settings()
    db_path = Path(args.db) if args.db else Path(settings.persona_db_dir(args.persona)) / "memory.sqlite"
    texts = _load_texts(db_path, args.limit)
    if len(texts) < 2:
        raise SystemExit(f"較正に必要な記憶本文が 2 件未満（{len(texts)} 件）: {db_path}")

    from nous.infrastructure.embedding.model import EmbeddingModel

    emb_config = settings.embedding
    if args.model or args.dimensions is not None:
        updates: dict[str, object] = {}
        if args.model:
            updates["model"] = args.model
        if args.dimensions is not None:
            updates["dimensions"] = args.dimensions
        emb_config = emb_config.model_copy(update=updates)
    model = EmbeddingModel(emb_config)
    vectors = model.encode_batch(texts, is_query=False)
    query_vectors = (
        [list(map(float, row)) for row in model.encode_batch([t[:80] for t in texts], is_query=True)]
        if args.asymmetric
        else None
    )

    artifact = calibrate_from_embeddings(
        [list(map(float, row)) for row in vectors],
        query_vectors=query_vectors,
        mode=args.mode,
        percentile=args.percentile,
        z=args.z,
        max_pairs=args.max_pairs,
        seed=args.seed,
        model=emb_config.model,
        dimensions=args.dimensions if args.dimensions is not None else int(vectors.shape[1]),
    )
    out_path = Path(args.output) if args.output else default_calibration_path(settings)
    save_calibration(out_path, artifact)
    print(
        f"calibrated: mode={artifact.mode} floor={artifact.floor:.4f} "
        f"null_mean={artifact.null_mean:.4f} null_std={artifact.null_std:.4f} "
        f"samples={artifact.sample_size} pairs={artifact.pairs} -> {out_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
