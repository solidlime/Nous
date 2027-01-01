/* Wiki タブ。共有 Wiki の閲覧のみ（編集は Wiki.js 側）。API は既存の /api/wiki/{persona}。
 * ペルソナの私的Wikiはサーバー側で混ざらない前提なので、ここでは共有分だけ出す。
 */
import { el, emptyCard, ensurePersona, get, put, render } from "../lib/core.js";
import { renderMarkdown } from "../lib/markdown.js";

// サーバー側 nous/application/wiki/categories.py の CATEGORY_LABELS と同じ語・同じ順。
const CATEGORY_ORDER = ["journal", "project", "persona", "other"];
const CATEGORY_LABELS = {
  journal: "日記",
  project: "プロジェクト",
  persona: "人柄",
  other: "その他",
};

/** category を持たない page（旧データ/テストの stub）は "other" 扱い。未知値も "other" に畳む。 */
function categoryOf(p) {
  const c = p.category || "other";
  return CATEGORY_ORDER.includes(c) ? c : "other";
}

async function page(persona, slug) {
  return get(`/api/wiki/${encodeURIComponent(persona)}/${encodeURIComponent(slug)}`);
}

/** updated を JST の `YYYY-MM-DD HH:mm` に整形する。タイムゾーン付きならそのまま、無ければ UTC 扱い。 */
function formatUpdated(updated) {
  const s = String(updated ?? "").trim();
  if (!s) return "";
  const iso = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(s) ? s : `${s.replace(" ", "T")}Z`;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return s;
  const jst = new Date(d.getTime() + 9 * 3600 * 1000);
  const p = (n) => String(n).padStart(2, "0");
  return `${jst.getUTCFullYear()}-${p(jst.getUTCMonth() + 1)}-${p(jst.getUTCDate())} ${p(jst.getUTCHours())}:${p(jst.getUTCMinutes())}`;
}

// テキストノードだけを辿って [[slug]] / [[slug|別名]] を .wiki-link ボタンへ。
// コード・リンクの中は変換しない。innerHTML は使わない。
const WIKILINK_SKIP = new Set(["CODE", "PRE", "A", "SCRIPT", "STYLE"]);
const WIKILINK_RE = /\[\[([^\[\]|\n]+)(?:\|([^\[\]\n]*))?\]\]/g;

function replaceWikilinks(node, titleFor, open) {
  for (const child of [...node.childNodes]) {
    if (child.nodeType === 3) {
      const s = child.nodeValue || "";
      if (!s.includes("[[")) continue;
      WIKILINK_RE.lastIndex = 0;
      let last = 0;
      let frag = null;
      for (let m = WIKILINK_RE.exec(s); m; m = WIKILINK_RE.exec(s)) {
        if (!frag) frag = document.createDocumentFragment();
        if (m.index > last) frag.append(document.createTextNode(s.slice(last, m.index)));
        const slug = m[1].trim();
        const alias = (m[2] || "").trim();
        if (slug) {
          frag.append(
            el(
              "button",
              { class: "wiki-link", type: "button", "data-slug": slug, onclick: () => open(slug) },
              alias || titleFor(slug) || slug,
            ),
          );
        } else {
          frag.append(document.createTextNode(m[0]));
        }
        last = m.index + m[0].length;
      }
      if (frag) {
        if (last < s.length) frag.append(document.createTextNode(s.slice(last)));
        child.replaceWith(frag);
      }
    } else if (child.nodeType === 1 && !WIKILINK_SKIP.has(child.tagName)) {
      replaceWikilinks(child, titleFor, open);
    }
  }
}

/** 本文に h2/h3 が2つ以上あれば目次を作り、見出しへ一意 id を振る。 */
function buildToc(frag, headings) {
  if (headings.length < 2) return null;
  const list = el("div", { class: "wiki-toc-list" });
  headings.forEach((h, i) => {
    const id = `wiki-sec-${i + 1}`;
    h.id = id;
    list.append(
      el(
        "button",
        {
          class: `wiki-toc-item lv${h.tagName === "H3" ? 3 : 2}`,
          type: "button",
          "data-target": id,
          onclick: () => {
            if (typeof h.scrollIntoView === "function") h.scrollIntoView({ behavior: "smooth", block: "start" });
          },
        },
        h.textContent,
      ),
    );
  });
  return el("details", { class: "wiki-toc", open: true }, el("summary", {}, "目次"), list);
}

/** 日記の自動生成スイッチ。実体は settings の wiki.journal_enabled（hot_reload）。 */
function journalToggleRow() {
  const note = el("span", { class: "muted" }, "");
  const toggle = el("input", {
    class: "journal-toggle",
    type: "checkbox",
    "aria-label": "日記の自動生成",
  });
  toggle.addEventListener("change", async () => {
    const next = toggle.checked;
    toggle.disabled = true;
    const res = await put("/api/settings", { category: "wiki", key: "journal_enabled", value: next });
    toggle.disabled = false;
    if (!res.ok) {
      toggle.checked = !next;
      note.textContent = `日記設定の保存に失敗: ${res.error}`;
      return;
    }
    note.textContent = next ? "日記を自動生成する。" : "日記の自動生成を止めた。";
  });
  get("/api/settings").then((res) => {
    const value = res.data?.settings?.wiki?.journal_enabled?.value;
    if (typeof value === "boolean") toggle.checked = value;
  });
  return el("div", { class: "card" }, el("label", {}, toggle, " 日記の自動生成"), " ", note);
}

export async function loadWiki(root) {
  const persona = await ensurePersona();
  if (!persona) {
    render(root, emptyCard("先にエージェントタブで相手を選ぶ。"));
    return;
  }

  render(root, el("div", { class: "sk" }));
  const res = await get(`/api/wiki/${encodeURIComponent(persona)}`);
  if (!res.ok) return render(root, el("p", { class: "err" }, `Wiki の取得に失敗した: ${res.error}`));

  const pages = res.data.pages || [];
  const pageBySlug = new Map();
  const titles = new Map();
  for (const p of pages) {
    if (!p?.slug) continue;
    pageBySlug.set(p.slug, p);
    titles.set(p.slug, p.title || p.slug);
  }
  const titleFor = (slug) => titles.get(slug) || slug;

  const list = el("div", { class: "wiki-list", id: "wiki-list" });
  const title = el("h3", { class: "wiki-title" }, "ページを選ぶ");
  const meta = el("div", { class: "wiki-meta" });
  const head = el("div", { class: "wiki-head" }, title, meta);
  const tocBox = el("div", { class: "wiki-toc-box" });
  const body = el("div", { class: "wiki-body" });
  // 未選択のあいだは .idle で grid の stretch を切る（一覧の高さまで伸びる空箱を防ぐ。#306）。
  const pageCard = el("div", { class: "card wiki-page idle" }, head, tocBox, body);
  // 検索。モックの #wiki-search と同じく一覧だけ畳む。本文は触らないので選択は壊れない。
  // カテゴリ見出しに一致したらそのグループ全体を出す。
  const search = el("input", {
    class: "wiki-search",
    type: "text",
    placeholder: "ページ検索…",
    "aria-label": "ページ検索",
  });
  search.addEventListener("input", () => {
    const q = search.value.trim().toLowerCase();
    for (const g of list.querySelectorAll(".wiki-group")) {
      const labelHit = !q || String(g.dataset.label || "").toLowerCase().includes(q);
      let any = false;
      for (const b of g.querySelectorAll(".wiki-item")) {
        const t = String(b.dataset.title || b.dataset.slug || "").toLowerCase();
        const show = !q || labelHit || t.includes(q);
        b.style.display = show ? "" : "none";
        any = any || show;
      }
      g.style.display = any ? "" : "none";
    }
  });

  let openSeq = 0;
  const open = async (slug) => {
    const seq = ++openSeq;
    pageCard.classList.remove("idle");
    title.textContent = titleFor(slug);
    meta.replaceChildren();
    tocBox.replaceChildren();
    pageCard.querySelector(".wiki-related")?.remove();
    body.textContent = "読み込み中…";
    const one = await page(persona, slug);
    if (seq !== openSeq) return;
    if (!one.ok) {
      body.textContent = `取得に失敗した: ${one.error}`;
      return;
    }
    const data = one.data || {};
    const pageTitle = data.title || titleFor(slug) || slug;
    titles.set(slug, pageTitle);
    title.textContent = pageTitle;

    // メタ行: 更新・カテゴリ・プロジェクト・出典件数・slug（補助）。
    const metaItems = [];
    const updated = formatUpdated(data.updated);
    if (updated) metaItems.push(el("span", { class: "wiki-updated" }, `更新 ${updated}`));
    const category = data.category || pageBySlug.get(slug)?.category;
    if (category) metaItems.push(el("span", { class: "wiki-cat" }, CATEGORY_LABELS[category] || String(category)));
    if (data.project) metaItems.push(el("span", { class: "wiki-proj" }, String(data.project)));
    const sources = Array.isArray(data.sources) ? data.sources.filter((s) => s != null) : [];
    if (sources.length) metaItems.push(el("span", { class: "wiki-src-count" }, `出典 ${sources.length}件`));
    metaItems.push(el("span", { class: "wiki-slug" }, slug));
    meta.replaceChildren(...metaItems);

    // 本文は Markdown。renderMarkdown は innerHTML を使わないのでここが XSS の閉じ込め先。
    const raw = data.content ?? data.body ?? JSON.stringify(data, null, 2);
    const frag = renderMarkdown(raw);
    const first = frag.firstElementChild;
    if (first && first.tagName === "H1" && first.textContent.trim() === pageTitle.trim()) first.remove();
    replaceWikilinks(frag, titleFor, open);
    const toc = buildToc(frag, [...frag.querySelectorAll("h2, h3")]);
    if (toc) tocBox.replaceChildren(toc);
    body.replaceChildren(frag);

    // 関連ページと出典。空なら何も出さない。
    const related = el("div", { class: "wiki-related" });
    if (sources.length) {
      related.append(
        el(
          "details",
          { class: "wiki-sources" },
          el("summary", {}, `出典 ${sources.length}件`),
          el("ul", {}, sources.map((s) => el("li", {}, String(s)))),
        ),
      );
    }
    const chips = (heading, slugs) => {
      const ids = slugs
        .map((s) => (typeof s === "string" ? s : s?.slug))
        .filter((s) => typeof s === "string" && s);
      if (!ids.length) return;
      related.append(
        el(
          "div",
          { class: "wiki-related-group" },
          el("h4", {}, heading),
          el(
            "div",
            { class: "wiki-chips" },
            ids.map((s) =>
              el(
                "button",
                { class: "wiki-chip", type: "button", "data-slug": s, onclick: () => open(s) },
                titleFor(s),
              ),
            ),
          ),
        ),
      );
    };
    chips("関連ページ", Array.isArray(data.links) ? data.links : []);
    chips("このページを参照", Array.isArray(data.backlinks) ? data.backlinks : []);
    if (related.childNodes.length) pageCard.append(related);

    for (const b of list.querySelectorAll(".wiki-item")) b.classList.toggle("sel", b.dataset.slug === slug);
  };

  // サーバーの並び（更新降順）を壊さないよう、カテゴリ内は受け取った順を維持する。
  const buckets = new Map(CATEGORY_ORDER.map((c) => [c, []]));
  for (const p of pages) buckets.get(categoryOf(p)).push(p);
  for (const c of CATEGORY_ORDER) {
    const group = buckets.get(c);
    if (!group.length) continue;
    const box = el(
      "div",
      { class: "wiki-group", "data-category": c, "data-label": CATEGORY_LABELS[c] },
      el("h4", { class: "wiki-group-title" }, CATEGORY_LABELS[c]),
    );
    for (const p of group) {
      box.append(
        el(
          "button",
          { class: "wiki-item", type: "button", "data-slug": p.slug, "data-title": p.title || p.slug, onclick: () => open(p.slug) },
          p.title || p.slug,
        ),
      );
    }
    list.append(box);
  }

  // モックと同じ 3 段: 検索カード → 2 カラム（左に一覧、右に本文）。
  render(
    root,
    el("h2", {}, "Wiki"),
    journalToggleRow(),
    pages.length ? el("div", { class: "card wiki-searchbox" }, search) : false,
    pages.length
      ? el(
          "div",
          { class: "wiki-layout" },
          el("div", { class: "card" }, el("h3", {}, "ページ一覧"), list),
          pageCard,
        )
      : el("p", { class: "muted" }, "ページがまだ無い。"),
  );
}

