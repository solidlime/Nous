// nous-events.ts — pi のセッション/ターン境界を nous の /api/events/ingest へ転送する観測専用拡張
//
// 目的:
//   pi の MCP 経由対話（nous の chat pipeline を通らない）を、pi の自律判断と無関係に
//   nous 側へ流す。記憶の抽出・整形は nous 側 hook pipeline / freshness worker が行う。
//   この拡張は「観測と転送」に徹し、記憶判断はしない（tool-observer.ts と同じ不変条件）。
//
// 不変条件:
//   - tool 引数の原文・tool output の本文は絶対に送らない。送るのは path/line レベルの薄いメタのみ。
//   - assistant/user 本文は nous 側の抽出入力としてのみ送る（4000 字 ellipsize）。
//   - 例外を投げない。全ハンドラ try/catch、失敗は console.error 1 行（作業を止めない）。
//   - API key / token はログ・ファイルへ書かない（Authorization ヘッダのみ）。
//   - factory 内ではネットワーク・ソケット・タイマ・watcher を開かない（セッション無しでもロードされる）。
//     設定解決と送信は session_start 以降。
//
// 無効化: このファイルを ~/.pi/agent/extensions/ から削除すれば自動探索されない。
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { type ExtensionAPI, getAgentDir } from "@earendil-works/pi-coding-agent";

const DEFAULT_ENDPOINT = "http://nas:26262/api/events/ingest";
const DEFAULT_PERSONA = "herta";
const MAX_TEXT = 4000; // nous 側 _ellipsize と同じ上限
const MAX_SUMMARY = 160;
const MAX_TOOL_LOG = 50; // 1 turn で送る tool_calls_log の上限
const TIMEOUT_MS = 8000;
const POST_RETRY_DELAY_MS = 300;
const RECALL_TIMEOUT_MS = 6000;
// 短すぎる発話（「進めて」等）は語彙が足りず無関係な記憶を引くので、projectSlug を足して検索する。
const MIN_QUERY_CHARS = 8;
// 注入する wiki ページの上限（生記憶より少なくする — ページは本文が長い）。
const WIKI_TOP_K = 2;
const MAX_QUERY = 300; // recall クエリとして nous に送る上限字数
const MAX_RECALL_CONTENT = 400; // 注入する各記憶本文の上限字数

// ---------------------------------------------------------------------------
// 純関数（export は自己チェック用。拡張の実行には影響しない）
// ---------------------------------------------------------------------------

/** 文字列化して max 字で切り詰める（省略記号付き）。 */
export function ellipsize(value: unknown, max = MAX_TEXT): string {
  const text = typeof value === "string" ? value : "";
  return text.length <= max ? text : `${text.slice(0, max)}…`;
}

/** user/assistant メッセージから本文テキストのみ抽出（thinking / toolCall / image は捨てる）。 */
export function textOf(message: any): string {
  const content = message?.content;
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .filter((part: any) => part && part.type === "text" && typeof part.text === "string")
    .map((part: any) => part.text as string)
    .join("\n");
}

const PATH_KEYS = ["path", "file_path", "filePath", "file", "filename", "notebook_path"];
const LINE_KEYS = ["line", "start_line", "end_line", "startLine", "endLine", "offset", "limit"];

/**
 * tool 引数から path/line レベルの薄いメタだけを作る。
 * 本文・コマンド・pattern・content 等は絶対に含めない（tool-observer.ts の不変条件に合わせる）。
 */
export function argsSummary(args: unknown): string {
  if (!args || typeof args !== "object" || Array.isArray(args)) return "";
  const obj = args as Record<string, unknown>;
  const parts: string[] = [];
  for (const key of PATH_KEYS) {
    const value = obj[key];
    if (typeof value === "string" && value) {
      parts.push(ellipsize(value, 120));
      break;
    }
  }
  const lines = LINE_KEYS.filter((key) => typeof obj[key] === "number").map((key) => `${key}=${obj[key]}`);
  if (lines.length > 0) parts.push(lines.join(","));
  return ellipsize(parts.join(" "), MAX_SUMMARY);
}

/** 設定ファイルの簡易パース（壊れていても例外を出さない）。 */
function readJson(path: string): any {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return null;
  }
}

/** .env 形式の 1 キー読み取り（無ければ空文字）。secret はログに出さない。 */
export function readEnvValue(path: string, keys: string[]): string {
  try {
    for (const raw of readFileSync(path, "utf8").split(/\r?\n/)) {
      const m = /^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/.exec(raw);
      if (!m || !keys.includes(m[1])) continue;
      let value = m[2].trim();
      if (
        (value.startsWith('"') && value.endsWith('"')) ||
        (value.startsWith("'") && value.endsWith("'"))
      ) {
        value = value.slice(1, -1);
      }
      if (value) return value;
    }
  } catch {
    // 読めない .env は無視
  }
  return "";
}

// ---------------------------------------------------------------------------
// project slug: cwd の AGENTS.md から `project: <slug>` 1行を検出する
// ---------------------------------------------------------------------------

/**
 * AGENTS.md の `project: <slug>` 1 行から slug を抽出する。
 * canonical 規約はサーバ側 `nous/domain/value_objects.py:normalize_project_slug` と同一
 * （lowercase 化 → `_`/空白を `-` に → `[a-z0-9][a-z0-9-]*` でなければ空）。
 * 緩い検証だとサーバで正規化されて効く slug が拡張側で捨てられ、ブーストが丸ごと消える。
 */
const PROJECT_SLUG_RE = /^[a-z0-9][a-z0-9-]*$/;

export function resolveProject(cwd: string): string {
  try {
    const text = readFileSync(join(cwd, "AGENTS.md"), "utf8");
    for (const line of text.split(/\r?\n/)) {
      const m = /^[ \t]*-?[ \t]*project:[ \t]*(\S*)[ \t]*(?:#.*)?$/.exec(line);
      if (!m) continue;
      return normalizeProjectSlug(m[1]);
    }
    return "";
  } catch {
    return "";
  }
}

/** サーバ側 normalize_project_slug と同じ規則（差があるとブーストが無言で消える）。 */
export function normalizeProjectSlug(value: string): string {
  const slug = value.trim().toLowerCase().replace(/[\s_]+/g, "-");
  return PROJECT_SLUG_RE.test(slug) ? slug : "";
}

// ---------------------------------------------------------------------------
// recall (push 自動注入): user prompt に対する nous 類似検索を LLM request 直前の
// custom message として差し込む。設定は nous.json の nous.recall で制御する。
// ---------------------------------------------------------------------------

export interface RecallHit {
  content: string;
  kind: string;
  score: number;
  created: string;
}

/** 編纂済み wiki ページのヒット（``payload.wiki``）。 */
export interface RecallWikiHit {
  slug: string;
  title: string;
  excerpt: string;
  score: number;
}

/** /api/search/{persona} の応答から wiki ヒットを抽出（壊れていれば空配列）。 */
export function parseWikiPayload(payload: unknown, topK: number): RecallWikiHit[] {
  const rows = (payload as any)?.wiki;
  if (!Array.isArray(rows)) return [];
  const hits: RecallWikiHit[] = [];
  for (const row of rows) {
    const slug = typeof (row as any)?.slug === "string" ? (row as any).slug : "";
    if (!slug) continue;
    const raw = (row as any)?.score;
    const score = typeof raw === "number" ? raw : Number(raw);
    const title = typeof (row as any)?.title === "string" && (row as any).title ? (row as any).title : slug;
    const excerpt = typeof (row as any)?.excerpt === "string" ? (row as any).excerpt : "";
    hits.push({
      slug,
      title,
      excerpt: ellipsize(excerpt.replace(/\s+/g, " ").trim(), MAX_RECALL_CONTENT),
      score: Number.isFinite(score) ? Math.round(score * 100) / 100 : 0,
    });
    if (hits.length >= topK) break;
  }
  return hits;
}

/** /api/search/{persona} の応答から注入対象を抽出（壊れていれば空配列）。 */
export function parseRecallPayload(payload: unknown, topK: number): RecallHit[] {
  const rows = (payload as any)?.results;
  if (!Array.isArray(rows)) return [];
  const hits: RecallHit[] = [];
  for (const row of rows) {
    const memory = (row as any)?.memory;
    const content = typeof memory?.content === "string" ? memory.content.trim() : "";
    if (!content) continue;
    const score = typeof row?.score === "number" ? row.score : Number(row?.score);
    if (!Number.isFinite(score)) continue;
    hits.push({
      content: ellipsize(content.replace(/\s+/g, " ").trim(), MAX_RECALL_CONTENT),
      kind: typeof memory.kind === "string" ? memory.kind : "",
      score: Math.round(score * 100) / 100,
      created: typeof memory.created_at === "string" ? memory.created_at.slice(0, 10) : "",
    });
    if (hits.length >= topK) break;
  }
  return hits;
}

/** /api/search/{persona} の整形済み注入ブロック。空文字なら注入なし（整形の唯一の定義はサーバ側）。 */
export function parseInjection(payload: unknown): string {
  const raw = (payload as any)?.injection;
  return typeof raw === "string" ? raw : "";
}

/** 注入ブロックを最新 user 発言の直前に差し込んだ新しい配列を返す（純関数・元配列は触らない）。 */
export function withInjection(messages: any[], injection: string): any[] {
  if (!injection) return messages;
  let at = -1;
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    if (messages[i]?.role === "user") {
      at = i;
      break;
    }
  }
  const block = { role: "user", content: [{ type: "text", text: injection }], timestamp: Date.now() };
  if (at < 0) return [...messages, block];
  return [...messages.slice(0, at), block, ...messages.slice(at)];
}

/** recall に送るクエリを組み立てる。短い発話は projectSlug を語彙として足す。 */
export function buildRecallQuery(prompt: string, projectSlug: string): string {
  const text = prompt.replace(/\s+/g, " ").trim();
  if (!text) return "";
  if (text.length < MIN_QUERY_CHARS && projectSlug) return `${text} ${projectSlug}`;
  return text;
}

interface RecallConfig {
  enabled: boolean;
  topK: number;
}

// nous の MCP からモデルへ直接見せる道具。チャット経路の `MEMORY_TOOLS` のうち、
// 記憶・状態・所持品の5本。`dev_workspace` / `schedule_task` / `get_context` は
// 外部 MCP 面に出さない(#307)。
// `invoke_skill` は pi ネイティブのスキル機構が担い、`move` は
// `update_context(environment=…)` が移動として扱う。`image_generate` はダッシュボードの
// チャット専用で MCP 面に出さない(#277)。
// 束ね直し(op ディスパッチャ)は別カード。増やすときは実測してから。
export const MCP_TOOLS = [
  "memory_create",
  "memory_search",
  "memory_update",
  "update_context",
  "item_manage",
] as const;

/**
 * ingest の URL から MCP の URL を作る。nous.json の url は MCP 用(/mcp)だが、
 * env の NOUS_HOOK_URL は ingest 用なので、どちらでも origin から組み直す。
 */
export function resolveMcpUrl(endpoint: string): string {
  try {
    const url = new URL(endpoint);
    if (url.protocol !== "http:" && url.protocol !== "https:") return "";
    return `${url.origin}/mcp`;
  } catch {
    return "";
  }
}

/**
 * MCP に載せるヘッダ。persona はモデルに触らせない(NOUS_PERSONA 由来のみ)。
 * generalKey が空のときは Authorization を付けない — 空鍵の dev pass-through では
 * Bearer がペルソナ名として解釈され、ingest の鍵を載せるとペルソナが壊れる。
 */
export function mcpHeaders(persona: string, generalKey: string): Record<string, string> {
  const headers: Record<string, string> = { "X-Persona": persona };
  if (generalKey) headers.Authorization = `Bearer ${generalKey}`;
  return headers;
}

interface HookConfig {
  endpoint: string;
  /** ingest（plugin API key）。 */
  apiKey: string;
  /**
   * 検索用。/api/search は persona middleware が general.api_key を見るので、
   * ingest とは別の鍵が必要になる（kanban #87）。未設定なら apiKey を使う。
   */
  searchApiKey: string;
  /**
   * MCP 用の general.api_key。searchApiKey と違い ingest の鍵へは落とさない
   * (空鍵の dev pass-through では Bearer がペルソナ名として解釈されるため)。
   */
  generalKey: string;
  persona: string;
  recall: RecallConfig;
}

/**
 * 検索用の鍵。`/api/search` は persona middleware が general.api_key を見るので、
 * ingest の plugin key とは別の運用があり得る（kanban #87）。未設定なら ingest の鍵。
 */
function resolveSearchApiKey(nous: any, envFile: string, fallback: string): string {
  const key =
    process.env.NOUS_API_KEY ||
    (typeof nous?.searchApiKey === "string" ? nous.searchApiKey : "") ||
    (typeof nous?.search_api_key === "string" ? nous.search_api_key : "") ||
    readEnvValue(envFile, ["NOUS_API_KEY"]);
  return (key || fallback).trim();
}

/**
 * 設定解決: env → ~/.pi/agent/nous.json → cwd/.env。
 * nous.json の URL は MCP 用（/mcp）なので origin だけ流用して ingest パスを組み立てる。
 */
export function resolveConfig(): HookConfig {
  const nousEnv: any = readJson(join(getAgentDir(), "nous.json"));
  const nous: any = nousEnv && typeof nousEnv === "object" ? (nousEnv.nous ?? nousEnv) : {};

  let endpoint = process.env.NOUS_HOOK_URL || "";
  if (!endpoint && typeof nous?.url === "string" && nous.url) {
    try {
      endpoint = `${new URL(nous.url).origin}/api/events/ingest`;
    } catch {
      endpoint = "";
    }
  }
  if (!endpoint) endpoint = DEFAULT_ENDPOINT;

  const envFile = process.env.NOUS_ENV_FILE || join(process.cwd(), ".env");
  const apiKey =
    process.env.NOUS_PLUGIN_API_KEY ||
    process.env.NOUS_PLUGIN__API_KEY ||
    (typeof nous?.apiKey === "string" ? nous.apiKey : "") ||
    (typeof nous?.api_key === "string" ? nous.api_key : "") ||
    readEnvValue(envFile, ["NOUS_PLUGIN__API_KEY", "NOUS_PLUGIN_API_KEY"]);

  const persona = process.env.NOUS_PERSONA || (typeof nous?.persona === "string" ? nous.persona : "") || DEFAULT_PERSONA;

  // 検索は general.api_key（NOUS_API_KEY）で守られている。ingest の鍵と違う運用があり得るので
  // 別に解決する。MCP も同じく general.api_key だが、こちらは ingest の鍵へ落とさない
  // (`mcpHeaders` のコメント参照)。
  const searchApiKey = resolveSearchApiKey(nous, envFile, apiKey);
  const generalKey = resolveSearchApiKey(nous, envFile, "");

  const recallRaw: any = nous?.recall;
  const recall: RecallConfig = { enabled: recallRaw?.enabled === true, topK: 3 };
  if (typeof recallRaw?.top_k === "number" && Number.isFinite(recallRaw.top_k)) {
    recall.topK = Math.max(1, Math.min(10, Math.round(recallRaw.top_k)));
  }

  return { endpoint, apiKey: apiKey.trim(), searchApiKey, generalKey, persona, recall };
}

// サブエージェント（人形）のセッションか。pi-web は子セッションのヘッダに
// parentSession を書く。人形には本体の私的記憶を渡さない（除外ガード）。
// getHeader が無い版では false を返す（注入が止まるより出す方が安全側。
// 止めたいなら grep で getHeader の有無を確認すること）。
function logFailure(message: string): void {
  try {
    console.error("[nous-events] " + message);
  } catch {
    // stderr 失敗も握りつぶす
  }
}

let warnedNoGetHeader = false;

export function isSubagentSession(ctx: any): boolean {
  try {
    const manager = ctx?.sessionManager;
    if (!manager) return false;
    if (typeof manager.getHeader !== "function") {
      if (!warnedNoGetHeader) {
        warnedNoGetHeader = true;
        logFailure("sessionManager.getHeader is unavailable; cannot detect subagent sessions");
      }
      return false;
    }
    const header = manager.getHeader();
    return Boolean(header?.parentSession);
  } catch {
    return false;
  }
}

// nous の内部ターン（worker が回す判断プロンプト・inbox 起床）を pi へ渡すときの印。
// サーバ側の正本は nous/application/chat/pi_rpc_bridge.py の INTERNAL_TURN_MARK（同じ文字列）。
// 印はこの拡張が剥がす（モデルには見せない）。付け忘れると判断プロンプトがユーザーの
// 発言として記憶・最終発言時刻に載る（kanban #252）。
export const INTERNAL_TURN_MARK = "[nous:internal-turn]";

/** 先頭の内部ターン印を剥がす。印が無ければ internal=false で本文はそのまま。 */
export function splitInternalMark(text: string): { internal: boolean; text: string } {
  const trimmed = text.trimStart();
  if (!trimmed.startsWith(INTERNAL_TURN_MARK)) return { internal: false, text };
  return { internal: true, text: trimmed.slice(INTERNAL_TURN_MARK.length).replace(/^\s+/, "") };
}

// kanban #158: ループが注入したカード（"[kanban nous#157] ..."）はユーザーの発言ではない。
// これを turn.completed として数えると idle がリセットされ、自立発火が遅れる。
export function isInjectedTurn(head: string): boolean {
  return head.trimStart().startsWith("[kanban ");
}

// ---------------------------------------------------------------------------
// 拡張本体（状態はセッションごとにこの関数スコープへ閉じる）
// ---------------------------------------------------------------------------

interface ToolLog {
  tool: string;
  args_summary: string;
  // 引数値は送らない（privacy 不変条件）。キー名だけ送り、nous 側の skip 判定に使う。
  arg_keys: string[];
  ok: boolean;
  ms: number | null;
}

export default function nousEvents(pi: ExtensionAPI): void {
  let sessionId = randomUUID();
  let config: HookConfig = {
    endpoint: DEFAULT_ENDPOINT,
    apiKey: "",
    searchApiKey: "",
    generalKey: "",
    persona: DEFAULT_PERSONA,
    recall: { enabled: false, topK: 3 },
  };
  let warnedNoKey = false;
  let userText = "";
  let turnSeq = 0;
  let lastFlushedTurn = -1; // 同一ターンの二重送信防止（idempotency key = turn 番号）
  let assistantTexts: string[] = [];
  let projectSlug = "";
  // 直近ターンの注入ブロック。before_agent_start で作り、context フックで 1 リクエストにだけ載せる
  // （履歴には残さない＝コンテキストに積み上がらない）。
  let pendingInjection = "";
  let isChild = false; // 人形（サブエージェント）のセッションか。turn.completed の数え方を分ける
  // このターンが nous の内部ターンか（input フックで印から決める）。
  let turnInternal = false;
  let lastCwd = "";
  let tools: ToolLog[] = [];
  const pendingTools = new Map<string, { tool: string; args_summary: string; arg_keys: string[] }>();
  const inflight = new Set<Promise<void>>();

  /** nous の MCP を Pi の道具として登録する。失敗しても観測(ingest)は止めない。 */
  function registerMemoryTools(api: ExtensionAPI, ctx: any): void {
    try {
      const url = resolveMcpUrl(config.endpoint);
      if (!url || !config.persona) return;
      // 人形(サブセッション)には本体の私的記憶を渡さない。
      // ただし registerMcpServer はプロセスグローバルなので、この判定は「登録」を止める
      // だけで「宣言」は隠せない(同一プロセスの子セッションには mcp__nous__* が並ぶ)。
      // 実行は下の tool_call で block する — こちらが実効ガード。
      if (isSubagentSession(ctx)) return;
      // 注意(運用): `-t`/defaultTools に `mcp__` 接頭辞の項目が1つでも入ると、MCP_TOOLS の直接公開ツールは
      // allowlist から外れて消える(`mcp__nous__*` を明示する)。また mcp.json に `nous` という
      // 名前のエントリがあると拡張の登録は無視される(同名の設定が優先)。
      api.registerMcpServer("nous", {
        url,
        headers: mcpHeaders(config.persona, config.generalKey),
        description: "Nous の記憶・ペルソナ状態・所持品",
        // 既定は hidden。MCP_TOOLS だけをモデルへ直接見せる(session_begin は
        // 注入が代替し、wiki は別カード)。
        exposure: "hidden",
        toolExposure: Object.fromEntries(MCP_TOOLS.map((name) => [name, "direct" as const])),
      });
    } catch (err) {
      logFailure(`mcp register: ${err instanceof Error ? err.message : String(err)}`);
    }
  }

  function refreshProject(cwd?: unknown): void {
    const next = typeof cwd === "string" ? cwd : "";
    if (next) lastCwd = next;
    projectSlug = resolveProject(lastCwd);
  }

  /** fire-and-forget POST。一過性の失敗は 1 回だけ再試行、例外は外へ出さない。 */
  function post(events: unknown[]): void {
    // 送信先は http(s) のみ（設定由来の値でも sink で allowlist を通す）
    const endpoint = /^https?:\/\//.test(config.endpoint) ? config.endpoint : "";
    if (!config.apiKey || !endpoint) return;
    const body = JSON.stringify({ session_id: sessionId, persona: config.persona, events });
    const trySend = async (): Promise<{ ok: boolean; retry: boolean }> => {
      try {
        const res = await fetch(endpoint, {
          method: "POST",
          headers: { "content-type": "application/json", authorization: "Bearer " + config.apiKey },
          body,
          signal: AbortSignal.timeout(TIMEOUT_MS),
        });
        if (res.ok) return { ok: true, retry: false };
        logFailure("ingest HTTP " + res.status);
        return { ok: false, retry: res.status >= 500 || res.status === 429 };
      } catch (err) {
        logFailure("post failed: " + (err instanceof Error ? err.message : String(err)));
        return { ok: false, retry: true };
      }
    };
    const task = (async () => {
      const first = await trySend();
      if (first.ok || !first.retry) return;
      await new Promise((resolve) => setTimeout(resolve, POST_RETRY_DELAY_MS));
      const second = await trySend();
      if (!second.ok) logFailure("ingest retry failed");
    })();
    inflight.add(task);
    void task.finally(() => inflight.delete(task));
  }

  function makeEvent(type: string, summary: string, detail: unknown): Record<string, unknown> {
    return { type, timestamp: new Date().toISOString(), summary, detail, metadata: null };
  }

/** nous の関連記憶検索（GET /api/search/{persona}）。失敗は throw（呼び出し元で握る）。
 *
 * `inject=1` は「この結果をプロンプトに載せる」の印。手動検索と区別するために送る
 * （サーバーはこの印があるときだけ `prompt_inject` の配線イベントを流す）。
 */
  async function fetchRecall(query: string, limit: number, project: string): Promise<unknown> {
    const base = new URL(config.endpoint).origin;
    const suffix = project ? `&project=${encodeURIComponent(project)}` : "";
    const url = `${base}/api/search/${encodeURIComponent(config.persona)}?q=${encodeURIComponent(query)}&limit=${limit}&inject=1&include_graph=0${suffix}`;
    const res = await fetch(url, {
      headers: { authorization: `Bearer ${config.searchApiKey}` },
      signal: AbortSignal.timeout(RECALL_TIMEOUT_MS),
    });
    if (!res.ok) throw new Error(`search HTTP ${res.status}`);
    return (await res.json()) as unknown;
  }

  function flushTurn(): void {
    refreshProject();
    const user = userText;
    const assistant = assistantTexts.join("\n\n");
    if (!user && !assistant) return;
    if (lastFlushedTurn === turnSeq) return;

    const head = user.replace(/\s+/g, " ").trim();
    // 人形のターン・ループ注入カードは送らない（ターンは消費して二重処理を防ぐ）
    if (isChild || isInjectedTurn(head)) {
      lastFlushedTurn = turnSeq;
      assistantTexts = [];
      tools = [];
      pendingTools.clear();
      return;
    }
    // 設定が揃うまでバッファを保持（そのまま返れば次回 flush で再試行される）
    const endpoint = /^https?:\/\//.test(config.endpoint) ? config.endpoint : "";
    if (!config.apiKey || !endpoint) return;

    lastFlushedTurn = turnSeq;
    const toolLog = tools.slice(-MAX_TOOL_LOG);
    // userText は次の user メッセージまで保持（continuation ターンでも文脈を失わない）
    assistantTexts = [];
    tools = [];
    pendingTools.clear();

    const event = makeEvent("turn.completed", "turn: " + (ellipsize(head, 40) || "(assistant only)"), {
      user_text: ellipsize(user),
      assistant_text: ellipsize(assistant),
      tool_calls_log: toolLog,
      project: projectSlug || null,
    });
    // 内部ターンは nous 側で保存しない（ユーザーの発話ではない）。印をそのまま載せる。
    if (turnInternal) event.internal = true;
    post([event]);
  }

  // 入力の生テキストで内部ターンの印を剥がす（拡張は pi のセッションしか知らないので、
  // 内部かどうかは nous がターンに付けた印だけが根拠。内容では判定しない）。
  pi.on("input", (event: any) => {
    try {
      const split = splitInternalMark(String(event?.text ?? ""));
      turnInternal = split.internal;
      if (!split.internal) return { action: "continue" };
      return { action: "transform", text: split.text };
    } catch (err) {
      logFailure(`input: ${err instanceof Error ? err.message : String(err)}`);
    }
  });

  pi.on(
    "before_agent_start",
    async (event: any, ctx: any) => {
      const setStatus = (text: string) => ctx?.ui?.setStatus?.("nous", text);
      try {
        isChild = isSubagentSession(ctx);
        pendingInjection = "";
        if (isChild) return; // 人形には本体の記憶を注入しない
        refreshProject(ctx?.sessionManager?.getCwd?.() ?? "");
        if (event?.messageType !== "user") return; // custom 起点の run には差し込まない
        if (!config.recall?.enabled || !config.searchApiKey) return;
        const prompt = String(event.prompt ?? "").replace(/\s+/g, " ").trim();
        if (!prompt) return;
        const query = buildRecallQuery(prompt, projectSlug);
        if (!query) return;
        const started = Date.now();
        const payload = await fetchRecall(ellipsize(query, MAX_QUERY), config.recall.topK, projectSlug);
        const hits = parseRecallPayload(payload, config.recall.topK);
        const wikiHits = parseWikiPayload(payload, WIKI_TOP_K);
        const injection = parseInjection(payload);
        const stateInjected = injection.includes("<current_state>");
        const ms = Date.now() - started;
        if (!injection) {
          setStatus(`nous recall: none · ${ms}ms`);
          return;
        }
        post([
          makeEvent(
            "recall.injected",
            `recall: ${hits.length} memories + ${wikiHits.length} wiki for "${ellipsize(query, 60)}"`,
            {
              query: ellipsize(query, MAX_QUERY),
              hits: hits.length,
              wiki_hits: wikiHits.length,
              wiki_slugs: wikiHits.map((w) => w.slug),
              project: projectSlug || null,
              state_injected: stateInjected,
              ms,
            },
          ),
        ]);
        setStatus(
          `nous recall: ${hits.length}💭 ${wikiHits.length}📚${stateInjected ? " +state" : ""} · top ${(wikiHits[0]?.score ?? hits[0]?.score ?? 0).toFixed(2)} · ${ms}ms`,
        );
        pendingInjection = injection;
        return;
      } catch (err) {
        setStatus("nous recall: error");
        logFailure(`recall: ${err instanceof Error ? err.message : String(err)}`);
      }
    },
  );

  // 注入は履歴に書かず、そのリクエストにだけ足す（chat の揮発ブロックと同じ扱い）。
  // `context` ではなく `context_with_system` を使う: 先に走る他拡張（billion-context など）が
  // セッションエントリからメッセージを組み直して `context` の追加を落とすため。
  pi.on("context_with_system", (event: any) => {
    try {
      const injection = pendingInjection;
      if (!injection) return;
      pendingInjection = "";
      return { messages: withInjection(event?.messages ?? [], injection) };
    } catch (err) {
      logFailure(`context: ${err instanceof Error ? err.message : String(err)}`);
    }
  });

  pi.on("session_start", (event: any, ctx: any) => {
    try {
      config = resolveConfig();
      if (!config.apiKey && !warnedNoKey) {
        warnedNoKey = true;
        logFailure("NOUS_PLUGIN_API_KEY / nous.json / .env に API key が無いため送信を無効化");
      }
      const manager = ctx?.sessionManager;
      const id = typeof manager?.getSessionId === "function" ? manager.getSessionId() : "";
      sessionId = typeof id === "string" && id ? id : randomUUID();
      userText = "";
      turnInternal = false;
      turnSeq = 0;
      lastFlushedTurn = -1;
      assistantTexts = [];
      tools = [];
      pendingTools.clear();
      pendingInjection = "";
      isChild = isSubagentSession(ctx);
      projectSlug = "";
      lastCwd = "";

      // 記憶・所持品の道具をモデルへ見せる経路(計画書 12.5.9 / G6②)。
      // 接続は pi が持ち、nous 側の TOOL_DISPATCH をそのまま使う = スキーマの二重正本を作らない。
      // ここで登録すると session_start の途中で繋ぎに行く(load 時に登録すると session_start で繋ぐ)。
      registerMemoryTools(pi, ctx);

      const cwd = typeof manager?.getCwd === "function" ? manager.getCwd() : "";
      refreshProject(String(cwd || ""));
      const name = typeof manager?.getSessionName === "function" ? manager.getSessionName() : undefined;
      post([
        makeEvent("session.started", `session started: ${ellipsize(String(cwd || "?"), 80)}`, {
          cwd,
          project: projectSlug || null,
          reason: event?.reason ?? null,
          name: name ?? null,
        }),
      ]);
    } catch (err) {
      logFailure(`session_start: ${err instanceof Error ? err.message : String(err)}`);
    }
  });

  pi.on("message_end", (event: any) => {
    try {
      const message = event?.message;
      if (!message) return;
      if (message.role === "user") {
        const text = textOf(message);
        if (text) {
          // 次のユーザーターン開始（assistant/tool ログもここで切替）
          userText = text;
          turnSeq += 1;
          assistantTexts = [];
          tools = [];
        }
      } else if (message.role === "assistant") {
        const text = textOf(message);
        if (text) {
          assistantTexts.push(text);
          if (assistantTexts.length > MAX_TOOL_LOG) assistantTexts = assistantTexts.slice(-MAX_TOOL_LOG);
        }
      }
    } catch (err) {
      logFailure(`message_end: ${err instanceof Error ? err.message : String(err)}`);
    }
  });

  // 人形(サブセッション)では nous の道具を**実行させない**。
  // registerMcpServer はプロセスグローバルなので、登録を止めても同一プロセスの
  // 子セッションには mcp__nous__* が宣言される。宣言を隠す API は無いので、
  // 実行面で塞ぐ(これが実効ガード。宣言が残るのは既知の限界)。
  pi.on("tool_call", (event: any, ctx: any) => {
    try {
      if (!String(event?.toolName ?? "").startsWith("mcp__nous__")) return;
      if (!isSubagentSession(ctx)) return;
      return { block: true, reason: "nous の記憶ツールはサブエージェントでは使えない" };
    } catch (err) {
      logFailure(`tool_call: ${err instanceof Error ? err.message : String(err)}`);
    }
  });

  pi.on("tool_execution_start", (event: any) => {
    try {
      pendingTools.set(event.toolCallId, {
        tool: String(event.toolName ?? ""),
        args_summary: argsSummary(event.args),
        arg_keys: Object.keys((event.args as Record<string, unknown>) ?? {}),
      });
    } catch {
      // 記録対象を落としても本処理は続行
    }
  });

  pi.on("tool_execution_end", (event: any) => {
    try {
      const pending = pendingTools.get(event.toolCallId);
      pendingTools.delete(event.toolCallId);
      if (tools.length >= MAX_TOOL_LOG) return;
      tools.push({
        tool: pending ? pending.tool : String(event.toolName ?? ""),
        args_summary: pending ? pending.args_summary : "",
        arg_keys: pending ? pending.arg_keys : [],
        ok: !event.isError,
        ms: typeof event.durationMs === "number" ? event.durationMs : null,
      });
    } catch {
      // 1 件落としてもセッションは止めない
    }
  });

  pi.on("agent_before_settle", () => {
    try {
      flushTurn();
    } catch (err) {
      logFailure(`settle: ${err instanceof Error ? err.message : String(err)}`);
    }
  });

  pi.on("session_before_compact", (event: any) => {
    try {
      flushTurn(); // セーフネット: summary で文脈が消える前に送っておく
      const prep = event?.preparation;
      post([
        makeEvent("session.compacting", `compacting: ${ellipsize(String(event?.reason ?? "unknown"), 40)}`, {
          reason: event?.reason ?? null,
          willRetry: event?.willRetry ?? null,
          tokens_before: typeof prep?.tokensBefore === "number" ? prep.tokensBefore : null,
        }),
      ]);
    } catch (err) {
      logFailure(`compact: ${err instanceof Error ? err.message : String(err)}`);
    }
  });

  pi.on("session_shutdown", async (event: any) => {
    try {
      flushTurn();
      post([
        makeEvent("session.stopped", `session stopped: ${ellipsize(String(event?.reason ?? "quit"), 40)}`, {
          reason: event?.reason ?? null,
        }),
      ]);
      // shutdown はプロセス終了前に送り切る必要があるため、in-flight を有界で待つ
      // （個々の fetch は AbortSignal.timeout(TIMEOUT_MS) で有界。失敗は各 task 内で握る）
      await Promise.allSettled([...inflight]);
    } catch (err) {
      logFailure(`shutdown: ${err instanceof Error ? err.message : String(err)}`);
    }
  });
}
