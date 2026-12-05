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

describe("ドックの中身（モック 470–660行の構造）", () => {
  const mount = async () => {
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    return root;
  };

  it("カンバンは3列の骨組みだけ。カードは出さない（API が無い）", async () => {
    const root = await mount();
    const k = root.querySelector("#dock-kanban .kanban");
    expect(k).not.toBeNull();
    expect([...k.querySelectorAll(".kcol h3")].map((h) => h.textContent)).toEqual([
      "TODO",
      "DOING",
      "DONE",
    ]);
    expect(k.querySelector(".kcard")).toBeNull();
    expect(root.querySelector("#dock-kanban .muted")).not.toBeNull();
  });

  it("会話の絞り込みは .card の中の .chat-input に載る（UA 既定の箱を出さない）", async () => {
    const root = await mount();
    const box = root.querySelector("#dock-sessions .card");
    expect(box).not.toBeNull();
    const row = box.querySelector(".chat-input");
    expect(row).not.toBeNull();
    const find = row.querySelector("input.sess-find");
    expect(find).not.toBeNull();
    expect(find.getAttribute("type")).toBe("text");
  });

  it("承認1件は .card.approval の3列（kv / hash / 操作）", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u === "/api/personas") return json({ personas: [{ id: "herta", role: "owner" }] });
        if (u.endsWith("/sessions")) return json({ sessions: [] });
        if (u.includes("/sessions/")) return json({ messages: [] });
        if (u === "/api/inbox/timeline") return json({ threads: [] });
        if (u === "/api/dev/approvals")
          return json({
            approvals: [
              {
                approval_id: "ap1",
                project: "nous",
                summary: "job j-207 — 低残高警告の修正",
                status: "pending",
                base_commit: "5b51e95aaaaaaaa",
                diff_hash: "906e8dbbbbbbbb",
              },
            ],
          });
        return json({});
      }),
    );
    const root = await mount();
    const card = root.querySelector("#dock-approvals .card.approval");
    expect(card).not.toBeNull();
    expect(card.querySelector(".grid.three")).not.toBeNull();
    expect(card.querySelector("dl.kv dd").textContent).toBe("nous");
    expect(card.querySelector('input[type="text"]').value).toBe("906e8dbbbbbbbb");
    const btns = [...card.querySelectorAll(".actions button")];
    expect(btns.map((b) => b.className)).toEqual([
      "btn",
      "btn ghost",
      "btn ghost",
    ]);
  });
});
