import { describe, expect, it } from "vitest";

import { memoryTitle, pageLabel, sortByImportance, summarizeGraph } from "./memory.js";

describe("memoryTitle", () => {
  it("長い本文は90文字で切って … を付ける", () => {
    const out = memoryTitle({ content: "あ".repeat(200) });
    expect(out).toHaveLength(91);
    expect(out.endsWith("…")).toBe(true);
  });

  it("短い本文はそのまま", () => {
    expect(memoryTitle({ content: "模擬宇宙の設計" })).toBe("模擬宇宙の設計");
  });

  it("改行と連続空白は1つに畳む", () => {
    expect(memoryTitle({ content: "  a\n\n b\tc  " })).toBe("a b c");
  });

  it("空でも落ちない", () => {
    expect(memoryTitle(null)).toBe("(空)");
    expect(memoryTitle({ content: "   " })).toBe("(空)");
  });
});

describe("sortByImportance", () => {
  it("重要度の高い順", () => {
    const rows = [{ importance: 0.2 }, { importance: 0.9 }, { importance: 0.5 }];
    expect(sortByImportance(rows).map((r) => r.importance)).toEqual([0.9, 0.5, 0.2]);
  });

  it("同値は新しい順（created_at の降順）", () => {
    const rows = [
      { importance: 0.5, created_at: "2026-01-01T00:00:00" },
      { importance: 0.5, created_at: "2026-03-01T00:00:00" },
    ];
    expect(sortByImportance(rows)[0].created_at).toBe("2026-03-01T00:00:00");
  });

  it("元の配列を壊さない", () => {
    const rows = [{ importance: 0.1 }, { importance: 0.9 }];
    sortByImportance(rows);
    expect(rows[0].importance).toBe(0.1);
  });

  it("重要度が欠けていても落ちない", () => {
    expect(() => sortByImportance([{}, { importance: 1 }])).not.toThrow();
  });
});

describe("summarizeGraph", () => {
  it("ノードと辺の実数を返し、タグを多い順に並べる", () => {
    const out = summarizeGraph({
      nodes: [
        { key: "a", tags: ["x", "y"] },
        { key: "b", tags: ["x"] },
      ],
      edges: [{ source: "a", target: "b" }],
    });
    expect(out.nodes).toBe(2);
    expect(out.edges).toBe(1);
    expect(out.topTags[0]).toEqual(["x", 2]);
  });

  it("サーバーの node_count/edge_count を優先する（全件でないことがある）", () => {
    const out = summarizeGraph({ nodes: [{ key: "a" }], node_count: 200, edge_count: 340 });
    expect(out.nodes).toBe(200);
    expect(out.edges).toBe(340);
  });

  it("タグは12件まで", () => {
    const nodes = Array.from({ length: 30 }, (_, i) => ({ key: String(i), tags: [`t${i}`] }));
    expect(summarizeGraph({ nodes }).topTags).toHaveLength(12);
  });

  it("空でも落ちない", () => {
    expect(summarizeGraph(null)).toEqual({ nodes: 0, edges: 0, topTags: [] });
  });
});

describe("pageLabel", () => {
  it("現在/総ページ", () => {
    expect(pageLabel(2, 5)).toBe("2/5");
  });

  it("総ページが 0 でも 1 として出す（空で 0/0 にしない）", () => {
    expect(pageLabel(1, 0)).toBe("1/1");
  });

  it("範囲外の現在ページは丸める", () => {
    expect(pageLabel(99, 5)).toBe("5/5");
    expect(pageLabel(0, 5)).toBe("1/5");
  });
});
