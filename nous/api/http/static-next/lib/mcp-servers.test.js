/* MCPセクション（lib/mcp-servers.js）。一覧表示とわりあて保存の写像を固定する。 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { state } from "./core.js";
import { mcpSection } from "./mcp-servers.js";

const servers = [
  { id: "hub", name: "hub", transport: "http", url: "http://x:1", headers: { Authorization: "Bear****" }, enabled: true },
  { id: "stdio1", name: "stdio1", transport: "stdio", command: "uvx", args: ["mcp"], headers: {}, enabled: true },
];
let calls;

beforeEach(() => {
  document.body.innerHTML = "";
  calls = [];
  state.personas = ["herta"];
  state.persona = "herta";
  state.personaNames = { herta: "ヘルタ" };
  globalThis.fetch = vi.fn(async (url, init) => {
    const u = String(url);
    calls.push({ url: u, method: init?.method || "GET", body: init?.body ? JSON.parse(init.body) : null });
    let body = {};
    if (u.includes("/api/mcp/servers") && !init?.method) body = { servers, assignments: { herta: ["hub"] } };
    else if (u.includes("/api/mcp/")) body = { ok: true };
    return { ok: true, status: 200, text: async () => JSON.stringify(body) };
  });
});

describe("mcpSection", () => {
  it("登録済み一覧と現在わりあて済チェックを出す", async () => {
    const host = document.createElement("div");
    await mcpSection(host);
    expect(host.textContent).toContain("hub");
    expect(host.textContent).toContain("http://x:1");
    const hubBox = host.querySelector('[aria-label="hub を ヘルタ にわりあてる"]');
    expect(hubBox.checked).toBe(true);
    const stdioBox = host.querySelector('[aria-label="stdio1 を ヘルタ にわりあてる"]');
    expect(stdioBox.checked).toBe(false);
  });

  it("わりあて保存は PUT /api/mcp/assignments/{persona} へid列を送る", async () => {
    const host = document.createElement("div");
    await mcpSection(host);
    host.querySelector('[aria-label="stdio1 を ヘルタ にわりあてる"]').click();
    [...host.querySelectorAll("button")].find((b) => b.textContent === "わりあてを保存").click();
    await vi.waitFor(() => {
      const put = calls.find((c) => c.url.includes("/api/mcp/assignments/herta"));
      expect(put).toBeTruthy();
      expect(put.method).toBe("PUT");
      expect(put.body).toEqual({ servers: ["hub", "stdio1"] });
    });
  });
});
