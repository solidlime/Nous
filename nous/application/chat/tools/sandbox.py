"""サンドボックス設定の解決（manager の URL / トークン / 有効判定）。

実際の exec は :mod:`nous.application.chat.tools.sandbox_shell` が担る。
ここに置いているのは、sandbox_shell と definitions の両方が参照するため。
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nous.domain.config.chat_config import ChatConfig

TOKEN_HEADER = "X-Sandbox-Token"
# manager 側の exec がタイムアウトを処理する間、こちらは少し長く待つ
TIMEOUT_GRACE_SECONDS = 10.0
_TRUE = {"1", "true", "yes", "on"}


def sandbox_settings(config: ChatConfig) -> tuple[bool, str, str]:
    """(enabled, url, token) を解決する。

    **優先順位は項目ごとに違う（意図的な非対称）**:

    - ``enabled``: 環境変数が優先 — 障害時のキルスイッチを 1 箇所で効かせる。
    - ``url``: config.json 優先、無ければ環境変数 — ペルソナ単位で別 manager に
      向ける用途を残す。
    - ``token``: 環境変数が優先、無ければ config.json — manager 側は
      ``NOUS_SANDBOX_MANAGER_TOKEN`` しか見ないので、**両者が同じ源から来ていなければ
      必ず 401 になる**。2026-12-06 の実測: 回転前の値が persona の config.json に
      残り（48 文字・hash 19d17e81…）、env（e262fba7…）を覆い隠して dev_workspace が
      「sandbox token mismatch」で全 op 落ちた。原因はエラー文からは見えない。
      よって秘密は deployment（env）を正とし、config は env が無い素の起動時の埋め草にする。
    """
    raw_enabled = os.environ.get("NOUS_SANDBOX_ENABLED", "").strip().lower()
    enabled = raw_enabled in _TRUE if raw_enabled else bool(getattr(config, "sandbox_enabled", False))
    url = str(getattr(config, "sandbox_manager_url", "") or os.environ.get("NOUS_SANDBOX_MANAGER_URL", ""))
    token = str(os.environ.get("NOUS_SANDBOX_MANAGER_TOKEN", "") or getattr(config, "sandbox_manager_token", ""))
    return enabled, url.rstrip("/"), token


def _exec_body(config: ChatConfig, persona: str, command: str, cwd: str | None) -> dict:
    """manager に送る本体を組み立てる。未設定の項目は manager の env に任せる。"""
    body: dict = {"persona": persona, "command": command}
    if cwd:
        body["cwd"] = str(cwd)
    for field, key in (
        ("sandbox_image", "image"),
        ("sandbox_network", "network"),
        ("sandbox_memory", "memory"),
    ):
        value = str(getattr(config, field, "") or "")
        if value:
            body[key] = value
    idle = getattr(config, "sandbox_idle_minutes", 0) or 0
    if idle > 0:
        body["idle_minutes"] = float(idle)
    body["timeout_seconds"] = float(getattr(config, "shell_timeout_seconds", 120))
    return body
