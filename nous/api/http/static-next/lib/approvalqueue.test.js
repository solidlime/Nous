import { describe, expect, it } from "vitest";

import {
  hashMatches,
  mergeBlockedReason,
  shortHash,
  STATUS_LABEL,
} from "./approvalqueue.js";

describe("shortHash", () => {
  it("12文字まではそのまま、超えたら省略する", () => {
    expect(shortHash("abc")).toBe("abc");
    expect(shortHash("0123456789ab")).toBe("0123456789ab");
    expect(shortHash("0123456789abcdef")).toBe("0123456789ab…");
  });

  it("null を落とさない", () => {
    expect(shortHash(null)).toBe("");
    expect(shortHash(undefined)).toBe("");
  });
});

describe("mergeBlockedReason", () => {
  const approved = { status: "approved", diff_hash: "aa" };

  it("approved かつ hash があれば押せる", () => {
    expect(mergeBlockedReason(approved)).toBeNull();
  });

  it("未承認・決定済み・期限切れは押せない", () => {
    expect(
      mergeBlockedReason({ status: "pending", diff_hash: "aa" }),
    ).toContain("まだ承認");
    expect(mergeBlockedReason({ status: "rejected" })).toContain("拒否");
    expect(mergeBlockedReason({ status: "expired" })).toContain("期限切れ");
    expect(mergeBlockedReason({ status: "merged" })).toContain("マージ済み");
  });

  it("hash が欠けていれば押せない", () => {
    expect(mergeBlockedReason({ status: "approved" })).toContain("diff_hash");
  });

  it("行が無ければ押せない", () => {
    expect(mergeBlockedReason(null)).toContain("無い");
  });
});

describe("hashMatches", () => {
  const row = { diff_hash: "deadbeef" };

  it("一致する（前後の空白は落とす）", () => {
    expect(hashMatches(row, "deadbeef")).toBe(true);
    expect(hashMatches(row, "  deadbeef\n")).toBe(true);
  });

  it("1文字でも違えば一致しない — これがサーバーの拒否条件と同じ", () => {
    expect(hashMatches(row, "deadbeee")).toBe(false);
    expect(hashMatches(row, "")).toBe(false);
    expect(hashMatches(null, "deadbeef")).toBe(false);
  });
});

describe("STATUS_LABEL", () => {
  it("全ての状態にラベルがある", () => {
    for (const s of ["pending", "approved", "rejected", "merged", "expired"])
      expect(STATUS_LABEL[s]).toBeTruthy();
  });
});
