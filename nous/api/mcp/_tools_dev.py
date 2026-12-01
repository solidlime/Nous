"""共有 sandbox（S6-1）のモデル向けツール実装 — dev_workspace.

MCP 面と builtin 面が共用する。actor は必ず persona（引数で受け取らない）:
他人の lease を掴めないことが lease の意味そのもの。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nous.api.mcp._envelope import ToolErrorCode, tool_error, tool_ok
from nous.application.chat.tools.shared_dev import shared_dev

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext
    from nous.domain.config.chat_config import ChatConfig

#: cwd 未指定時の作業ディレクトリ（manager の layout の共有ワークスペース）。
DEFAULT_CWD = "/workspace"

OPS = ("lease", "release", "exec", "run", "status", "list")


def _live_config(ctx: AppContext, persona: str) -> ChatConfig | None:
    """config.json を読み直す。``ctx.config`` は起動時の写しで、WebUI の保存を反映しない。

    実測（テストスタック）: 保存後の ``ctx.config.sandbox_enabled`` は True のままでも、
    AppContext が設定保存より先に作られたペルソナでは古い値を持ち続け、``dev_workspace`` が
    「sandbox-manager が未設定」で弾かれた。WikiWorker と同じくファイルを優先する。
    """
    try:
        from nous.config.settings import get_settings
        from nous.domain.config.chat_config import ChatConfigFileRepository

        return ChatConfigFileRepository(str(get_settings().data_root)).get(persona)
    except Exception:
        return ctx.config


async def _tool_dev_workspace(
    ctx: AppContext,
    persona: str,
    op: str,
    resource_key: str = "",
    command: str = "",
    cwd: str = "",
    lease_id: str = "",
    ttl_seconds: float = 0.0,
) -> str:
    """共有 sandbox の lease / 実行 / 状況照会。op は lease|release|exec|run|status|list。

    ``lease`` は resource_key（例 ``worktree:demo``）を排他で取る。409 なら誰かが握っている
    （error.code は DUPLICATE、http_status に 409）。``exec``/``run`` は lease_id 必須で、
    lease が無い・他人のもの・期限切れは 403。actor は persona 固定なので他人の lease は使えない。
    """
    config = _live_config(ctx, persona)
    if config is None:
        return tool_error(
            ToolErrorCode.VALIDATION_ERROR,
            "sandbox-manager が未設定（sandbox_enabled / sandbox_manager_url を設定すること）",
        )
    dev = shared_dev(config)
    if dev is None:
        return tool_error(
            ToolErrorCode.VALIDATION_ERROR,
            "sandbox-manager が未設定（sandbox_enabled / sandbox_manager_url を設定すること）",
        )
    workdir = cwd.strip() or DEFAULT_CWD
    if op == "lease":
        result = await dev.acquire(resource_key, persona, ttl_seconds or None)
    elif op == "release":
        result = await dev.release(lease_id)
    elif op == "exec":
        result = await dev.exec(persona, command, lease_id, workdir)
    elif op == "run":
        result = await dev.run(persona, command, lease_id, workdir)
    elif op == "status":
        result = await dev.status()
    elif op == "list":
        result = await dev.leases()
    else:
        return tool_error(ToolErrorCode.VALIDATION_ERROR, f"op が不正: {op}（{'|'.join(OPS)}）")
    return _envelope(result, op)


def _envelope(result: dict[str, Any], op: str) -> str:
    """クライアントの ``{"status": "error"}`` を envelope に写す（例外は投げない）。

    ``exit_code`` を持つ応答は「コマンドが走って非0で終わった」であってツールの失敗では
    ない。潰すと stderr が消え、モデルは理由を見ないまま推測で書き換える（実測: pytest が
    無いことを ``No module named pytest`` から読めず、INTERNAL だけを受け取って
    「pytest 未検証のまま確定する」選択肢を並べ始めた）。
    """
    if result.get("status") == "error" and "exit_code" not in result:
        status = result.get("http_status")
        if status == 409:
            code = ToolErrorCode.DUPLICATE
        elif status == 403:
            code = ToolErrorCode.VALIDATION_ERROR
        else:
            code = ToolErrorCode.INTERNAL
        meta = {"http_status": status} if status else {}
        return tool_error(code, str(result.get("message") or "sandbox-manager: failure"), op=op, **meta)
    return tool_ok(result, op=op)


__all__ = ["DEFAULT_CWD", "OPS", "_live_config", "_tool_dev_workspace"]
