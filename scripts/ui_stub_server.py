"""``/next`` の画面確認用の最小スタブ（stdlib のみ）。

本番は ``nous.main`` を uvicorn で起こすが、この環境には uvicorn も LLM の鍵も無い。
デザイン（CSS 変数・トースト・検索）の実ブラウザ確認だけなら API を固定 JSON で
返せば足りるので、その分だけを喋る。

    python3 scripts/ui_stub_server.py --port 8791     # http://127.0.0.1:8791/
"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

STATIC = Path(__file__).resolve().parent.parent / "nous" / "api" / "http" / "static-next"

PAGES = [
    {"slug": "project-nous-overview", "title": "Nous の全体像"},
    {"slug": "project-nous-webui-runtime", "title": "WebUI のタブと承認"},
    {"slug": "kanban-and-quality", "title": "Kanban 運用とレビュー品質"},
]

PERSONA = "herta"

# 本物の器（nous/api/http/routers/persona/persona_dashboard.py:_render_next_page）と同じ形。
SHELL = f"""<!DOCTYPE html>
<html lang="ja"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Nous</title>
<link rel="stylesheet" href="/static-next/next.css">
</head><body>
<div id="app" data-persona="{PERSONA}"></div>
<script type="module" src="/static-next/app.js"></script>
</body></html>"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 — 基底の引数名
        return

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: object) -> None:
        self._send(200, json.dumps(payload, ensure_ascii=False).encode(), "application/json")

    def do_GET(self) -> None:  # noqa: N802 — http.server の流儀
        path = urlparse(self.path).path
        if path in ("/", "/next", f"/next/{PERSONA}"):
            return self._send(200, SHELL.encode(), "text/html; charset=utf-8")
        if path.startswith("/static-next/"):
            target = STATIC / path.removeprefix("/static-next/")
            if not target.is_file():
                return self._send(404, b"not found", "text/plain")
            ctype = {".css": "text/css", ".js": "text/javascript", ".png": "image/png"}.get(target.suffix, "text/plain")
            return self._send(200, target.read_bytes(), ctype)

        if path == "/api/personas":
            return self._json(
                {
                    "personas": [PERSONA],
                    "items": [{"id": PERSONA, "name": "ヘルタ", "role": "doll", "model": "stub-model"}],
                    "roles": {PERSONA: "doll"},
                    "models": {PERSONA: "stub-model"},
                }
            )
        if path.startswith(f"/api/v2/overview/{PERSONA}"):
            return self._json(OVERVIEW)
        if path.startswith(f"/api/v2/recent/{PERSONA}"):
            return self._json({"recent": RECENT})
        if path.startswith(f"/api/wiki/{PERSONA}/"):
            slug = path.rsplit("/", 1)[-1]
            return self._json({"slug": slug, "content": f"# {slug}\n\n本文（スタブ）。"})
        if path.startswith("/api/wiki/"):
            return self._json({"pages": PAGES})
        if path.startswith("/api/"):
            return self._json({})
        return self._send(404, b"not found", "text/plain")


#: `/api/v2/overview/{id}` の形（`persona_dashboard_v2.py:72-80` の `_overview`）。
#: モーダルが読むキーだけを持つ。数値は描画の見た目を見るためだけの値。
OVERVIEW = {
    "persona": PERSONA,
    "stats": {
        "total_count": 1284,
        "linked_ratio": 0.73,
        "place_since": "3 時間",
        "environment": "自室",
        "fatigue": 36,
        "heart_rate": 62,
    },
    "context": {
        "emotion": "neutral",
        "emotion_intensity": 0.45,
        "environment": "自室",
        "appearance": "黒いベビードール",
        "fatigue": 36,
        "heart_rate": 62,
        "last_conversation_time": "2026-12-05T19:40:00+09:00",
    },
    "state_memories": {
        "physical_state": {"content": "疲労 36%。体温は平熱。"},
        "mental_state": {"content": "落ち着いている。"},
    },
    "wiki": {
        "pages": 21,
        "projects": 4,
        "reading": [{"slug": "stub-page", "title": "スタブの読み物"}],
    },
}

#: `/api/v2/recent/{id}` の形（日誌モーダルが読む `recent[]`）。
RECENT = [
    {"key": "stub-1", "content": "日誌の1件目（スタブ）。", "created_at": "2026-12-05T19:00:00+09:00"},
    {"key": "stub-2", "content": "日誌の2件目（スタブ）。", "created_at": "2026-12-05T18:00:00+09:00"},
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8791)
    args = ap.parse_args()
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
