"""`/health` が動いている版を返すこと（kanban #203）。

2026-12-04 の見落とし: 本番は 11-30 のイメージのまま動いており、`#199` で
バックエンド選択を `turn_events` に一本化した修正が入っていなかった。
`NOUS_CHAT_BACKEND=pi` なのに自発ターンは旧経路を通っていたが、実行中の
プロセスに「どの版か」を尋ねる口が無かったので、誰も気づけなかった。
"""

from __future__ import annotations

import pytest

from nous.api.http.routers.persona.persona_health import _do_health

pytestmark = pytest.mark.unit


async def test_health_reports_build_sha(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOUS_BUILD_SHA", "deadbeefcafe1234")
    body = await _do_health()
    assert body["build"] == "deadbeefcafe1234"


async def test_health_build_sha_defaults_to_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    """焼かれていないイメージは `unknown`。空文字にしないのは、値が無いことと
    イメージが古いことを呼び手が見分けられるようにするため。"""
    monkeypatch.delenv("NOUS_BUILD_SHA", raising=False)
    body = await _do_health()
    assert body["build"] == "unknown"
