"""相手ごとの関係値の注入（12.5.7）— カード #207。

対象: ``nous/infrastructure/sqlite/relationship_repo.py`` と
``nous/application/chat/pipeline/injection.py`` の ``relationship_lines``。

固定したい性質:
- 注入されるのは**現在の相手1件だけ**（他の相手が混ざらない）
- 数字を読み上げない（trust/affinity は短句に落ちる）
- 関係が無い・読めないときはセクションごと出ない（会話を落とさない）
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from nous.application.memory.recall.injection import (
    build_injection_block,
    relationship_lines,
)
from nous.domain.config.chat_config import ChatConfig
from nous.infrastructure.sqlite.connection import SQLiteConnection
from nous.infrastructure.sqlite.relationship_repo import RelationshipRepository

PERSONA = "herta"


@pytest.fixture
def repo(tmp_path):
    conn = SQLiteConnection(data_dir=str(tmp_path), persona=PERSONA)
    conn.initialize_schema()
    yield RelationshipRepository(conn)
    conn.close()


def _ctx(repo) -> MagicMock:
    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx.relationship_repo = repo
    ctx._session_event_repo = None
    ctx.memory_service.get_recent.return_value = MagicMock(items=[])
    return ctx


def _state(peer: str = "らうらう") -> dict:
    return {"user_info": {"name": peer}}


# --- リポジトリ -----------------------------------------------------------


def test_upsert_then_for_peer_roundtrips(repo):
    repo.upsert(PERSONA, "らうらう", trust=80, affinity=72, status="長く付き合っている")
    row = repo.for_peer(PERSONA, "らうらう")
    assert row is not None
    assert (row["trust"], row["affinity"]) == (80, 72)
    assert row["status"] == "長く付き合っている"
    assert row["updated_at"]


def test_upsert_is_partial_update(repo):
    """None の項目は既存値を保つ（部分更新）。全部消して書き直さない。"""
    repo.upsert(PERSONA, "らうらう", trust=80, affinity=72, status="長く付き合っている")
    repo.upsert(PERSONA, "らうらう", trust=90)
    row = repo.for_peer(PERSONA, "らうらう")
    assert row is not None
    assert row["trust"] == 90
    assert row["affinity"] == 72  # 触っていない
    assert row["status"] == "長く付き合っている"  # 触っていない


def test_out_of_range_is_clamped_not_raised(repo):
    """CHECK 制約で INSERT を落とす前に 0..100 へ丸める（抽出の粗い値で落とさない）。"""
    repo.upsert(PERSONA, "らうらう", trust=140, affinity=-3)
    row = repo.for_peer(PERSONA, "らうらう")
    assert row is not None
    assert (row["trust"], row["affinity"]) == (100, 0)


def test_direction_is_one_way(repo):
    """A→B と B→A は別の行（向きは片方向）。"""
    repo.upsert(PERSONA, "らうらう", trust=80)
    repo.upsert("らうらう", PERSONA, trust=20)
    assert repo.for_peer(PERSONA, "らうらう")["trust"] == 80
    assert repo.for_peer("らうらう", PERSONA)["trust"] == 20


# --- 注入 -----------------------------------------------------------------


def test_injects_only_the_current_peer(repo):
    repo.upsert(PERSONA, "らうらう", trust=80, affinity=72, status="長く付き合っている")
    repo.upsert(PERSONA, "doll03", trust=5, affinity=5, status="隣の作業者")
    text = relationship_lines(_state("らうらう"), _ctx(repo))
    assert "らうらう" in text
    assert "長く付き合っている" in text
    assert "doll03" not in text
    assert "隣の作業者" not in text


def test_no_section_when_peer_unknown(repo):
    """関係が無ければ空文字（セクションごと出ない）。"""
    assert relationship_lines(_state("知らない人"), _ctx(repo)) == ""


def test_no_section_when_state_has_no_user_info(repo):
    assert relationship_lines({}, _ctx(repo)) == ""


def test_numbers_are_spoken_not_printed(repo):
    """trust/affinity の数字をそのまま読ませない。"""
    repo.upsert(PERSONA, "らうらう", trust=80, affinity=72)
    text = relationship_lines(_state(), _ctx(repo))
    assert "80" not in text
    assert "72" not in text
    assert "深く信頼している" in text
    assert "気が合う" in text


def test_two_lines_at_most(repo):
    """status を長く書いても、出るのは「相手: 短句」＋ status の2行まで。"""
    repo.upsert(PERSONA, "らうらう", trust=80, status="長く付き合っている。毎晩話す。")
    text = relationship_lines(_state(), _ctx(repo))
    assert len(text.splitlines()) == 2


def test_repo_failure_does_not_break_the_turn():
    """関係が読めないだけで会話を落とさない。"""
    ctx = MagicMock()
    ctx.persona = PERSONA
    ctx.relationship_repo.for_peer.side_effect = RuntimeError("db gone")
    assert relationship_lines(_state(), ctx) == ""


def test_block_contains_relationships_section_only_with_a_row(repo):
    """関係行は <current_state> に統合され、独立 <relationships> タグは出ない。"""
    ctx = _ctx(repo)
    config = ChatConfig(persona=PERSONA, system_prompt="{persona}", enabled_skills=[])

    def _block():
        return build_injection_block(
            ctx,
            time_context="2026-12-02 18:00 / 水曜日 夕方",
            state_raw=_state(),
            context_section=("場所: 食堂", ""),
            memories="",
            config=config,
        )

    assert "<relationships>" not in _block()
    assert "深く信頼している" not in _block()

    repo.upsert(PERSONA, "らうらう", trust=80, affinity=72)
    block = _block()
    assert "<relationships>" not in block
    state_sec = block.split("<current_state>\n", 1)[1].split("\n</current_state>", 1)[0]
    assert "関係: らうらう: 深く信頼している、気が合う" in state_sec
