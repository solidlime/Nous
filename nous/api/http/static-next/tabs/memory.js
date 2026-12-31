/* 記憶タブ。旧 static/features/memories と graph.js の置き換え（S8 の削除ゲート2群）。
 *
 * 見出しを5つに割る:
 *   記憶  — /api/memories/{persona}  全件（offset ページング）。作成・編集・削除もここ
 *   探索  — /api/search/{persona}    語彙検索。結果はスコア付きで出す
 *   観測  — /api/observations/{persona}  直近のフィード（page ページング）
 *   関係  — /api/graph/{persona}     力学モデルを canvas に描く。書込みに合わせて光る
 *   文脈  — /api/project/{persona}/{slug}/context  プロジェクト単位の集約
 *
 * 関係グラフは旧画面（vis-network を unpkg の CDN から読んでいた）の置き換え。
 * 今の CSP は `script-src 'self'` なので、CDN から読む形には戻せない。
 * 依存を持たない自前の力学モデルで描く（lib/graph.js）。理由は #223:
 * CDN 依存はオフラインで絵が出ない、フィルタとドラッグは使っていなかった。
 */
import { apiToken, del, el, empty, emptyCard, ensurePersona, get, post, put, render, skeleton, state } from "../lib/core.js";
import { attachTablist } from "../lib/tablist.js";
import { FLASH_MS, edgeColor, edgeIndex, edgeLabel, edgeWidth, fitToCanvas, flashKeys, hitTest, nodeColor, nodeRadius, seedPositions, stepLayout } from "../lib/graph.js";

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

/** メタ行の項目（#304）。「 ・ 」で1本の文字列に繋ぐと、幅が足りない時に
 * 行の好きな位置で折れて「模擬宇／宙」のように語が割れる。項目のまま渡す。 */
export function metaItems(m) {
  return [
    `重要度 ${Number(m?.importance ?? 0).toFixed(2)}`,
    m?.emotion && m.emotion !== "neutral" ? String(m.emotion) : null,
    (m?.tags || []).join(", ") || null,
    m?.created_at ? String(m.created_at).slice(0, 16).replace("T", " ") : null,
  ].filter(Boolean);
}

function memoryCard(m, onChanged) {
  const key = String(m?.key ?? "");
  const body = el("h3", {}, memoryTitle(m));
  const meta = el(
    "div",
    { class: "muted card-meta" },
    metaItems(m).map((t) => el("span", { class: "meta-item" }, t)),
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
      "section",
      { class: "card" },
      el("h3", {}, "新しく覚えさせる"),
      el("div", { class: "frow" }, el("label", {}, "本文"), el("div", { class: "ctl" }, content)),
      el("div", { class: "frow" }, el("label", {}, "重要度"), el("div", { class: "ctl" }, importance)),
      el("div", { class: "frow" }, el("label", {}, "タグ"), el("div", { class: "ctl" }, tags)),
      el("div", { class: "actions" }, add),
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

  render(
    root,
    el("h2", {}, "探索"),
    el(
      "div",
      { class: "frow" },
      el("label", {}, "検索語"),
      el("div", { class: "ctl" }, q, mode, go),
    ),
    note,
    list,
  );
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

async function viewGraph(root, persona, ctx) {
  const note = el("p", { class: "muted" }, "読み込み中…");
  const canvas = el("canvas", { class: "graph-canvas" });
  const detail = el(
    "aside",
    { class: "graph-detail" },
    el("p", { class: "muted" }, "ノードを押すと本文が出る。"),
  );
  const wrap = el("div", { class: "graph-wrap" }, canvas, detail);

  const res = await get(`/api/graph/${encodeURIComponent(persona)}?limit=200`);
  if (!res.ok) {
    render(root, el("h2", {}, "関係"), el("p", { class: "muted" }, `取得に失敗した: ${res.error}`));
    return;
  }

  const nodes = Array.isArray(res.data?.nodes) ? res.data.nodes : [];
  const edges = edgeIndex(nodes, Array.isArray(res.data?.edges) ? res.data.edges : []);
  const sum = summarizeGraph(res.data);
  const legend = sum.topTags.length
    ? el(
        "div",
        { class: "cards tight" },
        sum.topTags.map(([tag, n]) => el("div", { class: "card" }, el("strong", {}, tag), badge(`${n} 件`))),
      )
    : null;

  render(root, el("h2", {}, "関係"), note, wrap, legend);

  const g2d = canvas.getContext?.("2d");
  if (!nodes.length) {
    note.textContent = "繋がりがまだ無い。";
    wrap.replaceChildren(empty("記憶が溜まるとここに形が出る。"));
    return;
  }
  if (!g2d) {
    // canvas が使えない環境。黙って空にせず、要約だけ残す。
    note.textContent = `${sum.nodes} ノード / ${sum.edges} 辺（この環境では canvas が使えない）`;
    wrap.replaceChildren();
    return;
  }

  // 実寸は CSS が決める。描画前に一度測る（0 なら既定値で退避）。
  const W = canvas.clientWidth || 720;
  const H = canvas.clientHeight || 460;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(W * dpr);
  canvas.height = Math.round(H * dpr);
  g2d.setTransform(dpr, 0, 0, dpr, 0, 0);

  let pos = seedPositions(nodes, { width: W, height: H });

  // 配置は最初に同期的に落ち着かせる。rAF のフレーム数に任せると、
  // タブを開いた瞬間の速度や裏タブでの間引きで**回数が変わり**、同じデータでも
  // 絵が違う（実測: テストは 120 回、ブラウザは 70 回で止まって中央に塌縮した）。
  // 200 ノードでも 200×200×回数なので、数十 ms で終わる。
  //
  // 温度（alpha）を回数で決めるので、何度開いても同じ形になる。
  const SETTLE = Math.min(160, 40 + nodes.length * 2);
  let a = 1;
  for (let i = 0; i < SETTLE; i++) {
    pos = stepLayout(pos, edges, { width: W, height: H, alpha: a });
    a *= 0.955;
  }
  // 力学モデルは等方なので、横長のままだと絵が円くなって左右が余る。
  // 形は変えずに一様倍率だけで収める。
  pos = fitToCanvas(pos, { width: W, height: H });

  const flashUntil = new Map(); // ノード添字 -> 消える時刻
  let raf = 0;
  let stopped = false;

  const draw = () => {
    const now = performance.now();
    g2d.clearRect(0, 0, W, H);

    // 辺。オントロジー辺は色・太さを変え、述語ラベルを中点に置く。
    g2d.font = "10px sans-serif";
    g2d.textAlign = "center";
    g2d.textBaseline = "middle";
    for (const e of edges) {
      const a = pos[e.source];
      const b = pos[e.target];
      if (!a || !b) continue;
      g2d.strokeStyle = edgeColor(e);
      g2d.lineWidth = edgeWidth(e);
      g2d.beginPath();
      g2d.moveTo(a.x, a.y);
      g2d.lineTo(b.x, b.y);
      g2d.stroke();
      const label = edgeLabel(e);
      if (label) {
        g2d.fillStyle = "rgba(200,190,255,0.75)";
        g2d.fillText(label, (a.x + b.x) / 2, (a.y + b.y) / 2);
      }
    }

    for (let i = 0; i < pos.length; i++) {
      const p = pos[i];
      const r = nodeRadius(nodes[i]);
      const lit = (flashUntil.get(i) || 0) > now;
      if (lit) {
        // 発火は「外側の輪」で出す。ノード自体を大きくすると配置が崩れて見える。
        g2d.beginPath();
        g2d.arc(p.x, p.y, r + 6, 0, Math.PI * 2);
        g2d.fillStyle = "rgba(255,255,255,0.22)";
        g2d.fill();
      }
      g2d.beginPath();
      g2d.arc(p.x, p.y, r, 0, Math.PI * 2);
      g2d.fillStyle = lit ? "#ffffff" : nodeColor(nodes[i]);
      g2d.fill();
    }
  };

  const tick = () => {
    if (stopped) return;
    draw();
    // 発火が残っている間だけ回す。配置はもう動かない。
    const flashing = [...flashUntil.values()].some((t) => t > performance.now());
    raf = flashing ? requestAnimationFrame(tick) : 0;
  };

  const wake = () => {
    if (!raf && !stopped) raf = requestAnimationFrame(tick);
  };

  note.textContent = `${sum.nodes} ノード / ${sum.edges} 辺。押すと本文が出る。書込みに合わせて光る。`;
  draw();
  if ([...flashUntil.values()].length) wake();

  // 押した位置に一番近いノードを出す。
  canvas.addEventListener("click", (ev) => {
    const rect = canvas.getBoundingClientRect();
    const i = hitTest(pos, nodes, ev.clientX - rect.left, ev.clientY - rect.top);
    if (i < 0) return;
    const n = nodes[i];
    flashUntil.set(i, performance.now() + FLASH_MS);
    wake();
    if (n.kind === "entity") {
      const rels = edges
        .filter((e) => e.type === "ontology" && (e.source === i || e.target === i))
        .slice(0, 20);
      const endpoint = (node) => (node?.key || "").replace(/^ent:/, "");
      detail.replaceChildren(
        el("h3", {}, String(n.label || n.key)),
        el("p", { class: "muted" }, n.entity_type ? String(n.entity_type) : "種類不明"),
        el(
          "ul",
          {},
          ...rels.map((e) =>
            el(
              "li",
              {},
              `${endpoint(nodes[e.source])} —${String(e.relation ?? "")}→ ${endpoint(nodes[e.target])}`,
            ),
          ),
        ),
      );
    } else {
      detail.replaceChildren(
        el("h3", {}, n.key),
        el("p", {}, String(n.content || "（本文なし）")),
        n.tags?.length ? el("p", { class: "muted" }, n.tags.join(" / ")) : null,
      );
    }
  });

  // 発火の購読。記憶の書込みに合わせてノードを光らせる。
  // EventSource はヘッダを送れないので鍵は ?token= で渡す。
  //
  // 設定 `brain_graph_flash_enabled` が false なら購読しない。旧画面はこれを
  // 読んでいた（features/graph.js:246）ので、新画面が読まないと旧画面の削除で
  // 孤児になる。発光は「あってもなくてもグラフは読める」程度の装飾なので、
  // 既定は ON のまま（session_config.py:191 の default=True）。
  const at = new Map();
  nodes.forEach((n, i) => {
    at.set(n.key, i);
  });
  const q = new URLSearchParams({ persona });
  const token = apiToken();
  if (token) q.set("token", token);
  let es = null;
  const subscribe = async () => {
    const cfg = await get(`/api/personas/${encodeURIComponent(persona)}/config`);
    // 取れなかったときは購読する。装飾が消えるより、光るほうが元の姿に近い。
    if (cfg.ok && cfg.data?.brain_graph_flash_enabled === false) {
      note.textContent += "（発火の表示は設定で切られている）";
      return;
    }
    try {
      es = new EventSource(`/api/memory/wiring/stream?${q}`);
      es.addEventListener("wiring", (msg) => {
        let ev;
        try {
          ev = JSON.parse(msg.data);
        } catch {
          return;
        }
        let hit = false;
        for (const key of flashKeys(ev)) {
          const i = at.get(key);
          if (i === undefined) continue;
          flashUntil.set(i, performance.now() + FLASH_MS);
          hit = true;
        }
        if (hit) wake();
      });
    } catch {
      // 購読できなくてもグラフは見える。発火だけが無い。
    }
  };
  await subscribe();

  ctx?.onLeave?.(() => {
    stopped = true;
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    es?.close();
  });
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
        { class: "card" },
        el("h3", {}, title),
        items.length
          ? el("ul", {}, items.map((it) => el("li", {}, String(it.content ?? it.title ?? it).slice(0, 200))))
          : el("p", { class: "muted" }, "無し。"),
      );
    const countsRows = [
      ["記憶", counts.memories],
      ["決定", counts.decisions],
      ["未解決の問い", counts.open_questions],
      ["Wiki", counts.wiki],
    ].flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, String(v ?? 0))]);
    box.replaceChildren(
      el("section", { class: "card" }, el("dl", { class: "kv" }, countsRows)),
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

  render(
    root,
    el("h2", {}, "文脈"),
    el("div", { class: "frow" }, el("label", {}, "プロジェクト名"), el("div", { class: "ctl" }, slug, go)),
    note,
    box,
  );
}

const VIEWS = [
  { id: "memories", label: "記憶", load: viewMemories },
  { id: "search", label: "探索", load: viewSearch },
  { id: "observations", label: "観測", load: viewObservations },
  { id: "graph", label: "関係", load: viewGraph },
  { id: "project", label: "文脈", load: viewProject },
];

export async function loadMemory(root, ctx) {
  const persona = await ensurePersona();
  if (!persona) {
    render(root, emptyCard("ペルソナがまだ居ない。"));
    return;
  }

  const body = el("div", {});
  const nav = el("div", { class: "setnav", role: "tablist" });
  attachTablist(nav);
  const show = async (id) => {
    // role="tab" は aria-selected と active を揃える（読み上げが選択済みを出せない）。
    for (const b of nav.querySelectorAll("button")) {
      const on = b.dataset.view === id;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", String(on));
    }
    body.replaceChildren(el("div", { class: "sk" }));
    const view = VIEWS.find((v) => v.id === id);
    await view.load(body, persona, ctx);
  };

  for (const v of VIEWS) {
    nav.append(
      el("button", { type: "button", role: "tab", "data-view": v.id, onclick: () => show(v.id) }, v.label),
    );
  }
  render(root, el("div", { class: "card" }, nav), body);
  show(VIEWS[0].id);
}
