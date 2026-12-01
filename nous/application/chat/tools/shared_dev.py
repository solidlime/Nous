"""共有 sandbox（S6-1）のクライアント — manager の ``/shared/*`` を叩く。

契約は ``plans/2026-12-01-s6-1-shared-sandbox.md`` の「HTTP 契約」節が正。
URL・token の解決は :func:`sandbox_settings` と同源にする（規則を二重に持たない）。
失敗は必ず ``{"status": "error", "message": ...}`` で返し、例外は投げない
（既存の sandbox ツールと同じ契約）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx

from nous.application.chat.tools.sandbox import TIMEOUT_GRACE_SECONDS, TOKEN_HEADER, sandbox_settings

if TYPE_CHECKING:
    from nous.domain.config.chat_config import ChatConfig


class SharedDev:
    """manager の共有 sandbox API を叩くハンドル。"""

    def __init__(self, config: ChatConfig) -> None:
        self.config = config

    async def acquire(self, resource_key: str, actor: str, ttl_seconds: float | None = None) -> dict:
        """resource_key（例 ``worktree:demo``）の lease を取る。409 は ``http_status`` で判別する。"""
        body: dict = {"resource_key": str(resource_key or "").strip(), "actor": str(actor or "").strip()}
        if not body["resource_key"]:
            return {"status": "error", "message": "resource_key が空"}
        if not body["actor"]:
            return {"status": "error", "message": "actor が空"}
        if (ttl := _as_float(ttl_seconds)) is not None:
            body["ttl_seconds"] = ttl
        return await self._post("/shared/lease/acquire", body, 10.0)

    async def release(self, lease_id: str) -> dict:
        """lease を解放する（失効時のプロセスグループ kill も manager 側の責務）。"""
        if not str(lease_id or "").strip():
            return {"status": "error", "message": "lease_id が空"}
        return await self._post("/shared/lease/release", {"lease_id": str(lease_id)}, 10.0)

    async def exec(
        self,
        actor: str,
        command: str,
        lease_id: str,
        cwd: str | None = None,
        timeout_seconds: float | None = None,
    ) -> dict:
        """lease の下でコマンドを 1 回実行する（同期）。"""
        body = self._exec_body(actor, command, lease_id, cwd)
        if (failed := _body_error(body)) is not None:
            return failed
        limit = _as_float(timeout_seconds) or _as_float(getattr(self.config, "shell_timeout_seconds", 120)) or 120.0
        body["timeout_seconds"] = limit
        return await self._post("/shared/exec", body, limit)

    async def run(self, actor: str, command: str, lease_id: str, cwd: str | None = None) -> dict:
        """lease の下で独立プロセスグループとして起動する（失効時に kill される）。"""
        body = self._exec_body(actor, command, lease_id, cwd)
        if (failed := _body_error(body)) is not None:
            return failed
        return await self._post("/shared/run", body, 10.0)

    async def leases(self) -> dict:
        """現在の lease 一覧（resource_key / owner_id / expires_at）。"""
        return await self._get("/shared/leases", 10.0)

    async def status(self) -> dict:
        """共有コンテナの稼働状況（container / running / gid / actors）。"""
        return await self._get("/shared/status", 10.0)

    def _exec_body(self, actor: str, command: str, lease_id: str, cwd: str | None) -> dict:
        body: dict = {
            "actor": str(actor or "").strip(),
            "command": str(command or "").strip(),
            "lease_id": str(lease_id or "").strip(),
        }
        if cwd:
            body["cwd"] = str(cwd)
        return body

    async def _post(self, path: str, body: dict, timeout_seconds: float) -> dict:
        return await self._call("POST", path, timeout_seconds, json=body)

    async def _get(self, path: str, timeout_seconds: float) -> dict:
        return await self._call("GET", path, timeout_seconds)

    async def _call(self, method: str, path: str, timeout_seconds: float, **kwargs: Any) -> dict:
        _enabled, url, token = sandbox_settings(self.config)
        if not url:
            return {"status": "error", "message": "sandbox_manager_url is not configured"}
        if not token:
            return {"status": "error", "message": "sandbox_manager_token is not configured"}
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds + TIMEOUT_GRACE_SECONDS) as client:
                response = await client.request(method, f"{url}{path}", headers={TOKEN_HEADER: token}, **kwargs)
        except (httpx.HTTPError, ValueError) as exc:
            return {"status": "error", "message": f"sandbox-manager: {exc}"}
        if response.status_code != 200:
            # 409/403 はサーバーの detail（誰が握っているか・lease の状態）を捨てない。
            # 呼び出し側が busy を判別できるように HTTP ステータスを添える。
            return {
                "status": "error",
                "message": f"sandbox-manager: HTTP {response.status_code} {_detail(response)}".strip(),
                "http_status": response.status_code,
            }
        try:
            payload = response.json()
        except ValueError:
            return {"status": "error", "message": "sandbox-manager: invalid response"}
        if not isinstance(payload, dict):
            return {"status": "error", "message": "sandbox-manager: invalid response"}
        return payload


def _detail(response: httpx.Response) -> str:
    """エラー応答から読める説明だけ取り出す（message/detail、無ければ key=value を並べる）。"""
    try:
        payload = response.json()
    except ValueError:
        return response.text[:500]
    if isinstance(payload, dict):
        for key in ("message", "detail"):
            if payload.get(key):
                return str(payload[key])
        # 409 は {"status": "busy", "held_by": ..., "expires_at": ...} — 誰が握っているかを落とさない
        return " ".join(f"{k}={v}" for k, v in payload.items() if v)
    return str(payload)[:500]


def _as_float(value: object) -> float | None:
    """数値化できない値は None（例外を外に出さない — ツールは dict だけを返す契約）。"""
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _body_error(body: dict) -> dict | None:
    for field in ("actor", "command", "lease_id"):
        if not body[field]:
            return {"status": "error", "message": f"{field} が空"}
    return None


def shared_dev(config: ChatConfig) -> SharedDev | None:
    """共有 sandbox が使える設定ならハンドル、使えないなら None。"""
    enabled, url, _token = sandbox_settings(config)
    return SharedDev(config) if enabled and url else None
