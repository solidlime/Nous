// probe-dialog.ts — 拡張UI（select/confirm/input/editor）を実機で一度出すだけの検証用プローブ
//
// 目的:
//   S5 フェーズ0の「extension_ui_request → WebUI → POST /api/chat/{p}/dialog → Pi 再開」往復を
//   実機で通す。ダイアログを出す拡張が1つも入っていないと、この経路は一度も実行されない。
//
// 不変条件:
//   - 副作用を持たない。値を返すだけで、ファイルも記憶も書かない。
//   - 例外を投げない（全ハンドラ try/catch）。
//   - 本番の会話で呼ばれても困らないよう、ツール名に probe_ を付け description で検証用と明示する。
//   - 使い終わったらこのファイルを消せば自動探索されない（他への依存なし）。
//   - 既定では**何も登録しない**。NOUS_PROBE_DIALOG=1 のときだけ道具を出す。
//     イメージには焼かれるが、モデルの道具一覧には env を入れない限り現れない。
import { Type } from "typebox";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

export default function (pi: ExtensionAPI) {
  if (process.env.NOUS_PROBE_DIALOG !== "1") return;

  pi.registerTool({
    name: "probe_dialog",
    label: "Probe Dialog",
    description:
      "検証用プローブ。WebUI の拡張UI往復を確かめるため、ユーザーに select/confirm/input/editor を1つ出す。値はそのまま返すだけで副作用はない。",
    parameters: Type.Object({
      method: Type.Union([Type.Literal("select"), Type.Literal("confirm"), Type.Literal("input"), Type.Literal("editor")]),
      title: Type.Optional(Type.String()),
      message: Type.Optional(Type.String()),
    }),

    async execute(_toolCallId, params, _signal, _onUpdate, ctx: ExtensionContext) {
      const title = params.title ?? "probe";
      try {
        if (!ctx.hasUI) return { content: [{ type: "text", text: "hasUI=false" }], details: {} };
        const method = params.method;
        if (method === "select") {
          // 選択肢は固定。何が返ったかをそのまま報告する。
          const picked = await ctx.ui.select(title, ["A: 模擬宇宙", "B: 人形"]);
          return { content: [{ type: "text", text: `select → ${JSON.stringify(picked)}` }], details: { picked } };
        }
        if (method === "confirm") {
          const ok = await ctx.ui.confirm(title, params.message ?? "よろしい？");
          return { content: [{ type: "text", text: `confirm → ${ok === undefined ? "undefined" : ok}` }], details: { ok } };
        }
        if (method === "input") {
          const text = await ctx.ui.input(title, params.message ?? "");
          return { content: [{ type: "text", text: `input → ${JSON.stringify(text)}` }], details: { text } };
        }
        const text = await ctx.ui.editor(title, params.message ?? "");
        return { content: [{ type: "text", text: `editor → ${JSON.stringify(text)}` }], details: { text } };
      } catch (err) {
        return { content: [{ type: "text", text: `probe failed: ${(err as Error)?.message ?? String(err)}` }], details: {} };
      }
    },
  });
}
