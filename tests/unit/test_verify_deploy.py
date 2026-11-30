"""scripts/verify_deploy.py の回帰テスト（kanban #181）。

検証器そのものが「過去の成功」で緑になってはいけない。旧セッションに nous の
道具呼び出しが残っている状態で新しいターンを回しても、増えた分だけを数えること。
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_deploy.py"


def _load():
    spec = importlib.util.spec_from_file_location("verify_deploy", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tool_result(name: str) -> str:
    return json.dumps(
        {"type": "message", "message": {"role": "toolResult", "toolName": name, "content": []}},
        ensure_ascii=False,
    )


def test_old_calls_do_not_satisfy_a_new_turn(tmp_path: Path) -> None:
    """旧セッションの nous 呼び出しは、ベースライン以降を数えるので合格にならない。"""
    mod = _load()
    sessions = tmp_path / "herta" / "sessions"
    sessions.mkdir(parents=True)
    session = sessions / "s1.jsonl"
    session.write_text(_tool_result("mcp__nous__memory_search") + "\n", encoding="utf-8")

    path, size = mod.session_baseline(tmp_path, "herta")
    assert path == session and size == session.stat().st_size

    # 新しいターンが道具を呼ばなかった（追記なし）
    count, calls = mod.check_session_tools(session, size)
    assert count == 0 and calls == []

    # 旧履歴を数えてしまうと 1 件になり「初回から合格」する — その退行を固定する
    naive, _ = mod.check_session_tools(session, 0)
    assert naive == 1


def test_new_calls_after_baseline_are_counted(tmp_path: Path) -> None:
    mod = _load()
    sessions = tmp_path / "herta" / "sessions"
    sessions.mkdir(parents=True)
    session = sessions / "s1.jsonl"
    session.write_text(_tool_result("mcp__nous__memory_search") + "\n", encoding="utf-8")
    _, size = mod.session_baseline(tmp_path, "herta")

    with session.open("a", encoding="utf-8") as fh:
        fh.write(_tool_result("mcp__nous__memory_create") + "\n")

    count, calls = mod.check_session_tools(session, size)
    assert count == 1
    assert calls == ["mcp__nous__memory_create"]


def test_baseline_offset_pointing_into_partial_line(tmp_path: Path) -> None:
    """offset が行の途中でも、壊れた行は捨てて残りを数える（例外を出さない）。"""
    mod = _load()
    sessions = tmp_path / "herta" / "sessions"
    sessions.mkdir(parents=True)
    session = sessions / "s1.jsonl"
    session.write_text("", encoding="utf-8")
    _, size = mod.session_baseline(tmp_path, "herta")
    session.write_text("not json\n" + _tool_result("mcp__nous__item_add") + "\n", encoding="utf-8")
    count, _calls = mod.check_session_tools(session, size)
    assert count == 1


def test_other_persona_sessions_do_not_set_the_baseline(tmp_path: Path) -> None:
    """他ペルソナの新しいセッションをベースラインに取ると、対象の追記が
    「新規ファイル」に見えて過去の成功で合格する。走査はペルソナに絞ること。"""
    mod = _load()
    herta = tmp_path / "herta" / "sessions"
    herta.mkdir(parents=True)
    # 対象ペルソナ: 古いセッション + 過去の nous 呼び出し
    old = herta / "old.jsonl"
    old.write_text(_tool_result("mcp__nous__memory_search") + "\n", encoding="utf-8")
    os.utime(old, (1_600_000_000, 1_600_000_000))
    # 他ペルソナ: 遥かに新しいセッション
    ruan = tmp_path / "ruan_mei" / "sessions"
    ruan.mkdir(parents=True)
    (ruan / "new.jsonl").write_text(_tool_result("mcp__nous__memory_create") + "\n", encoding="utf-8")

    path, size = mod.session_baseline(tmp_path, "herta")
    assert path == old, "他ペルソナのファイルをベースラインに取ってはいけない"
    # 対象に追記が無ければ 0 件 = 過去の成功で合格しない
    count, _calls = mod.check_session_tools(old, size)
    assert count == 0


def test_non_object_json_lines_are_ignored(tmp_path: Path) -> None:
    """数値・文字列・配列も妥当な JSON。型を確かめずに .get を呼ぶと落ちる。"""
    mod = _load()
    sessions = tmp_path / "herta" / "sessions"
    sessions.mkdir(parents=True)
    session = sessions / "s1.jsonl"
    session.write_text('123\n"str"\n[1,2]\n' + _tool_result("mcp__nous__item_add") + "\n", encoding="utf-8")
    count, calls = mod.check_session_tools(session, 0)
    assert count == 1 and calls == ["mcp__nous__item_add"]


def test_missing_extensions_dir_fails(tmp_path: Path) -> None:
    mod = _load()
    with pytest.raises(SystemExit) as excinfo:
        mod.check_extensions(tmp_path)
    assert excinfo.value.code == 1


def test_non_extension_files_are_not_counted(tmp_path: Path) -> None:
    mod = _load()
    ext = tmp_path / "extensions"
    ext.mkdir()
    (ext / "nous-events.ts").write_text("// ok")
    (ext / "_selfcheck.mjs").write_text("// dev")
    (ext / "README.md").write_text("// doc")
    assert mod.check_extensions(tmp_path) == ["nous-events.ts"]
