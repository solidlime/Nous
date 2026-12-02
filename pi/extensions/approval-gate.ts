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
//   書き込み・削除・シェル・外部送信に限る。読み取りは素通し（全部止めると自律性が死ぬ）。
//
// タイムアウト:
//   ここでは持たない。橋（pi_rpc_bridge）が DIALOG_TIMEOUT（既定 120 秒）で
//   キャンセルし、`confirmed: false` が返る = deny。旧画面 turn.js の 120 秒と同値。
//
// 不変条件:
//   - 承認応答が得られないとき（UI 無し・例外）は **deny**。通すのは明示の「はい」だけ。
//   - NOUS_APPROVAL_GATE=off で切れる。dev ワーカーのターンは off にする
//     （あちらは #190 の diff 承認キューが後段で受ける。二重に止めない）。
//   - **このディレクトリの .ts は全部拡張として読まれる**（default の factory が無いと
//     "does not export a valid factory function" でロードが壊れる）。だから判定関数も
//     このファイルに同居させる。分けるなら `extensions/lib/` のような別階層へ。
import type {
  ExtensionAPI,
  ExtensionContext,
} from "@earendil-works/pi-coding-agent";

// 承認が要るツール。nous/application/chat/tools/approval.py の
// APPROVAL_REQUIRED_TOOLS と同じ集合を保つ（pi 側は TS なので共有できない）。
export const DANGEROUS: ReadonlySet<string> = new Set([
  "bash",
  "write_file",
  "edit_file",
  "delegate",
  "write",
  "edit",
  "apply_patch",
]);

// 明示的に通す読み取り系。既知の危険だけ止める。
export const READ_ONLY: ReadonlySet<string> = new Set([
  "read_file",
  "read",
  "grep",
  "find",
  "ls",
  "glob",
  "web_search",
  "fetch_content",
  "symbol_search",
]);

/** 承認が要るか。読み取りは通し、危険なものは止める。 */
export function needsApproval(toolName: string): boolean {
  if (READ_ONLY.has(toolName)) return false;
  return DANGEROUS.has(toolName);
}

/** ツール引数のうち、ダイアログに出す分だけを取り出した形。 */
export type ToolArgs = {
  command?: string;
  path?: string;
  prompt?: string;
};

function asText(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined;
}

/** 境界（pi の tool_call）で unknown を既知の形へ落とす。ここだけが unknown を見る。 */
export function decodeToolArgs(raw: unknown): ToolArgs {
  if (raw === null || typeof raw !== "object") return {};
  const a: Record<string, unknown> = raw as Record<string, unknown>;
  const out: ToolArgs = {};
  const command = asText(a.command);
  const path = asText(a.path) ?? asText(a.file_path);
  const prompt = asText(a.prompt) ?? asText(a.pattern);
  if (command !== undefined) out.command = command;
  if (path !== undefined) out.path = path;
  if (prompt !== undefined) out.prompt = prompt;
  return out;
}

/** 承認ダイアログに出す1行。長い本文は切る（SSE と UI を重くしない）。 */
export function summarize(toolName: string, args: ToolArgs): string {
  const raw = toolName === "bash" ? args.command : (args.path ?? args.prompt);
  const text = raw ?? Object.values(args).join(" ");
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > 200 ? `${flat.slice(0, 200)}…` : flat;
}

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
