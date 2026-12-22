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
import { lstatSync, readFileSync, readlinkSync } from "node:fs";
import { dirname, isAbsolute, join, resolve, sep } from "node:path";
import { homedir } from "node:os";
import { fileURLToPath } from "node:url";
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
  workdir?: string;
};

export type ApprovalPolicy = { allowAll: boolean; allowDirs: string[] };

/** 素の unknown を境界で落とす。壊れた入力は「毎回聞く」既定へ。 */
export function parsePolicy(raw: unknown): ApprovalPolicy {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    return { allowAll: false, allowDirs: [] };
  }
  const o = raw as Record<string, unknown>;
  const allowAll = o.allowAll === true;
  const allowDirs = Array.isArray(o.allowDirs)
    ? o.allowDirs.filter(
        (d): d is string =>
          typeof d === "string" && d.length > 0 && isAbsolute(d) && resolve(d) !== "/",
      )
    : [];
  return { allowAll, allowDirs };
}

function isWithin(child: string, base: string): boolean {
  return child === base || child.startsWith(base.endsWith(sep) ? base : base + sep);
}

const MAX_SYMLINK_DEPTH = 40;

/**
 * symlink をコンポーネント単位で潰した正規化パス。
 * 先頭から lstat し、symlink なら readlink の解決先＋残りセグメントを再帰的に解決する。
 * 存在しないセグメントはそのまま連結（dangling symlink もリンク先で解決される）。
 * 追跡深さ超過・循環は例外 → 呼び出し側で拒否扱い。
 */
function realpathSafe(p: string, depth = 0): string {
  if (depth > MAX_SYMLINK_DEPTH) throw new Error("symlink depth exceeded");
  if (!isAbsolute(p)) throw new Error("path is not absolute");
  const parts = p.split(sep).filter((s) => s.length > 0 && s !== ".");
  let cur = sep;
  let exists = true;
  for (let i = 0; i < parts.length; i++) {
    const part = parts[i];
    // ".." は字句的に先に潰さず、直前までの symlink を解決した後の cur に対して pop する
    // （/allowed/link/../x をカーネルと同じ順で /outside 側へ解決する）。
    if (part === "..") {
      cur = dirname(cur);
      continue;
    }
    const next = join(cur, part);
    let st: ReturnType<typeof lstatSync> | null = null;
    if (exists) {
      try {
        st = lstatSync(next);
      } catch {
        exists = false;
      }
    }
    if (st?.isSymbolicLink()) {
      const target = readlinkSync(next);
      const base = isAbsolute(target) ? target : `${cur}${sep}${target}`;
      return realpathSafe([base, ...parts.slice(i + 1)].join(sep), depth + 1);
    }
    cur = next;
  }
  return cur;
}

const UNICODE_SPACES = /[\u00A0\u2000-\u200A\u202F\u205F\u3000]/g;

/**
 * pi の resolveToCwd（dist/utils/paths.js の normalizePath + resolvePath）と同規則。
 * 1. Unicode 空白を半角スペースへ 2. 先頭 @ を落とす 3. ~ をホームへ展開
 * 4. file:// は fileURLToPath 5. 絶対はそのまま、相対は cwd 基準。
 * ".." は pi の resolvePath と同じく字句的に先に潰す（実書き込み先と一致させる）。
 * 解釈できない URL は null（呼び出し側で拒否）。
 */
export function resolveToolPath(input: string, cwd: string): string | null {
  let p = input.replace(UNICODE_SPACES, " ");
  if (p.startsWith("@")) p = p.slice(1);
  if (p === "~") p = homedir();
  else if (p.startsWith("~/")) p = join(homedir(), p.slice(2));
  if (/^file:\/\//.test(p)) {
    try {
      p = fileURLToPath(p);
    } catch {
      return null;
    }
  } else if (/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(p)) {
    return null;
  }
  if (isAbsolute(p)) return resolve(p);
  return resolve(cwd, p);
}

function targetDir(toolName: string, args: ToolArgs, cwd: string): string {
  const base = cwd || ".";
  if (toolName === "bash") {
    // bash はコマンド内容を検査しない。cwd が許可ディレクトリ内なら通る。
    return realpathSafe(base);
  }
  if (toolName === "delegate") {
    const wd = args.workdir === undefined ? base : resolveToolPath(args.workdir, base);
    if (wd === null) throw new Error("invalid workdir");
    return realpathSafe(wd);
  }
  if (
    toolName === "write_file" ||
    toolName === "edit_file" ||
    toolName === "write" ||
    toolName === "edit"
  ) {
    // 最終コンポーネントも symlink を追う（許可内のリンクが外部を指す場合を弾く）。
    // path 無しは cwd 基準（空文字を resolve すると親ディレクトリになるのを避ける）。
    if (args.path === undefined) return realpathSafe(base);
    const resolved = resolveToolPath(args.path, base);
    if (resolved === null) throw new Error("invalid path");
    return realpathSafe(resolved);
  }
  // apply_patch は path 引数を持たないので cwd 基準で判定する。
  return realpathSafe(base);
}

/** ポリシーがこの呼び出しを無承認で通すか。相対パスの基準は常に cwd。 */
export function isAllowedByPolicy(
  policy: ApprovalPolicy,
  toolName: string,
  args: ToolArgs,
  cwd: string,
): boolean {
  if (policy.allowAll === true) return true;
  try {
    const target = targetDir(toolName, args, cwd);
    return policy.allowDirs.some((d) => isWithin(target, realpathSafe(d)));
  } catch {
    return false; // symlink 循環などで解決不能なら拒否
  }
}

function policyFilePath(): string {
  return join(process.env.NOUS_PI_AGENT_DIR || "/data/pi/agent", "approval-policy.json");
}

/** 毎回ファイルを読む（小さいファイルなので mtime キャッシュは持たない）。壊れたら既定。 */
export function loadPolicy(): ApprovalPolicy {
  try {
    const raw = JSON.parse(readFileSync(policyFilePath(), "utf8"));
    return parsePolicy(raw);
  } catch {
    return { allowAll: false, allowDirs: [] };
  }
}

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
  const workdir = asText(a.workdir);
  if (command !== undefined) out.command = command;
  if (path !== undefined) out.path = path;
  if (prompt !== undefined) out.prompt = prompt;
  if (workdir !== undefined) out.workdir = workdir;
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

    const args = decodeToolArgs(event?.input);
    const cwd = String((ctx as { cwd?: string }).cwd ?? "");
    if (isAllowedByPolicy(loadPolicy(), toolName, args, cwd)) return;
    const detail = summarize(toolName, args);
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
