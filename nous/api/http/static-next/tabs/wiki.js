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
  const list = el("div", { class: "wiki-list", id: "wiki-list" });
  const body = el("div", { class: "wiki-body" });
  const title = el("h3", {}, "ページを選ぶ");
  // 未選択のあいだは .idle で grid の stretch を切る（一覧の高さまで伸びる空箱を防ぐ。#306）。
  const pageCard = el("div", { class: "card wiki-page idle" }, title, body);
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

  const open = async (slug) => {
    pageCard.classList.remove("idle");
    title.textContent = slug;
    body.textContent = "読み込み中…";
    const one = await page(persona, slug);
    if (!one.ok) {
      body.textContent = `取得に失敗した: ${one.error}`;
      return;
    }
    // 本文は Markdown。renderMarkdown は innerHTML を使わないのでここが XSS の閉じ込め先。
    body.replaceChildren(renderMarkdown(one.data.content ?? one.data.body ?? JSON.stringify(one.data, null, 2)));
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
