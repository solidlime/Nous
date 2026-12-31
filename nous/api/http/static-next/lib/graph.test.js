import { describe, expect, it } from "vitest";
import {
  FLASH_MS,
  edgeColor,
  edgeIndex,
  edgeLabel,
  edgeWidth,
  flashKeys,
  hitTest,
  nodeColor,
  nodeRadius,
  seedPositions,
  stepLayout,
} from "./graph.js";

const nodes = [
  { key: "a", importance: 1.0, emotion: "joy", tags: ["x"] },
  { key: "b", importance: 0.5, emotion: "", tags: ["x"] },
  { key: "c", importance: 0.0, tags: [] },
];

describe("nodeRadius", () => {
  it("重要度で太る", () => {
    expect(nodeRadius({ importance: 1 })).toBeGreaterThan(nodeRadius({ importance: 0 }));
  });

  it("0〜1 の外は丸める（壊れた値で巨大な円を描かない）", () => {
    expect(nodeRadius({ importance: 99 })).toBe(nodeRadius({ importance: 1 }));
    expect(nodeRadius({ importance: -99 })).toBe(nodeRadius({ importance: 0 }));
  });

  it("重要度が無ければ 0.5 として扱う", () => {
    expect(nodeRadius({})).toBe(nodeRadius({ importance: 0.5 }));
  });

  it("エンティティは mention_count で緩く太る", () => {
    expect(nodeRadius({ kind: "entity", mention_count: 100 })).toBeGreaterThan(
      nodeRadius({ kind: "entity", mention_count: 1 }),
    );
    expect(nodeRadius({ kind: "entity", mention_count: 100 })).toBeCloseTo(5.0);
    expect(nodeRadius({ kind: "entity" })).toBeCloseTo(2.5);
  });
});

describe("nodeColor", () => {
  it("感情ごとに違う色を返す", () => {
    expect(nodeColor({ emotion: "joy" })).not.toBe(nodeColor({ emotion: "fear" }));
  });

  it("感情が無ければ既定色", () => {
    expect(nodeColor({})).toBe("#7aa2ff");
    expect(nodeColor({ emotion: "unknown-thing" })).toBe("#7aa2ff");
  });

  it("大文字でも引く", () => {
    expect(nodeColor({ emotion: "JOY" })).toBe(nodeColor({ emotion: "joy" }));
  });

  it("エンティティは記憶と違う色", () => {
    expect(nodeColor({ kind: "entity" })).not.toBe(nodeColor({}));
  });
});

describe("seedPositions", () => {
  it("円周に等間隔で置く（乱数を使わない＝毎回同じ絵）", () => {
    const a = seedPositions(nodes, { width: 400, height: 400 });
    const b = seedPositions(nodes, { width: 400, height: 400 });
    expect(a).toEqual(b);
    expect(a).toHaveLength(3);
  });

  it("全部キャンバスの中に収まる", () => {
    for (const p of seedPositions(nodes, { width: 400, height: 300 })) {
      expect(p.x).toBeGreaterThanOrEqual(0);
      expect(p.x).toBeLessThanOrEqual(400);
      expect(p.y).toBeGreaterThanOrEqual(0);
      expect(p.y).toBeLessThanOrEqual(300);
    }
  });

  it("中心から楕円上（半径は縦横それぞれ 36%）", () => {
    const pos = seedPositions(nodes, { width: 400, height: 300 });
    for (const p of pos) {
      expect(Math.hypot((p.x - 200) / (400 * 0.36), (p.y - 150) / (300 * 0.36))).toBeCloseTo(1, 5);
    }
  });

  it("空でも落ちない", () => {
    expect(seedPositions([], { width: 100, height: 100 })).toEqual([]);
  });
});

describe("stepLayout", () => {
  it("引数を壊さない", () => {
    const start = seedPositions(nodes, { width: 400, height: 300 });
    const copy = JSON.parse(JSON.stringify(start));
    stepLayout(start, [], { width: 400, height: 300 });
    expect(start).toEqual(copy);
  });

  it("戻り値の数は変わらない", () => {
    const start = seedPositions(nodes, { width: 400, height: 300 });
    expect(stepLayout(start, [], { width: 400, height: 300 })).toHaveLength(3);
  });

  it("縁からはみ出さない", () => {
    const start = seedPositions(nodes, { width: 400, height: 300 });
    const next = stepLayout(start, [], { width: 400, height: 300, alpha: 4 });
    for (const p of next) {
      expect(p.x).toBeGreaterThanOrEqual(4);
      expect(p.x).toBeLessThanOrEqual(396);
      expect(p.y).toBeGreaterThanOrEqual(4);
      expect(p.y).toBeLessThanOrEqual(296);
    }
  });

  it("重なった2点は剥がれる（乱数を使わず決定的に）", () => {
    const same = [
      { x: 100, y: 100, vx: 0, vy: 0 },
      { x: 100, y: 100, vx: 0, vy: 0 },
    ];
    const next = stepLayout(same, [], { width: 400, height: 300 });
    expect(Math.hypot(next[0].x - next[1].x, next[0].y - next[1].y)).toBeGreaterThan(0);
  });

  it("辺があると引き合う（ばね）", () => {
    const far = [
      { x: 60, y: 150, vx: 0, vy: 0 },
      { x: 340, y: 150, vx: 0, vy: 0 },
    ];
    const noEdge = stepLayout(far, [], { width: 400, height: 300 });
    const withEdge = stepLayout(far, [{ source: 0, target: 1 }], { width: 400, height: 300 });
    const d = (a) => Math.hypot(a[0].x - a[1].x, a[0].y - a[1].y);
    expect(d(withEdge)).toBeLessThan(d(noEdge));
  });

  it("存在しない添字の辺は黙って捨てる", () => {
    const start = seedPositions(nodes, { width: 400, height: 300 });
    expect(() => stepLayout(start, [{ source: 0, target: 9 }], { width: 400, height: 300 })).not.toThrow();
  });

  it("キャンバスを埋める（中央に塑ったりしない）", () => {
    // 実際に壊した形: 横長 1375x458 に 24 ノードを置くと、
    // ばねの自然長を短辺（458）から決めていたため
    // 中央 80px の円に溃れた。FR の k=√(面積/n) で強止する。
    const many = Array.from({ length: 24 }, (_, i) => ({
      key: `m${i}`,
      importance: (i % 5) / 4,
      emotion: "",
      tags: [],
    }));
    // タグ共起で 1 ノードに多くの辺が来る形（実際の /api/graph はこれを出す）。
    const es = [];
    for (let i = 1; i < many.length; i++) es.push({ source: 0, target: i });

    let pos = seedPositions(many, { width: 1375, height: 458 });
    let alpha = 1;
    for (let i = 0; i < 120; i++) {
      pos = stepLayout(pos, es, { width: 1375, height: 458, alpha });
      alpha *= 0.94;
    }

    const xs = pos.map((p) => p.x);
    const ys = pos.map((p) => p.y);
    const spreadX = Math.max(...xs) - Math.min(...xs);
    const spreadY = Math.max(...ys) - Math.min(...ys);
    // 測った横の伸びは 80px だった。キャンバスの 4 割以上は使う。
    expect(spreadX).toBeGreaterThan(1375 * 0.4);
    expect(spreadY).toBeGreaterThan(458 * 0.4);
    // そして全部が画面内にいること。
    for (const p of pos) {
      expect(p.x).toBeGreaterThanOrEqual(4);
      expect(p.x).toBeLessThanOrEqual(1371);
      expect(p.y).toBeGreaterThanOrEqual(4);
      expect(p.y).toBeLessThanOrEqual(454);
    }
  });

  it("ノードが増えても密度が保たれる", () => {
    // k=√(面積/n) なので、件数が倍になれば平均距離は 1/√2 になる。
    const avg = (count) => {
      const ns = Array.from({ length: count }, () => ({ importance: 0.5, emotion: "", tags: [] }));
      let pos = seedPositions(ns, { width: 800, height: 600 });
      for (let i = 0; i < 80; i++) pos = stepLayout(pos, [], { width: 800, height: 600, alpha: 1 });
      let sum = 0;
      let pairs = 0;
      for (let i = 0; i < pos.length; i++) {
        for (let j = i + 1; j < pos.length; j++) {
          sum += Math.hypot(pos[i].x - pos[j].x, pos[i].y - pos[j].y);
          pairs++;
        }
      }
      return sum / pairs;
    };
    const d8 = avg(8);
    const d32 = avg(32);
    expect(d32).toBeLessThan(d8);
    expect(d32).toBeGreaterThan(d8 * 0.3);
  });
});

describe("edgeIndex", () => {
  it("キーを添字に直す", () => {
    expect(edgeIndex(nodes, [{ source: "a", target: "b" }])).toEqual([{ source: 0, target: 1 }]);
  });

  it("未知のキーは落とす（描けない辺を数えない）", () => {
    expect(edgeIndex(nodes, [{ source: "a", target: "zzz" }])).toEqual([]);
  });

  it("自己ループは落とす", () => {
    expect(edgeIndex(nodes, [{ source: "a", target: "a" }])).toEqual([]);
  });

  it("多重辺もそのまま残す（本数を偽らない）", () => {
    const e = [
      { source: "a", target: "b" },
      { source: "a", target: "b" },
    ];
    expect(edgeIndex(nodes, e)).toHaveLength(2);
  });

  it("辺のメタデータを保持する", () => {
    const out = edgeIndex(nodes, [
      { source: "a", target: "b", type: "ontology", relation: "knows", evidence: ["m1"] },
    ]);
    expect(out[0]).toMatchObject({
      source: 0,
      target: 1,
      type: "ontology",
      relation: "knows",
      evidence: ["m1"],
    });
  });
});

describe("edge styling", () => {
  it("ontology 辺は色・太さが違う", () => {
    expect(edgeColor({ type: "ontology" })).not.toBe(edgeColor({ type: "tag" }));
    expect(edgeWidth({ type: "ontology" })).toBeGreaterThan(edgeWidth({}));
  });

  it("ラベルは ontology 辺の述語だけ", () => {
    expect(edgeLabel({ type: "ontology", relation: "knows" })).toBe("knows");
    expect(edgeLabel({ type: "tag", tag: "x" })).toBe("");
    expect(edgeLabel(null)).toBe("");
  });
});

describe("hitTest", () => {
  const pos = [
    { x: 100, y: 100, vx: 0, vy: 0 },
    { x: 200, y: 100, vx: 0, vy: 0 },
  ];

  it("真上なら当たる", () => {
    expect(hitTest(pos, nodes, 100, 100)).toBe(0);
  });

  it("離れていれば当たらない", () => {
    expect(hitTest(pos, nodes, 150, 100)).toBe(-1);
  });

  it("近いほうを選ぶ", () => {
    expect(hitTest(pos, nodes, 190, 100)).toBe(1);
  });

  it("何も無い場所は -1", () => {
    expect(hitTest(pos, nodes, -50, -50)).toBe(-1);
  });
});

describe("flashKeys", () => {
  it("source と target を両方光らせる", () => {
    expect(flashKeys({ source: "a", target: "b" })).toEqual(["a", "b"]);
  });

  it("片方だけなら片方", () => {
    expect(flashKeys({ source: "a" })).toEqual(["a"]);
  });

  it("空文字は捨てる", () => {
    expect(flashKeys({ source: "", target: "b" })).toEqual(["b"]);
  });

  it("壊れた入力で落ちない", () => {
    expect(flashKeys(null)).toEqual([]);
    expect(flashKeys("x")).toEqual([]);
    expect(flashKeys({ source: 42 })).toEqual([]);
  });
});

describe("FLASH_MS", () => {
  it("発火が見える程度で、常時光らない長さ", () => {
    expect(FLASH_MS).toBeGreaterThanOrEqual(300);
    expect(FLASH_MS).toBeLessThanOrEqual(2000);
  });
});
