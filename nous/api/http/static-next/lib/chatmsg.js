/* チャット1件の組み立て（カード #210 / S7-4）。
 *
 * ここが「誰の発言か」を決める唯一の場所。今までの static-next は
 * `あなた` / `エージェント` の2択しか無く、人形が複数居ると読めなかった。
 *
 * 3つの入口を同じ形に落とす:
 * - 履歴（`GET /api/chat/{p}/sessions/{id}`）→ `messageNode()`
 * - SSE の逐次（text_delta / thinking_delta / tool_call / tool_result）→ `node()` を掴んで `append*`
 * - ローカルの sysmsg / エラー → `systemNode()`
 *
 * 状態（`pending|streaming|done|error|interrupted|awaiting`）は吹き出しの属性で持つ。
 * DOM を作り直さずに進められることが、そのまま「スクロール位置が飛ばない」になる。
 */
import { el, state } from "./core.js";
import { icon } from "./icons.js";
import { renderMarkdown } from "./markdown.js";

// 顔の絵は assets/ に居る分だけ。居ないペルソナは人形の顔から選ぶ
// （画像が無いだけで 404 を踏ませない）。
export const FACES = [
  "herta",
  "ruan-mei",
  "doll-001",
  "doll-009",
  "doll-011",
  "doll-042",
  "doll-057",
];

const DOLLS = FACES.filter((f) => f.startsWith("doll-"));
// 稼働環境のルアン・メェイは id が oracle（絵は同じ ruan-mei を借りる）。
const ALIAS = { oracle: "ruan-mei" };

/** 未知の id にも人形の顔を1枚ずつ割り当てる（全員 doll-001 に潰れると誰が誰か読めない）。
 *  同じ id は常に同じ顔: ペルソナ一覧に居れば並び順、居なければ id の文字コード和。 */
export function faceFor(id) {
  const raw = String(id ?? "");
  // agent.yaml の保存顔が最優先。FACES に無い値（手書き yaml・画像が消えた等）は
  // 無視して下の従来規則に落とす（404 の画像を踏ませない）。
  const saved = (state.personaFaces || {})[raw];
  if (FACES.includes(saved)) return saved;
  const key = ALIAS[raw] || raw;
  if (FACES.includes(key)) return key;
  const idx = (state.personas || []).findIndex(
    (p) => (typeof p === "string" ? p : p?.id) === key,
  );
  if (idx >= 0) return DOLLS[idx % DOLLS.length];
  let sum = 0;
  for (let i = 0; i < key.length; i++) sum += key.charCodeAt(i);
  return DOLLS[sum % DOLLS.length];
}

/** 顔画像の URL。id 未指定は既定（herta）に落とす。 */
export function faceSrc(id) {
  return `/static-next/assets/char-${faceFor(id || "herta")}.webp`;
}

// 表示名。agent.yaml が持つ保存名（/api/personas の names）が正で、
// 無い既存ペルソナだけ決め打ち表に落とす（見た目を変えないため）。役割は roles を添える。
const NAME = { herta: "ヘルタ", "ruan-mei": "ルアン・メェイ" };
export function mainName(id) {
  const key = String(id ?? "");
  return state.personaNames[key] || NAME[key] || key || "エージェント";
}

// ロール文字列から名前の接頭辞を取り除く（稼働データの roles は
// 「ヘルタ人形#011 - 実装・修正」のように名前込みで来るため）。
export function roleSuffix(id, role) {
  const main = mainName(id);
  const r = String(role ?? "");
  return r.startsWith(`${main} - `) ? r.slice(main.length + 3) : r;
}

// バックエンドが組み立てた自由文（関係の status など）にペルソナIDが混ざるので、
// 表示の直前に表示名へ寄せる。未知のIDはそのまま返す。
export function nameInText(text) {
  const ids = [...new Set([...Object.keys(NAME), ...Object.keys(state.personaNames || {})])].filter((id) =>
    /^[a-z0-9][a-z0-9_-]*$/i.test(id),
  );
  if (!ids.length) return String(text ?? "");
  const re = new RegExp(`(?<![\\w-])${ids.join("|")}(?![\\w-])`, "gi");
  return String(text ?? "").replace(re, (m) => mainName(m.toLowerCase()));
}

export function displayName(id, role) {
  const main = mainName(id);
  const suffix = role ? roleSuffix(id, role) : "";
  return suffix ? `${main} - ${suffix}` : main;
}

const STATE_LABEL = {
  pending: "待機",
  streaming: "応答中",
  done: "完了",
  error: "失敗",
  interrupted: "中断",
  awaiting: "承認待ち",
};

/** 吹き出しの外枠。role は "user" | "assistant"。
 *  器はモック 519–543行の `.msg` > `.avatar-img` + `.body` > `.who` に合わせる。
 *  旧 class（`.msg-chip` 系・`.msg-body`）は残す——CSS 側の移植が追いつくまで両方で描く。 */
export function node({ role = "assistant", persona = "", role_ = "", state = "done" } = {}) {
  const mine = role === "user";
  const who = mine ? "あなた" : displayName(persona, role_);

  // 利用者は「あ」の一文字だと誰か分からない（#305）。人型の線画を置く。
  const avatar = mine
    ? el("span", { class: "avatar-img chip-face chip-me", "aria-hidden": "true" }, icon("user", 16))
    : el("img", {
        class: "avatar-img chip-face",
        src: faceSrc(persona),
        alt: "",
        loading: "lazy",
        decoding: "async",
      });

  const badge = el("span", { class: "chip-state" }, STATE_LABEL[state] || state);
  const usage = el("span", { class: "chip-usage" });
  // 名前・状態は .who に畳む。使用量はメッセージ下の .msg-foot に置く。
  const head = el(
    "div",
    { class: "who" },
    el("span", { class: "chip-name" }, who),
    badge,
  );
  const foot = el("div", { class: "msg-foot", hidden: true }, usage);

  const body = el("div", { class: "body msg-body" }, head, foot);
  const root = el(
    "div",
    { class: `msg ${mine ? "me user" : "agent"} state-${state}`, "data-state": state },
    avatar,
    body,
  );

  return {
    root,
    body,
    /** 本文の差し込み位置は .who の直後（思考を先頭に挿しても名前の上に出ない）。 */
    head,
    foot,
    setState(next) {
      root.className = `msg ${mine ? "me user" : "agent"} state-${next}`;
      root.setAttribute("data-state", next);
      badge.textContent = STATE_LABEL[next] || next;
    },
    setUsage(u) {
      const text = usageText(u);
      usage.textContent = text;
      usage.title = text ? "このターンで消費したトークン" : "";
      usage.hidden = !text;
      foot.hidden = !text && !foot.querySelector(".msg-acts");
    },
    /** 承認待ちにする。`data-state` も動かす——以前はバッジの文字だけ
     *  差し替えていて、`.state-awaiting` の色が一度も当たらなかった（#213 A）。 */
    setAwaiting(text) {
      this.setState("awaiting");
      if (text) badge.textContent = text;
    },
  };
}

/** usage（prompt/completion/total）を短く。無ければ空文字。
 *  サーバーが ``cost_usd`` を添えたときだけ金額を出す（#213 A）。
 *  単価未設定のサーバーでは金額を出さない——0 と「分からない」を混ぜない。 */
export function usageText(u) {
  if (!u || typeof u !== "object") return "";
  const p = Number(u.prompt_tokens ?? u.input_tokens ?? u.input ?? 0);
  const c = Number(u.completion_tokens ?? u.output_tokens ?? u.output ?? 0);
  const t = Number(u.total_tokens ?? p + c);
  const cacheRead = Number(u.cache_read_tokens ?? u.cached_tokens ?? u.cacheRead ?? 0);
  const cacheWrite = Number(u.cache_write_tokens ?? u.cacheWrite ?? 0);
  const cost = Number(u.cost_usd);
  const parts = [];
  if (p || c || t) parts.push(`↑${fmtTokens(p)} ↓${fmtTokens(c)}`);
  if (cacheRead > 0) parts.push(`R${fmtTokens(cacheRead)}`);
  if (cacheWrite > 0) parts.push(`W${fmtTokens(cacheWrite)}`);
  if (Number.isFinite(cost) && cost > 0) {
    if (cost < 0.0001) parts.push("<$0.0001");
    else {
      const money = cost < 0.01 ? cost.toFixed(4) : cost.toFixed(3);
      parts.push(`$${money}`);
    }
  }
  return parts.join(" ");
}

/** pi と同じ短縮表記（<1000 は素の数、1万未満は小数1桁 k、100万未満は整数 k、…）。 */
const fmtTokens = (n) => {
  if (n < 1000) return String(n);
  if (n < 10000) return `${(n / 1000).toFixed(1)}k`;
  if (n < 1e6) return `${Math.round(n / 1000)}k`;
  if (n < 1e7) return `${(n / 1e6).toFixed(1)}M`;
  return `${Math.round(n / 1e6)}M`;
};

// ---- セグメント ----

/** text セグメント。Markdown を解釈する。逐次追記は appendText で。 */
export function textSegment(content = "") {
  const host = el("div", { class: "seg seg-text" });
  host.append(renderMarkdown(content));
  return host;
}

/** 逐次追記用の器。毎回 Markdown を引き直すと重いので、確定時だけ解釈する。 */
export function streamingTextSegment() {
  const host = el("div", { class: "seg seg-text streaming" });
  host.append(document.createTextNode(""));
  return {
    root: host,
    append(chunk) {
      host.lastChild.textContent += chunk || "";
    },
    /** done で一度だけ Markdown にする（ANSI はここで剥がす）。 */
    finalize() {
      const raw = host.lastChild?.textContent || "";
      host.replaceChildren(...renderMarkdown(stripAnsi(raw)).childNodes);
      host.classList.remove("streaming");
    },
    get text() {
      return host.lastChild?.textContent || "";
    },
  };
}

/** thinking。既定は畳んでおく（本文と混ぜると読めない）。 */
export function thinkingSegment(content = "") {
  const body = el("div", { class: "think-body" });
  body.append(document.createTextNode(""));
  const details = el(
    "details",
    { class: "seg seg-think" },
    el("summary", {}, "思考"),
    body,
  );
  const append = (chunk) => {
    body.lastChild.textContent += chunk || "";
  };
  if (content) {
    body.replaceChildren(...renderMarkdown(stripAnsi(content)).childNodes);
  }
  return { root: details, append };
}

// 成否は線画（#302）。実行中だけは進捗の意味を持つ三点リーダを文字で出す。
const TOOL_ICON = { ok: () => icon("check", 12), err: () => icon("x", 12) };

/** ツール呼び出し。引数の要約・成否・所要時間。結果が画像ならインライン。 */
export function toolSegment({ name = "", input = {}, id = "" } = {}) {
  const summary = summarizeInput(input);
  const status = el("span", { class: "tool-state" }, "…");
  const took = el("span", { class: "tool-took" });
  const out = el("pre", { class: "tool-out" });
  out.hidden = true;
  const images = el("div", { class: "tool-images" });
  const head = el(
    "div",
    { class: "tool-head" },
    status,
    el("span", { class: "tool-name" }, name || "tool"),
    el("span", { class: "tool-args" }, summary),
    took,
  );
  const root = el("div", { class: "seg seg-tool" }, head, images, out);

  let started = performance.now();
  const card = {
    root,
    id,
    name,
    settled: false,
    settle(ok, result) {
      const ms = Math.round(performance.now() - started);
      card.settled = true;
      status.replaceChildren(ok ? TOOL_ICON.ok() : TOOL_ICON.err());
      root.classList.add(ok ? "ok" : "err");
      took.textContent = ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`;
      const text = resultText(result);
      if (text) {
        out.hidden = false;
        out.textContent = text;
      }
      for (const img of imagesIn(result)) {
        images.append(
          el("img", {
            class: "tool-img",
            src: img,
            alt: name,
            loading: "lazy",
            decoding: "async",
          }),
        );
      }
    },
    /** 実行中のままターンが終わったとき（中断）。 */
    abandon() {
      card.settled = true;
      status.replaceChildren(TOOL_ICON.err());
      root.classList.add("err");
      took.textContent = "中断";
    },
  };
  // 生成時刻を実測開始にする（node() を作った時刻ではなく渡された時点）。
  started = performance.now();
  return card;
}

/** 引数の1行要約。長い値は切る（全文は詳細を開けば見える、という設計にはしない —— 出さない）。 */
export function summarizeInput(input) {
  if (input == null) return "";
  if (typeof input !== "object") return clip(String(input), 80);
  const parts = [];
  for (const [k, v] of Object.entries(input)) {
    if (v == null || v === "") continue;
    const flat = typeof v === "object" ? JSON.stringify(v) : String(v);
    parts.push(`${k}=${clip(flat.replace(/\s+/g, " "), 60)}`);
    if (parts.join(", ").length > 100) break;
  }
  return clip(parts.join(", "), 120);
}

const clip = (s, n) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

/** ツール結果を表示用の文字列に。画像だけの結果は本文を出さない（画像を出す）。 */
export function resultText(result) {
  if (result == null) return "";
  if (typeof result === "string") return clip(stripAnsi(result), 4000);
  if (typeof result !== "object") return String(result);
  const pick =
    result.output ?? result.text ?? result.content ?? result.result ?? result.message ?? null;
  if (typeof pick === "string") return clip(stripAnsi(pick), 4000);
  if (pick != null) return clip(JSON.stringify(pick), 4000);
  // 画像だけの結果で JSON を敷くと base64 がそのまま見える。画像は画像で出す。
  if (imagesIn(result).length) return "";
  return clip(JSON.stringify(result, null, 0), 4000);
}

/** 結果に混ざる画像を data URL に正規化する（base64 素体・data URL の両方を受ける）。 */
export function imagesIn(result) {
  if (!result || typeof result !== "object") return [];
  const raw = result.images ?? result.image ?? null;
  let list = [];
  if (Array.isArray(raw)) list = raw;
  else if (raw) list = [raw];
  const out = [];
  for (const item of list) {
    const b64 = typeof item === "string" ? item : (item?.base64 ?? item?.data ?? "");
    if (!b64) continue;
    out.push(b64.startsWith("data:") ? b64 : `data:image/png;base64,${b64}`);
  }
  return out;
}

const ANSI = /\u001b\[[0-9;]*[A-Za-z]/g;
export const stripAnsi = (t) => String(t ?? "").replace(ANSI, "");

/** 発言時刻のラベル。当日は HH:MM、別日は MM/DD HH:MM（カード #300）。
 *  ISO の `ts` を最優先、無ければサーバーの `time`（HH:MM）。どちらも読めなければ空
 *  ——呼び手は空なら時刻要素を出さない（古い履歴・壊れた値で行を壊さない）。 */
export function timeLabel(ts, fallback = "") {
  const d = ts ? new Date(ts) : null;
  if (d && !Number.isNaN(d.getTime())) {
    const pad = (n) => String(n).padStart(2, "0");
    const hhmm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    const now = new Date();
    const sameDay =
      d.getFullYear() === now.getFullYear() &&
      d.getMonth() === now.getMonth() &&
      d.getDate() === now.getDate();
    return sameDay ? hhmm : `${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${hhmm}`;
  }
  const t = String(fallback ?? "").trim();
  return /^\d{1,2}:\d{2}$/.test(t) ? t : "";
}

/** サーバーが返す1件（role/content/segments/ts）を吹き出しにする。 */
export function messageNode(msg, { persona, role_ } = {}) {
  const mine = msg?.role === "user";
  const card = node({ role: mine ? "user" : "assistant", persona, role_, state: "done" });
  const segs = Array.isArray(msg?.segments) ? msg.segments : null;
  if (segs?.length) {
    // 履歴では tool_call と tool_result が別セグメントで帰る。id で繋いで
    // 1枚のカードにする（繋がないと「…」のままの空カードが残る）。
    const calls = new Map();
    const results = new Map();
    let hasText = false;
    for (const seg of segs) {
      if (seg?.type === "tool_call") {
        const t = toolSegment({ name: seg.name, input: seg.input, id: seg.id });
        calls.set(String(seg.id || ""), t);
        card.body.append(t.root);
      } else if (seg?.type === "tool_result") {
        results.set(String(seg.id || ""), seg);
      } else {
        const n = segmentNode(seg);
        if (seg?.type === "text") hasText = true;
        if (n) card.body.append(n);
      }
    }
    for (const [id, t] of calls) t.settle(...outcome(results.get(id)));
    // 呼び出しを受け取っていない結果（別セッション・復旧）も捨てない。
    for (const [id, seg] of results) {
      if (calls.has(id)) continue;
      const t = toolSegment({ name: seg.name, input: null, id });
      t.settle(...outcome(seg));
      card.body.append(t.root);
    }
    // Pi 履歴は本文を content、道具だけを segments に分けて返す。
    if (!hasText && msg?.content) card.body.append(textSegment(msg.content));
  } else {
    card.body.append(textSegment(msg?.content ?? ""));
  }
  if (msg?.usage) card.setUsage(msg.usage);
  return card.root;
}

function segmentNode(seg) {
  const type = seg?.type;
  if (type === "text") return textSegment(seg.content ?? "");
  if (type === "thinking") return thinkingSegment(seg.content ?? "").root;
  return null;
}

/** tool_result セグメント → settle(ok, result) の引数。結果が無くても成功扱いにしない。 */
function outcome(seg) {
  if (!seg) return [false, { error: "結果が記録されていない" }];
  const ok = !(seg.result && typeof seg.result === "object" && seg.result.error);
  return [ok, seg.result];
}

/** システム行（切替・拒否・エラー）。`.sysmsg` はモックと同じ見た目。
 *  `.msg.sys` は旧セレクタ（テストと既存の画面がこれで探している）——両方付ける。
 */
export function systemNode(text, kind = "") {
  const cls = `msg sys sysmsg${kind ? ` ${kind}` : ""}`;
  return el("div", { class: cls }, String(text ?? ""));
}

export { el };
