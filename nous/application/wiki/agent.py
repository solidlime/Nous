"""Agent-facing markdown helpers for wiki pages: outline, stable anchors, section extraction."""

from __future__ import annotations

import re
from typing import Any

_FRONTMATTER_RE = re.compile(r"\A---\n.*?\n---\n?", re.DOTALL)
_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MARKUP_RE = re.compile(r"[`*_~]")


def _strip_frontmatter(body: str) -> str:
    return _FRONTMATTER_RE.sub("", body, count=1)


def _anchor_base(text: str) -> str:
    t = _LINK_RE.sub(r"\1", text)
    t = _MARKUP_RE.sub("", t).strip().lower()
    t = re.sub(r"[^\w\s-]", "", t)
    t = re.sub(r"[\s_-]+", "-", t).strip("-")
    return t or "section"


def _scan(body: str) -> list[dict[str, Any]]:
    lines = _strip_frontmatter(body).split("\n")
    fence: str | None = None
    raw: list[tuple[int, int, str]] = []
    for idx, line in enumerate(lines):
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)[0]
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
            continue
        if fence:
            continue
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            raw.append((idx, len(heading_match.group(1)), heading_match.group(2).strip()))
    used: dict[str, int] = {}
    headings: list[dict[str, Any]] = []
    for pos, (line_no, level, text) in enumerate(raw):
        base = _anchor_base(text)
        count = used.get(base, 0)
        used[base] = count + 1
        anchor = base if count == 0 else f"{base}-{count}"
        end_line = len(lines)
        for next_line, next_level, _ in raw[pos + 1 :]:
            if next_level <= level:
                end_line = next_line
                break
        section = "\n".join(lines[line_no:end_line]).rstrip("\n")
        headings.append(
            {
                "level": level,
                "text": text,
                "anchor": anchor,
                "chars": len(section),
                "body": section,
            }
        )
    return headings


def build_outline(body: str) -> list[dict[str, Any]]:
    """見出しの平坦なアウトライン（level/text/anchor/chars）を文書順で返す。"""
    return [{k: h[k] for k in ("level", "text", "anchor", "chars")} for h in _scan(body)]


def extract_section(body: str, section: str) -> dict[str, Any] | None:
    """anchor か見出しテキストでセクション（見出し行〜次の同レベル以上）を返す。"""
    target = section.strip()
    if not target:
        return None
    target_anchor = target.lstrip("#").strip()
    headings = _scan(body)
    for h in headings:
        if h["anchor"] == target_anchor or h["anchor"] == target_anchor.lower():
            return h
    wanted = target.casefold()
    for h in headings:
        if h["text"].strip().casefold() == wanted:
            return h
    return None
