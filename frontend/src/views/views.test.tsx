import { h, render } from "preact";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CommandPalette } from "../components/CommandPalette";
import { setState, store } from "../state/store";
import { ConfigView } from "./ConfigView";
import { EquipmentView } from "./EquipmentView";
import { MemoryView } from "./MemoryView";
import { OverviewView } from "./OverviewView";

function jsonRes(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: status === 200 ? "OK" : "Error",
    text: async () => JSON.stringify(body),
  } as Response;
}

describe("WebUI v5 views", () => {
  let host: HTMLDivElement;

  beforeEach(() => {
    localStorage.clear();
    host = document.createElement("div");
    host.id = "app";
    document.body.append(host);
    setState({
      personas: ["herta"],
      persona: "herta",
      personaNames: { herta: "ヘルタ" },
      personaRoles: {},
      personaModels: {},
      personaFaces: {},
      tab: "overview",
      inspectorMemory: null,
      inspectorOpen: false,
      cmdkOpen: false,
      configDirty: false,
      health: null,
      toasts: [],
      refreshKey: 0,
    });
  });

  afterEach(() => {
    render(null, host);
    host.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("OverviewView renders create form with 0 personas and posts /api/personas", async () => {
    const calls: Array<{ url: string; method: string; body?: string }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        const method = init?.method || "GET";
        calls.push({ url, method, body: typeof init?.body === "string" ? init.body : undefined });
        if (url === "/api/personas" && method === "GET") return jsonRes({ personas: [] });
        if (url === "/api/personas" && method === "POST") return jsonRes({ status: "ok", persona: "nova" });
        return jsonRes({});
      }),
    );
    setState({ personas: [], persona: null });

    render(h(OverviewView, {}), host);

    const input = await vi.waitFor(() => {
      const el = host.querySelector("input[type='text']") as HTMLInputElement | null;
      expect(el).not.toBeNull();
      return el!;
    });
    input.value = "nova";
    input.dispatchEvent(new Event("input", { bubbles: true }));

    const createBtn = await vi.waitFor(() => {
      const btn = [...host.querySelectorAll("button")].find((b) => b.textContent?.includes("作成"));
      expect(btn).toBeDefined();
      return btn!;
    });
    createBtn.click();

    await vi.waitFor(() => {
      const postCall = calls.find((c) => c.url === "/api/personas" && c.method === "POST");
      expect(postCall).toBeDefined();
      expect(JSON.parse(postCall!.body || "{}")).toEqual({ name: "nova" });
    });
  });

  it("MemoryView graph cancels EventSource if unmounted while /config is in flight (#16)", async () => {
    let resolveConfig: ((res: Response) => void) | undefined;
    const esClose = vi.fn();
    const esCtor = vi.fn(function FakeES(this: Record<string, unknown>) {
      this.addEventListener = vi.fn();
      this.close = esClose;
    });
    vi.stubGlobal("EventSource", esCtor);
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      setTransform: vi.fn(),
      clearRect: vi.fn(),
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      stroke: vi.fn(),
      arc: vi.fn(),
      fill: vi.fn(),
      fillText: vi.fn(),
    } as unknown as CanvasRenderingContext2D);
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.startsWith("/api/memories/")) {
          return Promise.resolve(jsonRes({ memories: [], total: 0, limit: 20, offset: 0 }));
        }
        if (url.startsWith("/api/graph/")) {
          return Promise.resolve(
            jsonRes({
              nodes: [{ key: "m1", content: "alpha", tags: ["test"] }],
              edges: [],
              node_count: 1,
              edge_count: 0,
            }),
          );
        }
        if (url.includes("/api/personas/herta/config")) {
          return new Promise<Response>((resolve) => {
            resolveConfig = resolve;
          });
        }
        return Promise.resolve(jsonRes({}));
      }),
    );

    render(h(MemoryView, {}), host);

    const graphTab = await vi.waitFor(() => {
      const btn = [...host.querySelectorAll("[role='tab']")].find((b) => b.textContent?.includes("関係グラフ"));
      expect(btn).toBeDefined();
      return btn as HTMLButtonElement;
    });
    graphTab.click();

    await vi.waitFor(() => {
      expect(typeof resolveConfig).toBe("function");
    });

    // Unmount while GET /api/personas/herta/config is still pending.
    render(null, host);
    resolveConfig!(jsonRes({ brain_graph_flash_enabled: true }));
    await new Promise((r) => setTimeout(r, 20));

    expect(esCtor).not.toHaveBeenCalled();
    expect(esClose).not.toHaveBeenCalled();
  });

  it("EquipmentView opens slot picker modal and equips without window.prompt", async () => {
    const promptSpy = vi.spyOn(window, "prompt");
    const calls: Array<{ url: string; method: string; body?: string }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        const method = init?.method || "GET";
        calls.push({ url, method, body: typeof init?.body === "string" ? init.body : undefined });
        if (url.startsWith("/api/items/herta/equip") && method === "POST") return jsonRes({ status: "ok" });
        if (url.startsWith("/api/items/")) {
          return jsonRes({ items: [{ item_name: "星の髪飾り", category: "アクセ", quantity: 1 }] });
        }
        if (url.startsWith("/api/v2/equipment/")) return jsonRes({ equipment: {} });
        return jsonRes({});
      }),
    );

    render(h(EquipmentView, {}), host);

    const equipBtn = await vi.waitFor(() => {
      const btn = [...host.querySelectorAll("button")].find((b) => b.textContent?.trim() === "装備");
      expect(btn).toBeDefined();
      return btn!;
    });
    equipBtn.click();

    const dialog = await vi.waitFor(() => {
      const el = host.querySelector("[role='dialog']");
      expect(el).not.toBeNull();
      return el!;
    });
    const sel = dialog.querySelector("select") as HTMLSelectElement;
    expect(sel).not.toBeNull();
    sel.value = "head";
    sel.dispatchEvent(new Event("change", { bubbles: true }));
    await new Promise((r) => setTimeout(r, 20));

    const confirmBtn = [...dialog.querySelectorAll("button")].find((b) => b.textContent?.includes("装備"));
    expect(confirmBtn).toBeDefined();
    confirmBtn!.click();

    await vi.waitFor(() => {
      const equipCall = calls.find((c) => c.url === "/api/items/herta/equip" && c.method === "POST");
      expect(equipCall).toBeDefined();
      expect(JSON.parse(equipCall!.body || "{}")).toEqual({ head: "星の髪飾り" });
    });
    expect(promptSpy).not.toHaveBeenCalled();
  });

  it("ConfigView protects masked secrets and does not send empty password fields", async () => {
    const puts: Array<{ url: string; body?: string }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === "/api/settings" && (!init?.method || init.method === "GET")) {
          return jsonRes({
            settings: {
              general: {
                api_key: {
                  value: "***",
                  default_value: "",
                  source: "masked",
                  masked: true,
                  hot_reload: false,
                },
              },
            },
          });
        }
        if (url === "/api/settings" && init?.method === "PUT") {
          puts.push({ url, body: typeof init.body === "string" ? init.body : undefined });
          return jsonRes({ status: "ok" });
        }
        return jsonRes({});
      }),
    );

    render(h(ConfigView, {}), host);

    const pw = await vi.waitFor(() => {
      const el = host.querySelector("input[type='password']") as HTMLInputElement | null;
      expect(el).not.toBeNull();
      return el!;
    });
    expect(pw.value).toBe("");

    const saveBtn = [...host.querySelectorAll("button")].find((b) => b.textContent?.trim() === "保存");
    expect(saveBtn).toBeDefined();
    saveBtn!.click();
    await new Promise((r) => setTimeout(r, 20));
    expect(puts).toHaveLength(0);

    pw.value = "sk-1234****";
    pw.dispatchEvent(new Event("input", { bubbles: true }));
    await new Promise((r) => setTimeout(r, 10));
    saveBtn!.click();
    await new Promise((r) => setTimeout(r, 20));
    expect(puts).toHaveLength(0);
  });

  it("CommandPalette opens on Ctrl+K, filters entries, and closes on Escape", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonRes({ results: [] })));

    render(h(CommandPalette, {}), host);
    await new Promise((r) => setTimeout(r, 20));

    document.dispatchEvent(new KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true }));
    await vi.waitFor(() => {
      expect(store.cmdkOpen).toBe(true);
    });

    const input = await vi.waitFor(() => {
      const el = host.querySelector("input") as HTMLInputElement | null;
      expect(el).not.toBeNull();
      return el!;
    });
    input.value = "Wiki";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    await vi.waitFor(() => {
      expect(host.textContent).toContain("Wiki");
    });

    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await vi.waitFor(() => {
      expect(store.cmdkOpen).toBe(false);
    });
  });
});
