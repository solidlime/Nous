"""wiki 本文の見出し解析・アンカー・セクション抽出のテスト。"""

from __future__ import annotations

from nous.application.wiki.agent import build_outline, extract_section

BODY = """---\ntitle: ignored\n---\n# 見出し 一\n前文\n\n## 詳細 A\n本文 A\n\n### さらに深く\n深い本文\n\n## 詳細 B\n本文 B\n\n# 見出し 一\n重複\n\n```python\n# not a heading\n```\n"""


def test_outline_strips_frontmatter_keeps_unicode_and_unique_anchors():
    outline = build_outline(BODY)
    assert [(h["level"], h["text"], h["anchor"]) for h in outline] == [
        (1, "見出し 一", "見出し-一"),
        (2, "詳細 A", "詳細-a"),
        (3, "さらに深く", "さらに深く"),
        (2, "詳細 B", "詳細-b"),
        (1, "見出し 一", "見出し-一-1"),
    ]
    top = outline[0]
    assert "## 詳細 A" in extract_section(BODY, top["anchor"])["body"]
    assert "### さらに深く" in extract_section(BODY, top["anchor"])["body"]
    assert top["chars"] > 10
    assert outline[2]["chars"] == len("### さらに深く\n深い本文")


def test_extract_section_by_anchor_and_heading_text():
    by_anchor = extract_section(BODY, "詳細-a")
    assert by_anchor is not None
    assert by_anchor["text"] == "詳細 A"
    assert by_anchor["body"].startswith("## 詳細 A")
    assert "### さらに深く" in by_anchor["body"]
    assert "詳細 B" not in by_anchor["body"]

    by_text = extract_section(BODY, "詳細 B")
    assert by_text is not None
    assert by_text["anchor"] == "詳細-b"
    assert by_text["body"] == "## 詳細 B\n本文 B"

    assert extract_section(BODY, "存在しない") is None


def test_duplicate_heading_text_extracts_first_and_second_by_anchor():
    first = extract_section(BODY, "見出し-一")
    second = extract_section(BODY, "見出し-一-1")
    assert first is not None and first["anchor"] == "見出し-一"
    assert second is not None and second["anchor"] == "見出し-一-1"
