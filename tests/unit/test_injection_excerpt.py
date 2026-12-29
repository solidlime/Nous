"""#393: 注入 excerpt の純関数と format_memory_lines の検証。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from nous.application.chat.pipeline.injection import format_memory_lines, memory_excerpt
from nous.domain.config.chat_config import ChatConfig


def _memory(content: str, key: str = "k1"):
    return SimpleNamespace(
        key=key,
        content=content,
        confidence=1.0,
        created_at=datetime.now(UTC) - timedelta(hours=1),
        source_type="user_stated",
        kind="semantic",
    )


def test_excerpt_short_and_disabled_return_none():
    assert memory_excerpt("短い本文", "短い", 280) is None
    assert memory_excerpt("x" * 281, "x", 0) is None
    # exactly max_chars is short (unchanged)
    assert memory_excerpt("x" * 280, "x", 280) is None


def test_excerpt_no_match_head_and_tail_ellipsis():
    content = "あ" * 100 + "い" * 400
    out = memory_excerpt(content, "存在しない語", 50)
    assert out is not None
    assert out.endswith("…")
    assert not out.startswith("…")
    assert len(out) <= 51


def test_excerpt_match_is_centered_with_both_ellipses():
    content = "A" * 300 + "TARGET" + "B" * 300
    out = memory_excerpt(content, "TARGET", 40)
    assert out is not None
    assert out.startswith("…") and out.endswith("…")
    assert "TARGET" in out
    # window ~40 chars, TARGET near center
    inner = out.strip("…")
    assert abs(inner.index("TARGET") - (len(inner) // 2)) <= 6


def test_excerpt_match_near_head_has_no_leading_ellipsis():
    content = "TARGET" + "B" * 500
    out = memory_excerpt(content, "TARGET", 40)
    assert out is not None
    assert not out.startswith("…")
    assert out.endswith("…")
    assert "TARGET" in out


def test_excerpt_first_match_wins():
    content = "x" * 200 + "needle" + "y" * 200 + "needle" + "z" * 200
    out = memory_excerpt(content, "needle", 50)
    assert out is not None
    # 1st needle at 200; window centered there should not reach 2nd at 406
    assert out.count("needle") == 1


def test_format_memory_lines_short_unchanged_and_long_quoted():
    short = _memory("記憶の本文", "short1")
    text, _ = format_memory_lines([SimpleNamespace(memory=short, score=1.0)])
    assert text == "- （確か・最近） 記憶の本文（short1）"

    long_content = "始まり" + "あ" * 400 + "FINDME" + "い" * 400 + "終わり"
    long = _memory(long_content, "long1")
    text, memories = format_memory_lines(
        [SimpleNamespace(memory=long, score=1.0)], query="FINDME", excerpt_chars=60
    )
    assert text.startswith("- > ")
    assert "FINDME" in text
    assert "…" in text
    assert text.endswith("（long1）")
    assert [m.key for m in memories] == ["long1"]


def test_format_memory_lines_disabled_excerpt_keeps_full_content():
    content = "あ" * 500
    mem = _memory(content, "k2")
    text, _ = format_memory_lines([SimpleNamespace(memory=mem, score=1.0)], excerpt_chars=0)
    assert content in text
    assert text.startswith("- ")
    assert not text.startswith("- > ")


def test_chat_config_default_and_clamp():
    c = ChatConfig()
    assert c.injection_excerpt_chars == 280
    assert ChatConfig(injection_excerpt_chars=-5).injection_excerpt_chars == 0
    assert ChatConfig(injection_excerpt_chars=9999).injection_excerpt_chars == 2000
