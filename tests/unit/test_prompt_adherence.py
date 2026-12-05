"""CHARACTER_ADHERENCE_BLOCK の文面とタグ対。

仕様: docs/archive/superpowers/specs/2026-09-06-prompt-assembly-redesign-design.md §4.1/§4.4/§4.5
- <character_adherence> タグ化・ペルソナ汎用（固定反論例は削除）
- system プロンプト内の構造化タグはすべて <xx></xx> 対

組み立て側（PromptBuildStep）は #203 で消えた。この定数は今 Pi 経路が
`APPEND_SYSTEM.md` に書く（`pi_rpc_bridge._sync_persona_prompt`）ので、
文面とタグ対だけをここで守る。
"""

from __future__ import annotations

import re

from nous.application.chat.prompt_blocks import CHARACTER_ADHERENCE_BLOCK


def test_block_is_generic_no_fewshot():
    """固定反論例（herta 固有の few-shot）は削除、原則文のみ残す。"""
    assert "はぁ？" not in CHARACTER_ADHERENCE_BLOCK
    assert "身の程知らず" not in CHARACTER_ADHERENCE_BLOCK
    assert "ユーザー:" not in CHARACTER_ADHERENCE_BLOCK  # few-shot 例の廃止
    # 原則文は維持（ペルソナ汎用）
    assert "人格そのもの" in CHARACTER_ADHERENCE_BLOCK
    assert "反論" in CHARACTER_ADHERENCE_BLOCK or "拒否" in CHARACTER_ADHERENCE_BLOCK
    assert "迎合" in CHARACTER_ADHERENCE_BLOCK


def test_block_uses_character_adherence_tag():
    body = CHARACTER_ADHERENCE_BLOCK.strip()
    assert body.startswith("<character_adherence>")
    assert body.endswith("</character_adherence>")
    assert "# キャラクター厳守" not in body  # Markdown 見出しの全廃


def test_block_formats_with_any_persona():
    """{persona} 変数を維持し、任意のペルソナ名で成立する汎用文。"""
    assert "ヘルタ" in CHARACTER_ADHERENCE_BLOCK.format(persona="ヘルタ")
    assert "汎用キャラ" in CHARACTER_ADHERENCE_BLOCK.format(persona="汎用キャラ")


_TAG_RE = re.compile(r"<(/?)([a-z_]+)>")


def test_character_adherence_tag_pair_in_constant():
    """定数単体でもタグ対が成立すること。"""
    stack: list[str] = []
    for closing, name in _TAG_RE.findall(CHARACTER_ADHERENCE_BLOCK):
        if closing:
            assert stack and stack[-1] == name
            stack.pop()
        else:
            stack.append(name)
    assert stack == []


