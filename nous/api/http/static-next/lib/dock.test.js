/* lib/dock.js の操作（器・折りたたみ・リサイズ・保存/復元）。
 * jsdom は幅高さを 0 で返すので、測る要素だけ getBoundingClientRect を差し替える。
 */
import { mountDock } from "./dock.js";

const DOCK_KEY = "nous.dock";

beforeEach(() => {
  localStorage.clear();
});

// パネルの id は固定。document に残すと前のドックと id が重なり、jsdom は
// "#id .class" の子孫セレクタを引けなくなる。毎回捨てる。
afterEach(() => {
  document.body.replaceChildren();
});

const rect = (w, h) => () => ({ width: w, height: h, top: 0, left: 0, right: w, bottom: h });

function mount(bodies = {}, custom = null) {
  const root = document.createElement("div");
  const dispose = mountDock(root, bodies, custom);
  document.body.append(root);
  return { root, dock: root.querySelector(".dock"), dispose };
}

// モバイル境界（640px）を跨ぐ matchMedia 変更を起こせるスタブ。
function stubMobile(initial) {
  const original = window.matchMedia;
  const listeners = [];
  let mobile = initial;
  window.matchMedia = (q) => ({
    get matches() {
      return String(q).includes("640px") ? mobile : false;
    },
    media: q,
    addEventListener: (type, fn) => {
      if (type === "change") listeners.push(fn);
    },
    removeEventListener: (type, fn) => {
      const i = listeners.indexOf(fn);
      if (type === "change" && i >= 0) listeners.splice(i, 1);
    },
  });
  return {
    listeners,
    set(next) {
      mobile = next;
      for (const fn of [...listeners]) fn();
    },
    restore() {
      window.matchMedia = original;
    },
  };
}

const drag = (target, from, to) => {
  target.dispatchEvent(new MouseEvent("mousedown", { clientX: from.x, clientY: from.y, bubbles: true, cancelable: true }));
  document.dispatchEvent(new MouseEvent("mousemove", { clientX: to.x, clientY: to.y, bubbles: true }));
  document.dispatchEvent(new MouseEvent("mouseup", { clientX: to.x, clientY: to.y, bubbles: true }));
};

describe("mountDock の器", () => {
  it("3列を col-resizer で挟んで組む", () => {
    const { root, dock } = mount();
    expect(dock.id).toBe("dev-dock");
    expect(dock.querySelectorAll(".dcol")).toHaveLength(3);
    expect(dock.querySelectorAll(".col-resizer")).toHaveLength(2);
    expect([...dock.children].map((n) => n.className)).toEqual([
      "rail-backdrop",
      "dcol",
      "col-resizer",
      "dcol",
      "col-resizer",
      "dcol",
    ]);
    expect(root.querySelector(".dock")).toBe(dock);
  });

  it("レールは ✕ と幕で閉じられる", () => {
    const { dock } = mount();
    dock.classList.add("rail-open");
    dock.querySelector(".rail-backdrop").click();
    expect(dock.classList.contains("rail-open")).toBe(false);
    dock.classList.add("rail-open");
    dock.querySelector(".rail-close").click();
    expect(dock.classList.contains("rail-open")).toBe(false);
  });

  it("右サイドバーは ✕ と幕の両方で閉じ、左レールも一緒に閉じる（#356）", () => {
    const { root, dock } = mount();
    const toggle = document.createElement("button");
    toggle.className = "tools-toggle";
    toggle.setAttribute("aria-expanded", "true");
    root.append(toggle);
    const close = dock.querySelector(".right-close");
    const right = dock.querySelector('.dcol[data-col="right"]');
    expect(close).not.toBeNull();
    expect(close.parentElement).toBe(right);
    expect(right.firstElementChild).toBe(close);
    expect(dock.querySelector('#dev-dock-right')).toBe(right);
    expect(right.querySelectorAll(".dcol-body .dpanel").length).toBeGreaterThan(0);
    expect(close.getAttribute("aria-label")).toBe("サイドバーを閉じる");
    dock.classList.add("right-open", "rail-open");
    close.click();
    expect(dock.classList.contains("right-open")).toBe(false);
    expect(dock.classList.contains("rail-open")).toBe(false);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(toggle);
    toggle.setAttribute("aria-expanded", "true");
    dock.classList.add("right-open", "rail-open");
    dock.querySelector(".rail-backdrop").click();
    expect(dock.classList.contains("right-open")).toBe(false);
    expect(dock.classList.contains("rail-open")).toBe(false);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(toggle);
  });

  it("既定は左3・中1・右1のパネルで、中身は差し込んだもの", () => {
    const body = document.createElement("p");
    body.textContent = "中身";
    const { dock } = mount({ "dock-agents": body });
    const col = (i) => [...dock.querySelectorAll(".dcol")][i];
    expect([...col(0).querySelectorAll(".dpanel")].map((p) => p.id)).toEqual([
      "dock-agents",
      "dock-sessions",
      "dock-ftree",
    ]);
    expect(col(1).querySelector("#dock-chat")).not.toBeNull();
    expect(col(2).querySelector("#dock-kanban")).not.toBeNull();
    expect(col(0).querySelector("#dock-agents .dbody").firstChild).toBe(body);
    // 中身未指定は黙って空にせず「…」を出す。
    expect(col(2).querySelector(".dbody").textContent).toBe("…");
  });

  it("custom を渡すとその構成になる（hidden / collapsed も反映）", () => {
    const { dock } = mount({}, {
      left: [{ id: "a", title: "A" }, { id: "b", title: "B", collapsed: true }],
      right: [{ id: "c", title: "C", hidden: true }],
    });
    const a = dock.querySelector("#a");
    const b = dock.querySelector("#b");
    const c = dock.querySelector("#c");
    expect(a.querySelector(".dhead .t").textContent).toBe("A");
    expect(b.querySelector(".dbody").style.display).toBe("none");
    expect(b.querySelector("[data-collapse]").textContent).toBe("＋");
    expect(c.hidden).toBe(true);
    expect(c.style.display).toBe("none");
    expect(dock.querySelector(".dcol[data-col='center']").children).toHaveLength(0);
  });

  it("2回目の mount は前回のパネル参照を引き継がない", () => {
    mount({}, { left: [{ id: "old", title: "旧" }] });
    const { dock } = mount({}, { left: [{ id: "new", title: "新" }] });
    // 折りたたみは saveDock を呼ぶ。前回のパネルが残っていれば保存にも残る。
    dock.querySelector("#new [data-collapse]").click();
    expect(Object.keys(JSON.parse(localStorage.getItem(DOCK_KEY)).panels)).toEqual(["new"]);
  });
});

describe("折りたたみ", () => {
  it("本文だけ隠し、記号を差し替え、保存する", () => {
    const { dock } = mount();
    const p = dock.querySelector("#dock-agents");
    const btn = p.querySelector("[data-collapse]");
    const bodyEl = p.querySelector(".dbody");

    btn.click();
    expect(bodyEl.style.display).toBe("none");
    expect(btn.textContent).toBe("＋");
    expect(JSON.parse(localStorage.getItem(DOCK_KEY)).panels["dock-agents"].hidden).toBe(true);

    btn.click();
    expect(bodyEl.style.display).toBe("");
    expect(btn.textContent).toBe("─");
    expect(JSON.parse(localStorage.getItem(DOCK_KEY)).panels["dock-agents"].hidden).toBe(false);
  });

  it("保存された折りたたみは既定より優先して復元する", () => {
    localStorage.setItem(
      DOCK_KEY,
      JSON.stringify({ cols: [], panels: { "dock-sessions": { hidden: true, glyph: "＋" } } }),
    );
    const { dock } = mount();
    const p = dock.querySelector("#dock-sessions");
    expect(p.querySelector(".dbody").style.display).toBe("none");
    expect(p.querySelector("[data-collapse]").textContent).toBe("＋");
    // 触っていないパネルは開いたまま。
    expect(dock.querySelector("#dock-agents .dbody").style.display).toBe("");
  });
});
/* #298: 開閉トグルはボタンだけでなくヘッダ全面で効く。ドラッグ（移動あり）は開閉しない。 */
describe("ヘッダ全面クリック", () => {
  const head = (dock) => dock.querySelector("#dock-agents .dhead");

  it("余白・タイトルどこを押しても開閉する", () => {
    const { dock } = mount();
    const p = dock.querySelector("#dock-agents");
    const bodyEl = p.querySelector(".dbody");

    head(dock).click(); // ヘッダ自身が的（余白相当）
    expect(bodyEl.style.display).toBe("none");
    p.querySelector(".dhead .t").click();
    expect(bodyEl.style.display).toBe("");
  });

  it("トグルボタンはヘッダと二重に反応しない（1回で1回）", () => {
    const { dock } = mount();
    const p = dock.querySelector("#dock-agents");
    p.querySelector("[data-collapse]").click();
    expect(p.querySelector(".dbody").style.display).toBe("none");
  });

  it("ドラッグ（しきい値超の移動）では開閉しない", () => {
    const { dock } = mount();
    const p = dock.querySelector("#dock-agents");
    const h = head(dock);
    h.dispatchEvent(new MouseEvent("pointerdown", { clientX: 10, clientY: 10, bubbles: true }));
    h.dispatchEvent(new MouseEvent("click", { clientX: 10, clientY: 60, bubbles: true }));
    expect(p.querySelector(".dbody").style.display).toBe("");
  });
});


/* #295: 畳んだ棚が120pxの空箱になる。畳み状態を .collapsed でも持たせ、
 * CSS が min-height と行リサイザを落とせるようにする（3経路すべて）。 */
describe("畳み状態の .collapsed", () => {
  it("spec の初期折りたたみで付く（開いたパネルには付かない）", () => {
    const { dock } = mount({}, {
      left: [{ id: "a", title: "A" }, { id: "b", title: "B", collapsed: true }],
    });
    expect(dock.querySelector("#b").classList.contains("collapsed")).toBe(true);
    expect(dock.querySelector("#a").classList.contains("collapsed")).toBe(false);
  });

  it("トグルで付いて外れる", () => {
    const { dock } = mount();
    const p = dock.querySelector("#dock-agents");
    const btn = p.querySelector("[data-collapse]");

    btn.click();
    expect(p.classList.contains("collapsed")).toBe(true);
    btn.click();
    expect(p.classList.contains("collapsed")).toBe(false);
  });

  it("保存状態の復元でも付く（旧保存データの hidden だけでも畳む）", () => {
    localStorage.setItem(
      DOCK_KEY,
      JSON.stringify({ cols: [], panels: { "dock-sessions": { hidden: true, glyph: "＋" } } }),
    );
    const { dock } = mount();
    expect(dock.querySelector("#dock-sessions").classList.contains("collapsed")).toBe(true);
    expect(dock.querySelector("#dock-agents").classList.contains("collapsed")).toBe(false);
  });
});

describe("保存と復元", () => {
  it("折りたたみの記号も一緒に戻す", () => {
    localStorage.setItem(
      DOCK_KEY,
      JSON.stringify({ cols: [], panels: { "dock-ftree": { hidden: true, glyph: "×" } } }),
    );
    const { dock } = mount();
    expect(dock.querySelector("#dock-ftree [data-collapse]").textContent).toBe("×");
  });

  it("列とパネルの flex を戻す", () => {
    localStorage.setItem(
      DOCK_KEY,
      JSON.stringify({
        cols: [{ col: "left", flex: "0 0 260px", panels: [] }],
        panels: { "dock-chat": { flex: "0 0 500px" } },
      }),
    );
    const { dock } = mount();
    expect(dock.querySelector(".dcol[data-col='left']").style.flex).toBe("0 0 260px");
    expect(dock.querySelector("#dock-chat").style.flex).toBe("0 0 500px");
  });

  it("パネルの並び順を戻す", () => {
    localStorage.setItem(
      DOCK_KEY,
      JSON.stringify({ cols: [{ col: "left", panels: ["dock-ftree", "dock-agents"] }], panels: {} }),
    );
    const { dock } = mount();
    // append で並べ直すので、保存に無いパネルは先頭に残る。
    expect([...dock.querySelectorAll(".dcol[data-col='left'] .dpanel")].map((p) => p.id)).toEqual([
      "dock-sessions",
      "dock-ftree",
      "dock-agents",
    ]);
  });

  it("壊れた保存値は無視して既定で組む", () => {
    localStorage.setItem(DOCK_KEY, "{oops");
    const { dock } = mount();
    expect(dock.querySelectorAll(".dpanel")).toHaveLength(5);
  });
});

describe("モバイル配置の保存と画面幅変更（#362/#364）", () => {
  const desktopSaved = {
    cols: [
      { col: "left", flex: "0 0 260px", panels: ["dock-ftree", "dock-agents", "dock-sessions"] },
      { col: "center", panels: ["dock-chat"] },
      { col: "right", panels: ["dock-kanban"] },
    ],
    panels: {
      "dock-chat": { flex: "0 0 500px" },
      "dock-agents": { hidden: true, glyph: "＋" },
    },
  };

  it("モバイルでの折りたたみ保存はデスクトップの列構成を保ち、復帰時に並びとflexを戻す", () => {
    const mm = stubMobile(true);
    try {
      localStorage.setItem(DOCK_KEY, JSON.stringify(desktopSaved));
      const { dock, dispose } = mount();
      const col = (name) => dock.querySelector(`.dcol[data-col="${name}"]`);
      // モバイルでは保存されたデスクトップの列幅・パネル高を適用しない。
      expect(col("left").style.flex).toBe("");
      expect(dock.querySelector("#dock-chat").style.flex).toBe("");
      expect(col("left").querySelectorAll(".dpanel")).toHaveLength(0);

      dock.querySelector("#dock-agents [data-collapse]").click();
      const saved = JSON.parse(localStorage.getItem(DOCK_KEY));
      expect(saved.cols.find((c) => c.col === "left").panels).toEqual(["dock-ftree", "dock-agents", "dock-sessions"]);
      expect(saved.cols.find((c) => c.col === "left").flex).toBe("0 0 260px");
      expect(saved.panels["dock-chat"].flex).toBe("0 0 500px");
      expect(saved.panels["dock-agents"].hidden).toBe(false);

      mm.set(false);
      expect([...col("left").querySelectorAll(".dpanel")].map((p) => p.id)).toEqual([
        "dock-ftree",
        "dock-agents",
        "dock-sessions",
      ]);
      expect(col("left").style.flex).toBe("0 0 260px");
      expect(dock.querySelector("#dock-chat").style.flex).toBe("0 0 500px");
      dispose();
    } finally {
      mm.restore();
    }
  });

  it("画面幅を跨ぐと開いていたドロワーを閉じ、フォーカスとaria-expandedを戻す", () => {
    const mm = stubMobile(true);
    try {
      const { root, dock, dispose } = mount();
      const toggle = document.createElement("button");
      toggle.className = "tools-toggle";
      toggle.setAttribute("aria-expanded", "false");
      root.append(toggle);
      toggle.click();
      expect(dock.classList.contains("right-open")).toBe(true);
      expect(toggle.getAttribute("aria-expanded")).toBe("true");
      expect(document.activeElement).toBe(dock.querySelector(".right-close"));

      mm.set(false);
      expect(dock.classList.contains("right-open")).toBe(false);
      expect(toggle.getAttribute("aria-expanded")).toBe("false");
      expect(document.activeElement).toBe(toggle);

      const railBtn = document.createElement("button");
      railBtn.className = "rail-toggle";
      root.append(railBtn);
      railBtn.click();
      expect(dock.classList.contains("rail-open")).toBe(true);
      mm.set(true);
      expect(dock.classList.contains("rail-open")).toBe(false);
      dispose();
    } finally {
      mm.restore();
    }
  });

  it("dispose はルートのクリックリスナと matchMedia リスナを外す", () => {
    const mm = stubMobile(true);
    const root = document.createElement("div");
    document.body.append(root);
    const added = [];
    const removed = [];
    const add = root.addEventListener.bind(root);
    const remove = root.removeEventListener.bind(root);
    root.addEventListener = (type, fn, opts) => {
      if (type === "click") added.push(fn);
      return add(type, fn, opts);
    };
    root.removeEventListener = (type, fn, opts) => {
      if (type === "click") removed.push(fn);
      return remove(type, fn, opts);
    };
    const dispose = mountDock(root, {}, { left: [{ id: "a", title: "A" }] });
    expect(added).toHaveLength(1);
    expect(mm.listeners).toHaveLength(1);
    dispose();
    expect(removed).toEqual(added);
    expect(mm.listeners).toHaveLength(0);
    mm.restore();
  });
});

describe("リサイズ", () => {
  it("行リサイザは高さの差を flex に足す（最小80px）", () => {
    const { dock } = mount();
    const p = dock.querySelector("#dock-agents");
    p.getBoundingClientRect = rect(200, 200);
    const r = p.querySelector(".row-resizer");

    drag(r, { x: 0, y: 100 }, { x: 0, y: 160 });
    expect(p.style.flex).toBe("0 0 260px");

    drag(r, { x: 0, y: 100 }, { x: 0, y: -1000 });
    expect(p.style.flex).toBe("0 0 80px");
    expect(JSON.parse(localStorage.getItem(DOCK_KEY)).panels["dock-agents"].flex).toBe("0 0 80px");
  });

  it("列リサイザは左右の合計を保ったまま動かし、片側180pxで止める", () => {
    const { dock } = mount();
    // 1本目のリサイザは左列と中央列の間。
    const [left, mid] = [...dock.querySelectorAll(".dcol")];
    left.getBoundingClientRect = rect(300, 0);
    mid.getBoundingClientRect = rect(300, 0);
    const r = dock.querySelector(".col-resizer");

    drag(r, { x: 0, y: 0 }, { x: 1000, y: 0 });
    expect(left.style.flex).toBe("0 0 420px");
    expect(mid.style.flex).toBe("0 0 180px");

    left.getBoundingClientRect = rect(420, 0);
    mid.getBoundingClientRect = rect(180, 0);
    drag(r, { x: 0, y: 0 }, { x: -1000, y: 0 });
    expect(left.style.flex).toBe("0 0 180px");
    expect(mid.style.flex).toBe("0 0 420px");
  });
});
