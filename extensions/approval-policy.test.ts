// approval-policy.test.ts — 承認範囲と要約（pi/extensions/approval-gate.ts の純関数）
import { describe, expect, it } from "vitest";

import {
  DANGEROUS,
  READ_ONLY,
  decodeToolArgs,
  needsApproval,
  summarize,
} from "../pi/extensions/approval-gate";

describe("needsApproval", () => {
  it("危険なツールは承認が要る", () => {
    for (const name of ["bash", "write_file", "edit_file", "delegate"]) {
      expect(needsApproval(name)).toBe(true);
    }
  });

  it("読み取り系は素通し（自律性を殺さない）", () => {
    for (const name of ["read_file", "grep", "ls", "web_search"]) {
      expect(needsApproval(name)).toBe(false);
    }
  });

  it("既知でないツールは通す（既知の危険だけ止める）", () => {
    expect(needsApproval("some_future_tool")).toBe(false);
  });

  it("mcp の記憶ツールは止めない（nous 側の認可で守る）", () => {
    expect(needsApproval("mcp__nous__memory_create")).toBe(false);
  });

  it("DANGEROUS と READ_ONLY は重ならない", () => {
    for (const name of DANGEROUS) expect(READ_ONLY.has(name)).toBe(false);
  });
});

describe("summarize", () => {
  it("bash はコマンドを出す", () => {
    expect(
      summarize("bash", decodeToolArgs({ command: "rm -rf /tmp/x" })),
    ).toBe("rm -rf /tmp/x");
  });

  it("ファイル系はパスを出す", () => {
    expect(
      summarize("edit_file", decodeToolArgs({ path: "nous/main.py" })),
    ).toBe("nous/main.py");
    expect(summarize("write_file", decodeToolArgs({ file_path: "a.ts" }))).toBe(
      "a.ts",
    );
  });

  it("改行は畳む（ダイアログを1行にする）", () => {
    expect(
      summarize("bash", decodeToolArgs({ command: "echo a\necho b" })),
    ).toBe("echo a echo b");
  });

  it("200 字で切る", () => {
    const out = summarize("bash", decodeToolArgs({ command: "x".repeat(500) }));
    expect(out.length).toBe(201); // 200 + 省略記号
    expect(out.endsWith("…")).toBe(true);
  });

  it("引数が無くても落ちない", () => {
    expect(summarize("bash", decodeToolArgs(null))).toBe("");
    expect(summarize("bash", decodeToolArgs(undefined))).toBe("");
    expect(summarize("bash", decodeToolArgs("not an object"))).toBe("");
  });

  it("文字列以外の値は捨てる（数値の command で落ちない）", () => {
    expect(decodeToolArgs({ command: 42 }).command).toBeUndefined();
    expect(decodeToolArgs({ command: 42 }).path).toBeUndefined();
  });
});
