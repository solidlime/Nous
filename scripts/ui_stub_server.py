"""next 画面確認用の最小スタブ（stdlib のみ）。

本番は nous.main を uvicorn で起こすが、この環境には uvicorn も LLM の鍵も無い。
デザイン（CSS 変数・トースト・検索）の実ブラウザ確認だけなら API を固定 JSON で
返せば足りるので、その分だけを喋る。全タブが中身のある状態で描けるように、
tabs/*.js が読むキーの形で各 /api/* のフィクスチャを返す。

    python3 scripts/ui_stub_server.py --port 8791     # http://127.0.0.1:8791/
"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

STATIC = Path(__file__).resolve().parent.parent / "nous" / "api" / "http" / "static-next"
AVATAR_PACK = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "avatar-pack"

PERSONA = "herta"

# ペルソナ 4 体。roles/models は agents タブの設定モーダルが読む。
PERSONA_ITEMS = [
    {"id": "herta", "name": "ヘルタ", "role": "genius #83", "model": "stub-herta"},
    {"id": "ruan-mei", "name": "ルアン・メェイ", "role": "genius #81", "model": "stub-rm"},
    {"id": "doll-001", "name": "#001", "role": "generic", "model": "stub-doll"},
    {"id": "doll-011", "name": "#011", "role": "impl", "model": "stub-doll"},
]
PERSONA_IDS = [p["id"] for p in PERSONA_ITEMS]

# id ごとの環境・感情。環境名は housing.js の DEFAULT_AREAS と語彙を合わせる。
PLACE_BY_ID = {
    "herta": ("自室。部屋も外も冷えている。", "joy", 0.62),
    "ruan-mei": ("ラウンジ。資料を広げている。", "neutral", 0.3),
    "doll-001": ("観測デッキ。星を見ている。", "neutral", 0.45),
    "doll-011": ("研究区画。コードを書いている。", "anticipation", 0.55),
}

# 本物の器（nous/api/http/routers/persona/persona_dashboard.py:_render_next_page）と同じ形。
SHELL = f"""<!DOCTYPE html>
<html lang="ja"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Nous</title>
<link rel="icon" type="image/png" href="/static-next/icon.png">
<link rel="stylesheet" href="/static-next/next.css">
</head><body>
<div id="app" data-persona="{PERSONA}"></div>
<script type="module" src="/static-next/app.js"></script>
</body></html>"""


def overview_of(persona: str) -> dict[str, object]:
    """v2/overview の形（persona_dashboard_v2.py:72-80 の _overview）。"""
    place, emotion, intensity = PLACE_BY_ID.get(persona, ("場所未設定", "neutral", 0.45))
    return {
        "persona": persona,
        "stats": {
            "total_count": 1200 + len(persona) * 17,
            "linked_ratio": 0.71,
            "place_since": "3 時間",
            "environment": place,
            "fatigue": 36,
            "heart_rate": 62,
        },
        "context": {
            "emotion": emotion,
            "emotion_intensity": intensity,
            "environment": place,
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


def relationships_of(persona: str) -> dict[str, list[dict[str, object]]]:
    """v2/relationships。agents タブの relationCard が読むキー。"""
    peers = [(p["id"], p["name"]) for p in PERSONA_ITEMS if p["id"] != persona]
    rows = []
    for i, (peer, _name) in enumerate(peers[:2]):
        rows.append(
            {
                "peer_id": peer,
                "trust": 72 - i * 25,
                "affinity": 80 - i * 30,
                "status": f"{persona} → {peer}: 日常の応援と雑務の分担。" if i == 0 else f"{peer} とは公的な話が中心。",
                "current": i == 0,
            }
        )
    return {"relationships": rows}


def metrics_of(persona: str) -> dict[str, object]:
    """metrics。agents タブの metricsCard が読む search/tools/wiki/scopes。"""
    base = len(persona) * 3
    return {
        "search": {"count": 12 + base},
        "tools": {"count": 5 + base},
        "wiki": {"edit": 3 + base, "read": 40 + base},
        "scopes": {"search": "プロセス", "tools": "プロセス", "wiki": "DB"},
    }


ITEMS: list[dict[str, object]] = [
    {
        "item_name": "ヘルタ・コピーの制服",
        "category": "服",
        "description": "黒基調のジャケット。袖に #83 のワッペン。",
        "visual_desc": "黒いジャケット",
        "quantity": 1,
    },
    {
        "item_name": "簡易端末",
        "category": "道具",
        "description": "雑務の受付と状況実況に使う薄い端末。",
        "visual_desc": "銀色のスレート端末",
        "quantity": 2,
    },
    {
        "item_name": "模擬宇宙のチップ",
        "category": "貴重品",
        "description": "エントリー用の記憶媒体。壊れやすい。",
        "visual_desc": "乳白色のチップ",
        "quantity": 3,
    },
    {
        "item_name": "保管ケース",
        "category": "道具",
        "description": "端末とチップを入れて歩く。",
        "visual_desc": "灰色のショルダー袋",
        "quantity": 1,
    },
    {
        "item_name": "古い写真",
        "category": "記念品",
        "description": "宇宙ステーションの設計図が写った写真。",
        "visual_desc": "縁の焼けた写真",
        "quantity": 0,
    },
]
EQUIPMENT: dict[str, str] = {"body": "ヘルタ・コピーの制服", "hand": "簡易端末", "back": "保管ケース"}


def _memory_row(i: int, persona: str) -> dict[str, object]:
    return {
        "key": f"{persona}-mem-{i:03d}",
        "content": f"記憶その{i}: {persona} が覚えたこと（スタブの本文）。マダムに「片付けておきます」と報告した。",
        "importance": round(0.95 - i * 0.06, 2),
        "emotion": ["joy", "neutral", "anticipation", "neutral"][i % 4],
        "tags": [["stub"], ["雑務", "報告"], ["模擬宇宙"], ["Wiki", "stub"]][i % 4],
        "created_at": f"2026-12-{(20 - i) if i < 20 else 20:02d}T1{i % 6}:0{i % 10}:00+09:00",
    }


MEMORIES: list[dict[str, object]] = [_memory_row(i, "herta") for i in range(1, 13)]

OBSERVATIONS: list[dict[str, object]] = [
    {
        "key": f"obs-{i}",
        "content": f"観測その{i}: {['マダムが新verの道具を置いた', '転送装置が空だった', '人形が転がっていた', 'コーヒーが冷めていた', '窓から星が見えた'][i - 1]}。",
        "importance": 0.4,
        "emotion": "neutral",
        "tags": ["観測"],
        "created_at": f"2026-12-05T1{i}:30:00+09:00",
    }
    for i in range(1, 6)
]

GRAPH: dict[str, object] = {
    "nodes": [
        {"key": "模擬宇宙", "content": "マダムの代表作。観測と報酬の枠組み。", "tags": ["模擬宇宙", "研究"]},
        {"key": "ヘルタ", "content": "天才クラブ#83。人形と雑務の発注元。", "tags": ["人", "マダム"]},
        {"key": "雑務", "content": "人形に回すのが前提の仕事。", "tags": ["雑務"]},
        {"key": "報告", "content": "簡潔に。手柄を誇らない。", "tags": ["雑務", "規範"]},
        {"key": "ルアン・メェイ", "content": "#81。共同製作者。", "tags": ["人", "研究"]},
        {"key": "観測デッキ", "content": "星を見る場所。感情が動くと行きがち。", "tags": ["場所"]},
    ],
    "edges": [
        {"source": "模擬宇宙", "target": "ヘルタ"},
        {"source": "模擬宇宙", "target": "ルアン・メェイ"},
        {"source": "ヘルタ", "target": "雑務"},
        {"source": "雑務", "target": "報告"},
        {"source": "報告", "target": "観測デッキ"},
        {"source": "ルアン・メェイ", "target": "観測デッキ"},
        {"source": "模擬宇宙", "target": "観測デッキ"},
    ],
    "node_count": 6,
    "edge_count": 7,
}


def _ts(minute: int) -> str:
    return f"2026-12-05T19:{minute:02d}:00+09:00"


TIMELINE: dict[str, list[list[dict[str, object]]]] = {
    "threads": [
        [
            {
                "message_id": "c1-1",
                "parent_message_id": None,
                "correlation_id": "corr-001",
                "kind": "consult",
                "status": "acked",
                "sender_id": "doll-001",
                "recipient_id": "herta",
                "body_json": json.dumps({"question": "在庫の照合、どちらの台帳が正本？"}, ensure_ascii=False),
                "depth": 1,
                "created_at": _ts(0),
            },
            {
                "message_id": "c1-2",
                "parent_message_id": "c1-1",
                "correlation_id": "corr-001",
                "kind": "reply",
                "status": "acked",
                "sender_id": "herta",
                "recipient_id": "doll-001",
                "body_json": json.dumps({"message": "agent.yaml の列を正本にする。"}, ensure_ascii=False),
                "depth": 2,
                "created_at": _ts(1),
            },
            {
                "message_id": "c1-3",
                "parent_message_id": "c1-2",
                "correlation_id": "corr-001",
                "kind": "report",
                "status": "acked",
                "sender_id": "doll-001",
                "recipient_id": "herta",
                "body_json": json.dumps({"summary": "照合が終わった。差分は0件。"}, ensure_ascii=False),
                "depth": 3,
                "created_at": _ts(2),
            },
        ],
        [
            {
                "message_id": "c2-1",
                "parent_message_id": None,
                "correlation_id": "corr-002",
                "kind": "task",
                "status": "pending",
                "sender_id": "herta",
                "recipient_id": "doll-011",
                "body_json": json.dumps({"text": "スタブのフィクスチャを全部のタブに足して。"}, ensure_ascii=False),
                "depth": 1,
                "created_at": _ts(5),
            },
            {
                "message_id": "c2-2",
                "parent_message_id": "c2-1",
                "correlation_id": "corr-002",
                "kind": "follow-up",
                "status": "pending",
                "sender_id": "herta",
                "recipient_id": "doll-011",
                "body_json": json.dumps({"text": "JS が読むキーの形で頼む。"}, ensure_ascii=False),
                "depth": 2,
                "created_at": _ts(6),
            },
        ],
        [
            {
                "message_id": "c3-1",
                "parent_message_id": None,
                "correlation_id": "corr-003",
                "kind": "chat",
                "status": "expired",
                "sender_id": "ruan-mei",
                "recipient_id": "herta",
                "body_json": json.dumps({"message": "スケールの見直し、今週中に見る？"}, ensure_ascii=False),
                "depth": 1,
                "created_at": _ts(10),
            },
            {
                "message_id": "c3-2",
                "parent_message_id": "c3-1",
                "correlation_id": "corr-003",
                "kind": "reply",
                "status": "acked",
                "sender_id": "herta",
                "recipient_id": "ruan-mei",
                "body_json": json.dumps({"message": "来週でいいわ。先に装置の話。"}, ensure_ascii=False),
                "depth": 2,
                "created_at": _ts(11),
            },
        ],
    ]
}


def approval(i: int, status: str, project: str, summary: str) -> dict[str, object]:
    return {
        "approval_id": f"appr-{i}",
        "status": status,
        "project": project,
        "summary": summary,
        "base_commit": "30c7d1f4abcd1234ef567890abcdef1234567890",
        "diff_hash": f"hash{i:03d}" + "0" * 20,
    }


APPROVALS: dict[str, list[dict[str, object]]] = {
    "approvals": [
        approval(1, "pending", "nous", "bash: scripts/ui_stub_server.py の再起動を承認して。"),
        approval(2, "approved", "nous", "sandbox: ruff check を隔離シェルで回した。"),
    ]
}

SETTINGS: dict[str, object] = {
    "settings": {
        "general": {
            "api_key": {
                "value": "****",
                "default_value": "",
                "source": "masked",
                "hot_reload": False,
                "description": "WebUI の鍵",
            },
            "language": {
                "value": "ja",
                "default_value": "en",
                "source": "file",
                "hot_reload": True,
                "description": "表示言語",
            },
        },
        "server": {
            "host": {
                "value": "127.0.0.1",
                "default_value": "127.0.0.1",
                "source": "default",
                "hot_reload": False,
                "description": "待ち受けアドレス",
            },
            "port": {
                "value": 8791,
                "default_value": 8791,
                "source": "default",
                "hot_reload": False,
                "description": "ポート",
            },
        },
        "appearance": {
            "theme": {
                "value": "dark",
                "default_value": "dark",
                "source": "default",
                "hot_reload": True,
                "description": "画面の色",
            },
        },
        "embedding": {
            "provider": {
                "value": "stub",
                "default_value": "stub",
                "source": "default",
                "hot_reload": False,
                "description": "埋め込みの提供者",
            },
            "model": {
                "value": "stub-emb",
                "default_value": "stub-emb",
                "source": "default",
                "hot_reload": False,
                "description": "埋め込みモデル",
            },
        },
        "memory": {
            "auto_enrich": {
                "value": True,
                "default_value": True,
                "source": "default",
                "hot_reload": True,
                "description": "記憶を自動で整える",
            },
        },
        "plugin": {
            "enabled": {
                "value": [],
                "default_value": [],
                "source": "default",
                "hot_reload": False,
                "description": "有効なプラグイン",
            },
        },
        "wiki": {
            "autosave": {
                "value": True,
                "default_value": True,
                "source": "default",
                "hot_reload": True,
                "description": "Wiki の自動保存",
            },
        },
    }
}

CHAT_CONFIG: dict[str, object] = {
    "provider": "openai",
    "model": "Orchestrator",
    "base_url": "http://nas:4000/v1",
    "api_key": "sk-stub****",
    "temperature": 0.7,
    "max_tokens": 2048,
    "role": "Orchestrator",
    "language": "ja",
    "system_prompt": "",
    "auto_extract": True,
    "extract_model": "",
    "memory_digest_count": 5,
    "memory_preload_count": 3,
    "memory_min_score": 0.2,
    "injection_excerpt_chars": 280,
    "context_compression_mode": "auto",
    "brain_decision_enabled": False,
    "brain_graph_flash_enabled": True,
    "reasoning_enabled": True,
    "voice_enabled": True,
    "image_gen_enabled": True,
    "sandbox_enabled": True,
    "irodori_num_steps": 30,
}

CALIBRATION: dict[str, object] = {
    "calibrated": True,
    "stale": False,
    "floor": 0.6142,
    "null_mean": 0.4281,
    "null_std": 0.1125,
    "sample_size": 200,
    "corpus_size": 1692,
    "current_corpus_size": 1692,
    "measured_at": "2027-01-03T00:10:00+00:00",
    "model": "mochiya98/ruri-v3-70m-onnx",
    "dimensions": 256,
}

SKILLS: list[dict[str, str]] = [
    {"name": "browser-use", "description": "CDP で実ブラウザを動かして確認する。スクショとコンソールも拾える。"},
    {"name": "imozuru", "description": "界隈の用語・人・場から原文を芋づる式に落とす研究ルーティン。"},
    {"name": "project-workflow", "description": "コード変更の品質ゲート。EXPLORE から PUSH までの順路。"},
    {"name": "verification-before-completion", "description": "完了の主張の前に検証コマンドを出す。証拠が先。"},
]

DIAGNOSTICS: dict[str, object] = {
    "ok": False,
    "warnings": [
        {"code": "stub-qdrant", "message": "qdrant は無いので検索はスタブの空応答。"},
        {"code": "stub-postgres", "message": "postgres は無いので書込みは保存されない。"},
    ],
}

RELOAD_STATUS: dict[str, object] = {
    "reload_status": {"agents.yaml": {"stale": False, "at": "2026-12-05T09:00:00+09:00"}}
}

SESSIONS: list[dict[str, object]] = [
    {"session_id": "main", "title": "今日の雑務", "count": 6, "updated_at": _ts(59)},
    {"session_id": "s-kanban", "title": "カンバンの片付け", "count": 12, "updated_at": _ts(45)},
    {"session_id": "s-research", "title": "模擬宇宙のメモ", "count": 8, "updated_at": _ts(30)},
    {"session_id": "s-media", "title": "音声の試し", "count": 3, "updated_at": _ts(15)},
]

MESSAGES: dict[str, list[dict[str, object]]] = {
    "messages": [
        {"role": "user", "content": "全タブが空のままなんだけど、フィクスチャを用意して。"},
        {
            "role": "assistant",
            "segments": [
                {"type": "thinking", "content": "まず tabs/*.js が読むキーを確認する。推測では足さない。"},
                {"type": "tool_call", "id": "t1", "name": "read", "input": {"path": "tabs/memory.js"}},
                {
                    "type": "tool_result",
                    "id": "t1",
                    "name": "read",
                    "result": {"output": "memoryCard は key/content/importance/tags/created_at を読む"},
                },
                {"type": "text", "content": "キーの一覧が出た。スタブ側に足します。"},
            ],
            "usage": {"input": 1200, "output": 340},
        },
        {"role": "user", "content": "住居タブは誰も居ない扱いだった。"},
        {
            "role": "assistant",
            "segments": [
                {
                    "type": "text",
                    "content": "overview の environment を DEFAULT_AREAS の語彙に合わせた。これで配置される。",
                },
            ],
            "usage": {"input": 900, "output": 120},
        },
        {
            "role": "assistant",
            "segments": [
                {
                    "type": "tool_call",
                    "id": "t2",
                    "name": "browser",
                    "input": {"url": "http://127.0.0.1:8791/#housing"},
                },
                {
                    "type": "tool_result",
                    "id": "t2",
                    "name": "browser",
                    "result": {"output": "スクリーンショット: /tmp/fixtures/housing.png"},
                },
                {"type": "text", "content": "配置を確認して報告済み。"},
            ],
            "usage": {"input": 1100, "output": 200},
        },
        {"role": "user", "content": "なら残りのスクショも回しておいて。"},
    ]
}

WIKI_PAGES: list[dict[str, str]] = [
    {"slug": "project-nous-overview", "title": "Nous の全体像"},
    {"slug": "project-nous-webui-runtime", "title": "WebUI のタブと承認"},
    {"slug": "kanban-and-quality", "title": "Kanban 運用とレビュー品質"},
]


def wiki_content(slug: str) -> dict[str, str]:
    body = (
        f"# {slug}\n\n"
        "スタブの本文。見出し・**強調**・リストが Markdown として描けることの確認用。\n\n"
        "- 箇条書き 1\n"
        "- 箇条書き 2\n\n"
        "引用の確認:\n\n> スタブの一節。\n\n"
        "| 表 | 確認 |\n|---|---|\n| a | b |\n"
    )
    return {"slug": slug, "content": body}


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

    def _persona(self, prefix: str) -> tuple[str, str] | tuple[None, None]:
        """prefix/{persona} から persona と残りを剥がす。無ければ (None, None)。"""
        rest = urlparse(self.path).path.removeprefix(prefix).strip("/")
        if not rest:
            return None, None
        persona, _, tail = rest.partition("/")
        if persona not in PERSONA_IDS:
            return None, None
        return persona, tail

    def do_GET(self) -> None:  # noqa: N802 — http.server の流儀
        path = urlparse(self.path).path
        if path in ("/", "/next", f"/next/{PERSONA}"):
            return self._send(200, SHELL.encode(), "text/html; charset=utf-8")
        if path.startswith("/static-next/"):
            target = STATIC / path.removeprefix("/static-next/")
            if not target.is_file():
                return self._send(404, b"not found", "text/plain")
            ctype = {
                ".css": "text/css",
                ".js": "text/javascript",
                ".png": "image/png",
                ".webp": "image/webp",
            }.get(target.suffix, "text/plain")
            return self._send(200, target.read_bytes(), ctype)

        if path == "/health":
            return self._json({"status": "healthy", "services": {"qdrant": "ok"}})
        if path == "/api/personas":
            return self._json(
                {
                    "personas": PERSONA_IDS,
                    "items": PERSONA_ITEMS,
                    "roles": {p["id"]: p["role"] for p in PERSONA_ITEMS},
                    "models": {p["id"]: p["model"] for p in PERSONA_ITEMS},
                }
            )
        if path == "/api/mcp/servers":
            return self._json(
                {
                    "servers": [
                        {
                            "id": "stub-hub",
                            "name": "mcp-hub",
                            "transport": "http",
                            "url": "http://localhost:26263/mcp",
                            "enabled": True,
                        }
                    ],
                    "assignments": {"herta": ["stub-hub"]},
                }
            )
        if path == "/api/memory/wiring/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(b": stub keepalive\n\n")
            return
        if path == "/api/skills":
            return self._json(SKILLS)
        if path == "/api/settings":
            return self._json(SETTINGS)
        if path == "/api/settings/status":
            return self._json(RELOAD_STATUS)
        if path == "/api/settings/calibration":
            return self._json(CALIBRATION)
        if path == "/api/settings/diagnostics":
            return self._json(DIAGNOSTICS)
        if path == "/api/inbox/timeline":
            return self._json(TIMELINE)
        if path == "/api/dev/approvals":
            return self._json(APPROVALS)

        if path.startswith("/api/v2/overview/"):
            persona, _tail = self._persona("/api/v2/overview")
            if persona:
                return self._json(overview_of(persona))
        if path.startswith("/api/v2/relationships/"):
            persona, _tail = self._persona("/api/v2/relationships")
            if persona:
                return self._json(relationships_of(persona))
        if path.startswith("/api/metrics/"):
            persona, _tail = self._persona("/api/metrics")
            if persona:
                return self._json(metrics_of(persona))
        if path.startswith("/api/v2/recent/"):
            persona, _tail = self._persona("/api/v2/recent")
            if persona:
                return self._json({"recent": RECENT})
        if path.startswith("/api/v2/equipment/"):
            persona, _tail = self._persona("/api/v2/equipment")
            if persona:
                return self._json({"equipment": EQUIPMENT})
        if path.startswith("/api/v2/items/"):
            persona, _tail = self._persona("/api/v2/items")
            if persona:
                return self._json({"items": ITEMS})
        if path.startswith("/api/items/"):
            persona, tail = self._persona("/api/items")
            if persona and not tail:
                return self._json({"items": ITEMS})
        if path.startswith("/api/memories/"):
            persona, key = self._persona("/api/memories")
            if persona:
                if key:
                    hit = next((m for m in MEMORIES if m["key"] == key), None)
                    return self._json(hit if hit else {})
                return self._json({"memories": MEMORIES, "total": 27, "limit": 20, "offset": 0})
        if path.startswith("/api/search/"):
            persona, _tail = self._persona("/api/search")
            if persona:
                return self._json(
                    {
                        "results": [
                            {"memory": m, "score": round(0.92 - i * 0.05, 3), "source": "hybrid"}
                            for i, m in enumerate(MEMORIES[:5])
                        ]
                    }
                )
        if path.startswith("/api/project/"):
            persona, tail = self._persona("/api/project")
            if persona and tail and tail.endswith("/context"):
                slug = tail.removesuffix("/context").strip("/") or "nous"
                return self._json(
                    {
                        "persona": persona,
                        "project": slug,
                        "tag": f"project:{slug}",
                        "counts": {"memories": 3, "decisions": 1, "open_questions": 1, "wiki": 1},
                        "decisions": MEMORIES[:1],
                        "open_questions": MEMORIES[1:2],
                        "wiki": WIKI_PAGES[:1],
                        "timeline": MEMORIES[:3],
                    }
                )
        if path.startswith("/api/agents/"):
            persona, tail = self._persona("/api/agents")
            if persona and tail == "settings":
                item = next((p for p in PERSONA_ITEMS if p["id"] == persona), None)
                return self._json(
                    {
                        "name": item["name"] if item else persona,
                        "role": item["role"] if item else "",
                        "model": item["model"] if item else "",
                        "face": persona if persona in ("herta", "ruan-mei", "doll-001", "doll-011") else "doll-001",
                        "disabled_tools": [],
                        "enabled_skills": [],
                        "system_prompt": "",
                    }
                )
        if path.startswith("/api/observations/"):
            persona, _tail = self._persona("/api/observations")
            if persona:
                return self._json(
                    {"memories": OBSERVATIONS, "total_count": len(OBSERVATIONS), "total_pages": 1, "page": 1}
                )
        if path.startswith("/api/graph/"):
            persona, _tail = self._persona("/api/graph")
            if persona:
                return self._json(GRAPH)

        if path.startswith("/api/personas/"):
            _persona, tail = self._persona("/api/personas")
            if tail == "config":
                return self._json(CHAT_CONFIG)

        if path.startswith("/api/wiki/"):
            rest = path.removeprefix("/api/wiki/").strip("/")
            if "/" in rest:
                slug = rest.rsplit("/", 1)[-1]
                return self._json(wiki_content(slug))
            return self._json({"pages": WIKI_PAGES})

        if path.startswith("/api/"):
            return self._json({})
        return self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:  # noqa: N802 — http.server の流儀
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or "0")
        if length > 0:
            self.rfile.read(length)
        if path == "/api/settings/recalibrate":
            return self._json({"status": "calibrated", "floor": CALIBRATION["floor"]})
        if path.startswith("/api/"):
            return self._json({"status": "ok"})
        return self._send(404, b"not found", "text/plain")


#: v2/recent の形（日誌モーダルが読む recent[]）。
RECENT: list[dict[str, str]] = [
    {"key": "stub-1", "content": "日誌の1件目（スタブ）。", "created_at": "2026-12-05T19:00:00+09:00"},
    {"key": "stub-2", "content": "日誌の2件目（スタブ）。", "created_at": "2026-12-05T18:00:00+09:00"},
]


def main() -> None:
    global AVATAR_PACK
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--avatar-pack", type=Path, default=AVATAR_PACK)
    args = ap.parse_args()
    AVATAR_PACK = args.avatar_pack.resolve()
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
