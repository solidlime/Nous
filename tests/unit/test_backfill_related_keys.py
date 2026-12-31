"""Tests for scripts/backfill_related_keys.py."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path
from typing import Any

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "backfill_related_keys.py"


def _load_script() -> Any:
    spec = importlib.util.spec_from_file_location("backfill_related_keys", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = _load_script()


def test_shared_entity_links_mutually() -> None:
    mentions = {"a": ["e1"], "b": ["e1"], "c": ["e2"]}
    out = mod.compute_related(mentions, {}, top_k=8, max_df=200, min_score=0.5, max_related=20)
    assert out["a"] == ["b"]
    assert out["b"] == ["a"]
    assert out["c"] == []


def test_top_k_and_min_score() -> None:
    mentions = {
        "a": ["shared"],
        "b": ["shared"],
        "c": ["shared"],
        "d": ["shared"],
    }
    # all pairs share the same entity (idf == 1.0 for N=df=4)
    out = mod.compute_related(mentions, {}, top_k=1, max_df=200, min_score=0.5, max_related=20)
    # a picks b (tie broken by key), others pick a; union means b links only a
    assert out["b"] == ["a"]
    assert set(out["a"]) == {"b", "c", "d"}
    out_all = mod.compute_related(mentions, {}, top_k=3, max_df=200, min_score=0.5, max_related=20)
    assert len(out_all["b"]) == 3

    # min_score above score drops everything
    out2 = mod.compute_related(mentions, {}, top_k=8, max_df=200, min_score=1.5, max_related=20)
    assert all(v == [] for v in out2.values())


def test_max_df_excludes_frequent_entity() -> None:
    mentions = {"a": ["common"], "b": ["common"], "c": ["common"]}
    out = mod.compute_related(mentions, {}, top_k=8, max_df=2, min_score=0.5, max_related=20)
    assert all(v == [] for v in out.values())


def test_existing_related_preserved() -> None:
    mentions = {"a": ["e1"], "b": ["e1"], "c": []}
    existing = {"a": ["old"], "c": ["x", "x"]}
    out = mod.compute_related(mentions, existing, top_k=8, max_df=200, min_score=0.5, max_related=20)
    assert "b" in out["a"] and "old" in out["a"]
    assert out["b"] == ["a"]
    assert out["c"] == ["x"]


def test_max_related_caps_deterministically() -> None:
    mentions = {"a": ["e1", "e2", "e3"], "b": ["e1"], "c": ["e2"], "d": ["e3"]}
    existing = {"a": ["z"]}
    out1 = mod.compute_related(
        mentions, existing, top_k=8, max_df=200, min_score=0.5, max_related=2
    )
    out2 = mod.compute_related(
        mentions, existing, top_k=8, max_df=200, min_score=0.5, max_related=2
    )
    assert out1 == out2
    assert len(out1["a"]) == 2
    # scores equal (each shares one unique entity with N=4, df=2 -> same idf), key order breaks tie
    assert out1["a"] == ["b", "c"]


def test_empty_and_isolated_safe() -> None:
    assert mod.compute_related({}, {}) == {}
    out = mod.compute_related({"a": [], "b": []}, {})
    assert out == {"a": [], "b": []}


def _make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE memories (
            key TEXT PRIMARY KEY,
            content TEXT,
            related_keys TEXT DEFAULT '[]',
            lifecycle_status TEXT DEFAULT 'active',
            updated_at TEXT
        );
        CREATE TABLE memory_entities (
            memory_key TEXT NOT NULL,
            entity_id TEXT NOT NULL
        );
        """
    )
    conn.executemany(
        "INSERT INTO memories (key, content, related_keys, lifecycle_status, updated_at)"
        " VALUES (?, ?, ?, ?, ?)",
        [
            ("m1", "one", "[]", "active", "2024-01-01T00:00:00Z"),
            ("m2", "two", "[]", "active", "2024-01-02T00:00:00Z"),
            ("m3", "three", json.dumps(["m1"], ensure_ascii=False), "active", "2024-01-03T00:00:00Z"),
            ("old", "inactive", "[]", "consumed", "2024-01-04T00:00:00Z"),
        ],
    )
    conn.executemany(
        "INSERT INTO memory_entities (memory_key, entity_id) VALUES (?, ?)",
        [("m1", "e1"), ("m2", "e1"), ("m3", "e1"), ("old", "e1")],
    )
    conn.commit()
    conn.close()


def test_sqlite_dry_run_and_apply(tmp_path: Path) -> None:
    db = tmp_path / "memory.sqlite"
    _make_db(db)

    dry = mod.run(str(db), apply=False)
    assert dry["changed_rows"] >= 1
    assert dry["updated_rows"] == 0

    conn = sqlite3.connect(db)
    assert conn.execute("SELECT related_keys FROM memories WHERE key='m1'").fetchone()[0] == "[]"
    conn.close()

    applied = mod.run(str(db), apply=True)
    assert applied["updated_rows"] == applied["changed_rows"]
    conn = sqlite3.connect(db)
    rows = dict(conn.execute("SELECT key, related_keys FROM memories").fetchall())
    updated = dict(conn.execute("SELECT key, updated_at FROM memories").fetchall())
    conn.close()

    assert set(json.loads(rows["m1"])) == {"m2", "m3"}
    assert set(json.loads(rows["m2"])) == {"m1", "m3"}
    assert set(json.loads(rows["m3"])) == {"m1", "m2"}
    assert rows["old"] == "[]"  # inactive untouched
    # updated_at unchanged
    assert updated["m1"] == "2024-01-01T00:00:00Z"
    assert updated["m2"] == "2024-01-02T00:00:00Z"
    assert updated["m3"] == "2024-01-03T00:00:00Z"

    # idempotent second apply
    again = mod.run(str(db), apply=True)
    assert again["changed_rows"] == 0
    assert again["updated_rows"] == 0


def test_cli_dry_run_exit_zero(tmp_path: Path, capsys: Any) -> None:
    db = tmp_path / "memory.sqlite"
    _make_db(db)
    assert mod.main(["--db", str(db)]) == 0
    stats = json.loads(capsys.readouterr().out)
    assert stats["applied"] is False
    assert stats["updated_rows"] == 0



def test_no_cooccurrence_preserves_existing_related_keys() -> None:
    existing_list = [f"m{i:02d}" for i in range(25, -1, -1)]
    mentions = {"a": ["e1"], "b": ["e2"], "c": []}
    existing = {"a": existing_list, "c": ["x", "y"]}
    out = mod.compute_related(mentions, existing, top_k=8, max_df=200, min_score=0.5, max_related=3)
    assert out["a"] == existing_list
    assert out["c"] == ["x", "y"]
    assert out["b"] == []


def test_no_mentions_at_all_preserves_existing_related_keys() -> None:
    existing_list = [f"m{i:02d}" for i in range(10, -1, -1)]
    out = mod.compute_related({}, {"a": existing_list}, max_related=2)
    assert out == {"a": existing_list}
