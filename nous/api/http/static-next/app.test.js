import { afterEach, describe, expect, it, vi } from "vitest";

const leaves = vi.hoisted(() => []);

// 実タブの代わりに onLeave を複数登録するローダー。app.js の離脱フック登録を観測する。
vi.mock("./tabs/agents.js", () => ({
  loadAgents: async (root, ctx) => {
    ctx.onLeave(() => leaves.push("first"));
    ctx.onLeave(() => leaves.push("second"));
    root.textContent = "agents";
  },
}));

function json(body) {
  return { ok: true, status: 200, statusText: "OK", text: async () => JSON.stringify(body) };
}

describe("leaveHooks", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    location.hash = "";
    leaves.length = 0;
    vi.unstubAllGlobals();
  });

  it("1タブが onLeave を複数登録してもタブ切替で全部呼ばれる", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => json({ personas: [] })),
    );
    location.hash = "#agents";
    const host = document.createElement("div");
    host.id = "app";
    document.body.append(host);
    await import("./app.js");
    document.dispatchEvent(new Event("DOMContentLoaded"));
    await vi.waitFor(() =>
      expect(host.querySelector('[data-panel="agents"]').textContent).toBe("agents"),
    );
    // タブ列の overflow 判定は jsdom の scrollWidth=clientWidth=0 でも安全に動く。
    const bar = host.querySelector(".tab-bar");
    expect(bar.dataset.overflow).toBe("false");
    expect(bar.dataset.atEnd).toBe("true");
    // location.hash 代入で遅れて飛ぶ hashchange を先に消化してから数える。
    await new Promise((r) => setTimeout(r, 30));
    leaves.length = 0;

    window.dispatchEvent(new Event("nous:refresh"));
    expect(leaves).toEqual(["first", "second"]);
  });
});
