/* モーダルのフォーカストラップ。開いたら中へ、Tab は内側で循環、Escape で閉じ、閉じたら開き元へ。 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { el } from "./core.js";
import { trapFocus } from "./focus-trap.js";

const tabKey = (node, shift = false) => {
  const e = new KeyboardEvent("keydown", { key: "Tab", shiftKey: shift, bubbles: true, cancelable: true });
  node.dispatchEvent(e);
  return e;
};

let open = [];
afterEach(() => {
  for (const t of open) t.release();
  open = [];
  document.body.innerHTML = "";
});

function setup() {
  const opener = el("button", { type: "button" }, "開く");
  const box = el(
    "div",
    { class: "modal", role: "dialog" },
    el("button", { type: "button" }, "1"),
    el("button", { type: "button" }, "2"),
  );
  document.body.append(opener, box);
  opener.focus();
  return { opener, box };
}

function trap(...args) {
  const t = trapFocus(...args);
  open.push(t);
  return t;
}

describe("trapFocus", () => {
  it("開くと内側の最初（initial 指定があればそれ）へフォーカスする", () => {
    const { box } = setup();
    const [b1, b2] = box.querySelectorAll("button");
    trap(box);
    expect(document.activeElement).toBe(b1);
    trap(box, { initial: b2 });
    expect(document.activeElement).toBe(b2);
  });

  it("Tab / Shift+Tab は端で反対側へ回る", () => {
    const { box } = setup();
    const [b1, b2] = box.querySelectorAll("button");
    trap(box);
    b2.focus();
    expect(tabKey(b2).defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(b1);
    expect(tabKey(b1, true).defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(b2);
    // 内側の移動は邪魔しない
    b1.focus();
    expect(tabKey(b1).defaultPrevented).toBe(false);
  });

  it("hidden や inert の下のフォーカス可能要素は巡回対象にしない", () => {
    const { box } = setup();
    const hiddenWrap = document.createElement("div");
    hiddenWrap.hidden = true;
    hiddenWrap.append(el("button", { type: "button" }, "hidden"));
    const inertWrap = document.createElement("div");
    inertWrap.setAttribute("inert", "");
    inertWrap.append(el("button", { type: "button" }, "inert"));
    box.append(hiddenWrap, inertWrap);
    const [b1, b2] = box.querySelectorAll(":scope > button");
    trap(box);
    b2.focus();
    expect(tabKey(b2).defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(b1);
  });

  it("Escape は渡した閉じる処理を呼ぶ", () => {
    const { box } = setup();
    const onEscape = vi.fn();
    trap(box, { onEscape });
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(onEscape).toHaveBeenCalledTimes(1);
  });

  it("release で開き元へ戻り、以後キーを掴まない", () => {
    const { opener, box } = setup();
    const t = trap(box);
    t.release();
    expect(document.activeElement).toBe(opener);
    box.querySelector("button").focus();
    expect(tabKey(document.activeElement).defaultPrevented).toBe(false);
  });
});
