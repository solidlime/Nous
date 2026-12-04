"""画像生成の MCP 面（#225）。

旧ターン経路（``pipeline/inference.py``）を消すと、そこでモデルに渡していた
道具も消える。Pi 経路は MCP で届くので、ここに載せ替える。

## なぜ base64 を返さないか（実測）

ComfyUI の生成画像をそのまま返すと、768x768 の PNG で base64 が約 2.3MB、
4 枚で約 9MB になる。道具の結果はモデルの文脈に入るので、これは入らない。
そこで**保存先のパスと URL だけ**を返す。

Pi は ``read`` 道具でローカルの画像を開けるので、モデルはパスを受け取って
から自分で見ればよい。旧経路は画像をセッションに直接添付していたが、Pi 側の
``read`` で同じことができるため、内容は落ちない。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nous.api.mcp._envelope import ToolErrorCode, tool_error, tool_ok

if TYPE_CHECKING:
    from nous.application.use_cases import AppContext


async def _tool_image_generate(
    ctx: AppContext,
    persona: str,
    prompt: str,
    preset: str | None = None,
    n: int | None = None,
    self_portrait: bool = False,
    mode: str | None = None,
) -> str:
    """ComfyUI で画像を生成し、保存先を返す。base64 は返さない。

    ``prompt`` は必須。``preset`` は config の ``image_gen_presets`` のキー。
    ``n`` は 1〜4（範囲外はクランプ）。``self_portrait`` を真にすると config の
    ``image_gen_self_portrait_prompt`` を前置して自分の姿を描く。``mode`` は
    その構図（full_body / upper_body / face など）。

    戻り値の ``images[]`` には ``filename`` と ``url`` が入る。見るには
    ``read`` で ``filename`` を開く。
    """
    # 実装は builtin 側に一本化する（二重実装を作らない）。遅延 import は
    # builtin → nous.api.mcp.tools → ここ、の循環を避けるため。
    from nous.application.chat.tools.builtin import _handle_image_generate

    # ``ctx.config`` はペルソナの config.json が既にあるときしか埋まらない
    # （``AppContext.get`` の best-effort 経路）。作ったばかりのペルソナは
    # None なので、ここで正典の置き場から読む（無ければ既定を作って保存する）。
    # 読まないと「最初の1枚」だけが必ず失敗する。
    config = ctx.config
    if config is None:
        from nous.domain.config.chat_config import ChatConfigFileRepository

        config = ChatConfigFileRepository(str(ctx.settings.data_root)).get(persona)

    tool_input: dict[str, Any] = {"prompt": prompt}
    if preset is not None:
        tool_input["preset"] = preset
    if n is not None:
        tool_input["n"] = n
    if self_portrait:
        tool_input["self_portrait"] = True
    if mode is not None:
        tool_input["mode"] = mode

    result = await _handle_image_generate(ctx, config, tool_input)
    if result.get("status") != "success":
        return tool_error(ToolErrorCode.INTERNAL, str(result.get("message") or "画像生成に失敗した"))

    # base64 を落とす（上記の理由）。パスと URL だけで用は足りる。
    images = [{k: v for k, v in img.items() if k != "base64"} for img in (result.get("images") or [])]
    return tool_ok(
        {
            "message": result.get("message", ""),
            "images": images,
            "provider": result.get("provider"),
            "self_portrait": bool(result.get("self_portrait")),
            "note": "画像は filename のパスにある。見るには read で開く。",
        }
    )
