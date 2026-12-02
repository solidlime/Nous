"""共有ブラウザ（S6-6）のクライアント — manager の ``/browser/*`` を叩く。

契約は ``plans/2026-12-02-s6-6-shared-browser.md`` と ``nous/services/shared_browser.py`` が正。
URL・token の解決と通信の作法は :class:`SharedDev` と同一なので、**通信層をそれに委ねる**
（規則を二重に持たない）。継承にしないのは、``acquire``/``release`` の意味が共有 sandbox と
違うため（引数の数も違う）——上書きすると呼び出し側が取り違える。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nous.application.chat.tools.shared_dev import SharedDev, _as_float

if TYPE_CHECKING:
    from nous.domain.config.chat_config import ChatConfig


class SharedBrowser:
    """共有ブラウザの lease と CDP エンドポイントを扱うハンドル。"""

    def __init__(self, config: ChatConfig) -> None:
        self._dev = SharedDev(config)

    async def acquire(self, actor: str, profile: str = "default", ttl_seconds: float | None = None) -> dict:
        """lease を取り、操作できる CDP の URL を受け取る。

        ``profile`` は**認証状態の単位**。用途（仕事用・私用）ごとに分けると cookie が
        混ざらない。同じ profile は同時に1 actor しか持てない（409 = busy）。
        """
        body: dict[str, Any] = {"actor": str(actor or "").strip(), "resource_key": str(profile or "default")}
        if not body["actor"]:
            return {"status": "error", "message": "actor が空"}
        if (ttl := _as_float(ttl_seconds)) is not None:
            body["ttl_seconds"] = ttl
        # 起動を待つので既定より長めに取る（起動失敗でも 15 秒で返る）。
        return await self._dev._post("/browser/lease/acquire", body, 60.0)

    async def release(self, lease_id: str, actor: str) -> dict:
        """lease を返す（ブラウザの停止も manager 側の責務）。"""
        if not str(lease_id or "").strip():
            return {"status": "error", "message": "lease_id が空"}
        return await self._dev._post("/browser/lease/release", {"lease_id": str(lease_id), "actor": str(actor)}, 30.0)

    async def leases(self) -> dict:
        return await self._dev._get("/browser/leases", 10.0)

    async def status(self) -> dict:
        return await self._dev._get("/browser/status", 10.0)
