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
    satisfied_by_group: dict[str, int] = {}
    for group in pd.GROUP_ORDER:
        ops = [op for op in pd.REQUIRED if op.group == group]
        satisfied = sum(
            1
            for op in ops
            if any(c[0] == op.method and pd._compatible(pd._segments(c[1]), pd._segments(op.path)) for c in calls)
        )
        # 1群は「サーバーが承認を要求するか」も含むので、行の数と検査の数が違う
        if group == "1 承認キュー" and pd._server_side_approval()[0]:
            satisfied += 1
        satisfied_by_group[group] = satisfied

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
