/* Wiki の検索。題の部分一致 (大小無視) で一覧だけ畳む。選択中の本文は壊さない。
 * fetch は agents.test.js と同じく text() 返しで stub する。 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { loadWiki } from "./wiki.js";

/** /api/personas と /api/wiki/{persona}[/{slug}] だけ返す最小の fetch。
 *  `api()` は `res.text()` を読むので、`json()` ではなく `text()` を返す。 */
function stubFetch() {
  return vi.fn(async (url) => {
    const u = String(url);
    const body = u.includes("/api/personas")
      ? { personas: ["herta"] }
      : u.includes("/api/wiki/herta/")
        ? { content: "運用の本文" }
        : {
            pages: [
              { slug: "ops", title: "運用規約" },
              { slug: "memo", title: "雑記帳" },
            ],
          };
    return { ok: true, status: 200, text: async () => JSON.stringify(body) };
  });
}

function typeSearch(root, q) {
  const search = root.querySelector(".wiki-search");
  search.value = q;
  search.dispatchEvent(new Event("input", { bubbles: true }));
  return [...root.querySelectorAll(".wiki-item")].filter((b) => b.style.display !== "none");
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("loadWiki の検索", () => {
  it("題の部分一致で一覧を畳む (大小無視)", async () => {
    vi.stubGlobal("fetch", stubFetch());
    const root = document.createElement("div");
    await loadWiki(root);
    expect(root.querySelector(".wiki-search")).not.toBeNull();
    expect(root.querySelectorAll(".wiki-item")).toHaveLength(2);
    expect(typeSearch(root, "運用").map((b) => b.dataset.slug)).toEqual(["ops"]);
  });

  it("空に戻すと全件出る", async () => {
    vi.stubGlobal("fetch", stubFetch());
    const root = document.createElement("div");
    await loadWiki(root);
    typeSearch(root, "運用");
    expect(typeSearch(root, "").map((b) => b.dataset.slug)).toEqual(["ops", "memo"]);
  });

  it("畳んでも選択中の本文は残る", async () => {
    vi.stubGlobal("fetch", stubFetch());
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(root.querySelector(".wiki-body").textContent).toContain("運用の本文");
    typeSearch(root, "雑記");
    expect(root.querySelector('[data-slug="ops"]').style.display).toBe("none");
    expect(root.querySelector('[data-slug="ops"]').classList.contains("sel")).toBe(true);
    expect(root.querySelector(".wiki-body").textContent).toContain("運用の本文");
  });
});
