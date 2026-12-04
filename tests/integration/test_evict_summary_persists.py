"""evict 要約が**実際に DB に落ちる**ことを見る（LLM 呼び出しだけを差し替える）。

#203 で「旧パイプラインを消すと静かに失われる後処理」を数えたら evict 時の要約が
欠けていた。これまで固定していたのは
  - コールバックが張られること（ソース文字列 → 実行ベースに置換済み）
  - あふれたターンが要約に渡ること（TreeSessionWindow を実駆動）
  - 要約タスクが await されること
だが、**要約が記憶として保存される**ところまでは一度も通していなかった。
最後の区間だけが mock のままで、そこが本番で落ちても気づけない。

このテストは LLM の呼び出し（`collect_text`）だけを差し替え、次の実物を通す:
  実 TreeSessionWindow の evict → 実 summarize_and_store → 実 SQLite の memories 表
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from nous.application.chat.service import _pi_post_turn
from nous.application.chat.summarizer import summarize_and_store
from nous.application.chat.tree_session import TreeSessionWindow
from nous.domain.memory.service import MemoryService
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.memory_repo import SQLiteMemoryRepository

SUMMARY_TEXT = "私は来訪者と道具の話をした。彼は待つのが得意でないと言った。"


def _config(*, summarize: bool = True) -> MagicMock:
    config = MagicMock()
    config.session_summarize = summarize
    config.mental_model_enabled = False
    config.extract_model = "test-model"
    config.language = "ja"
    config.get_effective_api_key.return_value = "test-key"
    config.get_effective_model.return_value = "test-model"
    config.get_effective_base_url.return_value = "http://localhost:1"
    return config


@pytest.fixture
def ctx(tmp_path):
    """実 SQLite に書く AppContext 相当（memory_service だけ本物）。"""
    conn = SQLiteConnection(str(tmp_path), "e2e_evict")
    conn.initialize_schema()
    service = MemoryService(SQLiteMemoryRepository(conn))
    context = MagicMock()
    context.persona = "e2e_evict"
    context.memory_service = service
    context.connection = conn
    return context


@pytest.mark.asyncio
async def test_evicted_turns_end_up_as_a_memory_row(ctx) -> None:
    """あふれたターンが、記憶として DB に1行落ちる。"""
    session = TreeSessionWindow(max_messages=2)
    tasks: list = []
    session.evict_callback = lambda evicted: tasks.append(evicted)

    # 3往復 = 6メッセージ。max 2 なので 4 件あふれる。
    for i in range(3):
        session.add("user", f"質問{i}: 今日は何をする？", datetime.now())
        session.add("assistant", f"応答{i}: 模擬宇宙の観測を続ける。", datetime.now())

    assert tasks, "evict が発火していない"
    evicted = [turn for batch in tasks for turn in batch]
    assert len(evicted) >= 1

    # LLM だけ差し替える。prompt に会話が入っていることも同時に見る。
    seen_prompt: list[str] = []

    async def _fake_collect(provider, messages, system, tools, temperature, max_tokens):
        seen_prompt.append(messages[0].content)
        return SUMMARY_TEXT

    with patch("nous.application.chat.summarizer.collect_text", new=_fake_collect):
        await summarize_and_store(ctx, _config(), evicted)

    rows = (
        ctx.connection.get_memory_db()
        .execute(
            "SELECT key, content FROM memories WHERE content LIKE ?",
            (f"%{SUMMARY_TEXT[:20]}%",),
        )
        .fetchall()
    )
    assert rows, f"要約が記憶として保存されていない。DB の中身: {SUMMARY_TEXT!r}"

    # 保存された記憶に session_summary タグが付いている（後から探せる必要がある）
    tags = ctx.connection.get_memory_db().execute("SELECT tags FROM memories WHERE key = ?", (rows[0][0],)).fetchone()
    assert "session_summary" in str(tags[0]), f"session_summary タグが無い: {tags}"

    # あふれた**古い**ターンが prompt に入り、残っている新しいターンは入っていない
    assert "質問0" in seen_prompt[0], f"古いターンが要約に入っていない: {seen_prompt[0][:300]}"
    assert "質問2" not in seen_prompt[0], f"まだ残っているターンを要約している: {seen_prompt[0][:300]}"


@pytest.mark.asyncio
async def test_summarize_disabled_writes_nothing(ctx) -> None:
    """session_summarize=False なら1行も書かない（切ったのに書かれると気づけない）。"""
    turns = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}]

    async def _boom(*a, **k):  # pragma: no cover - 呼ばれたら失敗
        raise AssertionError("summarize_and_store が LLM を呼んだ（無効のはず）")

    with patch("nous.application.chat.summarizer.collect_text", new=_boom):
        result = await summarize_and_store(ctx, _config(summarize=False), turns)

    assert result is None
    count = ctx.connection.get_memory_db().execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    assert count == 0


@pytest.mark.asyncio
async def test_llm_failure_does_not_break_the_turn(ctx) -> None:
    """LLM が落ちても例外を外に出さず、記憶も書かない（ターンは完遂する）。"""

    async def _boom(*a, **k):
        raise RuntimeError("provider down")

    with patch("nous.application.chat.summarizer.collect_text", new=_boom):
        tasks = []
        session = TreeSessionWindow(max_messages=1)
        session.evict_callback = lambda ev: tasks.append(ev)
        for i in range(3):
            session.add("user", f"m{i}", datetime.now())
        assert tasks

        # 実際の _pi_post_turn を通す（要約失敗でターンが落ちないこと）
        await _pi_post_turn(ctx, _config(), [_summarize_task(ctx, ev) for ev in tasks], "応答")

    count = ctx.connection.get_memory_db().execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    assert count == 0


def _summarize_task(ctx, evicted):
    """evict_callback が作るのと同じ形のタスク。"""
    import asyncio

    from nous.application.chat.service import _do_summarize

    return asyncio.create_task(_do_summarize(ctx, _config(), evicted))
