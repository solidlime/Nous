// @vitest-environment node
import { describe, expect, it } from "vitest";

import { gestureParams } from "./gesture.js";

const EXPRESSIONS = ["default", "happy", "focused", "amused", "sleepy", "shy", "surprised", "smug"];

describe("gestureParams", () => {
  it("speaking では腕が非ゼロで時間変化する", () => {
    const a = gestureParams(0, { speaking: true, expression: "default" });
    const b = gestureParams(0.4, { speaking: true, expression: "default" });
    expect(a.ParamArmL).not.toBe(0);
    expect(a.ParamArmR).not.toBe(0);
    expect(a.ParamArmL).not.toBeCloseTo(b.ParamArmL, 4);
    expect(a.ParamArmR).not.toBeCloseTo(b.ParamArmR, 4);
    expect(a.ParamArmL).not.toBe(a.ParamArmR);
    expect(a.ParamAngleY).toBeDefined();
    expect(a.ParamBodyAngleZ).toBeDefined();
  });

  it("非 speaking では表情ごとに腕の値が変わる", () => {
    const poses = EXPRESSIONS.map((expression) =>
      gestureParams(1.2, { speaking: false, expression }),
    );
    const keys = poses.map((p) => p.ParamArmL + "," + p.ParamArmR);
    expect(new Set(keys).size).toBeGreaterThanOrEqual(5);
    expect(poses[0].ParamArmL).toBe(0);
    expect(poses[0].ParamArmR).toBe(0);
    expect(Math.abs(poses[1].ParamArmL)).toBeGreaterThan(Math.abs(poses[0].ParamArmL));
  });

  it("値域は -1..1 に収まる", () => {
    for (let s = 0; s < 40; s += 0.5) {
      const cases = [
        gestureParams(s, { speaking: true, expression: "default" }),
        ...EXPRESSIONS.map((expression) => gestureParams(s, { speaking: false, expression })),
      ];
      for (const params of cases) {
        for (const v of Object.values(params)) {
          expect(Number.isFinite(v)).toBe(true);
          expect(Math.abs(v)).toBeLessThanOrEqual(1);
        }
      }
    }
  });

  it("決定的で、不正な sec でも NaN にならない", () => {
    expect(gestureParams(2.5, { speaking: true, expression: "happy" })).toEqual(
      gestureParams(2.5, { speaking: true, expression: "happy" }),
    );
    expect(gestureParams(2.5, { speaking: false, expression: "shy" })).toEqual(
      gestureParams(2.5, { speaking: false, expression: "shy" }),
    );
    for (const s of [NaN, undefined, 1e7]) {
      for (const v of Object.values(gestureParams(s, { speaking: true, expression: "default" }))) {
        expect(Number.isFinite(v)).toBe(true);
      }
    }
  });
});
