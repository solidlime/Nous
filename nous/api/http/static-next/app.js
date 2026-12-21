/* Nous WebUI next — 入口。タブを1つ足すのは TABS に1行。
 *
 * 改訂22: 器は `prototype/webui-mock/index.html` の topbar 構成に寄せた
 * （logo / tab-bar / topstatus / 在席トグル）。データ層は lib/ の本物だけ。
 * 旧 `static/`（28,443行）は S8 で削除済み。画面の入口はここ（`/` が本番）。
 */
import { el, ensurePersona, get, render, savedPersona, state, switchPersona } from "./lib/core.js";
import { faceSrc, displayName, roleSuffix } from "./lib/chatmsg.js";
import { icon } from "./lib/icons.js";
import { isAbsent, restoreAbsent, setAbsent } from "./lib/shell.js";
import { attachTablist } from "./lib/tablist.js";

const TABS = [
  {
    id: "agents",
    label: "エージェント",
    load: () => import("./tabs/agents.js").then((m) => m.loadAgents),
  },
  {
    id: "dev",
    label: "会話",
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

/* ---- ペルソナ切替（topbar） --------------------------------------------
 * #app の外に置く。タブの再マウントで作り直されないので、開閉状態と選択が飛ばない。
 * 一覧は起動時に ensurePersona() で1回だけ取る（以降は state を読むだけ）。 */
const switchHost = el("div", { class: "persona-switch", id: "persona-switch" });
let menuOpen = false;
let tabBarEl = null;

/* タブ列が横スクロールで溢れている時だけ右端をフェードする（next.css の 1080px 以下の節）。
 * scrollWidth/clientWidth が 0 の環境でも負の max で壊れない。 */
function updateTabOverflow(bar) {
  if (!bar) return;
  const max = bar.scrollWidth - bar.clientWidth;
  bar.dataset.overflow = String(max > 1);
  bar.dataset.atEnd = String(bar.scrollLeft >= max - 1);
}


function personaItem(id) {
  const role = state.personaRoles[id] || "";
  return el(
    "button",
    {
      class: `persona-item${id === state.persona ? " active" : ""}`,
      type: "button",
      role: "menuitem",
      onclick: () => pickPersona(id),
    },
    el("img", { class: "avatar-sm", src: faceSrc(id), alt: "" }),
    el(
      "span",
      { class: "pinfo" },
      el("span", { class: "pname" }, displayName(id)),
      roleSuffix(id, role) ? el("span", { class: "prole" }, roleSuffix(id, role)) : null,
    ),
  );
}

function personaMenu() {
  const menu = el("div", { class: "persona-menu", role: "menu" });
  if (!state.personas.length) menu.append(el("p", { class: "muted" }, "ペルソナがまだ居ない。"));
  for (const id of state.personas) menu.append(personaItem(id));
  return menu;
}

function paintPersonaSwitch() {
  const id = state.persona;
  const role = (id && state.personaRoles[id]) || "";
  const btn = el(
    "button",
    {
      class: "persona-btn",
      type: "button",
      "aria-haspopup": "menu",
      "aria-expanded": String(menuOpen),
      title: "相手を切り替える",
      onclick: (e) => {
        e.stopPropagation();
        menuOpen = !menuOpen;
        paintPersonaSwitch();
      },
    },
    el("img", { class: "avatar-sm", src: faceSrc(id), alt: "" }),
    el(
      "span",
      { class: "pinfo" },
      el("span", { class: "pname" }, id ? displayName(id) : "相手を選ぶ"),
      roleSuffix(id, role) ? el("span", { class: "prole" }, roleSuffix(id, role)) : null,
    ),
    el("span", { class: "caret" }, icon("caretDown", 11)),
  );
  switchHost.replaceChildren(...[btn, menuOpen ? personaMenu() : null].filter(Boolean));
}

function closeMenu() {
  if (!menuOpen) return;
  menuOpen = false;
  paintPersonaSwitch();
}

function pickPersona(id) {
  if (!id) return;
  if (id === state.persona) {
    closeMenu();
    return;
  }
  if (state.tab === "config" && !window.confirm(`${id} に切り替える。未保存の設定があれば先に保存してちょうだい。切り替える？`)) {
    closeMenu();
    return;
  }
  switchPersona(id);
  closeMenu();
  // hash は変えず、いま開いているタブを開き直して選択中の口を差し替える。
  void show(state.tab);
}

/* ---- 承認バッジ。未処理の件数だけ出す。重くしないよう初回 + 30秒 + タブ遷移時。 */
const approveBadge = el(
  "button",
  {
    class: "topbar-badge",
    type: "button",
    hidden: true,
    title: "承認待ちの差分を開く",
    onclick: () => {
      window.__nousFocusApprovals = true;
      if (location.hash === "#dev") {
        window.dispatchEvent(new Event("nous:focus-approvals"));
      } else {
        location.hash = "#dev";
      }
    },
  },
  "",
);

async function updateApprovals() {
  const res = await get("/api/dev/approvals?project=__all__");
  if (!res.ok) return; // 権限が無い環境では何も出さない
  const n = (res.data && res.data.approvals ? res.data.approvals : []).length;
  approveBadge.hidden = n === 0;
  approveBadge.textContent = "承認待ち " + n;
}

function topbar() {
  const bar = el("header", { class: "topbar" });
  bar.append(el("div", { class: "logo" }, "Nous", el("small", {}, "v5")));
  bar.append(switchHost);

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
  attachTablist(tabBar);
  tabBar.addEventListener("scroll", () => updateTabOverflow(tabBar), { passive: true });
  tabBarEl = tabBar;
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

  bar.append(el("div", { class: "topstatus" }, sse, status, approveBadge, wrap));
  return bar;
}

/* 横スクロールするタブ列（モバイル）で、選んだタブが見える位置へ寄せる。
 * デスクトップは折り返して全部見えているので、はみ出している時だけ動く。 */
function revealTab(btn) {
  const bar = btn.parentElement;
  if (!bar || bar.scrollWidth <= bar.clientWidth) return;
  const t = btn.getBoundingClientRect();
  const b = bar.getBoundingClientRect();
  if (t.left >= b.left && t.right <= b.right) return;
  bar.scrollLeft += t.left - b.left - (b.width - t.width) / 2;
}

/* 仮想キーボードで縮むのは visualViewport 側（CSS の dvh は追従しない）。
 * 会話のコンポーザを画面下に残すため、実測の高さを --vvh に流す（next.css の 640px 節）。 */
function trackViewportHeight() {
  const vv = window.visualViewport;
  if (!vv) return;
  const apply = () => {
    const style = document.documentElement.style;
    style.setProperty("--vvh", Math.round(vv.height) + "px");
    style.setProperty("--vvtop", Math.round(vv.offsetTop || 0) + "px");
  };
  vv.addEventListener("resize", apply);
  vv.addEventListener("scroll", apply);
  apply();
}

function tabOf(hash) {
  const id = String(hash || "").replace(/^#/, "");
  return TABS.some((t) => t.id === id) ? id : TABS[0].id;
}

let showGen = 0;

async function show(id) {
  const gen = ++showGen;
  state.tab = id;
  // タブを離れる／描き直すタイミングで SSE などを必ず閉じる（重複接続の防止）。
  for (const [key, hooks] of leaveHooks) {
    for (const fn of hooks) {
      try {
        fn();
      } catch (err) {
        console.error(err);
      }
    }
    leaveHooks.delete(key);
  }
  for (const btn of document.querySelectorAll("[data-tab]")) {
    const on = btn.dataset.tab === id;
    btn.setAttribute("aria-selected", String(on));
    btn.classList.toggle("active", on);
    if (on) revealTab(btn);
  }
  if (tabBarEl) {
    const bar = tabBarEl;
    const schedule =
      typeof requestAnimationFrame === "function"
        ? requestAnimationFrame
        : (fn) => setTimeout(fn, 0);
    schedule(() => updateTabOverflow(bar));
  }
  for (const view of document.querySelectorAll("[data-panel]")) {
    view.hidden = view.dataset.panel !== id;
  }

  const root = roots.get(id);
  if (!root) return;
  const ctx = {
    onLeave: (fn) => {
      let set = leaveHooks.get(id);
      if (!set) leaveHooks.set(id, (set = new Set()));
      set.add(fn);
    },
  };
  try {
    const loader =
      loaders.get(id) || (await TABS.find((t) => t.id === id).load());
    loaders.set(id, loader);
    await loader(root, ctx);
    if (gen !== showGen || state.tab !== id) return; // 古い描画の後勝ちを捨てる
  } catch (err) {
    if (gen !== showGen || state.tab !== id) return;
    render(
      root,
      el("p", { class: "err" }, `画面の組み立てに失敗した: ${err.message}`),
    );
  }
}

function appFooter() {
  return el(
    "footer",
    { class: "app-footer" },
    el(
      "a",
      { href: "https://github.com/solidlime/Nous", target: "_blank", rel: "noopener" },
      "ソースコード (AGPL-3.0)",
    ),
  );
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

  render(host, topbar(), main, appFooter());
  host.classList.add("nous-shell");
  updateTabOverflow(tabBarEl);
  window.addEventListener("resize", () => updateTabOverflow(tabBarEl));
  // toast の置き場 (モックの #toast-host と同じ器)。二重 mount でも1つだけ作る。
  if (!document.getElementById("toast-host")) {
    host.append(el("div", { class: "toast-host", id: "toast-host", "aria-live": "polite" }));
  }
  // メニューの外側クリック / Esc で閉じる（切替ボタン側は stopPropagation で残す）。
  document.addEventListener("click", closeMenu);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeMenu();
  });
  paintPersonaSwitch();
  void ensurePersona().then(() => paintPersonaSwitch());
  void updateApprovals();
  const badgeTimer = setInterval(() => {
    if (!approveBadge.isConnected) return clearInterval(badgeTimer);
    void updateApprovals();
  }, 30000);
  window.addEventListener("hashchange", () => {
    paintPersonaSwitch();
    void updateApprovals();
    show(tabOf(location.hash));
  });
  window.addEventListener("nous:refresh", () => {
    paintPersonaSwitch();
    show(state.tab);
  });
  show(tabOf(location.hash));
}

document.addEventListener("DOMContentLoaded", () => {
  const host = document.getElementById("app");
  if (!host) return;
  state.persona = savedPersona() || host.dataset.persona || null;
  restoreAbsent();
  trackViewportHeight();
  mount(host);
});
