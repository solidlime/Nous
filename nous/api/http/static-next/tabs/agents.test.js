import { afterEach, describe, expect, it, vi } from "vitest";

/** `/api/personas` だけを返す最小の fetch。他の経路は空で倒す。
 *  `api()` は `res.text()` を読むので、`json()` ではなく `text()` を返す。 */
function stubFetch(payload) {
  return vi.fn(async (url) => {
    const body = String(url).includes("/api/personas") ? payload : {};
    return { ok: true, status: 200, text: async () => JSON.stringify(body) };
  });
}

describe("loadAgents", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it("ペルソナが0人でも作成フォームを出す", async () => {
    // ここが空になると、/ を新画面に切り替えた瞬間に最初の1人を作れなくなる
    // （旧 / の setup ページが唯一の入口だった）。
    vi.stubGlobal("fetch", stubFetch({ personas: [] }));
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    expect(root.textContent).toContain("エージェント");
    expect(root.querySelector("input")).not.toBeNull();
    expect(root.textContent).toContain("作成");
  });

  it("ペルソナが居れば作成フォームと一覧の両方を出す", async () => {
    vi.stubGlobal("fetch", stubFetch({ personas: ["herta"], roles: {}, models: {} }));
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    expect(root.querySelector("input")).not.toBeNull();
    expect(root.querySelector('[data-agent="herta"]')).not.toBeNull();
  });
});
