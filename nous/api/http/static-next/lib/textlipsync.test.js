import { describe, expect, it } from "vitest";

import { createTextMouth } from "./textlipsync.js";

describe("createTextMouth", () => {
  it("push 前と空白のみは 0 のまま", () => {
    const m = createTextMouth();
    expect(m.levelAt(0)).toBe(0);
    expect(m.levelAt(1234)).toBe(0);
    const blank = createTextMouth();
    blank.push("  \n\t", 1000);
    expect(blank.levelAt(1100)).toBe(0);
    expect(blank.levelAt(1000)).toBe(0);
  });

  it("文字が届くと開き、振れ、400ms で減衰して閉じる", () => {
    const m = createTextMouth();
    m.push("あいう", 1000);
    const l0 = m.levelAt(1000);
    expect(l0).toBeGreaterThan(0);
    expect(l0).toBeLessThanOrEqual(1);
    expect(m.levelAt(1050)).not.toBe(m.levelAt(1100));
    expect(m.levelAt(1050)).toBeGreaterThanOrEqual(0);
    expect(m.levelAt(1050)).toBeLessThanOrEqual(1);
    expect(m.levelAt(1400)).toBeLessThan(l0);
    expect(m.levelAt(1500)).toBe(0);
  });

  it("文字数で phase が進み、開き具合の実値が変わる", () => {
    const a = createTextMouth();
    const b = createTextMouth();
    a.push("a", 0);
    b.push("aa", 0);
    expect(a.levelAt(0)).toBeCloseTo(0.35 + 0.65 * Math.abs(Math.sin(0.55)));
    expect(b.levelAt(0)).toBeCloseTo(0.35 + 0.65 * Math.abs(Math.sin(1.1)));
  });
});
