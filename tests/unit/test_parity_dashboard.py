"""5群 parity 計器の突き合わせ、`scripts/parity_dashboard.py`。

計器そのものの正しさは計器では測れないので、経路の潰し方と照合だけ固定する。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "parity_dashboard.py"


def _load():
    spec = importlib.util.spec_from_file_location("parity_dashboard", _SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # dataclass は ``sys.modules[cls.__module__]`` を引くので、exec の前に登録する
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def pd():
    return _load()


def test_segments_treat_templates_and_params_alike(pd):
    """`${encodeURIComponent(x)}` と `{persona}` が同じ記号に潰れること。

    ここが揃わないと、新画面が呼んでいる経路を全部 MISS にする（偽の閉ゲート）。
    """
    assert pd._segments("/api/chat/${encodeURIComponent(p)}/approval") == ["api", "chat", "*", "approval"]
    assert pd._segments("/api/chat/{persona}/approval") == ["api", "chat", "*", "approval"]


def test_segments_drop_query_string(pd):
    assert pd._segments("/api/memories/herta?limit=10") == ["api", "memories", "herta"]


def test_compatible_requires_same_length(pd):
    """`/api/memories/{persona}` が `/api/memories/{persona}/{key}` に化けないこと。"""
    assert not pd._compatible(pd._segments("/api/memories/{persona}"), pd._segments("/api/memories/*/*"))
    assert pd._compatible(pd._segments("/api/memories/{}"), pd._segments("/api/memories/herta"))


def test_required_groups_cover_the_plan(pd):
    """計画書の5群が全部入っていること（群を足して計器を忘れるのを防ぐ）。"""
    assert set(pd.GROUP_ORDER) == {op.group for op in pd.REQUIRED}
    assert len(pd.REQUIRED) == 32


def test_all_five_groups_stay_satisfied(pd):
    """5 群が揃ったままであることを固定する（2026-12-03、#219 で達成）。

    このテストは 2 つの崩れ方を守る：
    - どれかの群が欠けたら落ちる（画面から API 呼び出しが消えた＝ゲートが閉じ直す）。
    - 実測が下の期待値とズレたら落ちて、計画書の表の更新を強制する。

    ゲートが全群揃ったことで「開くのを待つ」役目は終わったが、
    **画面を触ると閉じ直す**ので、番人はここから先も要る。
    とくに 1 群は計器側の偽陰性で一度 0/5 と誤判定している。

    もう一つの役目は**「群の数が足りているか」**。2026-12-03 に、声明されている
    5 群が実際には 43 操作のうち 21 しか覆っていないことが見つかった。表に
    載っていない能力は計器が測らないので、5/5 はゲートを開ける根拠にならなかった。
    以下では REQUIRED の群を GROUP_ORDER と突き合わせ、どの群も空でないことを見る。
    """
    calls = pd._calls()
    results = pd.evaluate(calls)
    satisfied_by_group: dict[str, int] = {}
    for group in pd.GROUP_ORDER:
        satisfied_by_group[group] = sum(1 for op, ok, _ in results if op.group == group and ok)
        # 1群は「サーバーが承認を要求するか」も含むので、行の数と検査の数が違う
        if group == "1 承認キュー" and pd._server_side_approval()[0]:
            satisfied_by_group[group] += 1

    assert satisfied_by_group == {
        "1 承認キュー": 2,
        "2 記憶の運用": 7,
        "3 セッションの修復": 5,
        "4 設定の書き込み": 4,
        "5 可観測性": 4,
        "6 装備": 6,
        "7 ペルソナ管理": 2,
        "8 メディア": 3,
    }, f"実測が記録とズレた: {satisfied_by_group}。計画書 8章の表を更新すること"


def test_no_group_is_empty(pd):
    """どの群にも検査対象があること。

    空の群は集計上「0/0」で PASS になるので、群を宣言だけして中身を忘れると
    ゲートが静かに開く。
    """
    for group in pd.GROUP_ORDER:
        assert [op for op in pd.REQUIRED if op.group == group], f"{group} が空"


def test_href_counts_as_get(pd, tmp_path, monkeypatch):
    """`href` を GET として読むこと。

    メディアのアバター取得はリンクで叩く（core.js の get() は JSON 前提で、
    VRM のバイナリを食わせるとパースで落ちる）。ここが効かないと偽陰性になる。

    `_calls()` は `ROOT` からの相対でも記録するので、一時ディレクトリを
    `ROOT` の下に作ってから `NEXT` だけ差し替える。
    """
    sandbox = Path(pd.ROOT) / ".tmp-parity-test"
    sandbox.mkdir(exist_ok=True)
    (sandbox / "x.js").write_text(
        'el("a", { href: `/api/chat/${p}/avatar/model` }, "x");',
        encoding="utf-8",
    )
    try:
        monkeypatch.setattr(pd, "NEXT", sandbox)
        calls = pd._calls()
    finally:
        (sandbox / "x.js").unlink(missing_ok=True)
        sandbox.rmdir()
    assert [(m, p) for m, p, _f, _l in calls] == [("GET", "/api/chat/${p}/avatar/model")]


def test_draws_catches_call_without_drawing(pd, tmp_path, monkeypatch):
    """API を呼ぶだけで描かない画面を MISS にすること（#223 の穴）。

    旧計器は関係グラフを 4/4 と判定したが、画面は辺の本数を並べるだけで
    グラフを描いていなかった。この検査が効かなければ同じ見逃しが再発する。
    """
    sandbox = Path(pd.ROOT) / ".tmp-parity-draws"
    sandbox.mkdir(exist_ok=True)
    # 呼んでいるが描いていない（まさに #223 で見逃した形）
    flat = sandbox / "flat.js"
    flat.write_text(
        "const r = await get(`/api/graph/${persona}?limit=200`);\n"
        "box.replaceChildren(el('p', {}, `辺 ${r.data.edge_count} 本`));\n",
        encoding="utf-8",
    )
    try:
        monkeypatch.setattr(pd, "NEXT", sandbox)
        calls = pd._calls()
        op = next(o for o in pd.REQUIRED if o.name == "関係グラフ" and o.group.startswith("2"))
        monkeypatch.setattr(pd, "REQUIRED", (op,))
        (_, ok, why) = pd.evaluate(calls)[0]
    finally:
        flat.unlink(missing_ok=True)
        sandbox.rmdir()

    assert ok is False, "描画の証拠が無いのに PASS している"
    assert "描かない" in why


def test_draws_passes_when_canvas_is_used(pd, tmp_path, monkeypatch):
    """canvas に描いて wiring を購読していれば PASS。

    「描画の証拠を要求する」方針が厳しすぎて正直な実装を落とさないことの釣り合い。
    """
    sandbox = Path(pd.ROOT) / ".tmp-parity-draws-ok"
    sandbox.mkdir(exist_ok=True)
    drawn = sandbox / "drawn.js"
    drawn.write_text(
        "const r = await get(`/api/graph/${persona}?limit=200`);\n"
        "const g = canvas.getContext('2d');\n"
        "g.beginPath(); g.arc(x, y, 3, 0, 6.28); g.fill();\n"
        "requestAnimationFrame(tick);\n"
        "new EventSource('/api/memory/wiring/stream');\n",
        encoding="utf-8",
    )
    try:
        monkeypatch.setattr(pd, "NEXT", sandbox)
        calls = pd._calls()
        op = next(o for o in pd.REQUIRED if o.name == "関係グラフ" and o.group.startswith("2"))
        monkeypatch.setattr(pd, "REQUIRED", (op,))
        (_, ok, why) = pd.evaluate(calls)[0]
    finally:
        drawn.unlink(missing_ok=True)
        sandbox.rmdir()

    assert ok is True, f"描いているのに MISS: {why}"


def test_relative_import_counts_as_drawing(pd, tmp_path, monkeypatch):
    """実装が `lib/` に出ていても詰めないこと。

    `tabs/` から描画ヘルパを import する形は普通なので、
    相対 import の1段だけでも中身を見る。
    """
    sandbox = Path(pd.ROOT) / ".tmp-parity-draws-lib"
    lib = sandbox / "lib"
    lib.mkdir(parents=True, exist_ok=True)
    (lib / "g.js").write_text("g.beginPath(); g.arc(0,0,3,0,6);\n", encoding="utf-8")
    (sandbox / "t.js").write_text(
        "import { draw } from './lib/g.js';\n"
        "const r = await get(`/api/graph/${persona}`);\n"
        "canvas.getContext('2d'); requestAnimationFrame(draw);\n",
        encoding="utf-8",
    )
    try:
        monkeypatch.setattr(pd, "NEXT", sandbox)
        calls = pd._calls()
        op = next(o for o in pd.REQUIRED if o.name == "関係グラフ" and o.group.startswith("2"))
        monkeypatch.setattr(pd, "REQUIRED", (op,))
        (_, ok, why) = pd.evaluate(calls)[0]
    finally:
        (sandbox / "t.js").unlink(missing_ok=True)
        (lib / "g.js").unlink(missing_ok=True)
        lib.rmdir()
        sandbox.rmdir()

    # wiring 購読はこのフィクスチャに無いので、それで落ちるのは正しい挙動。
    assert ok is False
    assert "wiring/stream" in why
