/* タブバーの矢印キー。手動アクティベーションなのでフォーカスだけ動き、選択は変わらない。 */
import { afterEach, describe, expect, it } from "vitest";

import { el } from "./core.js";
import { attachTablist } from "./tablist.js";

function bar() {
  const nav = el("nav", { class: "tab-bar", role: "tablist" });
  for (const id of ["a", "b", "c"]) {
    nav.append(el("button", { type: "button", role: "tab", "data-tab": id }, id));
  }
  document.body.append(nav);
  attachTablist(nav);
  return nav;
}

const key = (node, k) => node.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true }));
const focused = () => document.activeElement?.dataset?.tab;

afterEach(() => {
  document.body.innerHTML = "";
});

describe("attachTablist", () => {
  it("ArrowRight / ArrowLeft はフォーカスを隣へ動かし、端で回り込む", () => {
    const nav = bar();
    const [a, b] = nav.querySelectorAll('[role="tab"]');
    a.focus();
    key(a, "ArrowRight");
    expect(focused()).toBe("b");
    key(b, "ArrowRight");
    expect(focused()).toBe("c");
    key(document.activeElement, "ArrowRight");
    expect(focused()).toBe("a");
    key(a, "ArrowLeft");
    expect(focused()).toBe("c");
  });

  it("Home / End は端へ飛ぶ", () => {
    const nav = bar();
    const b = nav.querySelectorAll('[role="tab"]')[1];
    b.focus();
    key(b, "End");
    expect(focused()).toBe("c");
    key(document.activeElement, "Home");
    expect(focused()).toBe("a");
  });

  it("選択は動かさない（aria-selected / active は触らない）", () => {
    const nav = bar();
    const [a, b] = nav.querySelectorAll('[role="tab"]');
    a.setAttribute("aria-selected", "true");
    a.focus();
    key(a, "ArrowRight");
    expect(a.getAttribute("aria-selected")).toBe("true");
    expect(b.getAttribute("aria-selected")).toBeNull();
    expect(b.classList.contains("active")).toBe(false);
  });

  it("矢印以外のキーと、タブの外に居るときは何もしない", () => {
    const nav = bar();
    const [a] = nav.querySelectorAll('[role="tab"]');
    const other = el("input", { type: "text" });
    nav.append(other);
    other.focus();
    key(other, "ArrowRight");
    expect(document.activeElement).toBe(other);
    a.focus();
    key(a, "ArrowUp");
    expect(focused()).toBe("a");
  });
});
