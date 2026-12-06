"""凭依(possess)の状態機械（S6-3/S6-4、kanban #253）。

人間が「次の発話をエージェントとして注入する」ための最小の遷移だけを持つ::

    idle --request--> requested --approve--> active --release--> idle
    requested --release--> idle          （取り下げ）
    active --request--> 拒否             （二重凭依を作らない）

状態はプロセス内に持つ。凭依は「今このターン」のための一時状態で、再起動を跨いで
有効なものではない——永続化すると、落ちたサーバーが「誰かに凭依されたまま」で戻る。

注入の実行（:meth:`PossessRegistry.say`）はここではやらない。HTTP 層が台帳の窓へ
追記する。このクラスは「注入してよい状態か」だけを判定する。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

IDLE, REQUESTED, ACTIVE = "idle", "requested", "active"
STATES = (IDLE, REQUESTED, ACTIVE)


class PossessRejected(RuntimeError):  # noqa: N818 — inbox の InboxRejected と同じ語彙に揃える
    """遷移の前提を満たさない。理由は日本語で持ち、呼び元はそのまま画面に出す。"""

    def __init__(self, message: str, *, state: str) -> None:
        super().__init__(message)
        self.state = state


@dataclass
class _Slot:
    state: str = IDLE
    note: str = ""
    #: 依頼・承認の履歴（新しい順は持たない。append のみ）。
    history: list[str] = field(default_factory=list)

    def view(self) -> dict[str, Any]:
        return {"state": self.state, "note": self.note, "history": list(self.history)}


class PossessRegistry:
    """ペルソナごとの凭依状態。"""

    def __init__(self) -> None:
        self._slots: dict[str, _Slot] = {}

    def _slot(self, persona: str) -> _Slot:
        return self._slots.setdefault(persona, _Slot())

    def get(self, persona: str) -> dict[str, Any]:
        return self._slot(persona).view()

    def request(self, persona: str, note: str = "") -> dict[str, Any]:
        slot = self._slot(persona)
        if slot.state == ACTIVE:
            raise PossessRejected("既に凭依中。解除してから依頼する。", state=slot.state)
        if slot.state == REQUESTED:
            # 同じ依頼の押し直しは成功として扱う（二重送信で画面が詰まらない）。
            return slot.view()
        slot.state = REQUESTED
        slot.note = note
        slot.history.append(f"request: {note}".strip())
        return slot.view()

    def approve(self, persona: str) -> dict[str, Any]:
        slot = self._slot(persona)
        if slot.state != REQUESTED:
            raise PossessRejected(
                "依頼が無い（先に凭依を依頼する）。" if slot.state == IDLE else "既に凭依中。",
                state=slot.state,
            )
        slot.state = ACTIVE
        slot.history.append("approve")
        return slot.view()

    def release(self, persona: str) -> dict[str, Any]:
        slot = self._slot(persona)
        if slot.state == IDLE:
            # 解除の押し直しは成功（多重解除で画面が詰まらない）。
            return slot.view()
        slot.state = IDLE
        slot.note = ""
        slot.history.append("release")
        return slot.view()

    def require_active(self, persona: str) -> None:
        """注入してよい状態かを確かめる。``say`` の入口で呼ぶ。"""
        slot = self._slot(persona)
        if slot.state != ACTIVE:
            raise PossessRejected("凭依していない（依頼→承認が要る）。", state=slot.state)


_registry = PossessRegistry()


def get_possess() -> PossessRegistry:
    return _registry
