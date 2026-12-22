// @vitest-environment node
// approval-policy.test.ts — 承認範囲と要約（pi/extensions/approval-gate.ts の純関数）
import { describe, expect, it } from "vitest";
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";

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

import { isAllowedByPolicy, loadPolicy, parsePolicy } from "../pi/extensions/approval-gate";

describe("parsePolicy", () => {
  it("壊れた入力は既定（毎回聞く）", () => {
    for (const raw of [null, undefined, "x", 42, [], { allowAll: "yes" }, { allowDirs: "/a" }]) {
      const p = parsePolicy(raw);
      expect(p.allowAll).toBe(false);
      expect(p.allowDirs).toEqual([]);
    }
  });

  it("allowDirs のルート（/ と //）は落とす", () => {
    expect(parsePolicy({ allowAll: false, allowDirs: ["/", "//", "/a"] })).toEqual({
      allowAll: false,
      allowDirs: ["/a"],
    });
  });

  it("正しい形は読む（文字列以外の allowDirs は捨てる）", () => {
    expect(parsePolicy({ allowAll: true, allowDirs: ["/a", 1, null, "/b"] })).toEqual({
      allowAll: true,
      allowDirs: ["/a", "/b"],
    });
  });
});

describe("isAllowedByPolicy", () => {
  const policy = (allowAll: boolean, allowDirs: string[]) => ({ allowAll, allowDirs });

  it("allowAll は何でも通す", () => {
    expect(isAllowedByPolicy(policy(true, []), "bash", { command: "rm -rf /" }, "/")).toBe(true);
  });

  it("相対パスは cwd 基準で判定する", () => {
    const p = policy(false, ["/data/pi/proj"]);
    expect(isAllowedByPolicy(p, "write", { path: "proj/a.txt" }, "/data/pi")).toBe(true);
    expect(isAllowedByPolicy(p, "write", { path: "other.txt" }, "/data/pi")).toBe(false);
  });

  it("~ はホームディレクトリに展開する", () => {
    const p = policy(false, [join(homedir(), "proj")]);
    expect(isAllowedByPolicy(p, "write", { path: "~/proj/a.txt" }, "/data/pi")).toBe(true);
    expect(isAllowedByPolicy(p, "write", { path: "~/other.txt" }, "/data/pi")).toBe(false);
  });

  it("symlink で許可ディレクトリの外へ出るパスは通さない", () => {
    const tmp = mkdtempSync(join(tmpdir(), "approval-"));
    try {
      const allowed = join(tmp, "allowed");
      const outside = join(tmp, "outside");
      mkdirSync(allowed);
      mkdirSync(outside);
      symlinkSync(outside, join(allowed, "link"));
      const p = policy(false, [allowed]);
      expect(isAllowedByPolicy(p, "write", { path: "allowed/link/x.txt" }, tmp)).toBe(false);
      expect(isAllowedByPolicy(p, "write", { path: "allowed/ok.txt" }, tmp)).toBe(true);
    } finally {
      rmSync(tmp, { recursive: true, force: true });
    }
  });

  it("許可ディレクトリ内の既存 symlink ファイルが外部を指すなら通さない", () => {
    const tmp = mkdtempSync(join(tmpdir(), "approval-"));
    try {
      const allowed = join(tmp, "allowed");
      const outside = join(tmp, "outside");
      mkdirSync(allowed);
      mkdirSync(outside);
      writeFileSync(join(outside, "x.txt"), "x");
      symlinkSync(join(outside, "x.txt"), join(allowed, "link.txt"));
      const p = policy(false, [allowed]);
      expect(isAllowedByPolicy(p, "write_file", { path: "allowed/link.txt" }, tmp)).toBe(false);
      expect(isAllowedByPolicy(p, "write", { path: "allowed/link.txt" }, tmp)).toBe(false);
      writeFileSync(join(allowed, "ok.txt"), "ok");
      expect(isAllowedByPolicy(p, "write_file", { path: "allowed/ok.txt" }, tmp)).toBe(true);
    } finally {
      rmSync(tmp, { recursive: true, force: true });
    }
  });

  it("dangling symlink（ファイル・ディレクトリ）は外部を指すなら通さない", () => {
    const tmp = mkdtempSync(join(tmpdir(), "approval-"));
    try {
      const allowed = join(tmp, "allowed");
      const outside = join(tmp, "outside");
      mkdirSync(allowed);
      mkdirSync(outside);
      symlinkSync(join(outside, "newfile"), join(allowed, "dangling-file"));
      symlinkSync(join(outside, "newdir"), join(allowed, "dangling-dir"));
      const p = policy(false, [allowed]);
      expect(isAllowedByPolicy(p, "write_file", { path: "allowed/dangling-file" }, tmp)).toBe(false);
      expect(isAllowedByPolicy(p, "write_file", { path: "allowed/dangling-dir/x.txt" }, tmp)).toBe(false);
      symlinkSync(join(allowed, "loop"), join(allowed, "loop"));
      expect(isAllowedByPolicy(p, "write_file", { path: "allowed/loop/x.txt" }, tmp)).toBe(false);
    } finally {
      rmSync(tmp, { recursive: true, force: true });
    }
  });

  it("path 無しのファイル系は cwd 基準（apply_patch 相当）", () => {
    const tmp = mkdtempSync(join(tmpdir(), "approval-"));
    try {
      const allowed = join(tmp, "allowed");
      const outside = join(tmp, "outside");
      mkdirSync(allowed);
      mkdirSync(outside);
      const p = policy(false, [allowed]);
      expect(isAllowedByPolicy(p, "apply_patch", {}, allowed)).toBe(true);
      expect(isAllowedByPolicy(p, "write_file", {}, allowed)).toBe(true);
      expect(isAllowedByPolicy(p, "apply_patch", {}, outside)).toBe(false);
    } finally {
      rmSync(tmp, { recursive: true, force: true });
    }
  });

  it("bash は cwd が許可ディレクトリ内なら通り、外なら通らない", () => {
    const p = policy(false, ["/data/pi"]);
    expect(isAllowedByPolicy(p, "bash", { command: "ls" }, "/data/pi")).toBe(true);
    expect(isAllowedByPolicy(p, "bash", { command: "ls" }, "/data/pi/sub")).toBe(true);
    expect(isAllowedByPolicy(p, "bash", { command: "ls" }, "/tmp")).toBe(false);
  });

  it("ファイル系は path の dirname で判定する", () => {
    const p = policy(false, ["/w"]);
    expect(isAllowedByPolicy(p, "write_file", { path: "a/b.txt" }, "/w")).toBe(true);
    expect(isAllowedByPolicy(p, "edit_file", { path: "sub/x.ts" }, "/w/sub")).toBe(true);
    expect(isAllowedByPolicy(p, "edit_file", { path: "other/x.ts" }, "/x")).toBe(false);
    expect(isAllowedByPolicy(p, "apply_patch", { path: "a/x.ts" }, "/w")).toBe(true);
    expect(isAllowedByPolicy(p, "write_file", {}, "/x")).toBe(false);
  });

  it("delegate は workdir（無ければ cwd）を cwd 基準で解決する", () => {
    expect(isAllowedByPolicy(policy(false, ["/w/sub"]), "delegate", { workdir: "sub" }, "/w")).toBe(true);
    expect(isAllowedByPolicy(policy(false, ["/w"]), "delegate", {}, "/w")).toBe(true);
    expect(isAllowedByPolicy(policy(false, ["/other"]), "delegate", { workdir: "/other/x" }, "/w")).toBe(true);
    expect(isAllowedByPolicy(policy(false, ["/w"]), "delegate", { workdir: "/other" }, "/w")).toBe(false);
  });

  it("pi と同じパス正規化: @ 接頭辞・file:// は cwd 配下とみなさない", () => {
    const p = policy(false, ["/data/pi"]);
    expect(isAllowedByPolicy(p, "write", { path: "@/etc/x" }, "/data/pi")).toBe(false);
    expect(isAllowedByPolicy(p, "write", { path: "file:///etc/x" }, "/data/pi")).toBe(false);
    expect(isAllowedByPolicy(p, "write", { path: "@a.txt" }, "/data/pi")).toBe(true);
    expect(isAllowedByPolicy(p, "write", { path: "file:///data/pi/a.txt" }, "/data/pi")).toBe(true);
    expect(isAllowedByPolicy(p, "write", { path: "http://evil/x" }, "/data/pi")).toBe(false);
    expect(isAllowedByPolicy(p, "write", { path: "file://host/x" }, "/data/pi")).toBe(false);
  });

  it("Unicode 空白は半角スペース扱い（pi の normalizePath と同規則）", () => {
    const p = policy(false, ["/data/pi"]);
    expect(isAllowedByPolicy(p, "write", { path: "/data/pi/a\u00A0b.txt" }, "/data/pi")).toBe(true);
    expect(isAllowedByPolicy(p, "write", { path: "/data/pi/\u3000x" }, "/data/pi")).toBe(true);
  });

  it(".. は字句的に先に潰す（pi の resolvePath と同一。link を踏まない）", () => {
    const tmp = mkdtempSync(join(tmpdir(), "approval-"));
    try {
      const allowed = join(tmp, "allowed");
      const outside = join(tmp, "outside");
      mkdirSync(allowed);
      mkdirSync(outside);
      symlinkSync(outside, join(allowed, "link"));
      const p = policy(false, [allowed]);
      expect(isAllowedByPolicy(p, "write", { path: `${allowed}/link/../x` }, tmp)).toBe(true);
      expect(isAllowedByPolicy(p, "write", { path: `${allowed}/sub/../x` }, tmp)).toBe(true);
    } finally {
      rmSync(tmp, { recursive: true, force: true });
    }
  });

  it("深い symlink を .. で抜けて外部へ出るパスは通さない", () => {
    const tmp = mkdtempSync(join(tmpdir(), "approval-"));
    try {
      const allowed = join(tmp, "allowed");
      mkdirSync(join(allowed, "a", "b"), { recursive: true });
      symlinkSync(join(allowed, "a", "b"), join(allowed, "link"));
      const p = policy(false, [allowed]);
      // pi の実書き込み先は tmp/x.txt（許可外）
      expect(isAllowedByPolicy(p, "write", { path: `${allowed}/link/../../x.txt` }, tmp)).toBe(false);
      // pi の字句解決では allowed/x
      expect(isAllowedByPolicy(p, "write", { path: `${allowed}/link/../x` }, tmp)).toBe(true);
    } finally {
      rmSync(tmp, { recursive: true, force: true });
    }
  });

  it("セパレータ境界と .. を正規化して判定する", () => {
    expect(isAllowedByPolicy(policy(false, ["/w"]), "bash", {}, "/w2")).toBe(false);
    expect(isAllowedByPolicy(policy(false, ["/w"]), "write_file", { path: "../w/sub/x" }, "/")).toBe(true);
    expect(isAllowedByPolicy(policy(false, ["/w"]), "write_file", { path: "../w2/x" }, "/")).toBe(false);
  });
});

describe("loadPolicy", () => {
  function withAgentDir(fn: (dir: string) => void) {
    const prev = process.env.NOUS_PI_AGENT_DIR;
    const dir = mkdtempSync(join(tmpdir(), "approval-policy-"));
    process.env.NOUS_PI_AGENT_DIR = dir;
    try {
      fn(dir);
    } finally {
      if (prev === undefined) delete process.env.NOUS_PI_AGENT_DIR;
      else process.env.NOUS_PI_AGENT_DIR = prev;
      rmSync(dir, { recursive: true, force: true });
    }
  }

  it("ファイル不在は既定（毎回聞く）", () => {
    withAgentDir(() => {
      expect(loadPolicy()).toEqual({ allowAll: false, allowDirs: [] });
    });
  });

  it("壊れた JSON・型違いは既定", () => {
    withAgentDir((dir) => {
      writeFileSync(join(dir, "approval-policy.json"), "{oops");
      expect(loadPolicy()).toEqual({ allowAll: false, allowDirs: [] });
      writeFileSync(join(dir, "approval-policy.json"), JSON.stringify({ allowAll: "yes", allowDirs: "x" }));
      expect(loadPolicy()).toEqual({ allowAll: false, allowDirs: [] });
    });
  });

  it("書き換えると即座に反映される（キャッシュ無し）", () => {
    withAgentDir((dir) => {
      const file = join(dir, "approval-policy.json");
      writeFileSync(file, JSON.stringify({ allowAll: false, allowDirs: ["/a"] }));
      expect(loadPolicy()).toEqual({ allowAll: false, allowDirs: ["/a"] });
      writeFileSync(file, JSON.stringify({ allowAll: true, allowDirs: ["/b"] }));
      expect(loadPolicy()).toEqual({ allowAll: true, allowDirs: ["/b"] });
    });
  });

  it("非絶対の allowDirs は落とす", () => {
    withAgentDir((dir) => {
      writeFileSync(
        join(dir, "approval-policy.json"),
        JSON.stringify({ allowAll: false, allowDirs: ["/a", "relative", "~/home"] }),
      );
      expect(loadPolicy()).toEqual({ allowAll: false, allowDirs: ["/a"] });
    });
  });
});
