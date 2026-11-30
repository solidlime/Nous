/* Nous WebUI next — 入口。タブを1つ足すのは TABS に1行。
 * 改訂21: 旧 static/ は S8 まで並走。こちらは #hash でタブを切り替える。
 */
import { el, render, state } from "./lib/core.js";

const TABS = [
  { id: "agents", label: "エージェント", icon: "users", load: () => import("./tabs/agents.js").then((m) => m.loadAgents) },
  { id: "dev", label: "開発", icon: "code-2", load: () => import("./tabs/dev.js").then((m) => m.loadDev) },
  { id: "housing", label: "住居", icon: "home", load: () => import("./tabs/housing.js").then((m) => m.loadHousing) },
  { id: "wiki", label: "Wiki", icon: "book-open", load: () => import("./tabs/wiki.js").then((m) => m.loadWiki) },
  { id: "config", label: "設定", icon: "sliders-horizontal", load: () => import("./tabs/config.js").then((m) => m.loadConfig) },
];

const roots = new Map();
const loaders = new Map();
const leaveHooks = new Map();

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
  }
  for (const view of document.querySelectorAll("[data-panel]")) {
    view.hidden = view.dataset.panel !== id;
  }

  const root = roots.get(id);
  if (!root) return;
  const ctx = { onLeave: (fn) => leaveHooks.set(id, fn) };
  try {
    const loader = loaders.get(id) || (await TABS.find((t) => t.id === id).load());
    loaders.set(id, loader);
    await loader(root, ctx);
  } catch (err) {
    render(root, el("p", { class: "err" }, `画面の組み立てに失敗した: ${err.message}`));
  }
}

function mount(host) {
  const bar = el("nav", { role: "tablist" });
  const main = el("main");

  for (const t of TABS) {
    bar.append(
      el(
        "button",
        { type: "button", role: "tab", "data-tab": t.id, "aria-selected": "false", onclick: () => (location.hash = `#${t.id}`) },
        el("i", { "data-lucide": t.icon }),
        t.label,
      ),
    );
    const root = el("section", { "data-panel": t.id, hidden: true });
    roots.set(t.id, root);
    main.append(root);
  }

  render(host, bar, main);
  window.addEventListener("hashchange", () => show(tabOf(location.hash)));
  window.addEventListener("nous:refresh", () => show(state.tab));
  show(tabOf(location.hash));
}

document.addEventListener("DOMContentLoaded", () => {
  const host = document.getElementById("app");
  if (!host) return;
  state.persona = host.dataset.persona || null;
  mount(host);
});
