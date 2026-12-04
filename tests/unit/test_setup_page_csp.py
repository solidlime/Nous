"""0 人のときの入口が新画面であることを固定する。

旧 setup ページ（`nous/api/http/static/setup.js` + `static/vendor/lucide.min.js`）は
S8 で退役した。0 人環境の作成フォームは新画面（static-next）の agents タブが持つ。

ここで守るのは2点だけ:

1. **0 人でも `/` が新画面を返す**。ここが旧 setup へ戻ると、旧 static を消した
   瞬間に「最初の1人を作る口」が消える（新装環境が詰む）。
2. **新画面はインライン script を持たない**。CSP は `script-src 'self'` で
   `'unsafe-inline'` が無いので、インライン script と `onsubmit=` は動かない。
   旧 setup ページがこれで死んだのがカード#193 だった。
"""

from __future__ import annotations

import re
from pathlib import Path

from nous.api.http.routers.persona.persona_dashboard import _render_next_page

_NEXT_JS = Path(__file__).resolve().parents[2] / "nous/api/http/static-next/app.js"
_NEXT_TABS = Path(__file__).resolve().parents[2] / "nous/api/http/static-next/tabs/agents.js"


def test_zero_persona_page_is_the_new_screen() -> None:
    html = _render_next_page(None)

    assert "/static-next/app.js" in html
    # 旧 static の資産を 1 つでも読んでいたら、旧 static の削除でここが死ぬ。
    assert "/static/" not in html.replace("/static-next/", "")
    assert "setup.js" not in html


def test_new_screen_has_no_inline_script() -> None:
    html = _render_next_page("herta")

    inline = [tag for tag in re.findall(r"<script\b[^>]*>", html) if "src=" not in tag]
    assert inline == [], f"インライン script は CSP で拒否される: {inline}"
    assert "onsubmit=" not in html


def test_agents_tab_creates_the_first_persona() -> None:
    """0 人で早期 return すると、作成フォームが出ずに詰む（#203 で実際に踏んだ）。"""
    source = _NEXT_TABS.read_text(encoding="utf-8")

    assert 'post("/api/personas"' in source
    # 0 人分岐の中に personaAdmin（作成フォーム）が居ること。
    zero_branch = source.split("if (!ids.length)", 1)
    assert len(zero_branch) == 2, "0 人の分岐が無い"
    assert "personaAdmin(" in zero_branch[1].split("\n  }", 1)[0]


def test_app_entry_mounts_without_persona() -> None:
    """`/` は persona 無しで開く。null で早期 return していると真っ白になる。"""
    source = _NEXT_JS.read_text(encoding="utf-8")

    assert "host.dataset.persona || null" in source
    assert "if (!host) return;" in source
