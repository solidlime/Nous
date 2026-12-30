"""瞬間の状態を記憶から締め出し、関係を相手ごとに残す（kanban #215）。

#207 で想起から状態マーカーを外したが、それは症状を消しただけだった:

- 本番 herta 2,329 件のうち ``mental_state:`` 212 + ``physical_state:`` 165 = 377 件
  （16%）が記憶表に同居していた
- 「私のことどう思ってるの」の候補 17 件中 16 件がマーカー。除外すると 0 件 =
  関係の記憶が想起で実在していないことが露見した
- ``relationships`` 表は読む道（``injection.relationship_lines``）だけがあり、
  書く側が一人も居なかったので常に空だった

固定したい性質:

1. 状態マーカーは**記憶として保存されない**（RLM が fact として返しても落とす）
2. 状態マーカーの判定は保存側と想起側で**同じ関数**を使う（片方だけ直すと再発する）
3. ``relationship_status`` を書いたターンは ``relationships`` にも相手ごとに残る
4. 相手が特定できなければ書かない（違う相手の行を作らない）
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from nous.domain.memory.entities import is_state_marker
from nous.domain.persona.entities import PersonaState
from nous.domain.shared.result import Success
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.relationship_repo import RelationshipRepository

PERSONA = "herta"


# --- 判定の共有 -----------------------------------------------------------


@pytest.mark.parametrize(
    "content",
    ["mental_state: 眠い", "  physical_state: 疲労 90%", "physical_state: 空腹"],
)
def test_state_marker_prefixes_are_recognised(content: str):
    assert is_state_marker(content) is True


@pytest.mark.parametrize(
    "content",
    ["普通の記憶", "mental_state を更新した", "彼女は mental_state: 眠いと言った", ""],
)
def test_non_markers_are_kept(content: str):
    """前置きでない言及は記憶として残す（部分一致で落とすと実記憶まで消える）。"""
    assert is_state_marker(content) is False


def test_both_sides_use_the_same_function():
    """保存側と想起側が同じ判定を共有していること（片方だけ直す再発を防ぐ）。"""
    from nous.application.chat.pipeline import memory_retriever
    from nous.application.memory.extraction import extractor as memory_extractor

    assert memory_extractor.is_state_marker is is_state_marker
    assert memory_retriever._is_state_marker is is_state_marker


# --- 保存側の関所 ---------------------------------------------------------


@pytest.mark.asyncio
async def test_extracted_state_marker_is_not_saved():
    """抽出 LLM が ``mental_state: 眠い`` を fact として返しても記憶にしない。"""
    from nous.application.memory.extraction.extractor import _save_extracted_facts

    ctx = MagicMock()
    ctx.search_engine.search = AsyncMock(return_value=Success([]))
    # ``create_memory`` は ``Success(Memory)`` を返す契約（裸の MagicMock だと
    # isinstance(Success) が False になり、全件 _saved=False になってしまう）。
    _memory = MagicMock(key="memory_20261203_state", content="jj 移行を決めた")
    ctx.memory_service.create_memory = AsyncMock(return_value=Success(_memory))
    ctx.vector_store = None

    facts = [
        {"content": "mental_state: 眠い", "importance": 0.5},
        {"content": "physical_state: 疲労 90%", "importance": 0.5},
        {"content": "jj 移行を決めた", "importance": 0.7},
    ]
    await _save_extracted_facts(ctx, PERSONA, facts)

    saved = [c.kwargs["content"] for c in ctx.memory_service.create_memory.await_args_list]
    assert saved == ["jj 移行を決めた"]
    assert [f["_saved"] for f in facts] == [False, False, True]


# --- 関係を相手ごとに残す -------------------------------------------------


@pytest.fixture
def repo(tmp_path):
    conn = SQLiteConnection(data_dir=str(tmp_path), persona=PERSONA)
    conn.initialize_schema()
    yield RelationshipRepository(conn)
    conn.close()


def _ctx(repo, *, user_name: str | None = "らうらう") -> MagicMock:
    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx.relationship_repo = repo
    ctx.persona_service.get_context.return_value = Success(
        PersonaState(persona=PERSONA, user_info={"name": user_name} if user_name else {})
    )
    ctx.persona_service.update_relationship.return_value = Success(None)
    return ctx


@pytest.mark.asyncio
async def test_relationship_status_is_recorded_per_peer(repo):
    """``relationship_status`` は相手ごとにも残る（読む側が初めて拾えるようになる）。"""
    from nous.application.memory.extraction.extractor import _apply_context_update

    ctx = _ctx(repo)
    await _apply_context_update(ctx, PERSONA, {"relationship_status": "信頼している友人"}, False, False, False, False)

    row = repo.for_peer(PERSONA, "らうらう")
    assert row is not None
    assert row["status"] == "信頼している友人"


@pytest.mark.asyncio
async def test_relationship_status_without_peer_is_skipped(repo):
    """相手が分からないターンで行を作らない（``owner``+空文字の幽霊行を防ぐ）。"""
    from nous.application.memory.extraction.extractor import _apply_context_update

    ctx = _ctx(repo, user_name=None)
    await _apply_context_update(ctx, PERSONA, {"relationship_status": "知り合い"}, False, False, False, False)

    assert repo.recent(PERSONA) == []


@pytest.mark.asyncio
async def test_relationship_write_failure_does_not_break_turn(repo):
    """関係の記録が落ちても turn を落とさない（注入は best-effort と同じ方針）。"""
    from nous.application.memory.extraction.extractor import _apply_context_update

    ctx = _ctx(repo)
    ctx.relationship_repo = MagicMock()
    ctx.relationship_repo.upsert.side_effect = RuntimeError("db locked")

    await _apply_context_update(ctx, PERSONA, {"relationship_status": "友人"}, False, False, False, False)

    ctx.persona_service.update_relationship.assert_called_once()
