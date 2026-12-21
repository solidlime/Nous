// @vitest-environment node
import { describe, expect, it } from "vitest";

import { blinkTimes, eyeOpenAt, idleMotion } from "./idle-motion.js";

describe("idle-motion", () => {
  it("まばたき間隔は 2.6〜5.4s、7 回に 1 回は二度まばたき", () => {
    const times = blinkTimes(120);
    expect(times.length).toBeGreaterThan(20);
    const gaps = [];
    for (let i = 1; i < times.length; i++) gaps.push(+(times[i] - times[i - 1]).toFixed(3));
    const doubles = gaps.filter((g) => g < 0.3);
    const singles = gaps.filter((g) => g >= 0.3);
    expect(doubles.length).toBeGreaterThanOrEqual(3);
    for (const g of doubles) expect(g).toBeCloseTo(0.24, 2);
    for (const g of singles) {
      expect(g).toBeGreaterThanOrEqual(2.5);
      expect(g).toBeLessThanOrEqual(5.5);
    }
  });

  it("eyeOpen は 0..1 で、まばたき時刻に 0 になる", () => {
    let min = 1;
    let max = 0;
    for (let s = 0; s < 30; s += 0.005) {
      const v = eyeOpenAt(s);
      expect(v).toBeGreaterThanOrEqual(0);
      expect(v).toBeLessThanOrEqual(1);
      min = Math.min(min, v);
      max = Math.max(max, v);
    }
    expect(min).toBeLessThan(0.05);
    expect(max).toBe(1);
    const [first] = blinkTimes(10);
    expect(eyeOpenAt(first + 0.07)).toBeLessThan(0.05);
    expect(eyeOpenAt(first + 0.04)).toBeCloseTo(1 - 0.04 / 0.07, 1);
  });

  it("呼吸と首・体の揺れが 0 ではなく、範囲に収まる", () => {
    const mins = {};
    const maxs = {};
    for (let s = 0; s < 30; s += 0.05) {
      const { params } = idleMotion(s);
      for (const [k, v] of Object.entries(params)) {
        expect(Number.isFinite(v)).toBe(true);
        mins[k] = Math.min(mins[k] ?? Infinity, v);
        maxs[k] = Math.max(maxs[k] ?? -Infinity, v);
      }
    }
    expect(mins.ParamBreath).toBeLessThan(0.05);
    expect(maxs.ParamBreath).toBeGreaterThan(0.95);
    expect(maxs.ParamAngleZ - mins.ParamAngleZ).toBeGreaterThan(1.5);
    expect(maxs.ParamAngleZ).toBeLessThanOrEqual(1.2);
    expect(mins.ParamAngleX).toBeLessThan(-1);
    expect(maxs.ParamAngleX).toBeGreaterThan(1);
    expect(maxs.ParamBodyAngleZ - mins.ParamBodyAngleZ).toBeLessThan(0.8);
  });

  it("揺れ物（前髪・横髪・後ろ髪・スカート・リボン）のパラメータが非ゼロで ±0.5 以内", () => {
    const keys = [
      "ParamHairFront",
      "ParamHairSide1",
      "ParamHairSide2",
      "ParamHairBack1",
      "ParamHairBack2",
      "ParamSkirtSway",
      "ParamRibbonSway",
    ];
    const range = {};
    for (let s = 0; s < 30; s += 0.05) {
      const { params } = idleMotion(s);
      for (const k of keys) {
        expect(Number.isFinite(params[k])).toBe(true);
        const r = (range[k] ??= { min: Infinity, max: -Infinity });
        r.min = Math.min(r.min, params[k]);
        r.max = Math.max(r.max, params[k]);
      }
    }
    for (const k of keys) {
      expect(range[k].max - range[k].min).toBeGreaterThan(0.3);
      expect(Math.max(Math.abs(range[k].min), Math.abs(range[k].max))).toBeLessThanOrEqual(0.5);
    }
  });

  it("大きな時刻でも NaN にならない", () => {
    for (const s of [3600, 86400, 1e7, NaN, undefined]) {
      const { eyeOpen, params } = idleMotion(s);
      expect(Number.isFinite(eyeOpen)).toBe(true);
      for (const v of Object.values(params)) expect(Number.isFinite(v)).toBe(true);
    }
  });
});
