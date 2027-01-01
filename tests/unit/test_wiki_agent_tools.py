"""wiki_outline / wiki_read(section) / wiki_search の MCP ツールテスト。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from nous.api.mcp._tools_wiki import (
    _tool_wiki_outline,
    _tool_wiki_read,
    _tool_wiki_search,
)
from nous.infrastructure.wiki.store import WikiStore


def _ctx(tmp_path) -> Any:
    return SimpleNamespace(settings=SimpleNamespace(data_root=str(tmp_path)), vector_store=None)


def _payload(raw: str) -> dict:
    return json.loads(raw)


def _seed(tmp_path) -> WikiStore:
    store = WikiStore(tmp_path, "herta")
    store.write_page(
        "project-nous-memory",
        "NOUS の記憶",
        "# 概要\n記憶の設計。\n\n## SQLite の索引\nベクトルは派生索引。[[topic-vector]]\n",
        project="nous",
    )
    store.write_page(
        "topic-vector",
        "ベクトル",
        "## 参照\n[[project-nous-memory]] を見よ。",
    )
    return store


async def test_wiki_outline_returns_structure(tmp_path):
    _seed(tmp_path)
    result = _payload(await _tool_wiki_outline(_ctx(tmp_path), "herta", "project-nous-memory"))
    assert result["ok"] is True
    data = result["data"]
    assert data["slug"] == "project-nous-memory"
    assert data["title"] == "NOUS の記憶"
    assert data["total_chars"] > 0
    assert [h["anchor"] for h in data["headings"]] == ["概要", "sqlite-の索引"]
    assert data["headings"][0]["level"] == 1


async def test_wiki_outline_missing_is_not_found(tmp_path):
    result = _payload(await _tool_wiki_outline(_ctx(tmp_path), "herta", "no-such-page"))
    assert result["ok"] is False
    assert result["error"]["code"] == "NOT_FOUND"


async def test_wiki_read_keeps_shape_and_adds_backlinks(tmp_path):
    _seed(tmp_path)
    result = _payload(await _tool_wiki_read(_ctx(tmp_path), "herta", "project-nous-memory"))
    assert result["ok"] is True
    assert result["data"].startswith("# 概要")
    assert result["title"] == "NOUS の記憶"
    assert result["backlinks"] == ["topic-vector"]
    assert result["links"] == ["topic-vector"]


async def test_wiki_read_section_returns_body_and_meta(tmp_path):
    _seed(tmp_path)
    result = _payload(await _tool_wiki_read(_ctx(tmp_path), "herta", "project-nous-memory", section="sqlite-の索引"))
    assert result["ok"] is True
    assert result["data"].startswith("## SQLite の索引")
    assert "参照" not in result["data"]
    assert result["section"] == {"level": 2, "text": "SQLite の索引", "anchor": "sqlite-の索引"}
    assert result["links"] == ["topic-vector"]
    assert result["backlinks"] == ["topic-vector"]

    by_text = _payload(await _tool_wiki_read(_ctx(tmp_path), "herta", "project-nous-memory", section="概要"))
    assert by_text["section"]["anchor"] == "概要"


async def test_wiki_read_missing_section_lists_available_anchors(tmp_path):
    _seed(tmp_path)
    result = _payload(await _tool_wiki_read(_ctx(tmp_path), "herta", "project-nous-memory", section="nope"))
    assert result["ok"] is False
    assert result["error"]["code"] == "NOT_FOUND"
    assert result["available"] == ["概要", "sqlite-の索引"]


async def test_wiki_search_returns_heading_hits(tmp_path):
    _seed(tmp_path)
    result = _payload(await _tool_wiki_search(_ctx(tmp_path), "herta", "SQLite の索引"))
    assert result["ok"] is True
    hits = result["data"]
    assert hits
    assert hits[0]["slug"] == "project-nous-memory"
    assert hits[0]["matched_in"] == "heading"
    assert hits[0]["heading"] == "SQLite の索引"
    assert set(hits[0]) >= {"slug", "title", "project", "excerpt", "score"}
