import { describe, it, expect } from "vitest";
import {
  FLASH_MS,
  edgeColor,
  edgeIndex,
  edgeWidth,
  fitToCanvas,
  flashKeys,
  hitTest,
  nodeColor,
  nodeRadius,
  seedPositions,
  stepLayout,
} from "./graph";

describe("graph", () => {
  it("uses Astral Observatory palette", () => {
    expect(nodeColor({ kind: "entity" })).toBe("#4dd9ff");
    expect(nodeColor({ emotion: "fear" })).toBe("#9d7cff");
    expect(nodeColor({ emotion: "trust" })).toBe("#34d399");
    expect(nodeColor({ emotion: "joy" })).toBe("#fbbf24");
    expect(nodeColor({ emotion: "anger" })).toBe("#fb7185");
    expect(nodeColor({ emotion: "sadness" })).toBe("#60a5fa");
    expect(edgeColor({ type: "ontology" })).toContain("157,124,255");
    expect(edgeColor({ type: "related" })).toContain("77,217,255");
    expect(edgeWidth({ type: "ontology" })).toBeGreaterThan(edgeWidth({ type: "related" }));
  });

  it("seedPositions is deterministic on an ellipse", () => {
    const a = seedPositions([1, 2, 3], { width: 400, height: 200 });
    const b = seedPositions([1, 2, 3], { width: 400, height: 200 });
    expect(a).toEqual(b);
    expect(a[0]).toEqual({ x: 344, y: 100, vx: 0, vy: 0 });
  });

  it("stepLayout is deterministic and does not mutate input", () => {
    const pos = seedPositions([1, 2, 3], { width: 400, height: 200 });
    const snapshot = JSON.parse(JSON.stringify(pos));
    const edges = [{ source: 0, target: 1 }];
    const out1 = stepLayout(pos, edges, { width: 400, height: 200 });
    const out2 = stepLayout(pos, edges, { width: 400, height: 200 });
    expect(out1).toEqual(out2);
    expect(pos).toEqual(snapshot);
    expect(out1).not.toBe(pos);
  });

  it("stepLayout separates overlapping nodes deterministically", () => {
    const pos = [
      { x: 100, y: 100, vx: 0, vy: 0 },
      { x: 100, y: 100, vx: 0, vy: 0 },
    ];
    const out = stepLayout(pos, [], { width: 400, height: 200 });
    expect(out).toEqual(stepLayout(pos, [], { width: 400, height: 200 }));
    expect(Math.hypot(out[0].x - out[1].x, out[0].y - out[1].y)).toBeGreaterThan(0);
  });

  it("edgeIndex maps keys to indices and drops unknown/self", () => {
    const nodes = [{ key: "a" }, { key: "b" }];
    const out = edgeIndex(nodes, [
      { source: "a", target: "b", type: "ontology", relation: "causes" },
      { source: "a", target: "x" },
      { source: "a", target: "a" },
    ]);
    expect(out).toEqual([{ source: 0, target: 1, type: "ontology", relation: "causes" }]);
  });

  it("fitToCanvas fits within padding and keeps aspect ratio", () => {
    const pos = [
      { x: 0, y: 0, vx: 0, vy: 0 },
      { x: 100, y: 50, vx: 0, vy: 0 },
    ];
    const out = fitToCanvas(pos, { width: 300, height: 200, padding: 20 });
    for (const p of out) {
      expect(p.x).toBeGreaterThanOrEqual(20);
      expect(p.x).toBeLessThanOrEqual(280);
      expect(p.y).toBeGreaterThanOrEqual(20);
      expect(p.y).toBeLessThanOrEqual(180);
    }
    const ratioIn = (pos[1].x - pos[0].x) / (pos[1].y - pos[0].y);
    const ratioOut = (out[1].x - out[0].x) / (out[1].y - out[0].y);
    expect(ratioOut).toBeCloseTo(ratioIn, 6);
  });

  it("fitToCanvas leaves degenerate layouts untouched", () => {
    const pos = [{ x: 5, y: 5, vx: 0, vy: 0 }];
    expect(fitToCanvas(pos, { width: 300, height: 200 })).toBe(pos);
  });

  it("hitTest picks the nearest node within radius + 8", () => {
    const nodes = [{ importance: 1 }, { importance: 0 }];
    const positions = [
      { x: 10, y: 10, vx: 0, vy: 0 },
      { x: 100, y: 100, vx: 0, vy: 0 },
    ];
    expect(hitTest(positions, nodes, 12, 10)).toBe(0);
    expect(hitTest(positions, nodes, 102, 100)).toBe(1);
    expect(hitTest(positions, nodes, 50, 50)).toBe(-1);
    expect(nodeRadius(nodes[0])).toBe(5.5);
  });

  it("flashKeys extracts source/target and FLASH_MS is 900", () => {
    expect(flashKeys({ source: "a", target: "b" })).toEqual(["a", "b"]);
    expect(flashKeys({ source: "a" })).toEqual(["a"]);
    expect(flashKeys(null)).toEqual([]);
    expect(FLASH_MS).toBe(900);
  });
});
