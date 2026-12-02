// approval-policy.ts — 承認が要るかの判定と、ダイアログに出す1行（副作用なし・テスト対象）
//
// Pi に依存させない。拡張の本体（approval-gate.ts）はフックの配線だけにする。
// vitest の include は `extensions/**/*.test.ts` なので、判定はここに置く。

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

// 明示的に通す読み取り系。未知のツールは承認（安全側）。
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

/** 承認が要るか。読み取りは通し、危険なものは止める。未知は通す（既知の危険だけ止める）。 */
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

/** 境界（pi の tool_call）で `unknown` を既知の形へ落とす。ここだけが unknown を見る。 */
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
