/* 文字アイコンの置き換え（#302）。フォント依存の字形（☰ / ▾ 等）は環境によって
 * 豆腐（⊠）になる。線画はインラインSVGで持ち、色は currentColor に従わせる。 */
import { describe, expect, it } from "vitest";

import { ICONS, icon } from "./icons.js";

describe("icon", () => {
  it("名前ごとに線画の path を1本持つ SVG を返す", () => {
    for (const name of Object.keys(ICONS)) {
      const svg = icon(name);
      expect(svg.tagName.toLowerCase()).toBe("svg");
      expect(svg.getAttribute("viewBox")).toBe("0 0 24 24");
      expect(svg.querySelectorAll("path")).toHaveLength(1);
      expect(svg.querySelector("path").getAttribute("d")).toBe(ICONS[name]);
    }
  });

  it("色は currentColor に従い、読み上げからは外す（label は呼び出し側が持つ）", () => {
    const svg = icon("menu");
    expect(svg.getAttribute("stroke")).toBe("currentColor");
    expect(svg.getAttribute("fill")).toBe("none");
    expect(svg.getAttribute("aria-hidden")).toBe("true");
    expect(svg.dataset.icon).toBe("menu");
  });

  it("大きさは px 指定。未知の名前は空の path にする（豆腐の代わりに空白）", () => {
    const svg = icon("caretDown", 11);
    expect(svg.getAttribute("width")).toBe("11");
    expect(svg.getAttribute("height")).toBe("11");
    expect(icon("nope").querySelector("path").getAttribute("d")).toBe("");
  });
});

/* #305: 利用者アバター用の人型。線画1本・currentColor の流儀に従う。 */
describe("user アイコン（#305）", () => {
  it("人型の線画を持つ", () => {
    expect(ICONS.user).toMatch(/^M/);
    expect(icon("user", 16).querySelector("path").getAttribute("d")).toBe(ICONS.user);
  });
});
