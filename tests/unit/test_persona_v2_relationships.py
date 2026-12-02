"""v2 分割 API: 関係値（12.5.7 / kanban #202）。

`relationships` 表は #215 まで書き手が誰も居らず常に空だったので、画面を作っても
空を見せるだけになりうる。ここでは「相手を特定できる/できない」「行が無い」「読めない」
の3つで壊れないことを固定する（注入側 `relationship_lines` と同じ解決順に揃える）。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from starlette.requests import Request

from nous.api.http.routers.persona import persona_dashboard_v2 as v2


def _ctx(rows, *, user_info=None, raise_on_read=False):
    """AppContext の代わり。relationship_repo と persona_service だけ持たせる。"""
    repo = MagicMock()
    if raise_on_read:
        repo.recent.side_effect = RuntimeError("db gone")
    else:
        repo.recent.return_value = rows
    state = SimpleNamespace(user_info=user_info if user_info is not None else {})
    ctx = MagicMock()
    ctx.relationship_repo = repo
    ctx.persona_service.get_context.return_value = SimpleNamespace(value=state)
    return ctx


def _request(query: str = "") -> Request:
    """本当の Request を作る（SimpleNamespace では query_params の型が合わない）。"""
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v2/relationships/herta",
            "query_string": query.encode(),
            "headers": [],
        }
    )


ROW = {
    "owner_id": "herta",
    "peer_id": "らうらう",
    "trust": 82,
    "affinity": 91,
    "status": "長く信頼している相手",
    "updated_at": "2026-12-03T06:00:00+09:00",
}


def test_returns_rows_with_current_flag():
    """今の相手（user_info.name）に印が付く。注入側と同じ解決順。"""
    ctx = _ctx([ROW], user_info={"name": "らうらう"})
    out = v2._relationships("herta", ctx, 10)

    assert out["peer"] == "らうらう"
    assert out["relationships"][0]["peer_id"] == "らうらう"
    assert out["relationships"][0]["current"] is True
    assert out["relationships"][0]["trust"] == 82


def test_other_peer_is_not_current():
    ctx = _ctx([ROW], user_info={"name": "ルアン・メェイ"})
    out = v2._relationships("herta", ctx, 10)

    assert out["relationships"][0]["current"] is False
    assert out["peer"] == "ルアン・メェイ"


def test_no_user_info_leaves_peer_null():
    """相手が分からないときは peer=None。幽霊の「今の相手」を作らない。"""
    out = v2._relationships("herta", _ctx([ROW], user_info={}), 10)

    assert out["peer"] is None
    assert out["relationships"][0]["current"] is False


def test_empty_table_is_not_an_error():
    """行が無いのは正常（#215 前はこれが常態だった）。"""
    out = v2._relationships("herta", _ctx([]), 10)

    assert out["relationships"] == []
    assert out["peer"] is None


def test_read_failure_degrades_to_empty():
    """関係が読めないだけで 500 にしない。"""
    out = v2._relationships("herta", _ctx([], raise_on_read=True), 10)

    assert out["relationships"] == []


def test_context_without_repo_degrades():
    """relationship_repo を持たない ctx（古い経路）でも落とさない。"""
    ctx = MagicMock(spec=["persona_service"])
    out = v2._relationships("herta", ctx, 10)

    assert out["relationships"] == []


@pytest.mark.parametrize(("raw", "expected"), [("3", 3), ("0", 1), ("999", 50), ("abc", 10), ("", 10)])
def test_limit_is_clamped(raw, expected):
    """limit は 1..50 に丸める。0 や巨大値で DB を殴らせない。"""
    ctx = _ctx([ROW], user_info={"name": "らうらう"})
    out = v2._relationships_route(_request(f"limit={raw}" if raw else ""), "herta", ctx)

    assert out["relationships"][0]["peer_id"] == "らうらう"
    ctx.relationship_repo.recent.assert_called_once_with("herta", expected)


def test_status_missing_becomes_empty_string():
    """status が NULL でも画面が "null" を出さない。"""
    row = {**ROW, "status": None}
    out = v2._relationships("herta", _ctx([row], user_info={}), 10)

    assert out["relationships"][0]["status"] == ""
