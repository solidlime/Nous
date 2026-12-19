// LangCore バンドルの再生成と allowlist 検査。
// 実行: node nous/api/http/static-next/vendor/langcore/build.mjs
// 上流の src/ は無改造。ここに無いファイルが import 閉包へ入ったら失敗する。
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import * as esbuild from "esbuild";

const HERE = dirname(fileURLToPath(import.meta.url));
const VENDOR = JSON.parse(readFileSync(join(HERE, "VENDOR.json"), "utf8"));
const entry = join(HERE, "entry.ts");
const outfile = join(HERE, "engine.js");

const sha256 = (buf) => createHash("sha256").update(buf).digest("hex");

// 1. ベンダリング済みソースが VENDOR.json の記録どおりか（無断改変の検出）。
for (const [rel, hash] of Object.entries(VENDOR.files)) {
  const actual = sha256(readFileSync(join(HERE, rel)));
  if (actual !== hash) {
    console.error(`vendor source changed: ${rel}`);
    process.exit(1);
  }
}

// 2. バンドル。入力ファイルが allowlist の外へ出たら失敗。
const result = await esbuild.build({
  entryPoints: [entry],
  bundle: true,
  format: "esm",
  target: "es2022",
  outfile,
  metafile: true,
  logLevel: "warning",
});
const allowed = new Set(["entry.ts", ...Object.keys(VENDOR.files)]);
for (const input of Object.keys(result.metafile.inputs)) {
  const rel = resolve(process.cwd(), input);
  if (!rel.startsWith(HERE + "/") || !allowed.has(rel.slice(HERE.length + 1))) {
    console.error(`import outside vendor allowlist: ${input}`);
    process.exit(1);
  }
}

const built = readFileSync(outfile);
if (VENDOR.bundle.sha256 !== sha256(built)) {
  console.log(`bundle rebuilt: ${VENDOR.bundle.sha256.slice(0, 12)} -> ${sha256(built).slice(0, 12)} (${built.length} bytes)`);
  VENDOR.bundle.sha256 = sha256(built);
  VENDOR.bundle.bytes = built.length;
  writeFileSync(join(HERE, "VENDOR.json"), JSON.stringify(VENDOR, null, 2) + "\n");
} else {
  console.log(`bundle unchanged (${built.length} bytes)`);
}
