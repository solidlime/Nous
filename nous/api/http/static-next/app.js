/* Nous WebUI next — 入口。タブを1つ足すのは TABS に1行。
 *
 * 改訂22: 器は `prototype/webui-mock/index.html` の topbar 構成に寄せた
 * （logo / tab-bar / topstatus / 在席トグル）。データ層は lib/ の本物だけ。
 * 旧 `static/`（28,443行）は S8 まで並走させる。
 */
import { el, render, state } from "./lib/core.js";
import { isAbsent, restoreAbsent, setAbsent } from "./lib/shell.js";

const TABS = [
  {
    id: "agents",
    label: "エージェント",
    load: () => import("./tabs/agents.js").then((m) => m.loadAgents),
  },
  {
    id: "dev",
    label: "開発",
    load: () => import("./tabs/dev.js").then((m) => m.loadDev),
  },
  {
    id: "housing",
    label: "住居",
    load: () => import("./tabs/housing.js").then((m) => m.loadHousing),
  },
  {
    id: "memory",
    label: "記憶",
    load: () => import("./tabs/memory.js").then((m) => m.loadMemory),
  },
  {
    id: "equipment",
    label: "装備",
    load: () => import("./tabs/equipment.js").then((m) => m.loadEquipment),
  },
  {
    id: "media",
    label: "メディア",
    load: () => import("./tabs/media.js").then((m) => m.loadMedia),
  },
  {
    id: "timeline",
    label: "タイムライン",
    load: () => import("./tabs/timeline.js").then((m) => m.loadTimeline),
  },
  {
    id: "wiki",
    label: "Wiki",
    load: () => import("./tabs/wiki.js").then((m) => m.loadWiki),
  },
  {
    id: "config",
    label: "設定",
    load: () => import("./tabs/config.js").then((m) => m.loadConfig),
  },
];

const roots = new Map();
const loaders = new Map();
const leaveHooks = new Map();

function topbar() {
  const bar = el("header", { class: "topbar" });
  bar.append(el("div", { class: "logo" }, "Nous", el("small", {}, "v5")));

  const tabBar = el("nav", { class: "tab-bar", role: "tablist" });
  for (const t of TABS) {
    tabBar.append(
      el(
        "button",
        {
          type: "button",
          role: "tab",
          class: "tab-btn",
          "data-tab": t.id,
          "aria-selected": "false",
          onclick: () => (location.hash = `#${t.id}`),
        },
        t.label,
      ),
    );
  }
  bar.append(tabBar);

  const sse = el(
    "span",
    {},
    el("span", { class: "dot warn", id: "sse-dot" }),
    "SSE",
  );
  const status = el("span", { class: "sec", id: "hdr-status" }, "待機");
  const lbl = el(
    "span",
    { class: "lbl", id: "absent-label" },
    isAbsent() ? "不在" : "在席",
  );
  const toggle = el("button", {
    class: "absent-toggle",
    id: "absent-toggle",
    type: "button",
    role: "switch",
    "aria-checked": String(!isAbsent()),
    "aria-label": "在席/不在の切り替え",
    title: "不在にすると、応答を待っている質問を取り消します",
    onclick: () => setAbsent(!isAbsent()),
  });
  const wrap = el(
    "span",
    { class: `absent-wrap${isAbsent() ? " is-absent" : ""}` },
    lbl,
    toggle,
  );

  bar.append(el("div", { class: "topstatus" }, sse, status, wrap));
  return bar;
}

function tabOf(hash) {
  const id = String(hash || "").replace(/^#/, "");
  return TABS.some((t) => t.id === id) ? id : TABS[0].id;
}

async function show(id) {
  state.tab = id;
  // タブを離れる／描き直すタイミングで SSE などを必ず閉じる（重複接続の防止）。
  for (const [key, hook] of leaveHooks) {
    hook();
    leaveHooks.delete(key);
  }
  for (const btn of document.querySelectorAll("[data-tab]")) {
    btn.setAttribute("aria-selected", String(btn.dataset.tab === id));
    btn.classList.toggle("active", btn.dataset.tab === id);
  }
  for (const view of document.querySelectorAll("[data-panel]")) {
    view.hidden = view.dataset.panel !== id;
  }

  const root = roots.get(id);
  if (!root) return;
  const ctx = { onLeave: (fn) => leaveHooks.set(id, fn) };
  try {
    const loader =
      loaders.get(id) || (await TABS.find((t) => t.id === id).load());
    loaders.set(id, loader);
    await loader(root, ctx);
  } catch (err) {
    render(
      root,
      el("p", { class: "err" }, `画面の組み立てに失敗した: ${err.message}`),
    );
  }
}

function mount(host) {
  const main = el("main");

  for (const t of TABS) {
    const root = el("section", {
      class: "panel",
      "data-panel": t.id,
      hidden: true,
    });
    roots.set(t.id, root);
    main.append(root);
  }

  render(host, topbar(), main);
  host.classList.add("nous-shell");
  // toast の置き場 (モックの #toast-host と同じ器)。二重 mount でも1つだけ作る。
  if (!document.getElementById("toast-host")) {
    host.append(el("div", { class: "toast-host", id: "toast-host", "aria-live": "polite" }));
  }
  window.addEventListener("hashchange", () => show(tabOf(location.hash)));
  window.addEventListener("nous:refresh", () => show(state.tab));
  show(tabOf(location.hash));
}

document.addEventListener("DOMContentLoaded", () => {
  const host = document.getElementById("app");
  if (!host) return;
  state.persona = host.dataset.persona || null;
  restoreAbsent();
  mount(host);
});
