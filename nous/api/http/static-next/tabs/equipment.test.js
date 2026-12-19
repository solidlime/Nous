import { beforeEach, describe, expect, it } from "vitest";

import { SLOTS, slotLabel, slotOf, sortItems, stockLabel } from "./equipment.js";

describe("slotOf", () => {
  it("装備中の名前からスロットを引く", () => {
    expect(slotOf({ head: "赤い帽子", body: "コート" }, "コート")).toBe("body");
  });

  it("装備していない名前は null", () => {
    expect(slotOf({ head: "赤い帽子" }, "コート")).toBeNull();
  });

  it("装備が空でも落ちない", () => {
    expect(slotOf(null, "コート")).toBeNull();
    expect(slotOf({}, "")).toBeNull();
  });
});

describe("sortItems", () => {
  it("装備中が先に来る", () => {
    const items = [{ item_name: "あ" }, { item_name: "い" }];
    const out = sortItems(items, { hand: "い" });
    expect(out.map((i) => i.item_name)).toEqual(["い", "あ"]);
  });

  it("同じ群では名前順", () => {
    const items = [{ item_name: "ん" }, { item_name: "あ" }];
    expect(sortItems(items, {}).map((i) => i.item_name)).toEqual(["あ", "ん"]);
  });

  it("元の配列を書き換えない", () => {
    const items = [{ item_name: "ん" }, { item_name: "あ" }];
    sortItems(items, {});
    expect(items[0].item_name).toBe("ん");
  });

  it("空でも落ちない", () => {
    expect(sortItems(undefined, {})).toEqual([]);
  });
});

describe("stockLabel", () => {
  it("数量を ×N で出す", () => {
    expect(stockLabel({ quantity: 3 })).toBe("×3");
  });

  it("0 以下は在庫なし", () => {
    expect(stockLabel({ quantity: 0 })).toBe("在庫なし");
  });

  it("数量が無い・数でないときは何も出さない", () => {
    expect(stockLabel({})).toBe("");
    expect(stockLabel({ quantity: "たくさん" })).toBe("");
  });
});

describe("SLOTS", () => {
  it("空でなく重複もない", () => {
    expect(SLOTS.length).toBeGreaterThan(0);
    expect(new Set(SLOTS).size).toBe(SLOTS.length);
  });
});

// ---- 器（モックのデザイン規則: card / frow+ctl / table / actions）----
import { loadEquipment } from "./equipment.js";
import { state } from "../lib/core.js";

function jsonOf(body) {
  return { ok: true, status: 200, statusText: "", text: async () => JSON.stringify(body) };
}

beforeEach(() => {
  state.persona = "ヘルタ";
  state.personas = ["ヘルタ"];
  globalThis.fetch = async (url) => {
    const p = String(url);
    if (p === "/api/personas") return jsonOf({ personas: ["ヘルタ"] });
    if (p.startsWith("/api/v2/equipment/")) return jsonOf({ equipment: { head: "赤い帽子" } });
    if (p.startsWith("/api/v2/items/")) return jsonOf({ items: [] });
    if (p.startsWith("/api/items/"))
      return jsonOf({
        items: [
          { item_name: "石", quantity: 0, description: "そのへんの石" },
          { item_name: "赤い帽子", category: "帽子", quantity: 2, description: "赤い" },
        ],
      });
    return { ok: false, status: 404, statusText: "not found", text: async () => "" };
  };
});

describe("loadEquipment の器", () => {
  it("面は section.card（.glass を使わない）", async () => {
    const root = document.createElement("div");
    await loadEquipment(root);
    expect(root.querySelector("h2").textContent).toContain("装備");
    expect(root.querySelectorAll("section.card").length).toBeGreaterThan(0);
    expect(root.querySelector(".glass")).toBeNull();
  });

  it("所持品は table の th/td で出す（.row/.rows/.grow を残さない）", async () => {
    const root = document.createElement("div");
    await loadEquipment(root);
    const table = root.querySelector("table");
    expect(table).not.toBeNull();
    expect([...table.querySelectorAll("th")].map((n) => n.textContent)).toEqual([
      "名前",
      "分類",
      "在庫",
      "説明",
      "操作",
    ]);
    expect(table.querySelectorAll("tbody tr")).toHaveLength(2);
    expect(table.querySelector("tbody tr .badge.g").textContent).toBe("頭");
    expect(root.querySelector(".row, .rows, .grow")).toBeNull();
  });

  it("追加の入力は .frow の .ctl に入れる", async () => {
    const root = document.createElement("div");
    await loadEquipment(root);
    expect(root.querySelectorAll(".frow .ctl input").length).toBeGreaterThan(0);
    expect(root.querySelector(".additem")).toBeNull();
  });

  it("見出しのペルソナは表示名（生IDを出さない）", async () => {
    state.persona = "herta";
    const root = document.createElement("div");
    await loadEquipment(root);
    expect(root.querySelector("h2").textContent).toBe("装備 — ヘルタ");
  });

  it("操作ボタンは .actions に並べる", async () => {
    const root = document.createElement("div");
    await loadEquipment(root);
    const actions = root.querySelector("tbody tr .actions");
    expect(actions).not.toBeNull();
    for (const b of actions.querySelectorAll("button")) expect(b.className).toContain("btn");
  });
});

/* #305: スロット名が英語のままだった。サーバーの VALID_SLOTS に揃えて日本語で出す。 */
describe("slotLabel", () => {
  it("既知のスロットは日本語", () => {
    expect(slotLabel("top")).toBe("トップス");
    expect(slotLabel("head")).toBe("頭");
  });

  it("未知のスロットは原文のまま（壊れない）", () => {
    expect(slotLabel("tail")).toBe("tail");
    expect(slotLabel(undefined)).toBe("");
  });

  it("SLOTS はサーバーの VALID_SLOTS と一致する（entities.py:9）", () => {
    expect(SLOTS).toEqual([
      "top",
      "bottom",
      "shoes",
      "outer",
      "head",
      "accessory_1",
      "accessory_2",
      "accessory_3",
    ]);
  });
});

/* #305: SLOTS に無いスロット（旧データ・スタブ）でも「装備中」を落とさない。 */
describe("loadEquipment の未知スロット", () => {
  it("SLOTS に無い名前でも行を出し、ラベルは原文/対応表で出す", async () => {
    globalThis.fetch = async (url) => {
      const p = String(url);
      if (p === "/api/personas") return jsonOf({ personas: ["ヘルタ"] });
      if (p.startsWith("/api/v2/equipment/")) return jsonOf({ equipment: { body: "コート", tail: "しっぽ" } });
      if (p.startsWith("/api/v2/items/")) return jsonOf({ items: [] });
      if (p.startsWith("/api/items/")) return jsonOf({ items: [] });
      return { ok: false, status: 404, statusText: "not found", text: async () => "" };
    };
    const root = document.createElement("div");
    await loadEquipment(root);
    const labels = [...root.querySelectorAll(".frow > label")].map((n) => n.textContent);
    expect(labels).toContain("胴体");
    expect(labels).toContain("tail");
  });
});
