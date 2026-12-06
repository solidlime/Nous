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
    db.executescript(LEGACY)  # 定数の DDL（差し込み値なし）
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


def test_list_sessions_counts_list_nodes_layout():
    """現行の実形式: ``{"nodes": [...]}`` — nodes は **list**。

    dict と決め打ちして ``.values()`` を呼んでいたため、実機の
    ``GET /api/chat/{p}/sessions`` が 500 になった（2026-12-02 の実測）。
    """
    db = sqlite3.connect(":memory:")
    msgs = (
        '{"root_id": "a", "active_leaf_id": "b", "version": 1, "history_summary": "",'
        ' "nodes": [{"id": "a", "role": "user", "content": "新形式"},'
        '           {"id": "b", "role": "assistant", "content": "x"}]}'
    )
    db.executescript(LEGACY)  # 定数の DDL（差し込み値なし）
    db.execute(
        "INSERT INTO chat_sessions VALUES (?,?,?,?,?)",
        ("herta", "main", msgs, "[]", "2026-12-02T03:00:00"),
    )
    out = SessionManager.list_sessions(db, "herta")
    assert out[0]["count"] == 2
    assert out[0]["title"] == "新形式"


def test_list_sessions_counts_dict_nodes_layout():
    """nodes が dict の形（id -> node）も読める（将来の schema 変更に耐える）。"""
    db = sqlite3.connect(":memory:")
    msgs = '{"nodes": {"a": {"role": "user", "content": "辞書形式"}}, "active_leaf_id": "a"}'
    db.executescript(LEGACY)  # 定数の DDL（差し込み値なし）
    db.execute(
        "INSERT INTO chat_sessions VALUES (?,?,?,?,?)",
        ("herta", "main", msgs, "[]", "2026-12-02T03:00:00"),
    )
    out = SessionManager.list_sessions(db, "herta")
    assert out[0]["count"] == 1
    assert out[0]["title"] == "辞書形式"


def test_list_sessions_handles_empty_nodes():
    """nodes が空・欠落でも 500 にしない（履歴の無いセッション）。"""
    db = sqlite3.connect(":memory:")
    db.executescript(LEGACY)  # 定数の DDL（差し込み値なし）
    for i, raw in enumerate(['{"nodes": []}', "{}", "not json at all"]):
        db.execute(
            "INSERT INTO chat_sessions VALUES (?,?,?,?,?)",
            ("herta", f"s{i}", raw, "[]", f"2026-12-02T0{i}:00:00"),
        )
    out = SessionManager.list_sessions(db, "herta")
    assert [s["count"] for s in out] == [0, 0, 0]
    assert all(s["title"] == "無題" for s in out)


def test_get_messages_returns_usage_and_segments():
    """履歴が usage / segments を返すこと（#220）。

    `session.add` は usage と segments を書いているのに、`get_messages` が
    落としていた。再読込すると**ツールカードと金額だけが消える**——しかも
    エラーにならないので、画面を見るまで気づけない。
    """
    db = sqlite3.connect(":memory:")
    db.executescript(LEGACY)
    nodes = {
        "root_id": "a",
        "active_leaf_id": "b",
        "version": 1,
        "history_summary": "",
        "nodes": [
            {"id": "a", "role": "user", "content": "道具を使って"},
            {
                "id": "b",
                "role": "assistant",
                "content": "やった",
                "created_at": "2026-12-03T21:00:00",
                "segments": [
                    {"type": "tool_call", "name": "bash", "input": {"command": "ls"}, "id": "c1"},
                    {"type": "tool_result", "name": "bash", "result": {"content": "a\n"}, "id": "c1"},
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2, "cost_usd": 0.001},
            },
        ],
    }
    import json

    db.execute(
        "INSERT INTO chat_sessions VALUES (?,?,?,?,?)",
        ("herta", "s", json.dumps(nodes), "[]", "2026-12-03T21:00:00"),
    )

    msgs = SessionManager.get_messages(db, "herta", "s")

    assert msgs[-1]["usage"] == {"prompt_tokens": 10, "completion_tokens": 2, "cost_usd": 0.001}
    assert [s["type"] for s in msgs[-1]["segments"]] == ["tool_call", "tool_result"]


def test_list_sessions_hides_internal_windows():
    """旧内部窓（activity:/proactive:/self:）は一覧に出さない（行は消さない）。"""
    db = _db()
    for i, sid in enumerate(["activity:2026-12-06", "proactive:2026-12-06", "self:2026-12-06"]):
        db.execute(
            "INSERT INTO chat_sessions VALUES (?,?,?,?,?)",
            ("herta", sid, '[{"role":"user","content":"分ひとりでいる"}]', "[]", f"2026-12-03T0{i}:00:00"),
        )
    out = SessionManager.list_sessions(db, "herta")
    assert [s["session_id"] for s in out] == ["b", "main"]
    # 隠すだけで消さない（後から中身を読みたい場面がある）
    assert db.execute("SELECT count(*) FROM chat_sessions").fetchone()[0] == 5
