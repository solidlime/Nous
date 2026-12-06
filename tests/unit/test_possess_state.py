"""凭依(possess)の状態機械（kanban #253）。遷移だけを見る。"""

from __future__ import annotations

import pytest

from nous.services.possess import (
    ACTIVE,
    IDLE,
    REQUESTED,
    PossessRegistry,
    PossessRejected,
)


def test_request_then_approve_then_release() -> None:
    reg = PossessRegistry()
    assert reg.get("herta")["state"] == IDLE

    assert reg.request("herta", "話したい")["state"] == REQUESTED
    assert reg.approve("herta")["state"] == ACTIVE
    assert reg.release("herta")["state"] == IDLE


def test_request_is_idempotent_while_waiting() -> None:
    """ボタンの二度押しで画面が詰まらない（同じ依頼は成功扱い）。"""
    reg = PossessRegistry()
    reg.request("herta")
    assert reg.request("herta")["state"] == REQUESTED


def test_release_from_requested_cancels() -> None:
    reg = PossessRegistry()
    reg.request("herta")
    assert reg.release("herta")["state"] == IDLE
    # 取り下げた後は承認できない
    with pytest.raises(PossessRejected):
        reg.approve("herta")


def test_no_double_possess() -> None:
    reg = PossessRegistry()
    reg.request("herta")
    reg.approve("herta")
    with pytest.raises(PossessRejected):
        reg.request("herta")


def test_approve_without_request_is_rejected() -> None:
    reg = PossessRegistry()
    with pytest.raises(PossessRejected) as exc:
        reg.approve("herta")
    assert exc.value.state == IDLE


def test_say_requires_active() -> None:
    reg = PossessRegistry()
    with pytest.raises(PossessRejected):
        reg.require_active("herta")

    reg.request("herta")
    with pytest.raises(PossessRejected):
        reg.require_active("herta")

    reg.approve("herta")
    reg.require_active("herta")  # ここだけ通る

    reg.release("herta")
    with pytest.raises(PossessRejected):
        reg.require_active("herta")


def test_states_are_per_persona() -> None:
    """1体を凭依しても、他の人形は idle のまま。"""
    reg = PossessRegistry()
    reg.request("herta")
    reg.approve("herta")
    assert reg.get("doll-001")["state"] == IDLE
