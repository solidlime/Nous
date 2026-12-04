"""静的プロンプトが両経路に届くかを数える（#228）。

旧 ``PromptBuildStep``（``pipeline/prompt.py``）は system プロンプトに静的ブロックを
積んでいた。Pi 経路は ``PromptBuildStep`` を通らないので、そこに置いたままでは
**本番で一度も適用されない**（実測 2026-12-04）。この検査は「消したときに本番の
振る舞いが変わらない」を、ブロックの在処と到達経路で確かめる。

数える対象:

- ``prompt_blocks`` に居るブロックが ``APPEND_SYSTEM.md`` の生成に載っているか
- ``them`` ブロックが ``/api/search`` の注入に載っているか
- ``prompt.py`` が両者から独立しているか（消しても壊れない向きの依存か）

数えない対象（捨てた判断。``docs/chat-flow.md`` の表）:

- ``TOOL_USAGE_GUIDELINES`` / ``_SHORT`` — Pi は道具を direct 公開する
- スキル一覧・発動中スキル本文 — Pi ネイティブのスキル機構が担う
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / "nous" / "application" / "chat" / "pi_rpc_bridge.py"
BLOCKS = ROOT / "nous" / "application" / "chat" / "prompt_blocks.py"
SEARCH = ROOT / "nous" / "api" / "http" / "routers" / "memory" / "search.py"
INJECTION = ROOT / "nous" / "application" / "chat" / "pipeline" / "injection.py"

# 移植した（= 本番の Pi 経路で効く必要がある）ブロック
MIGRATED = ("PRECEDENCE_BLOCK", "CHARACTER_ADHERENCE_BLOCK")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_migrated_blocks_live_outside_prompt_py() -> None:
    """ブロックの正本が prompt.py に残っていない（消せる向きの依存）。"""
    src = _read(BLOCKS)
    for name in MIGRATED:
        assert re.search(rf"^{name} = ", src, re.MULTILINE), f"{name} が prompt_blocks.py に無い"


def test_bridge_feeds_blocks_into_append_system_md() -> None:
    """Pi が実際に読むファイル（APPEND_SYSTEM.md）の生成に 2 ブロックが入る。"""
    src = _read(BRIDGE)
    assert "from nous.application.chat.prompt_blocks import" in src
    for name in MIGRATED:
        assert name in src, f"{name} が bridge で使われていない"


def test_them_block_reaches_the_pi_injection() -> None:
    """them は prompt.py ではなく injection.py に居り、/api/search が渡している。"""
    assert re.search(r"^def them_block\(", _read(INJECTION), re.MULTILINE)
    assert "them=them_block(" in _read(SEARCH)


def test_prompt_py_does_not_own_anything_the_pi_path_needs() -> None:
    """prompt.py は prompt_blocks / injection からの再輸出だけ（消しても Pi は動く）。"""
    src = _read(ROOT / "nous" / "application" / "chat" / "pipeline" / "prompt.py")
    for name in MIGRATED:
        assert not re.search(rf"^{name} = ", src, re.MULTILINE), f"{name} を prompt.py が再定義している"
    # 逆向きの依存（prompt_blocks → prompt）を作っていない
    assert "pipeline.prompt" not in _read(BLOCKS)


def test_dropped_blocks_are_not_reached_from_the_pi_path() -> None:
    """捨てた判断: ツールガイドラインは Pi 経路に載らない（載せるなら移植と記録が必要）。"""
    for path in (BRIDGE, INJECTION, SEARCH, BLOCKS):
        assert "TOOL_USAGE_GUIDELINES" not in _read(path), f"{path.name} が捨てた判断に反している"
    # まだ prompt.py には残っている（#203 で消える）
    assert "TOOL_USAGE_GUIDELINES" in _read(ROOT / "nous" / "application" / "chat" / "pipeline" / "prompt.py")
