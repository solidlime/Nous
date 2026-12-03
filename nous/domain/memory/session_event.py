"""互換の再輸出。定義は ``nous.models.session`` に移した（S4 / kanban #206）。

新しいコードは ``from nous.models import SessionEvent`` を使う。

このファイルは import 経路の互換のためだけに残している。
"""

from __future__ import annotations

from nous.models.session import SessionEvent

__all__ = ["SessionEvent"]
