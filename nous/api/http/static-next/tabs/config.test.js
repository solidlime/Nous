import { describe, expect, it } from "vitest";

import { coerce } from "./config.js";

// `coerce` はフォームの生値をサーバーが期待する型へ寄せる唯一の場所。
// ここが間違うと「保存したのに値が変わらない」が起きる（boolean を文字列で送る等）。
const ctl = (type, extra = {}) => ({ type, dataset: {}, ...extra });

describe("coerce", () => {
  it("text はそのまま", () => {
    expect(coerce(ctl("text"), "hello")).toBe("hello");
  });

  it("number は数値にする", () => {
    expect(coerce(ctl("number"), "0.25")).toBe(0.25);
  });

  it("number で数値にならない値は原文のまま返す（勝手に 0 にしない）", () => {
    expect(coerce(ctl("number"), "abc")).toBe("abc");
  });

  it("checkbox は checked を見る（value ではない）", () => {
    expect(coerce({ type: "checkbox", checked: true, dataset: {}, value: "false" })).toBe(true);
    expect(coerce({ type: "checkbox", checked: false, dataset: {}, value: "true" })).toBe(false);
  });

  it("data-json 付きは JSON として読む", () => {
    expect(coerce(ctl("textarea", { dataset: { json: "1" } }), '["a","b"]')).toEqual(["a", "b"]);
    expect(coerce(ctl("textarea", { dataset: { json: "1" } }), '{"k":1}')).toEqual({ k: 1 });
  });

  it("壊れた JSON は原文のまま送る（サーバーの検証に任せる）", () => {
    expect(coerce(ctl("textarea", { dataset: { json: "1" } }), "[oops")).toBe("[oops");
  });

  it("number の 0 を落とさない", () => {
    expect(coerce(ctl("number"), "0")).toBe(0);
    expect(coerce(ctl("number"), 0)).toBe(0);
  });
});
