import { afterEach, describe, expect, it, vi } from "vitest";

// 実タブは不要。DOMContentLoaded 時の --vvh / --vvtop 更新だけを見る。
vi.mock("./tabs/dev.js", () => ({
  loadDev: async (root) => {
    root.textContent = "dev";
  },
}));

function json(body) {
  return { ok: true, status: 200, statusText: "OK", text: async () => JSON.stringify(body) };
}

describe("trackViewportHeight (visualViewport)", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    document.documentElement.style.cssText = "";
    location.hash = "";
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it("visualViewport の height / offsetTop を --vvh / --vvtop に反映し、resize / scroll で追随する", async () => {
    const vv = new EventTarget();
    vv.height = 400.4;
    vv.offsetTop = 12.6;
    vi.stubGlobal("visualViewport", vv);
    vi.stubGlobal("fetch", vi.fn(async () => json({ personas: [], approvals: [] })));
    location.hash = "#dev";
    const host = document.createElement("div");
    host.id = "app";
    document.body.append(host);
    await import("./app.js");
    document.dispatchEvent(new Event("DOMContentLoaded"));
    const rootStyle = document.documentElement.style;
    expect(rootStyle.getPropertyValue("--vvh")).toBe("400px");
    expect(rootStyle.getPropertyValue("--vvtop")).toBe("13px");

    vv.height = 320.2;
    vv.offsetTop = 0;
    vv.dispatchEvent(new Event("resize"));
    expect(rootStyle.getPropertyValue("--vvh")).toBe("320px");
    expect(rootStyle.getPropertyValue("--vvtop")).toBe("0px");

    vv.height = 300;
    vv.offsetTop = 20;
    vv.dispatchEvent(new Event("scroll"));
    expect(rootStyle.getPropertyValue("--vvh")).toBe("300px");
    expect(rootStyle.getPropertyValue("--vvtop")).toBe("20px");
  });
});
