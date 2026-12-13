/**
 * @vitest-environment node
 */
/* next.css の器の回帰網。:root に無い var(--x) は画面が崩れる
 * (改訂22の器が未定義のまま落ちていた)。node:fs で実ファイルを直接読む。
 * フォールバック付き (var(--x, ...)) は対象外。コメント内の言及も器じゃないので除く。 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const here = dirname(fileURLToPath(import.meta.url));
const cssPath = resolve(here, "../next.css");

// フォールバック無しだけ抜く。var(--x, fallback) は除外 (カンマ付きは対象外)。
function usedVars(css) {
  const body = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const out = new Set();
  for (const m of body.matchAll(/var\(--([A-Za-z0-9_-]+)\)/g)) out.add(m[1]);
  return out;
}

// :root {...} の定義だけ集める (他セレクタの --x は器じゃない)。
function rootTokens(css) {
  const out = new Set();
  for (const block of css.matchAll(/:root\s*\{([^}]*)\}/g)) {
    for (const m of block[1].matchAll(/--([A-Za-z0-9_-]+)\s*:/g)) out.add(m[1]);
  }
  return out;
}

describe("next.css の器", () => {
  it("フォールバック無しの var(--x) は :root に定義がある", () => {
    const css = readFileSync(cssPath, "utf8");
    const tokens = rootTokens(css);
    const missing = [...usedVars(css)].filter((n) => !tokens.has(n));
    expect(missing).toEqual([]);
  });

  it(":root の器は1ブロックだけ", () => {
    const css = readFileSync(cssPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    expect([...css.matchAll(/:root\s*\{/g)]).toHaveLength(1);
  });
});
