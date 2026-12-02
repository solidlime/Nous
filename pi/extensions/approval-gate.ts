// approval-gate.ts — 危険なツール実行を人間の承認で止める（#204 / 計画書 12.5.3）
//
// 隙間:
//   NOUS_CHAT_BACKEND=pi（本番の既定）では `request_approval` の呼び元が旧パイプライン
//   （inference.py）だけで、pi 経路のツール実行は誰にも止められずに走っていた。
//
// 継ぎ目:
//   Pi の `tool_call` フックは `{block, reason}` を返すとその呼び出しを止める。
//   人間への確認は `ctx.ui.confirm`（= extension_ui_request の confirm）で、これは
//   probe-dialog で往復を実測済みの経路。WebUI は dialog_request を受けて
//   POST /api/chat/{p}/dialog で答える。
//
// 範囲（計画書 12.5.3「危険操作の承認点」）:
//   判定は approval-policy.ts。書き込み・削除・シェル・外部送信に限り、読み取りは通す。
//
// タイムアウト:
//   ここでは持たない。橋（pi_rpc_bridge）が DIALOG_TIMEOUT（既定 120 秒）で
//   キャンセルし、`confirmed: false` が返る = deny。旧画面 turn.js の 120 秒と同値。
//
// 不変条件:
//   - 承認応答が得られないとき（UI 無し・例外）は **deny**。通すのは明示の「はい」だけ。
//   - NOUS_APPROVAL_GATE=off で切れる。dev ワーカーのターンは off にする
//     （あちらは #190 の diff 承認キューが後段で受ける。二重に止めない）。
import type {
  ExtensionAPI,
  ExtensionContext,
} from "@earendil-works/pi-coding-agent";

import { decodeToolArgs, needsApproval, summarize } from "./approval-policy";

export default function (pi: ExtensionAPI) {
  if (process.env.NOUS_APPROVAL_GATE === "off") return;

  pi.on("tool_call", async (event: any, ctx: ExtensionContext) => {
    const toolName = String(event?.toolName ?? "");
    if (!needsApproval(toolName)) return;

    const detail = summarize(toolName, decodeToolArgs(event?.input));
    if (!ctx.hasUI) {
      return { block: true, reason: `承認 UI がありません（${toolName}）` };
    }
    let ok = false;
    try {
      ok = await ctx.ui.confirm(
        `実行してよい？ ${toolName}`,
        detail || "(引数なし)",
      );
    } catch (err) {
      // 例外・タイムアウトは拒否（勝手に実行しない）。
      return {
        block: true,
        reason: `承認の取得に失敗: ${(err as Error)?.message ?? String(err)}`,
      };
    }
    if (ok === true) return;
    return { block: true, reason: `ユーザーが承認しなかった（${toolName}）` };
  });
}
