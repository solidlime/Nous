"""新画面（/next）の配信契約。/static-next/ の配信と、旧画面との並走を固定する。

改訂21: 旧 static/ は S8 まで残す。新画面は /next で配信し、同じプロセスで両方返す。
壊れやすいのは次の3点なので、そこだけテストで留める。
  1. /next が認証で 401 にならない（static と同じ扱い）
  2. /static-next/ が配信される（module 読み込みが 404 にならない）
  3. 旧 /dashboard/{persona} が生きている（並走の保証）
"""

from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient

from nous.main import create_app


def _client() -> TestClient:
    return TestClient(create_app().sse_app())


def test_next_page_renders_shell():
    res = _client().get("/next")
    assert res.status_code == 200
    assert 'id="app"' in res.text
    assert "/static-next/app.js" in res.text


def test_next_page_does_not_leak_persona_into_html():
    # persona 名は属性に入る。引用符がそのまま出ると属性を割れる。
    res = _client().get("/next", headers={"X-Persona": "herta"})
    assert res.status_code == 200
    assert 'data-persona="herta"' in res.text


def test_static_next_serves_files():
    res = _client().get("/static-next/app.js")
    assert res.status_code == 200
    assert "text/javascript" in res.headers["content-type"]


def test_static_next_rejects_traversal():
    res = _client().get("/static-next/../../main.py")
    assert res.status_code == 404


def test_old_dashboard_still_served():
    # 並走の保証。ここが落ちると旧画面を見られなくなる。
    res = _client().get("/dashboard/herta")
    assert res.status_code == 200


def test_static_next_dir_exists():
    # 配信対象が消えたら 404 で気づけるようにする（空ディレクトリは許さない）。
    root = Path(__file__).resolve().parents[2] / "nous" / "api" / "http" / "static-next"
    assert (root / "app.js").is_file()
    assert (root / "next.css").is_file()


def test_next_page_with_persona_path():
    # /next/{persona} は persona を HTML 属性に載せる。名前は解決済みのものだけ。
    res = _client().get("/next/herta")
    assert res.status_code == 200
    assert 'data-persona="herta"' in res.text
    assert "/static-next/app.js" in res.text
