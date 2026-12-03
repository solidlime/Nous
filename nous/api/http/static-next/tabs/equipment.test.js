import { describe, expect, it } from "vitest";

import { SLOTS, slotOf, sortItems, stockLabel } from "./equipment.js";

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
