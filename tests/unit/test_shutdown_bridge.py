"""停止経路が pi RPC の子プロセスを畳むこと（カード #200）。

`shutdown_bridge()` は存在していたが、誰からも呼ばれていなかった。つまり
サーバーを止めても pi の子プロセスが残る。S6 で3回出た「緑だが経路の終端が
繋がっていない」型なので、`main._shutdown()` から呼ばれることを固定する。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import nous.main as main_mod
from nous.application.chat import pi_rpc_bridge

if TYPE_CHECKING:
    import pytest


def test_shutdown_closes_the_pi_rpc_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[int] = []

    async def fake_shutdown() -> None:
        called.append(1)

    monkeypatch.setattr(pi_rpc_bridge, "shutdown_bridge", fake_shutdown)

    class _Registry:
        @staticmethod
        async def close_all_async() -> None:
            return None

    # _shutdown は関数内 import なので、参照元ごと差し替える。
    monkeypatch.setattr("nous.application.use_cases.AppContextRegistry", _Registry)
    monkeypatch.setattr(main_mod, "_workers", [])

    main_mod._shutdown()

    assert called == [1], "停止時に pi RPC のブリッジが畳まれていない"


def test_bridge_failure_does_not_skip_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    """1工程の失敗で残りを飛ばさない（#081 の順序保証と同じ規則）。"""
    closed: list[int] = []

    async def boom() -> None:
        raise RuntimeError("bridge exploded")

    class _Registry:
        @staticmethod
        async def close_all_async() -> None:
            closed.append(1)

    monkeypatch.setattr(pi_rpc_bridge, "shutdown_bridge", boom)
    monkeypatch.setattr("nous.application.use_cases.AppContextRegistry", _Registry)
    monkeypatch.setattr(main_mod, "_workers", [])

    main_mod._shutdown()  # 例外を外へ出さない

    assert closed == [1]
