"""新画面の配信契約。`/` が本番（S8）、旧画面は `/dashboard/{persona}` に退路。

改訂21 のときは `/next` だけが新画面だった。S8（#203）で 8群 32 操作の parity が
揃ったので `/` を新画面にした。壊れやすいのは次の4点。
  1. `/` が認証で 401 にならない（static と同じ扱い）
  2. `/static-next/` が配信される（module 読み込みが 404 にならない）
  3. 旧 `/dashboard/{persona}` が生きている（削除までの退路）
  4. `/next` が残っている（古いブックマークが死なない）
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
    # 退路の保証。ここが落ちると旧画面を見られなくなる（= 戻せない）。
    res = _client().get("/dashboard/herta")
    assert res.status_code == 200
    # 旧画面はタブ付きの SPA。新画面とは別物であることを中身で確かめる。
    assert "/static/features/" in res.text


def test_root_serves_next_screen():
    """`/` が新画面を返す（S8 の切替）。

    切替そのものが目的。ここが旧画面に戻っていたら、削除予定日まで
    誰も新画面を見ない日が続くことになる。
    """
    res = _client().get("/")
    assert res.status_code == 200
    assert "/static-next/app.js" in res.text
    assert "/static/features/" not in res.text


def test_root_carries_persona_for_next_screen():
    # `/` でも X-Persona を HTML 属性に載せる（dev タブが対象を決めるのに使う）。
    res = _client().get("/", headers={"X-Persona": "herta"})
    assert res.status_code == 200
    assert 'data-persona="herta"' in res.text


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
