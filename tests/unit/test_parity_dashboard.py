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
    assert len(pd.REQUIRED) == 21


def test_gate_is_closed_while_the_new_screens_lack_the_operations(pd):
    """2026-12-03 の実測では 0/5 群。開いたらこのテストが落ちて、記録の更新を強制する。

    ゲートが開いた（＝全部揃った）のに計画書の表が「未」のままになるのを防ぐための番人で、
    「揃うな」と言っているのではない。
    """
    calls = pd._calls()
    for group in pd.GROUP_ORDER:
        ops = [op for op in pd.REQUIRED if op.group == group]
        satisfied = sum(
            1
            for op in ops
            if any(c[0] == op.method and pd._compatible(pd._segments(c[1]), pd._segments(op.path)) for c in calls)
        )
        # 1群は「サーバーが承認を要求するか」も含むので、行の数と検査の数が違う
        total = len(ops) + 1 if group == "1 承認キュー" else len(ops)
        assert satisfied + (0 if group != "1 承認キュー" else int(pd._server_side_approval()[0])) < total, (
            f"{group} が揃った。計画書の表と削除ゲートを更新すること"
        )
