/* Markdown → Preact VNode。**innerHTML を一切使わない。**
 *
 * 危険なのは属性だけ（href）。javascript: / data: / vbscript: / file: と
 * プロトコル相対 // を弾く（safeHref）。テキストは全て子ノード、コードも文字列。
 * HTML ブロックの生埋め込みは意図的に非対応。
 */
import { Fragment, h, type ComponentChildren, type VNode } from "preact";

export interface MarkdownOptions {
  onWikiLink?: (slug: string) => void;
  titleFor?: (slug: string) => string;
}

export interface TocItem {
  id: string;
  level: number;
  text: string;
}

/** リンクにしてよい URL だけ通す。危険スキームと // は捨てる。 */
export function safeHref(raw: unknown): string | null {
  const href = String(raw ?? "").trim();
  if (!href) return null;
  // 空白・制御文字を挟んだ `java\tscript:` を潰してから判定する。
  const probe = href.replace(/[\u0000-\u0020]/g, "").toLowerCase();
  if (/^(javascript|data|vbscript|file):/.test(probe)) return null;
  if (probe.startsWith("//")) return null; // プロトコル相対
  if (/^(https?:|mailto:)/.test(probe)) return href;
  if (/^[/#.?]/.test(href)) return href;
  return null;
}

const INLINE =
  /(\[\[([^\[\]|\n]+)(?:\|([^\[\]\n]*))?\]\])|(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(\*[^*\n]+\*)|(~~[^~\n]+~~)|(\[[^\]\n]*\]\([^)\s]+\))/g;

function inlineChildren(src: unknown, opts: MarkdownOptions): ComponentChildren[] {
  const s = String(src ?? "");
  const out: ComponentChildren[] = [];
  let last = 0;
  for (const m of s.matchAll(INLINE)) {
    const at = m.index ?? 0;
    if (at > last) out.push(s.slice(last, at));
    const tok = m[0];
    if (m[2] !== undefined) {
      const slug = m[2].trim();
      const alias = (m[3] || "").trim();
      if (slug) {
        out.push(
          h(
            "button",
            {
              class: "wiki-link",
              type: "button",
              "data-slug": slug,
              onClick: () => opts.onWikiLink?.(slug),
            },
            alias || opts.titleFor?.(slug) || slug,
          ),
        );
      } else {
        out.push(tok);
      }
    } else if (tok.startsWith("`")) {
      out.push(h("code", { class: "md-code" }, tok.slice(1, -1)));
    } else if (tok.startsWith("**")) {
      out.push(h("strong", null, tok.slice(2, -2)));
    } else if (tok.startsWith("~~")) {
      out.push(h("del", null, tok.slice(2, -2)));
    } else if (tok.startsWith("*")) {
      out.push(h("em", null, tok.slice(1, -1)));
    } else {
      const label = tok.slice(1, tok.indexOf("]"));
      const href = safeHref(tok.slice(tok.indexOf("](") + 2, -1));
      if (href) {
        out.push(
          h("a", { class: "md-a", href, target: "_blank", rel: "noopener noreferrer" }, label || href),
        );
      } else {
        out.push(label || tok);
      }
    }
    last = at + tok.length;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}

export function renderInline(src: unknown, opts: MarkdownOptions = {}): VNode<any> {
  return h("span", null, ...inlineChildren(src, opts));
}

// ---- コードの簡易ハイライト ----

const KEYWORDS: Record<string, string> = {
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
const COMMENT: Record<string, string | null> = {
  py: "#",
  python: "#",
  sh: "#",
  bash: "#",
  yaml: "#",
  js: "//",
  ts: "//",
  json: null,
};

export function highlight(code: string, lang?: string): ComponentChildren[] {
  const key = String(lang || "").toLowerCase();
  const words = KEYWORDS[key];
  if (!words) return [String(code)];
  const kw = new Set(words.split(/\s+/).filter(Boolean));
  const mark = COMMENT[key];
  const out: ComponentChildren[] = [];
  const s = String(code);
  let i = 0;
  while (i < s.length) {
    const nl = s.indexOf("\n", i);
    const lineEnd = nl === -1 ? s.length : nl + 1;
    const line = s.slice(i, lineEnd);
    if (mark) {
      const trimmed = line.trimStart();
      if (trimmed.startsWith(mark)) {
        out.push(h("span", { class: "hl-comment" }, line));
        i = lineEnd;
        continue;
      }
    }
    let rest = line;
    while (rest) {
      const str = STRING_RE.exec(rest);
      const num = NUMBER_RE.exec(rest);
      const hit = [str, num].filter(Boolean).sort((a, b) => (a!.index ?? 0) - (b!.index ?? 0))[0];
      if (!hit) {
        out.push(...splitWords(rest, kw));
        break;
      }
      if (hit.index > 0) out.push(...splitWords(rest.slice(0, hit.index), kw));
      out.push(
        h("span", { class: hit === str ? "hl-str" : "hl-num" }, hit[0]),
      );
      rest = rest.slice(hit.index + hit[0].length);
    }
    i = lineEnd;
  }
  return out;
}

function splitWords(chunk: string, kw: Set<string>): ComponentChildren[] {
  const out: ComponentChildren[] = [];
  for (const piece of chunk.split(/(\b\w+\b)/)) {
    if (!piece) continue;
    out.push(kw.has(piece) ? h("span", { class: "hl-kw" }, piece) : piece);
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
const TABLE_DIV = /^\s*\|\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)+\|?\s*$/;

const splitRow = (line: string): string[] =>
  line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim());

/** 見出しの一覧。本文の描画と同じ連番 id（md-sec-N）を振る。 */
export function extractToc(src: unknown): TocItem[] {
  const lines = String(src ?? "").replace(/\r\n?/g, "\n").split("\n");
  const out: TocItem[] = [];
  let i = 0;
  let seq = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (FENCE.test(line)) {
      i++;
      while (i < lines.length && !FENCE.test(lines[i])) i++;
      i++;
      continue;
    }
    const hd = HEADING.exec(line);
    if (hd) {
      seq++;
      out.push({ id: `md-sec-${seq}`, level: hd[1].length, text: hd[2].trim() });
    }
    i++;
  }
  return out;
}

export function renderMarkdown(src: unknown, opts: MarkdownOptions = {}): VNode<any> {
  const lines = String(src ?? "").replace(/\r\n?/g, "\n").split("\n");
  const blocks: ComponentChildren[] = [];
  let i = 0;
  let headingSeq = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (!line.trim()) {
      i++;
      continue;
    }

    const fence = FENCE.exec(line);
    if (fence) {
      const lang = fence[1];
      const body: string[] = [];
      i++;
      while (i < lines.length && !FENCE.test(lines[i])) body.push(lines[i++]);
      i++;
      const code = body.join("\n");
      blocks.push(
        h(
          "pre",
          { class: `md-pre${lang ? ` lang-${lang}` : ""}` },
          h("code", null, ...highlight(code, lang)),
          lang ? h("span", { class: "md-lang" }, lang) : null,
        ),
      );
      continue;
    }

    const hd = HEADING.exec(line);
    if (hd) {
      const level = hd[1].length;
      headingSeq++;
      const tag = `h${level}`;
      blocks.push(
        h(tag, { class: "md-h", id: `md-sec-${headingSeq}` }, ...inlineChildren(hd[2], opts)),
      );
      i++;
      continue;
    }

    if (HR.test(line)) {
      blocks.push(h("hr", { class: "md-hr" }));
      i++;
      continue;
    }

    if (QUOTE.test(line)) {
      const qs: ComponentChildren[] = [];
      let k = 0;
      while (i < lines.length && QUOTE.test(lines[i])) {
        const m = QUOTE.exec(lines[i++])!;
        qs.push(h("p", null, ...inlineChildren(m[1], opts)));
        k++;
      }
      if (k) blocks.push(h("blockquote", { class: "md-quote" }, ...qs));
      continue;
    }

    if (line.includes("|") && TABLE_DIV.test(lines[i + 1] || "")) {
      const head = splitRow(line);
      const aligns = splitRow(lines[i + 1]).map((c) =>
        c.startsWith(":") && c.endsWith(":") ? "center" : c.endsWith(":") ? "right" : "left",
      );
      i += 2;
      const rows: ComponentChildren[] = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        const cells = splitRow(lines[i++]);
        rows.push(
          h(
            "tr",
            null,
            ...cells.map((c, k) =>
              h("td", { style: aligns[k] ? { textAlign: aligns[k] } : undefined }, ...inlineChildren(c, opts)),
            ),
          ),
        );
      }
      blocks.push(
        h(
          "div",
          { class: "md-scroll" },
          h(
            "table",
            { class: "md-table" },
            h(
              "thead",
              null,
              h(
                "tr",
                null,
                ...head.map((c, k) =>
                  h("th", { style: aligns[k] ? { textAlign: aligns[k] } : undefined }, ...inlineChildren(c, opts)),
                ),
              ),
            ),
            h("tbody", null, ...rows),
          ),
        ),
      );
      continue;
    }

    if (ULIST.test(line) || OLIST.test(line)) {
      const res = parseList(lines, i, opts);
      blocks.push(res.node);
      i = res.next;
      continue;
    }

    // 段落。空行・別ブロックの手前までを1つにまとめる（水平線も段落を切る）。
    const para: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !FENCE.test(lines[i]) &&
      !HEADING.test(lines[i]) &&
      !QUOTE.test(lines[i]) &&
      !HR.test(lines[i]) &&
      !ULIST.test(lines[i]) &&
      !OLIST.test(lines[i]) &&
      !(lines[i].includes("|") && TABLE_DIV.test(lines[i + 1] || ""))
    ) {
      para.push(lines[i++]);
    }
    blocks.push(h("p", { class: "md-p" }, ...inlineChildren(para.join("\n"), opts)));
  }

  return h(Fragment, null, ...blocks);
}

function parseList(
  lines: string[],
  start: number,
  opts: MarkdownOptions,
): { node: VNode<any>; next: number } {
  const first = (ULIST.exec(lines[start]) || OLIST.exec(lines[start]))!;
  const baseIndent = first[1].length;
  const ordered = Boolean(OLIST.exec(lines[start]));
  const items: ComponentChildren[] = [];
  let i = start;

  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      if (!(lines[i + 1] || "").trim()) break;
      i++;
      continue;
    }
    const m = ULIST.exec(line) || OLIST.exec(line);
    if (!m) break;
    const indent = m[1].length;
    if (indent < baseIndent) break;
    if (indent > baseIndent) {
      const nested = parseList(lines, i, opts);
      const last = items[items.length - 1] as VNode<any> | undefined;
      if (last && (last as VNode).type === "li") {
        const kids = Array.isArray(last.props.children) ? last.props.children : [last.props.children];
        last.props.children = [...kids, nested.node];
      }
      i = nested.next;
      continue;
    }
    items.push(h("li", null, ...inlineChildren(m[3], opts)));
    i++;
  }

  return { node: h(ordered ? "ol" : "ul", { class: "md-list" }, ...items), next: i };
}

export default renderMarkdown;
