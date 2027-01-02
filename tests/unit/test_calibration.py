"""Tests for semantic floor calibration (#391)."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from typing import Any

import pytest

from nous.config.settings import Settings
from nous.domain.search.calibration import (
    CalibrationArtifact,
    calibrate_from_embeddings,
    clear_calibration_cache,
    default_calibration_path,
    is_stale,
    load_calibration,
    load_calibration_cached,
    save_calibration,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _artifact(**overrides: Any) -> CalibrationArtifact:
    base: dict[str, Any] = dict(
        version=1,
        mode="percentile",
        floor=0.5,
        null_mean=0.1,
        null_std=0.05,
        sample_size=4,
        pairs=16,
        measured_at="2025-01-01T00:00:00+00:00",
        model="m",
        dimensions=2,
    )
    base.update(overrides)
    return CalibrationArtifact(**base)


def test_percentile_mode() -> None:
    vectors = [[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]]
    art = calibrate_from_embeddings(vectors, mode="percentile", percentile=100.0, max_pairs=200, seed=0, model="m")
    assert art.mode == "percentile"
    assert art.sample_size == 3
    assert art.pairs == 200
    assert art.dimensions == 2
    assert art.model == "m"
    assert art.floor == pytest.approx(2**-0.5, abs=1e-9)


def test_pair_sampling_is_deterministic() -> None:
    vectors = [[1.0, 0.0, 0.0], [0.5, 0.5, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    a = calibrate_from_embeddings(vectors, mode="percentile", percentile=80.0, max_pairs=32, seed=7)
    b = calibrate_from_embeddings(vectors, mode="percentile", percentile=80.0, max_pairs=32, seed=7)
    c = calibrate_from_embeddings(vectors, mode="percentile", percentile=80.0, max_pairs=32, seed=8)
    assert a.floor == b.floor
    assert a.null_mean == b.null_mean
    assert a.null_std == b.null_std
    assert (a.floor, a.null_mean) != (c.floor, c.null_mean)


def test_zscore_mode() -> None:
    vectors = [[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]]
    art = calibrate_from_embeddings(vectors, mode="zscore", z=2.0, max_pairs=200, seed=0)
    assert art.floor == pytest.approx(art.null_mean + 2.0 * art.null_std, abs=1e-12)


def test_separation_mode_with_positives() -> None:
    vectors = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    art = calibrate_from_embeddings(vectors, mode="separation", positives=[0.8, 1.0], max_pairs=200, seed=0)
    assert art.null_mean == pytest.approx(0.0, abs=1e-9)
    assert art.floor == pytest.approx(0.45, abs=1e-9)


def test_separation_mode_falls_back_without_positives() -> None:
    vectors = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    art = calibrate_from_embeddings(vectors, mode="separation", max_pairs=200, seed=0)
    assert art.floor == pytest.approx(art.null_mean + 3.0 * art.null_std, abs=1e-12)


def test_invalid_inputs() -> None:
    with pytest.raises(ValueError):
        calibrate_from_embeddings([[1.0, 0.0]])
    with pytest.raises(ValueError):
        calibrate_from_embeddings([[1.0, 0.0], [0.0, 1.0]], mode="unknown")
    with pytest.raises(ValueError):
        calibrate_from_embeddings([[1.0, 0.0], [0.0, 1.0]], max_pairs=0)


def test_save_load_roundtrip_and_missing(tmp_path: Path) -> None:
    path = tmp_path / "calibration" / "semantic_floor.json"
    art = _artifact(dimensions=256, floor=0.42)
    save_calibration(path, art)
    loaded = load_calibration(path)
    assert loaded == art
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == {
        "version",
        "mode",
        "floor",
        "null_mean",
        "null_std",
        "sample_size",
        "pairs",
        "measured_at",
        "model",
        "dimensions",
        "corpus_size",
    }
    assert load_calibration(tmp_path / "missing.json") is None


def test_load_invalid_json_returns_none(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    assert load_calibration(path) is None


def test_is_stale_checks_model_and_dimensions() -> None:
    art = _artifact(model="m", dimensions=256)
    assert not is_stale(art, "m", 256)
    assert not is_stale(art, "m", None)
    assert is_stale(art, "other", 256)
    assert is_stale(art, "m", 128)


def test_default_calibration_path() -> None:
    settings = Settings(data_root="/tmp/nous-data")
    assert default_calibration_path(settings) == Path("/tmp/nous-data/calibration/semantic_floor.json")


def test_cached_load_reloads_on_mtime_change(tmp_path: Path) -> None:
    path = tmp_path / "semantic_floor.json"
    clear_calibration_cache()
    save_calibration(path, _artifact(floor=0.3))
    first = load_calibration_cached(path)
    assert first is not None and first.floor == 0.3
    save_calibration(path, _artifact(floor=0.7))
    st = path.stat()
    os.utime(path, (st.st_atime, st.st_mtime + 10))
    second = load_calibration_cached(path)
    assert second is not None and second.floor == 0.7
    clear_calibration_cache()


def test_calibration_script_help_and_import() -> None:
    script = REPO_ROOT / "scripts" / "calibrate_semantic_floor.py"
    spec = importlib.util.spec_from_file_location("calibrate_semantic_floor", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    help_text = module._build_parser().format_help()
    assert "--mode" in help_text
    assert "--percentile" in help_text
    assert "--max-pairs" in help_text
    assert "--seed" in help_text
