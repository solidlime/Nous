"""semantic floor の較正（calibration artifact）とクエリ時ゲート用ヘルパー。

null 分布（関係のない memory 同士のコサイン）から semantic 受け入れ下限 floor を
オフラインで算出し、JSON artifact として保存する。クエリ時は artifact を
mtime 付きモジュールキャッシュで読み、model/dimensions が現行設定と不一致なら
ゲートを無効化する（勝手に候補を落とさない）。
"""

from __future__ import annotations

import json
import math
import random
import threading
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any

ARTIFACT_VERSION = 1
DEFAULT_MODES = ("percentile", "zscore", "separation")


@dataclass(frozen=True)
class CalibrationArtifact:
    """semantic floor の較正結果（JSON 化可能）。"""

    version: int
    mode: str
    floor: float
    null_mean: float
    null_std: float
    sample_size: int
    pairs: int
    measured_at: str
    model: str
    dimensions: int | None
    corpus_size: int | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CalibrationArtifact:
        return cls(
            version=int(data["version"]),
            mode=str(data["mode"]),
            floor=float(data["floor"]),
            null_mean=float(data["null_mean"]),
            null_std=float(data["null_std"]),
            sample_size=int(data["sample_size"]),
            pairs=int(data["pairs"]),
            measured_at=str(data["measured_at"]),
            model=str(data["model"]),
            dimensions=None if data.get("dimensions") is None else int(data["dimensions"]),
            corpus_size=None if data.get("corpus_size") is None else int(data["corpus_size"]),
        )


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b, strict=False):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / math.sqrt(na * nb)


def _percentile(sorted_values: list[float], percentile: float) -> float:
    """線形補間の分位点（numpy.percentile 既定と同じ）。"""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    p = max(0.0, min(100.0, percentile)) / 100.0
    pos = p * (len(sorted_values) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_values[lo]
    frac = pos - lo
    return sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac


def calibrate_from_embeddings(
    vectors: Sequence[Sequence[float]],
    *,
    query_vectors: Sequence[Sequence[float]] | None = None,
    mode: str = "percentile",
    percentile: float = 95.0,
    z: float = 3.0,
    max_pairs: int = 4096,
    seed: int = 0,
    positives: Sequence[float] | None = None,
    model: str = "",
    dimensions: int | None = None,
    corpus_size: int | None = None,
) -> CalibrationArtifact:
    """埋め込みベクトル群のランダムなペア（i != j）のコサインを null 分布として較正する。

    ``query_vectors``（``vectors`` と同長）を渡すと、実検索と同じ非対称分布
    （query_vectors[i] × vectors[j]）で null 分布を計測する。

    ``mode``:
      - ``percentile``: null の percentile 分位。
      - ``zscore``: null 平均 + z * 標準偏差。
      - ``separation``: positives があれば null 平均と positive 平均の中点。
        無ければ null の mean + 3*std にフォールバック。
    """
    if mode not in DEFAULT_MODES:
        raise ValueError(f"unknown calibration mode: {mode!r}")
    n = len(vectors)
    if n < 2:
        raise ValueError("calibration requires at least 2 vectors")
    if query_vectors is not None and len(query_vectors) != n:
        raise ValueError("query_vectors must have the same length as vectors")
    if max_pairs < 1:
        raise ValueError("max_pairs must be >= 1")

    rng = random.Random(seed)
    cosines: list[float] = []
    for _ in range(max_pairs):
        i = rng.randrange(n)
        j = rng.randrange(n - 1)
        if j >= i:
            j += 1
        left = query_vectors[i] if query_vectors is not None else vectors[i]
        cosines.append(_cosine(left, vectors[j]))

    null_mean = sum(cosines) / len(cosines)
    variance = sum((v - null_mean) ** 2 for v in cosines) / len(cosines)
    null_std = math.sqrt(variance)

    if mode == "percentile":
        floor = _percentile(sorted(cosines), percentile)
    elif mode == "zscore":
        floor = null_mean + z * null_std
    else:  # separation
        if positives:
            pos_mean = sum(positives) / len(positives)
            floor = (null_mean + pos_mean) / 2.0
        else:
            floor = null_mean + 3.0 * null_std

    dim = dimensions if dimensions is not None else len(vectors[0])
    return CalibrationArtifact(
        version=ARTIFACT_VERSION,
        mode=mode,
        floor=float(floor),
        null_mean=float(null_mean),
        null_std=float(null_std),
        sample_size=n,
        pairs=len(cosines),
        measured_at=datetime.now(UTC).isoformat(),
        model=model,
        dimensions=dim,
        corpus_size=corpus_size,
    )


def default_calibration_path(settings) -> Path:
    """既定の calibration artifact 保存先（{data_root}/calibration/semantic_floor.json）。"""
    return Path(settings.data_root) / "calibration" / "semantic_floor.json"


def contrast_normalize_cosine(cosine: float, artifact: CalibrationArtifact | None) -> float:
    """Stretch cosine against calibrated ``null_mean`` so unrelated noise maps near 0."""
    if artifact is None or not (0.0 < artifact.null_mean < 0.95):
        return float(cosine)
    return max(0.0, min(1.0, (float(cosine) - artifact.null_mean) / (1.0 - artifact.null_mean)))


def save_calibration(path: str | Path, artifact: CalibrationArtifact) -> Path:
    import os
    import tempfile

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(artifact.to_dict(), ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=p.parent, prefix=f".{p.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
        os.replace(tmp_name, p)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return p


def load_calibration(path: str | Path) -> CalibrationArtifact | None:
    p = Path(path)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        return CalibrationArtifact.from_dict(data)
    except (OSError, ValueError, TypeError, KeyError):
        return None


def is_stale(
    artifact: CalibrationArtifact,
    model: str,
    dimensions: int | None,
    *,
    current_corpus_size: int | None = None,
) -> bool:
    """artifact が現行の embedding 設定（model / dimensions）やコーパス規模と不一致かを返す。"""
    if artifact.model != model:
        return True
    if dimensions is not None and artifact.dimensions != dimensions:
        return True
    if current_corpus_size is not None and current_corpus_size >= 30:
        base = artifact.corpus_size if artifact.corpus_size is not None else artifact.sample_size
        if base <= 0 or abs(current_corpus_size - base) >= max(300, int(base * 0.5)):
            return True
    return False


# --- クエリ時キャッシュ（検索ごとにディスクを読まない。mtime 変更で再読込） ---
_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, tuple[float, int, CalibrationArtifact | None]] = {}


def load_calibration_cached(path: str | Path) -> CalibrationArtifact | None:
    key = str(Path(path).resolve())
    try:
        st = Path(path).stat()
    except OSError:
        with _CACHE_LOCK:
            _CACHE.pop(key, None)
        return None
    stamp = (st.st_mtime, st.st_size)
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None and (cached[0], cached[1]) == stamp:
            return cached[2]
    artifact = load_calibration(path)
    with _CACHE_LOCK:
        _CACHE[key] = (stamp[0], stamp[1], artifact)
    return artifact


def clear_calibration_cache() -> None:
    """テスト用: モジュールキャッシュを空にする。"""
    with _CACHE_LOCK:
        _CACHE.clear()
