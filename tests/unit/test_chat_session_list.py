"""#210 C: セッション一覧・改名・エクスポート元の API。"""

from __future__ import annotations

import sqlite3

from nous.application.chat.session_manager import SessionManager

LEGACY = (
    "CREATE TABLE chat_sessions (persona TEXT NOT NULL, session_id TEXT NOT NULL, "
    "messages TEXT NOT NULL DEFAULT '[]', timestamps TEXT NOT NULL DEFAULT '[]', "
    "updated_at TEXT NOT NULL, PRIMARY KEY (persona, session_id))"
)


def _db() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.execute(LEGACY)  # noqa: S608 — 定数の DDL
    db.execute(
        "INSERT INTO chat_sessions VALUES (?,?,?,?,?)",
        ("herta", "main", '[{"role":"user","content":"  最初の  相談です "}]', "[]", "2026-12-02T01:00:00"),
    )
    db.execute(
        "INSERT INTO chat_sessions VALUES (?,?,?,?,?)",
        ("herta", "b", '[{"role":"assistant","content":"hi"}]', "[]", "2026-12-02T02:00:00"),
    )
    return db


def test_list_sessions_behaviour():
    out = SessionManager.list_sessions(_db(), "herta")
    assert [s["session_id"] for s in out] == ["b", "main"]
    assert out[0]["title"] == "無題"  # assistant しか無い
    assert out[1]["title"] == "最初の 相談です"  # 連続空白は畳む
    assert out[1]["count"] == 1


def test_list_sessions_works_on_legacy_schema():
    db = _db()
    assert SessionManager.set_title(db, "herta", "b", "二本目") is True
    out = SessionManager.list_sessions(db, "herta")
    assert out[0]["title"] == "二本目"
    assert out[0]["renamed"] is True


def test_set_title_missing_session_is_false():
    assert SessionManager.set_title(_db(), "herta", "nope", "x") is False


def test_list_sessions_counts_dict_layout():
    db = sqlite3.connect(":memory:")
    msgs = '{"nodes": {"a": {"role": "user", "content": "新形式"}, "b": {"role": "assistant", "content": "x"}}, "active_leaf_id": "b"}'
    db.execute(LEGACY)
    db.execute(
        "INSERT INTO chat_sessions VALUES (?,?,?,?,?)",
        ("herta", "main", msgs, "[]", "2026-12-02T03:00:00"),
    )
    out = SessionManager.list_sessions(db, "herta")
    assert out[0]["count"] == 2
    assert out[0]["title"] == "新形式"
