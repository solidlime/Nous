/* Markdown → DOM。**innerHTML を一切使わない。**
 *
 * なぜ自前か:
 * - CSP は `script-src 'self'`（CDN ホストは middleware から外した）なので、CDN の
 *   marked/highlight.js は読めない。
 * - static-next はビルド無しで配信する（main.py の FileResponse 直配信）ので、
 *   node_modules から束ねる段が無い。
 * - よって「ノードを組む」以外の選択肢が無い。**有利でもある**: 文字列連結をしないので
 *   `<img onerror>` のような混入は構造的に起こらない。危険なのは属性だけ。
 *
 * 属性で唯一の穴は href。`javascript:` / `data:` を弾く（safeHref）。
 * テキストは全て createTextNode、コードも textContent。ここが XSS の閉じ込め先。
 *
 * 対象は「会話に出る Markdown」: 見出し・段落・箇条書き（入れ子）・番号付き・引用・
 * 表・水平線・フェンスコード（簡易ハイライト）・インライン（`code` / 強調 / 打消 / リンク）。
 * HTML ブロックの生埋め込みは**意図的に非対応**（許可すると閉じ込めが崩れる）。
 */

const el = (tag, attrs, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") n.className = v;
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return n;
};

const text = (s) => document.createTextNode(String(s ?? ""));

/** リンクにしてよい URL だけ通す。相対（/ と # と .）は許可、危険スキームは捨てる。 */
export function safeHref(raw) {
  const href = String(raw ?? "").trim();
  if (!href) return null;
  // 空白・制御文字を挟んだ `java\tscript:` を潰してから判定する。
  const probe = href.replace(/[\u0000-\u0020]/g, "").toLowerCase();
  if (/^(javascript|data|vbscript|file):/.test(probe)) return null;
  if (/^(https?:|mailto:)/.test(probe)) return href;
  if (/^[/#.?]/.test(href)) return href;
  // スキーム無しの相対（`foo/bar`）は許可しない —— 基準 URL 次第で scheme が変わる。
  return null;
}

// ---- インライン ----

// 強調の入れ子は 1 段まで。`**a *b* c**` の内側は素のテキストとして扱う
// （無限に潜ると可視化できない壊れ方をする）。
const INLINE =
  /(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(\*[^*\n]+\*)|(~~[^~\n]+~~)|(\[[^\]\n]*\]\([^)\s]+\))/g;

function inlineInto(parent, src) {
  const s = String(src ?? "");
  let last = 0;
  for (const m of s.matchAll(INLINE)) {
    const at = m.index;
    if (at > last) parent.append(text(s.slice(last, at)));
    const tok = m[0];
    if (tok.startsWith("`")) {
      parent.append(el("code", { class: "md-code" }, tok.slice(1, -1)));
    } else if (tok.startsWith("**")) {
      parent.append(el("strong", {}, tok.slice(2, -2)));
    } else if (tok.startsWith("~~")) {
      parent.append(el("del", {}, tok.slice(2, -2)));
    } else if (tok.startsWith("*")) {
      parent.append(el("em", {}, tok.slice(1, -1)));
    } else {
      const label = tok.slice(1, tok.indexOf("]"));
      const href = safeHref(tok.slice(tok.indexOf("](") + 2, -1));
      if (href) {
        // target=_blank は rel 無しだと reverse tabnabbing になる。両方付ける。
        parent.append(
          el("a", { class: "md-a", href, target: "_blank", rel: "noopener noreferrer" }, label || href),
        );
      } else {
        // 通せない URL はリンクにせず、書かれたとおり出す（黙って消さない）。
        parent.append(text(label || tok));
      }
    }
    last = at + tok.length;
  }
  if (last < s.length) parent.append(text(s.slice(last)));
  return parent;
}

export function renderInline(src) {
  const span = document.createElement("span");
  return inlineInto(span, src);
}

// ---- コードの簡易ハイライト ----

// 「色が付く」ことが目的ではなく「地の文と code が視覚的に分かれる」ことが目的。
// 言語ごとの厳密な字句解析はしない（壊れた色分けは無いより悪い）。
const KEYWORDS = {
  py: "def class return if elif else for while in not and or import from as with try except finally raise yield lambda None True False async await pass break continue global nonlocal",
  python:
    "def class return if elif else for while in not and or import from as with try except finally raise yield lambda None True False async await pass break continue global nonlocal",
  js: "function const let var return if else for while of in new class extends import export default async await try catch finally throw typeof instanceof null undefined true false this",
  ts: "function const let var return if else for while of in new class extends import export default async await try catch finally throw typeof instanceof interface type null undefined true false this",
  sh: "if then else elif fi for while do done case esac function return export local set unset echo cd exit",
  bash: "if then else elif fi for while do done case esac function return export local set unset echo cd exit",
  json: "true false null",
  yaml: "true false null",
};

const STRING_RE = /"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`/;
const NUMBER_RE = /\b\d+(?:\.\d+)?\b/;
const COMMENT = { py: "#", python: "#", sh: "#", bash: "#", yaml: "#", js: "//", ts: "//", json: null };

/** ハイライトしたノード列を返す。未知の言語はそのまま1つのテキスト。 */
export function highlight(code, lang) {
  const key = String(lang || "").toLowerCase();
  const words = KEYWORDS[key];
  if (!words) return [text(code)];
  const kw = new Set(words.split(/\s+/).filter(Boolean));
  const mark = COMMENT[key];
  const out = [];
  const s = String(code);
  let i = 0;
  // 1 行ずつ、行頭のコメントだけ先に剥がす（文字列中の # を誤爆しないため）。
  while (i < s.length) {
    const nl = s.indexOf("\n", i);
    const lineEnd = nl === -1 ? s.length : nl + 1;
    let line = s.slice(i, lineEnd);
    if (mark) {
      const trimmed = line.trimStart();
      if (trimmed.startsWith(mark)) {
        out.push(el("span", { class: "hl-comment" }, line));
        i = lineEnd;
        continue;
      }
    }
    let rest = line;
    while (rest) {
      const str = STRING_RE.exec(rest);
      const num = NUMBER_RE.exec(rest);
      const hit = [str, num].filter(Boolean).sort((a, b) => a.index - b.index)[0];
      if (!hit) {
        out.push(...splitWords(rest, kw));
        break;
      }
      if (hit.index > 0) out.push(...splitWords(rest.slice(0, hit.index), kw));
      out.push(
        hit === str
          ? el("span", { class: "hl-str" }, hit[0])
          : el("span", { class: "hl-num" }, hit[0]),
      );
      rest = rest.slice(hit.index + hit[0].length);
    }
    i = lineEnd;
  }
  return out;
}

function splitWords(chunk, kw) {
  const out = [];
  for (const piece of chunk.split(/(\b\w+\b)/)) {
    if (!piece) continue;
    out.push(kw.has(piece) ? el("span", { class: "hl-kw" }, piece) : text(piece));
  }
  return out;
}

// ---- ブロック ----

const FENCE = /^\s*(?:```|~~~)\s*([\w+-]*)\s*$/;
const HEADING = /^(#{1,6})\s+(.*)$/;
const ULIST = /^(\s*)([-*+])\s+(.*)$/;
const OLIST = /^(\s*)(\d{1,9})[.)]\s+(.*)$/;
const QUOTE = /^\s*>\s?(.*)$/;
const HR = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;
// 表の区切り行。`| --- | :-: |` の形だけを受ける。
// **必ず `|` を1つ以上含む**こと —— これが無いと `---`（水平線）まで表の区切りに
// 見えて、水平線が丸ごと表扱いで飲み込まれる。
const TABLE_DIV = /^\s*\|\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)+\|?\s*$/;

const splitRow = (line) =>
  line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim());

/** Markdown 全体を DocumentFragment にする。 */
export function renderMarkdown(src) {
  const root = document.createDocumentFragment();
  const lines = String(src ?? "").replace(/\r\n?/g, "\n").split("\n");
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (!line.trim()) {
      i++;
      continue;
    }

    const fence = FENCE.exec(line);
    if (fence) {
      const lang = fence[1];
      const body = [];
      i++;
      while (i < lines.length && !FENCE.test(lines[i])) body.push(lines[i++]);
      i++; // 閉じるフェンス（無いまま終わっても中身は失わない）
      const code = body.join("\n");
      const pre = el("pre", { class: `md-pre${lang ? ` lang-${lang}` : ""}` });
      const codeEl = el("code", {});
      for (const node of highlight(code, lang)) codeEl.append(node);
      pre.append(codeEl);
      if (lang) pre.append(el("span", { class: "md-lang" }, lang));
      root.append(pre);
      continue;
    }

    const h = HEADING.exec(line);
    if (h) {
      const level = h[1].length;
      root.append(el(`h${level}`, { class: "md-h" }, renderInline(h[2])));
      i++;
      continue;
    }

    if (HR.test(line)) {
      root.append(el("hr", { class: "md-hr" }));
      i++;
      continue;
    }

    if (QUOTE.test(line)) {
      const q = el("blockquote", { class: "md-quote" });
      while (i < lines.length && QUOTE.test(lines[i])) {
        const m = QUOTE.exec(lines[i++]);
        q.append(el("p", {}, renderInline(m[1])));
      }
      root.append(q);
      continue;
    }

    // 表: 見出し行 + 区切り行 が揃っているときだけ表として扱う。
    if (line.includes("|") && TABLE_DIV.test(lines[i + 1] || "")) {
      const head = splitRow(line);
      const aligns = splitRow(lines[i + 1]).map((c) =>
        c.startsWith(":") && c.endsWith(":") ? "center" : c.endsWith(":") ? "right" : "left",
      );
      i += 2;
      const table = el("table", { class: "md-table" });
      const thead = el("thead", {});
      const htr = el("tr", {});
      head.forEach((c, k) => {
        const th = el("th", {}, renderInline(c));
        if (aligns[k]) th.style.textAlign = aligns[k];
        htr.append(th);
      });
      thead.append(htr);
      table.append(thead);
      const tbody = el("tbody", {});
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        const cells = splitRow(lines[i++]);
        const tr = el("tr", {});
        cells.forEach((c, k) => {
          const td = el("td", {}, renderInline(c));
          if (aligns[k]) td.style.textAlign = aligns[k];
          tr.append(td);
        });
        tbody.append(tr);
      }
      table.append(tbody);
      root.append(el("div", { class: "md-scroll" }, table));
      continue;
    }

    if (ULIST.test(line) || OLIST.test(line)) {
      i = parseList(lines, i, root);
      continue;
    }

    // 段落。空行・別ブロックの手前までを1つにまとめる。
    const para = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !FENCE.test(lines[i]) &&
      !HEADING.test(lines[i]) &&
      !QUOTE.test(lines[i]) &&
      !ULIST.test(lines[i]) &&
      !OLIST.test(lines[i]) &&
      !(lines[i].includes("|") && TABLE_DIV.test(lines[i + 1] || ""))
    ) {
      para.push(lines[i++]);
    }
    root.append(el("p", { class: "md-p" }, renderInline(para.join("\n"))));
  }

  return root;
}

/** 入れ子のリスト。インデント幅は 2 か 4 のどちらでも動く（深さで見る）。 */
function parseList(lines, start, root) {
  const first = ULIST.exec(lines[start]) || OLIST.exec(lines[start]);
  const baseIndent = first[1].length;
  const ordered = Boolean(OLIST.exec(lines[start]));
  const list = el(ordered ? "ol" : "ul", { class: "md-list" });
  let i = start;

  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      // 空行1つは項目内の続き。2つ続いたらリストを閉じる。
      if (!(lines[i + 1] || "").trim()) break;
      i++;
      continue;
    }
    const m = ULIST.exec(line) || OLIST.exec(line);
    if (!m) break;
    const indent = m[1].length;
    if (indent < baseIndent) break;
    if (indent > baseIndent) {
      // 深い項目は直前の項目の中に入れる（入れ子リスト）。
      const nested = el("div", {});
      i = parseList(lines, i, nested);
      const lastLi = list.lastElementChild;
      if (lastLi) lastLi.append(...nested.childNodes);
      continue;
    }
    const li = el("li", {}, renderInline(m[3]));
    list.append(li);
    i++;
  }

  root.append(list);
  return i;
}

export default renderMarkdown;
