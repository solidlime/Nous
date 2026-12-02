"""``_sqlite_keys`` の生存判定（kanban #215）。

``cleanup_orphan_vectors.py`` は「SQLite に対応行が無い point」を孤児として消す。
以前は tombstone された行も「行がある限り生存」と見なしていたため、検索から
除外済みの記憶のベクトルが collection に残り続けた。行は SQLite 側のフィルタで
落ちるのに、qdrant 側の近傍はその point で埋まったままになる——これが #215 の
「候補プールを広げても実記憶が増えない」の実体。

固定したい性質:

1. ``lifecycle_status='tombstoned'`` の行は**孤児扱い**（point を消す対象）
2. 生きている行・``lifecycle_status`` が空の旧スキーマ行は残す
3. ``memories`` に対応行が無い key は従来どおり孤児
"""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "cleanup_orphan_vectors.py"


@pytest.fixture(scope="module")
def sqlite_keys():
    """スクリプトをモジュールとして読む（scripts/ はパッケージではない）。"""
    spec = importlib.util.spec_from_file_location("cleanup_orphan_vectors", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module._sqlite_keys


def _db(tmp_path: Path, rows: list[tuple[str, str | None]]) -> Path:
    path = tmp_path / "memory.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE memories (key TEXT PRIMARY KEY, lifecycle_status TEXT)")
    conn.executemany("INSERT INTO memories (key, lifecycle_status) VALUES (?, ?)", rows)
    conn.commit()
    conn.close()
    return path


def test_tombstoned_row_is_an_orphan(sqlite_keys, tmp_path):
    """tombstone された記憶のベクトルは消す（検索に出ないのに近傍を食う）。"""
    db = _db(tmp_path, [("live_1", "active"), ("dead_1", "tombstoned")])
    assert sqlite_keys(db) == {"live_1"}


def test_null_lifecycle_is_treated_as_alive(sqlite_keys, tmp_path):
    """旧スキーマ（lifecycle_status が NULL）を孤児にすると全ベクトルを消してしまう。"""
    db = _db(tmp_path, [("old_1", None), ("live_1", "active")])
    assert sqlite_keys(db) == {"old_1", "live_1"}


def test_other_lifecycles_are_alive(sqlite_keys, tmp_path):
    """tombstoned 以外の値は生きているものとして扱う（archived 等を勝手に消さない）。"""
    db = _db(tmp_path, [("a", "active"), ("b", "archived"), ("c", "tombstoned")])
    assert sqlite_keys(db) == {"a", "b"}
