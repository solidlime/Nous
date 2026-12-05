/* 開発タブの実マウント。ドックを本物の DOM に組み終えた後で、pi の setWidget が
 * 隠しパネル（#dock-widget / #widget-body）を開いて本文を書けることを見る。
 * shell.test.js は手作り HTML で uiEvent 単体を見る。ここは「実画面の経路」だけ。 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { state } from "../lib/core.js";
import { uiEvent } from "../lib/shell.js";
import { loadDev } from "./dev.js";

function json(body) {
  return { ok: true, status: 200, statusText: "OK", text: async () => JSON.stringify(body) };
}

/** loadDev が踏む GET を URL 前方一致で返す。足りない口は空で返す。 */
function stubFetch() {
  return vi.fn(async (url) => {
    const u = String(url);
    if (u === "/api/personas") return json({ personas: [{ id: "herta", role: "owner" }] });
    if (u.endsWith("/sessions")) return json({ sessions: [] });
    if (u.includes("/sessions/")) return json({ messages: [] });
    if (u === "/api/inbox/timeline") return json({ threads: [] });
    if (u === "/api/dev/approvals") return json({ approvals: [] });
    return json({});
  });
}

beforeEach(() => {
  state.persona = null;
  state.personas = [];
  state.session = "main";
  vi.stubGlobal("fetch", stubFetch());
  // dev.js は購読と追従に実物を使う。jsdom には無いので最低限だけ差す。
  vi.stubGlobal(
    "EventSource",
    class {
      constructor() {}
      close() {}
    },
  );
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

describe("mountDock 実マウント後の setWidget", () => {
  it("隠しウィジェットを開き、題と本文を書く", async () => {
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});

    const panel = root.querySelector("#dock-widget");
    expect(panel).not.toBeNull();
    expect(panel.hidden).toBe(true);
    expect(root.querySelector("#widget-body")).not.toBeNull();

    uiEvent("setWidget", { title: "予算", content: "残 62%" });

    expect(panel.hidden).toBe(false);
    expect(panel.style.display).toBe("");
    expect(panel.querySelector(".dhead .t").textContent).toBe("予算");
    expect(root.querySelector("#widget-body").textContent).toBe("残 62%");
  });
});
