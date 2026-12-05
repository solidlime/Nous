/* shell.js の pi UI イベント (notify/setStatus/setWidget)。モックの uiEvent と同じ規則。
 * toast-host が無ければ捨てる。notify は ANSI を剥がして4秒で消す。 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { toast, uiEvent } from "./shell.js";

beforeEach(() => {
  document.body.innerHTML = "";
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = "";
});

describe("uiEvent notify", () => {
  it("ANSI を剥がした .toast を #toast-host に足し、4秒で消す", () => {
    document.body.innerHTML = '<div id="toast-host"></div>';
    uiEvent("notify", { message: "\u001b[32mturn completed\u001b[0m → job を投入", level: "warn" });
    const t = document.querySelector("#toast-host .toast");
    expect(t).not.toBeNull();
    expect(t.textContent).toBe("turn completed → job を投入");
    expect(t.className).toContain("warn");
    vi.advanceTimersByTime(4000);
    expect(document.querySelector("#toast-host .toast")).toBeNull();
  });

  it("toast-host が無ければ何もしない", () => {
    expect(() => uiEvent("notify", { message: "x" })).not.toThrow();
    expect(() => toast("x")).not.toThrow();
    expect(document.querySelector(".toast")).toBeNull();
  });

  it("toast() 直呼びも同じ器に載る", () => {
    document.body.innerHTML = '<div id="toast-host"></div>';
    toast("\u001b[1m太字\u001b[0m", "err");
    const t = document.querySelector("#toast-host .toast");
    expect(t.textContent).toBe("太字");
    expect(t.className).toContain("err");
  });
});

describe("uiEvent setStatus", () => {
  it("#hdr-status に書く", () => {
    document.body.innerHTML = '<span id="hdr-status">待機</span>';
    uiEvent("setStatus", { text: "ターン実行中" });
    expect(document.getElementById("hdr-status").textContent).toBe("ターン実行中");
  });
});

describe("uiEvent setWidget", () => {
  it("板があれば隠しを解いて題と本文を書く", () => {
    document.body.innerHTML =
      '<div id="dock-widget" hidden><div class="dhead"><span class="t">旧題</span></div><div id="widget-body">旧文</div></div>';
    uiEvent("setWidget", { title: "予算", content: "残 62%" });
    const panel = document.getElementById("dock-widget");
    expect(panel.hidden).toBe(false);
    expect(panel.querySelector(".dhead .t").textContent).toBe("予算");
    expect(document.getElementById("widget-body").textContent).toBe("残 62%");
  });

  it("板が無ければ何もしない", () => {
    expect(() => uiEvent("setWidget", { title: "t", content: "c" })).not.toThrow();
  });
});
