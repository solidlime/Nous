import { describe, it, expect, beforeEach } from "vitest";
import {
  SAME,
  coerce,
  deleteInflight,
  getInflight,
  isMaskValue,
  isSecretKey,
  masksLost,
  sameShape,
  setInflight,
  settleSaves,
} from "./settings-guard";

describe("settings-guard", () => {
  it("isMaskValue detects both mask forms recursively", () => {
    expect(isMaskValue("***")).toBe(true);
    expect(isMaskValue("sk-a****")).toBe(true);
    expect(isMaskValue("plain")).toBe(false);
    expect(isMaskValue(["x", "***"])).toBe(true);
    expect(isMaskValue({ a: { b: "abcd****" } })).toBe(true);
    expect(isMaskValue(["*"])).toBe(false);
    expect(isMaskValue(42)).toBe(false);
  });

  it("masksLost flags removed or altered masks", () => {
    expect(masksLost("***", "new")).toBe(true);
    expect(masksLost("***", "***")).toBe(false);
    expect(masksLost(["***", "x"], ["new", "x"])).toBe(true);
    expect(masksLost(["***"], "not-array")).toBe(true);
    expect(masksLost({ api_key: "****" }, { api_key: "abcd****" })).toBe(true);
    expect(masksLost({ api_key: "****" }, { api_key: "****" })).toBe(false);
    expect(masksLost({ a: "plain" }, { a: "changed" })).toBe(false);
  });

  it("sameShape only permits matching container kinds", () => {
    expect(sameShape([], [])).toBe(true);
    expect(sameShape([], {})).toBe(false);
    expect(sameShape({}, { a: 1 })).toBe(true);
    expect(sameShape({}, null)).toBe(false);
    expect(sameShape({}, [])).toBe(false);
  });

  it("coerce handles checkbox, number, json and string", () => {
    expect(coerce({ type: "checkbox", checked: true }, "")).toBe(true);
    expect(coerce({ type: "number" }, "42")).toBe(42);
    expect(coerce({ type: "number" }, "abc")).toBe("abc");
    expect(coerce({ type: "text", dataset: { json: "1" } }, '{"a":1}')).toEqual({ a: 1 });
    expect(() => coerce({ type: "text", dataset: { json: "1" } }, "{bad")).toThrow();
    expect(coerce({ type: "text" }, "hi")).toBe("hi");
  });

  it("isSecretKey matches api_key and *_api_key", () => {
    expect(isSecretKey("api_key")).toBe(true);
    expect(isSecretKey("openai_api_key")).toBe(true);
    expect(isSecretKey("api_key_header")).toBe(false);
  });

  it("SAME compares by JSON", () => {
    expect(SAME({ a: 1 }, { a: 1 })).toBe(true);
    expect(SAME([1], [2])).toBe(false);
  });

  describe("inflight ledger", () => {
    beforeEach(() => {
      for (const uid of ["x", "y", "z"]) deleteInflight(uid);
    });

    it("stores, reads and deletes entries", () => {
      const entry = { promise: Promise.resolve(1), result: null };
      setInflight("x", entry);
      expect(getInflight("x")).toBe(entry);
      deleteInflight("x");
      expect(getInflight("x")).toBeUndefined();
    });

    it("settleSaves waits for all pending promises", async () => {
      let done = false;
      const p = new Promise((r) =>
        setTimeout(() => {
          done = true;
          r("ok");
        }, 5),
      );
      setInflight("y", { promise: p, result: null });
      const settled = await settleSaves();
      expect(done).toBe(true);
      expect(settled.length).toBe(1);
      expect(settled[0].status).toBe("fulfilled");
      deleteInflight("y");
    });
  });
});
