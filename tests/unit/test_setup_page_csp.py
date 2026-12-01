"""初回セットアップ画面が CSP で死んでいないことを固定する（カード#193）。

CSP は `script-src 'self'`（`'unsafe-inline'` なし）。インライン script と
`onsubmit=` はブラウザに拒否されるので、セットアップ画面の作成フォームは
外部ファイルの JS だけで動いている必要がある。
"""

from __future__ import annotations

import re
from pathlib import Path

from nous.api.http.routers.persona.persona_dashboard import _render_setup_page

# tests/unit/ から repo ルートは parents[2]。ルートは小文字 "Nous" ではないので注意
# （mount は大文字の /root/workspace/Nous）。
_SETUP_JS = Path(__file__).resolve().parents[2] / "nous/api/http/static/setup.js"


def test_setup_page_uses_external_script_only() -> None:
    html = _render_setup_page()

    assert "onsubmit=" not in html, "インラインイベントハンドラは CSP で拒否される"
    # `src` の無い <script> が1つでもあれば、その中身は実行されない。
    inline = [tag for tag in re.findall(r"<script\b[^>]*>", html) if "src=" not in tag]
    assert inline == [], f"インライン script が残っている: {inline}"
    assert '<script src="/static/setup.js" defer></script>' in html


def test_setup_js_posts_to_personas() -> None:
    source = _SETUP_JS.read_text(encoding="utf-8")

    assert 'fetch("/api/personas"' in source
    assert 'addEventListener("submit"' in source
    # 遷移先はユーザー入力なので、遷移前に名前を再検証する（open redirect 対策）。
    assert "Invalid persona name" in source
