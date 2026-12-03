/* 記憶タブ。旧 static/features/memories と graph.js の置き換え（S8 の削除ゲート2群）。
 *
 * 見出しを5つに割る:
 *   記憶  — /api/memories/{persona}  全件（offset ページング）。作成・編集・削除もここ
 *   探索  — /api/search/{persona}    語彙検索。結果はスコア付きで出す
 *   観測  — /api/observations/{persona}  直近のフィード（page ページング）
 *   関係  — /api/graph/{persona}     語の共起。グラフそのものは描かず、辺の数を嘘なく出す
 *   文脈  — /api/project/{persona}/{slug}/context  プロジェクト単位の集約
 *
 * グラフを SVG の力学モデルで描くと、ノード 200 件で初期表示に数秒かかる。旧画面は
 * vis.js で描いていたが、ここで欲しいのは「どの語が繋がっているか」であって
 * 見た目ではない。だから辺の本数と上位の語を並べる（嘘をつかない範囲で軽い）。
 */
import { del, el, empty, ensurePersona, get, post, put, render, skeleton, state } from "../lib/core.js";

const PER_PAGE = 20;

/** 記憶の見出し。本文は長いので1行に畳む。 */
export function memoryTitle(m) {
  const text = String(m?.content ?? "").replace(/\s+/g, " ").trim();
  return text.length > 90 ? `${text.slice(0, 90)}…` : text || "(空)";
}

/** 重要度の高い順。同値は新しい順（created_at の辞書順で足りる）。 */
export function sortByImportance(rows) {
  return [...rows].sort(
    (a, b) =>
      Number(b?.importance ?? 0) - Number(a?.importance ?? 0) ||
      String(b?.created_at ?? "").localeCompare(String(a?.created_at ?? "")),
  );
}

/** グラフ応答を人が読める形に畳む。nodes/edges の実数はサーバーの値を優先する。 */
export function summarizeGraph(data) {
  const nodes = Array.isArray(data?.nodes) ? data.nodes : [];
  const edges = Array.isArray(data?.edges) ? data.edges : [];
  const counts = new Map();
  for (const n of nodes) for (const t of n?.tags || []) counts.set(t, (counts.get(t) || 0) + 1);
  const topTags = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 12);
  return {
    nodes: Number(data?.node_count ?? nodes.length),
    edges: Number(data?.edge_count ?? edges.length),
    topTags,
  };
}

/** 「1/3」形式。0 件でも 1 ページ目と出す（空のときに 0/0 にしない）。 */
export function pageLabel(page, totalPages) {
  const total = Math.max(1, Number(totalPages) || 1);
  const now = Math.min(Math.max(1, Number(page) || 1), total);
  return `${now}/${total}`;
}

function badge(text, cls = "") {
  return el("span", { class: `badge${cls ? ` ${cls}` : ""}` }, text);
}

function memoryCard(m, onChanged) {
  const key = String(m?.key ?? "");
  const body = el("p", {}, memoryTitle(m));
  const meta = el(
    "div",
    { class: "muted" },
    [
      `重要度 ${Number(m?.importance ?? 0).toFixed(2)}`,
      m?.emotion && m.emotion !== "neutral" ? m.emotion : null,
      (m?.tags || []).join(", ") || null,
      m?.created_at ? String(m.created_at).slice(0, 16).replace("T", " ") : null,
    ]
      .filter(Boolean)
      .join(" ・ "),
  );
  const actions = el("div", { class: "actions" });

  const editor = el("div", {});
  const startEdit = () => {
    const box = el("textarea", { rows: "4" }, String(m?.content ?? ""));
    const save = el("button", { class: "btn small", type: "button" }, "保存");
    const cancel = el("button", { class: "btn ghost small", type: "button" }, "取消");
    save.addEventListener("click", async () => {
      const text = box.value.trim();
      if (!text) return;
      save.disabled = true;
      const res = await put(
        `/api/memories/${encodeURIComponent(state.persona)}/${encodeURIComponent(key)}`,
        { content: text },
      );
      save.disabled = false;
      if (!res.ok) {
        editor.replaceChildren(el("p", { class: "err" }, `保存に失敗した: ${res.error}`));
        return;
      }
      onChanged();
    });
    cancel.addEventListener("click", () => editor.replaceChildren());
    editor.replaceChildren(box, el("div", { class: "actions" }, save, cancel));
  };

  const remove = async () => {
    if (!confirm(`この記憶を消す？\n\n${memoryTitle(m)}`)) return;
    const res = await del(
      `/api/memories/${encodeURIComponent(state.persona)}/${encodeURIComponent(key)}`,
    );
    if (!res.ok) {
      editor.replaceChildren(el("p", { class: "err" }, `削除に失敗した: ${res.error}`));
      return;
    }
    onChanged();
  };

  actions.append(
    el("button", { class: "btn ghost small", type: "button", onclick: startEdit }, "編集"),
    el("button", { class: "btn ghost small", type: "button", onclick: remove }, "削除"),
  );

  return el("article", { class: "card", "data-key": key }, body, meta, actions, editor);
}

// ---- 各ビュー ----

async function viewMemories(root, persona) {
  let offset = 0;
  const list = el("div", { class: "cards tight" });
  const note = el("p", { class: "muted" }, "読み込み中…");
  const prev = el("button", { class: "btn ghost small", type: "button" }, "前へ");
  const next = el("button", { class: "btn ghost small", type: "button" }, "次へ");
  const pager = el("div", { class: "actions" }, prev, next);

  const load = async () => {
    list.replaceChildren(skeleton(3));
    const res = await get(
      `/api/memories/${encodeURIComponent(persona)}?limit=${PER_PAGE}&offset=${offset}`,
    );
    if (!res.ok) {
      list.replaceChildren();
      note.textContent = `取得に失敗した: ${res.error}`;
      return;
    }
    const rows = res.data.memories || [];
    const total = Number(res.data.total ?? rows.length);
    const totalPages = Math.max(1, Math.ceil(total / PER_PAGE));
    note.textContent = `${total} 件（${pageLabel(offset / PER_PAGE + 1, totalPages)}）`;
    prev.disabled = offset === 0;
    next.disabled = offset + PER_PAGE >= total;
    list.replaceChildren(
      ...(rows.length ? rows.map((m) => memoryCard(m, load)) : [empty("記憶がまだ無い。")]),
    );
  };

  prev.addEventListener("click", () => {
    offset = Math.max(0, offset - PER_PAGE);
    load();
  });
  next.addEventListener("click", () => {
    offset += PER_PAGE;
    load();
  });

  // 作成。content だけ必須（サーバーの CreateMemoryRequest と同じ）。
  const content = el("textarea", { rows: "3", placeholder: "覚えておくこと" });
  const importance = el("input", { type: "number", min: "0", max: "1", step: "0.05", value: "0.5" });
  const tags = el("input", { type: "text", placeholder: "タグ（カンマ区切り）" });
  const add = el("button", { class: "btn", type: "button" }, "追加");
  add.addEventListener("click", async () => {
    const text = content.value.trim();
    if (!text) return;
    add.disabled = true;
    const res = await post(`/api/memories/${encodeURIComponent(persona)}`, {
      content: text,
      importance: Number(importance.value) || 0.5,
      tags: tags.value
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean),
    });
    add.disabled = false;
    if (!res.ok) {
      note.textContent = `追加に失敗した: ${res.error}`;
      return;
    }
    content.value = "";
    tags.value = "";
    await load();
  });

  render(
    root,
    el("h2", {}, "記憶"),
    el(
      "div",
      { class: "glass" },
      el("h3", {}, "新しく覚えさせる"),
      content,
      el("div", { class: "actions" }, importance, tags, add),
    ),
    note,
    list,
    pager,
  );
  await load();
}

async function viewSearch(root, persona) {
  const q = el("input", { type: "search", placeholder: "語彙で探す（例: 模擬宇宙）" });
  const mode = el(
    "select",
    {},
    ["hybrid", "semantic", "keyword"].map((m) => el("option", { value: m }, m)),
  );
  const go = el("button", { class: "btn", type: "button" }, "探す");
  const note = el("p", { class: "muted" }, "語を入れて探す。");
  const list = el("div", { class: "cards tight" });

  const run = async () => {
    const term = q.value.trim();
    if (!term) return;
    list.replaceChildren(skeleton(2));
    const res = await get(
      `/api/search/${encodeURIComponent(persona)}?q=${encodeURIComponent(term)}&limit=20&mode=${encodeURIComponent(mode.value)}`,
    );
    if (!res.ok) {
      list.replaceChildren();
      note.textContent = `検索に失敗した: ${res.error}`;
      return;
    }
    const rows = res.data.results || [];
    note.textContent = `${rows.length} 件（${mode.value}）`;
    list.replaceChildren(...(rows.length ? rows.map(searchCard) : [empty("当たらなかった。")]));
  };

  const searchCard = (r) => {
    const m = { ...(r.memory || {}) };
    const card = memoryCard(m, run);
    // スコアは順位の根拠。0.8 のような数だけ出すと意味が伝わらないので
    // どの経路で当たったかを添える。
    card.append(
      el("div", { class: "muted" }, `score ${Number(r.score ?? 0).toFixed(3)}${r.source ? ` ・ ${r.source}` : ""}`),
    );
    return card;
  };

  go.addEventListener("click", run);
  q.addEventListener("keydown", (e) => {
    if (e.key === "Enter") run();
  });

  render(root, el("h2", {}, "探索"), el("div", { class: "actions" }, q, mode, go), note, list);
}

async function viewObservations(root, persona) {
  let page = 1;
  const note = el("p", { class: "muted" }, "読み込み中…");
  const list = el("div", { class: "cards tight" });
  const prev = el("button", { class: "btn ghost small", type: "button" }, "前へ");
  const next = el("button", { class: "btn ghost small", type: "button" }, "次へ");
  const pager = el("div", { class: "actions" }, prev, next);

  const load = async () => {
    list.replaceChildren(skeleton(3));
    const res = await get(
      `/api/observations/${encodeURIComponent(persona)}?page=${page}&per_page=${PER_PAGE}&sort=desc`,
    );
    if (!res.ok) {
      list.replaceChildren();
      note.textContent = `取得に失敗した: ${res.error}`;
      return;
    }
    const rows = res.data.memories || [];
    const totalPages = Number(res.data.total_pages || 1);
    note.textContent = `${Number(res.data.total_count ?? rows.length)} 件（${pageLabel(page, totalPages)}）`;
    prev.disabled = page <= 1;
    next.disabled = page >= totalPages;
    list.replaceChildren(...(rows.length ? rows.map((m) => memoryCard(m, load)) : [empty("観測がまだ無い。")]));
  };

  prev.addEventListener("click", () => {
    page = Math.max(1, page - 1);
    load();
  });
  next.addEventListener("click", () => {
    page += 1;
    load();
  });

  render(root, el("h2", {}, "観測"), note, list, pager);
  await load();
}

async function viewGraph(root, persona) {
  const note = el("p", { class: "muted" }, "読み込み中…");
  const box = el("div", {});

  const load = async () => {
    const res = await get(`/api/graph/${encodeURIComponent(persona)}?limit=200`);
    if (!res.ok) {
      note.textContent = `取得に失敗した: ${res.error}`;
      return;
    }
    const sum = summarizeGraph(res.data);
    note.textContent = `${sum.nodes} ノード / ${sum.edges} 辺。語の共起で繋いだもの。`;
    box.replaceChildren(
      sum.topTags.length
        ? el(
            "div",
            { class: "cards tight" },
            sum.topTags.map(([tag, n]) => el("div", { class: "card" }, el("strong", {}, tag), badge(`${n} 件`))),
          )
        : empty("繋がりがまだ無い。"),
    );
  };

  render(root, el("h2", {}, "関係"), note, box);
  await load();
}

async function viewProject(root, persona) {
  const slug = el("input", { type: "text", placeholder: "プロジェクト名（例: nous）" });
  const go = el("button", { class: "btn", type: "button" }, "見る");
  const note = el("p", { class: "muted" }, "プロジェクト名を入れる。");
  const box = el("div", {});

  const run = async () => {
    const name = slug.value.trim();
    if (!name) return;
    note.textContent = "読み込み中…";
    const res = await get(
      `/api/project/${encodeURIComponent(persona)}/${encodeURIComponent(name)}/context`,
    );
    if (!res.ok) {
      box.replaceChildren();
      note.textContent = `取得に失敗した: ${res.error}`;
      return;
    }
    const d = res.data;
    const counts = d.counts || {};
    note.textContent = `${d.tag || name} の集約`;
    const section = (title, items) =>
      el(
        "section",
        { class: "glass" },
        el("h3", {}, title),
        items.length
          ? el("ul", {}, items.map((it) => el("li", {}, String(it.content ?? it.title ?? it).slice(0, 200))))
          : el("p", { class: "muted" }, "無し。"),
      );
    box.replaceChildren(
      el(
        "div",
        { class: "cards tight" },
        [
          ["記憶", counts.memories],
          ["決定", counts.decisions],
          ["未解決の問い", counts.open_questions],
          ["Wiki", counts.wiki],
        ].map(([k, v]) => el("div", { class: "card" }, el("strong", {}, String(v ?? 0)), el("p", { class: "muted" }, k))),
      ),
      section("決定事項", d.decisions || []),
      section("未解決の問い", d.open_questions || []),
      section("Wiki", (d.wiki || []).map((w) => w.title ?? w)),
      section("最近の記憶", d.timeline || []),
    );
  };

  go.addEventListener("click", run);
  slug.addEventListener("keydown", (e) => {
    if (e.key === "Enter") run();
  });

  render(root, el("h2", {}, "文脈"), el("div", { class: "actions" }, slug, go), note, box);
}

const VIEWS = [
  { id: "memories", label: "記憶", load: viewMemories },
  { id: "search", label: "探索", load: viewSearch },
  { id: "observations", label: "観測", load: viewObservations },
  { id: "graph", label: "関係", load: viewGraph },
  { id: "project", label: "文脈", load: viewProject },
];

export async function loadMemory(root) {
  const persona = await ensurePersona();
  if (!persona) {
    render(root, empty("ペルソナがまだ居ない。"));
    return;
  }

  const body = el("div", {});
  const nav = el("div", { class: "setnav", role: "tablist" });
  const show = async (id) => {
    for (const b of nav.querySelectorAll("button")) b.classList.toggle("active", b.dataset.view === id);
    body.replaceChildren(el("div", { class: "sk" }));
    const view = VIEWS.find((v) => v.id === id);
    await view.load(body, persona);
  };

  for (const v of VIEWS) {
    nav.append(
      el("button", { type: "button", role: "tab", "data-view": v.id, onclick: () => show(v.id) }, v.label),
    );
  }
  render(root, el("div", { class: "glass" }, nav), body);
  show(VIEWS[0].id);
}
