"""日記の自律判断（write / skip / defer）の固定（計画書 2026-12-02-s7-3 §2）。

日記本文を作る前に 1 回だけ本人に聞く。skip は書かない・defer は書かない（後で）、
write は現行どおり。判断が壊れている時は write に倒す（書けない日が戻らないより、
要らない 1 枚が増える方がまし）。journal_decision_enabled=False は完全な旧挙動。
"""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from nous.application.workers.wiki_worker import WikiWorker
from nous.domain.memory.entities import Memory
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository
from nous.infrastructure.wiki.store import WikiStore

JST = ZoneInfo("Asia/Tokyo")
PERSONA = "test_jd"
NOW = datetime(2026, 11, 9, 23, 0, tzinfo=JST)
SLUG = "journal-2026-11-09"
BODY = "## やったこと\n\n- 日記を書いた"


def _mem(key: str, ts: datetime) -> Memory:
    return Memory(
        key=key,
        content=f"{key} の記憶内容。日記の材料になる本文。",
        created_at=ts,
        updated_at=ts,
        importance=0.6,
        kind="semantic",
        source_type="user_stated",
        lifecycle_status="active",
        tags=[],
    )


def _settings(tmp_path) -> MagicMock:
    from nous.config.settings import WikiConfig

    s = MagicMock()
    s.wiki = WikiConfig(enabled=True)
    s.data_root = str(tmp_path)
    return s


def _setup(tmp_path, *, decision_enabled: bool = True, decision: object = None):
    """DB + worker を用意する。decision は判断プロンプトへの返答（例外も可）。"""
    conn = SQLiteConnection(data_dir=str(tmp_path), persona=PERSONA)
    conn.initialize_schema()
    repo = SQLiteMemoryRepository(conn)
    repo.save(_mem("a", datetime(2026, 11, 9, 10, 0, tzinfo=JST)))
    ctx = SimpleNamespace(memory_repo=repo, connection=conn)
    worker = WikiWorker(_settings(tmp_path))
    # 判断の検証だけを見る。暮らし生成は LLM をもう 1 回叩くので切る。
    worker._cfg = worker._cfg.model_copy(
        update={
            "journal_enabled": True,
            "journal_apply_state": False,
            "life_enabled": False,
            "journal_decision_enabled": decision_enabled,
        }
    )
    worker.vector_enabled = False
    scheduled: list[tuple] = []
    worker._schedule_tomorrow = lambda *a, **k: scheduled.append(a)  # type: ignore[method-assign]
    prompts: list[str] = []

    def ask(prompt: str, boost: int = 0) -> str:
        prompts.append(prompt)
        if '"decision"' not in prompt:
            return BODY
        if isinstance(decision, Exception):
            raise decision
        return str(decision or "")

    worker._ask_text = ask  # type: ignore[method-assign]
    return conn, worker, ctx, scheduled, prompts


def _events(conn) -> list[tuple[str, str, dict]]:
    rows = conn.get_memory_db().execute("SELECT event_type, summary, detail FROM session_events ORDER BY id").fetchall()
    return [(r["event_type"], r["summary"], json.loads(r["detail"]) if r["detail"] else {}) for r in rows]


def _run(conn, worker, ctx, tmp_path) -> WikiStore:
    worker._compile_journal(ctx, PERSONA, WikiStore(tmp_path, PERSONA), NOW)
    return WikiStore(tmp_path, PERSONA)


def _decision(value: str, reason: str) -> str:
    return json.dumps({"decision": value, "reason": reason}, ensure_ascii=False)


def test_decision_flag_defaults_to_enabled() -> None:
    """既定は判断する（False が明示された時だけ旧挙動）。"""
    from nous.config.settings import WikiConfig

    assert WikiConfig().journal_decision_enabled is True


def test_write_writes_journal_and_schedules_tomorrow(tmp_path) -> None:
    conn, worker, ctx, scheduled, prompts = _setup(tmp_path, decision=_decision("write", "材料がある"))
    try:
        store = _run(conn, worker, ctx, tmp_path)
        assert store.read_page(SLUG).is_ok
        assert len(scheduled) == 1  # write のときだけ翌日ぶんを積む
        assert '"decision"' in prompts[0]  # 本文より先に判断を聞いている
        assert [e[0] for e in _events(conn) if e[0].startswith("journal.")] == []
    finally:
        conn.close()


def test_skip_writes_no_body_and_records_reason(tmp_path) -> None:
    conn, worker, ctx, scheduled, prompts = _setup(tmp_path, decision=_decision("skip", "材料が乏しい"))
    try:
        store = _run(conn, worker, ctx, tmp_path)
        assert store.read_page(SLUG).is_ok is False
        assert scheduled == []
        assert len(prompts) == 1  # 本文の LLM を回していない
        events = [e for e in _events(conn) if e[0].startswith("journal.")]
        assert [e[0] for e in events] == ["journal.skipped"]
        assert events[0][2]["reason"] == "材料が乏しい"
        assert events[0][2]["day"] == "2026-11-09"
    finally:
        conn.close()


def test_defer_writes_no_body_and_records_retry(tmp_path) -> None:
    conn, worker, ctx, scheduled, prompts = _setup(tmp_path, decision=_decision("defer", "材料が揃っていない"))
    try:
        store = _run(conn, worker, ctx, tmp_path)
        assert store.read_page(SLUG).is_ok is False
        assert scheduled == []
        assert len(prompts) == 1
        events = [e for e in _events(conn) if e[0].startswith("journal.")]
        assert [e[0] for e in events] == ["journal.deferred"]
        assert events[0][2]["reason"] == "材料が揃っていない"
        assert events[0][2]["day"] == "2026-11-09"
    finally:
        conn.close()


def test_broken_llm_falls_back_to_write(tmp_path) -> None:
    """判断の LLM が落ちても日記は書く（cycle も落とさない）。"""
    conn, worker, ctx, scheduled, _prompts = _setup(tmp_path, decision=RuntimeError("boom"))
    try:
        store = _run(conn, worker, ctx, tmp_path)
        assert store.read_page(SLUG).is_ok
        assert len(scheduled) == 1
        assert [e for e in _events(conn) if e[1].startswith("error:")] == []
    finally:
        conn.close()


def test_unreadable_decision_falls_back_to_write(tmp_path) -> None:
    """本文が返った・未知の値は判断不能として write に倒す。"""
    for decision in ("ごちゃごちゃ", _decision("maybe", "?"), ""):
        conn, worker, ctx, _scheduled, _prompts = _setup(tmp_path, decision=decision)
        try:
            store = _run(conn, worker, ctx, tmp_path)
            assert store.read_page(SLUG).is_ok, decision
        finally:
            conn.close()


def test_disabled_never_asks_the_decision(tmp_path) -> None:
    """False なら判断を呼ばない（= 旧挙動）。"""
    conn, worker, ctx, scheduled, prompts = _setup(
        tmp_path, decision_enabled=False, decision=_decision("skip", "書かない")
    )
    try:
        store = _run(conn, worker, ctx, tmp_path)
        assert store.read_page(SLUG).is_ok
        assert len(scheduled) == 1
        assert len(prompts) == 1 and '"decision"' not in prompts[0]
        assert [e[0] for e in _events(conn) if e[0].startswith("journal.")] == []
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 12.5.5 副作用の分離: 保存が失敗しても状態反映と翌日予定は落ちない
# ---------------------------------------------------------------------------


def test_write_failure_still_schedules_tomorrow(tmp_path) -> None:
    """write_page が落ちても翌日予定は積まれる（本文はできているのだから）。

    計画書 12.5.5「副作用の分離」の実装。旧実装は `_apply_journal_state` と
    `_schedule_tomorrow` を `write_page` の**後**に置いていたので、予算超過や
    disk 失敗で日記の保存が落ちると、本文が正しくできていても副作用が両方
    消えていた。2026-12-05 に実測（`max_page_bytes=40` で再現）。
    """
    conn, worker, ctx, scheduled, _prompts = _setup(tmp_path, decision=_decision("write", "材料がある"))
    worker._cfg = worker._cfg.model_copy(update={"max_page_bytes": 40})
    try:
        store = _run(conn, worker, ctx, tmp_path)
        assert store.read_page(SLUG).is_ok is False, "本文は保存されない（予算超過）"
        assert len(scheduled) == 1, "それでも翌日予定は積まれる"
    finally:
        conn.close()


def test_state_apply_runs_before_the_page_is_saved(tmp_path) -> None:
    """状態反映も保存の成否より前に走る（順序の固定）。"""
    conn, worker, ctx, _scheduled, _prompts = _setup(tmp_path, decision=_decision("write", "材料がある"))
    order: list[str] = []
    worker._apply_journal_state = lambda *a, **k: order.append("state")  # type: ignore[method-assign]
    original_write = WikiStore.write_page

    def _write(*a, **k):
        order.append("write")
        return original_write(*a, **k)

    WikiStore.write_page = _write  # type: ignore[method-assign]
    try:
        _run(conn, worker, ctx, tmp_path)
        assert order == ["state", "write"]
    finally:
        WikiStore.write_page = original_write  # type: ignore[method-assign]
        conn.close()
