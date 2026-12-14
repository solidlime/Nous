import { beforeEach, describe, expect, it } from "vitest";

import { memoryTitle, metaItems, pageLabel, sortByImportance, summarizeGraph } from "./memory.js";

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

/* #304: メタ行が「模擬宇／宙」のように語中で割れていた。項目ごとに要素へ割って
 * 折り返しを項目の境目に寄せる（memoryCard がこれを span にする）。 */
describe("metaItems", () => {
  it("重要度・感情・タグ・時刻を1項目ずつに割る", () => {
    expect(
      metaItems({
        importance: 0.5,
        emotion: "joy",
        tags: ["模擬宇宙", "研究"],
        created_at: "2026-12-19T11:01:00+09:00",
      }),
    ).toEqual(["重要度 0.50", "joy", "模擬宇宙, 研究", "2026-12-19 11:01"]);
  });

  it("中立の感情と空の項目は出さない", () => {
    expect(metaItems({ importance: 0.25, emotion: "neutral", tags: [], created_at: null })).toEqual([
      "重要度 0.25",
    ]);
  });

  it("null でも落ちない", () => {
    expect(metaItems(null)).toEqual(["重要度 0.00"]);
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

// ---- 器（モックのデザイン規則: card / frow+ctl / kv / actions）----
import { loadMemory } from "./memory.js";
import { state } from "../lib/core.js";

function okJson(body) {
  return { ok: true, status: 200, statusText: "", text: async () => JSON.stringify(body) };
}

const tick = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  state.persona = "ヘルタ";
  state.personas = ["ヘルタ"];
  globalThis.fetch = async (url) => {
    const p = String(url);
    if (p === "/api/personas") return okJson({ personas: ["ヘルタ"] });
    if (p.startsWith("/api/memories/"))
      return okJson({
        memories: [{ key: "k1", content: "模擬宇宙の設計", importance: 0.8, tags: ["設計"] }],
        total: 1,
      });
    if (p.startsWith("/api/project/"))
      return okJson({
        tag: "nous",
        counts: { memories: 3, decisions: 1, open_questions: 2, wiki: 4 },
        decisions: [],
        open_questions: [],
        wiki: [],
        timeline: [],
      });
    return { ok: false, status: 404, statusText: "not found", text: async () => "" };
  };
});

const mount = async () => {
  const root = document.createElement("div");
  await loadMemory(root, {});
  // loadMemory は show() を待たない（初回ビューは裏で描かれる）。描画を待つ。
  await tick();
  await tick();
  return root;
};

describe("loadMemory の器", () => {
  it("面は .card、記憶の本文は h3 の見出し", async () => {
    const root = await mount();
    expect(root.querySelector("h2").textContent).toBe("記憶");
    expect(root.querySelectorAll("section.card").length).toBeGreaterThan(0);
    expect(root.querySelector(".glass")).toBeNull();
    expect(root.querySelector("article.card h3").textContent).toBe("模擬宇宙の設計");
  });

  // role="tab" なのに aria-selected が無いと、読み上げが「選択済み」を出せない。
  it("サブタブは aria-selected を active と同期する", async () => {
    const root = await mount();
    const btns = [...root.querySelectorAll('.setnav button[role="tab"]')];
    const selected = () => btns.filter((b) => b.getAttribute("aria-selected") === "true");
    expect(selected()).toHaveLength(1);
    expect(selected()[0]).toBe(btns[0]);

    btns[1].click();
    await tick();
    expect(btns[1].getAttribute("aria-selected")).toBe("true");
    expect(btns[0].getAttribute("aria-selected")).toBe("false");
  });

  it("追加の入力は .frow の .ctl に入れる", async () => {
    const root = await mount();
    expect(root.querySelector(".frow .ctl textarea")).not.toBeNull();
    expect(root.querySelectorAll(".frow .ctl input").length).toBeGreaterThan(0);
  });

  it("探索の検索語と方式は .frow の .ctl に入れる", async () => {
    const root = await mount();
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === "探索").click();
    await tick();
    const ctl = root.querySelector(".frow .ctl");
    expect(ctl.querySelector('input[type="search"]')).not.toBeNull();
    expect(ctl.querySelector("select")).not.toBeNull();
  });

  it("文脈の集計は dl.kv で出す", async () => {
    const root = await mount();
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === "文脈").click();
    await tick();
    root.querySelector(".frow .ctl input").value = "nous";
    [...root.querySelectorAll("button")].find((b) => b.textContent === "見る").click();
    await tick();
    const kv = root.querySelector("dl.kv");
    expect(kv).not.toBeNull();
    expect([...kv.querySelectorAll("dt")].map((n) => n.textContent)).toEqual([
      "記憶",
      "決定",
      "未解決の問い",
      "Wiki",
    ]);
  });
});
