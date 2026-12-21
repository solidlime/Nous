/* 開発ドックの器。改訂22 の正本（prototype/webui-mock/index.html 1185–1300行）から
 * レイアウト操作だけを持ってきた。中身（パネル）は各タブが差し込む。
 *
 * モックは初期化が末尾1ブロックに集積していて呼び忘れやすいので、
 * 全部 `initDock()` に畳んだ。パネルを足すときはここに1行足す。
 */

import { el, render } from "./core.js";
import { trapFocus } from "./focus-trap.js";
import { icon } from "./icons.js";

const DOCK_KEY = "nous.dock";

// 2行目以降も描けるよう、列の並びを差し替え可能にする。今は dev タブだけが使う。
let layout = null;

// 3列の並び。モックの静的 HTML と同じ初期構成。
// 中身は呼び出し側（タブ）が差し込む。ここは器だけで、データを作らない。
const LAYOUT = {
  left: [
    { id: "dock-agents", title: "エージェント" },
    { id: "dock-sessions", title: "セッション一覧" },
    { id: "dock-ftree", title: "ファイルツリー" },
  ],
  center: [{ id: "dock-chat", title: "チャット" }],
  right: [{ id: "dock-kanban", title: "カンバン" }],
};

const cols = {};
const panels = new Map();

/** 畳み状態の正は .collapsed クラス（#295）。.dbody のインライン display は
 *  従来どおり併用する——CSS の min-height:120px を落とすのはクラス側の役目で、
 *  クラスが無いと畳んだ棚が120pxの空箱として残る。 */
function setCollapsed(p, hid) {
  p.classList.toggle("collapsed", hid);
  const body = p.querySelector(".dbody");
  body.style.display = hid ? "none" : "";
  body.hidden = hid;
  const cb = p.querySelector("[data-collapse]");
  if (cb) cb.textContent = hid ? "＋" : "─";
}

function dpanel(id, title, body) {
  const head = el(
    "div",
    { class: "dhead" },
    el("span", { class: "t" }, title),
    el("span", { class: "ops" }),
  );
  const collapse = el(
    "button",
    { type: "button", "data-collapse": "1", "aria-label": "折りたたみ" },
    "─",
  );
  head.lastElementChild.append(collapse);
  // 行リサイザはパネルの中に閉じる。兄弟に置くと loadDock の並べ直しで迷子になる。
  const rowRz = el("div", { class: "row-resizer", "aria-hidden": "true" });
  const n = el(
    "section",
    { class: "dpanel", id },
    head,
    el("div", { class: "dbody" }, body),
    rowRz,
  );
  bindRowResizer(rowRz);
  const bodyEl = n.querySelector(".dbody");
  const toggle = () => {
    // body だけ隠す。パネルごと消すと行リサイザが残って隙間が空く。
    setCollapsed(n, bodyEl.style.display !== "none");
    saveDock();
  };
  collapse.onclick = toggle;
  // ヘッダ全面を開閉の的にする（#298）。ボタンは自前の onclick に任せ、
  // ドラッグ（pointerdown から閾値超の移動）は開閉と区別する。
  let downAt = null;
  head.addEventListener("pointerdown", (e) => {
    downAt = { x: e.clientX, y: e.clientY };
  });
  head.addEventListener("click", (e) => {
    if (e.target.closest("button")) return;
    if (downAt && Math.hypot(e.clientX - downAt.x, e.clientY - downAt.y) > 5) return;
    toggle();
  });
  panels.set(id, n);
  return n;
}

// ---- 保存・復元。モックの saveDock/loadDock と同じ形（cols[].panels は id の配列）。
function saveDock() {
  const out = { cols: [], panels: {} };
  for (const [name, col] of Object.entries(cols)) {
    const holder = col.querySelector(".dcol-body") || col;
    out.cols.push({
      col: name,
      flex: col.style.flex || "",
      panels: [...holder.children]
        .filter((p) => p.classList.contains("dpanel"))
        .map((p) => p.id),
    });
  }
  for (const [id, p] of panels) {
    const body = p.querySelector(".dbody");
    const cb = p.querySelector("[data-collapse]");
    out.panels[id] = {
      flex: p.style.flex || "",
      hidden: !!body && body.style.display === "none",
      glyph: cb ? cb.textContent : "─",
    };
  }
  try {
    localStorage.setItem(DOCK_KEY, JSON.stringify(out));
  } catch {
    // 保存できなくても操作は続く
  }
}

function loadDock() {
  let saved = null;
  try {
    saved = JSON.parse(localStorage.getItem(DOCK_KEY) || "null");
  } catch {
    saved = null;
  }
  if (!saved) return;
  for (const c of saved.cols || []) {
    const col = cols[c.col];
    if (!col) continue;
    if (c.flex) col.style.flex = c.flex;
    const holder = col.querySelector(".dcol-body") || col;
    for (const id of c.panels || []) {
      const p = panels.get(id);
      if (p) holder.append(p); // 保存順に並べ直す
    }
  }
  for (const [id, st] of Object.entries(saved.panels || {})) {
    const p = panels.get(id);
    if (!p) continue;
    if (st.flex) p.style.flex = st.flex;
    // 保存された開閉を既定より優先する（開いていたなら開き直す）。
    // 旧保存データ（collapsed クラス導入前）も hidden だけで同じ結果になる。
    setCollapsed(p, !!st.hidden);
    const cb = p.querySelector("[data-collapse]");
    if (cb && st.hidden) cb.textContent = st.glyph || "＋";
  }
}

// ---- 列リサイザ。最小幅は「差」に当てる（モック 1227-1233行のクランプ）。
// 両側を個別に clamp すると合計が増えて3列目が画面外へ押し出される。
function bindColResizer(r) {
  r.addEventListener("mousedown", (e) => {
    e.preventDefault();
    const left = r.previousElementSibling;
    const right = r.nextElementSibling;
    if (!left || !right) return;
    const startX = e.clientX;
    const lw = left.getBoundingClientRect().width;
    const rw = right.getBoundingClientRect().width;
    const mm = (ev) => {
      const d = Math.max(180 - lw, Math.min(rw - 180, ev.clientX - startX));
      left.style.flex = `0 0 ${lw + d}px`;
      right.style.flex = `0 0 ${rw - d}px`;
    };
    const mu = () => {
      document.removeEventListener("mousemove", mm);
      document.removeEventListener("mouseup", mu);
      saveDock();
    };
    document.addEventListener("mousemove", mm);
    document.addEventListener("mouseup", mu);
  });
}

function bindRowResizer(r) {
  r.addEventListener("mousedown", (e) => {
    e.preventDefault();
    const p = r.closest(".dpanel");
    if (!p) return;
    const startY = e.clientY;
    const ph = p.getBoundingClientRect().height;
    const mm = (ev) => {
      p.style.flex = `0 0 ${Math.max(80, ph + (ev.clientY - startY))}px`;
    };
    const mu = () => {
      document.removeEventListener("mousemove", mm);
      document.removeEventListener("mouseup", mu);
      saveDock();
    };
    document.addEventListener("mousemove", mm);
    document.addEventListener("mouseup", mu);
  });
}

/** ドックを組む。`custom` を渡すと LAYOUT の代わりにそれを使う（id は自由）。 */
export function mountDock(root, bodies = {}, custom = null) {
  layout = custom;
  // 再マウントで前回の DOM を掴み続けないよう、器の参照は毎回捨てる。
  for (const k of Object.keys(cols)) delete cols[k];
  panels.clear();
  const name = (label) => {
    const col = el("div", { class: "dcol", "data-col": label });
    cols[label] = col;
    return col;
  };

  const dock = el("div", { class: "dock", id: "dev-dock" });
  let rightTrap = null;
  const releaseRight = () => {
    rightTrap?.release();
    rightTrap = null;
  };
  const closeRail = () => {
    const hadRight = dock.classList.contains("right-open");
    releaseRight();
    dock.classList.remove("rail-open", "right-open");
    const toggle = root.querySelector(".tools-toggle");
    if (toggle) {
      toggle.setAttribute("aria-expanded", "false");
      if (hadRight && toggle.focus) toggle.focus();
    }
  };
  // 900px 未満で左レールを閉じる口（レール内の ✕ / 背後の幕 / Esc）。
  const backdrop = el("div", { class: "rail-backdrop", "aria-hidden": "true" });
  backdrop.addEventListener("click", closeRail);
  const left = name("left");
  left.append(
    el("button", { class: "btn ghost tiny rail-close", type: "button", "aria-label": "一覧を閉じる", onclick: closeRail }, icon("x", 14)),
  );
  const center = name("center");
  const right = name("right");
  right.id = "dev-dock-right";
  // 右サイドバー（ファイル・カンバン・端末）は 640px 以下でオフキャンバスになる。
  // 閉じる口はスクロールする中身の外（右列の先頭）に置き、最後に Tab で中身へ入る順序にする。
  const rightClose = el("button", { class: "btn ghost tiny right-close", type: "button", "aria-label": "サイドバーを閉じる", onclick: closeRail }, icon("x", 14));
  const rightBody = el("div", { class: "dcol-body" });
  right.append(rightClose, rightBody);

  for (const [where, spec] of Object.entries(layout || LAYOUT)) {
    for (const p of spec) {
      const n = dpanel(p.id, p.title, bodies[p.id] || el("p", { class: "muted" }, "…"));
      // `.dpanel` は display:flex なので hidden 属性だけでは隠れない（next.css:561）。
      if (p.hidden) {
        n.hidden = true;
        n.style.display = "none";
      } else if (p.collapsed) {
        // spec 既定の折りたたみ。保存（loadDock）があればそちらが優先される。
        setCollapsed(n, true);
      }
      (where === "right" ? rightBody : cols[where]).append(n);
    }
  }

  const colResizer = () => {
    const r = el("div", { class: "col-resizer", "aria-hidden": "true" });
    bindColResizer(r);
    return r;
  };

  dock.append(backdrop, left, colResizer(), center, colResizer(), right);
  render(root, dock);

  // 右サイドバーと左レールの開閉はドックが持つ（フォーカス封じ込めもここで管理）。
  root.addEventListener("click", (e) => {
    const target = e.target instanceof Element ? e.target : null;
    const toggle = target?.closest(".tools-toggle");
    if (toggle) {
      if (dock.classList.contains("right-open")) {
        closeRail();
        return;
      }
      dock.classList.remove("rail-open");
      dock.classList.add("right-open");
      toggle.setAttribute("aria-expanded", "true");
      releaseRight();
      rightTrap = trapFocus(right, { onEscape: closeRail, initial: rightClose });
      return;
    }
    const railBtn = target?.closest(".rail-toggle");
    if (!railBtn) return;
    if (dock.classList.contains("rail-open")) {
      dock.classList.remove("rail-open");
      return;
    }
    if (dock.classList.contains("right-open")) {
      releaseRight();
      dock.classList.remove("right-open");
      root.querySelector(".tools-toggle")?.setAttribute("aria-expanded", "false");
    }
    dock.classList.add("rail-open");
    railBtn.focus?.();
  });

  loadDock();
}
