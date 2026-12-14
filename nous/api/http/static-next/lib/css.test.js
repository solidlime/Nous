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

  /* #295: 畳んだ棚が120pxの空箱になる。.dpanel の定義は2コピーあるので両方に置く。 */
  it("畳んだパネルには高さの床も行リサイザも無い", () => {
    const css = readFileSync(cssPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    expect([...css.matchAll(/\.dpanel\{/g)]).toHaveLength(2);
    expect([...css.matchAll(/\.dpanel\.collapsed\{min-height:0\}/g)]).toHaveLength(2);
    expect([...css.matchAll(/\.dpanel\.collapsed \.row-resizer\{display:none\}/g)]).toHaveLength(2);
  });

  it(":root の器は1ブロックだけ", () => {
    const css = readFileSync(cssPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    expect([...css.matchAll(/:root\s*\{/g)]).toHaveLength(1);
  });
});

/* モバイル（#293）。幅390pxで全タブが使えることを守る回帰網。
 * 見た目は playwright で測るが、節ごと消える事故はここで止める。 */
function mediaBlocks(css, header) {
  const out = [];
  let i = css.indexOf(header);
  while (i >= 0) {
    const start = css.indexOf("{", i);
    if (start < 0) break;
    let depth = 0;
    let end = -1;
    for (let j = start; j < css.length; j++) {
      if (css[j] === "{") depth++;
      else if (css[j] === "}" && --depth === 0) { end = j; break; }
    }
    if (end < 0) break;
    out.push(css.slice(start + 1, end));
    i = css.indexOf(header, end);
  }
  return out;
}

function declsOf(body) {
  const out = new Map();
  for (const m of body.matchAll(/([^{}]+)\{([^{}]*)\}/g)) out.set(m[1].trim(), m[2]);
  return out;
}

describe("next.css のモバイル節（#293）", () => {
  const css = readFileSync(cssPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const mobile = mediaBlocks(css, "@media (max-width: 640px)").join("\n");
  const decls = declsOf(mobile);
  const at = (sel) => decls.get(sel) || "";

  it("640px 以下の節がある", () => {
    expect(mobile).not.toBe("");
  });

  it("タブ列は折り返さず横スクロール（折り返すと topbar が画面を食う）", () => {
    const bar = at(".topbar .tab-bar") || at(".tab-bar");
    expect(bar).toMatch(/flex-wrap:\s*nowrap/);
    expect(bar).toMatch(/overflow-x:\s*auto/);
    expect(bar).toMatch(/flex:\s*1 0 100%/);
  });

  it("タブと主要ボタンは 44px 級のタップ高さ", () => {
    expect(at(".tab-btn")).toMatch(/min-height:\s*(4[4-9]|[5-9]\d)px/);
    expect(at(".btn")).toMatch(/min-height:\s*(3[6-9]|4\d)px/);
  });

  it("シェルの高さは動的ビューポート（キーボードで潰れない）", () => {
    expect(mobile).toMatch(/height:\s*var\(--vvh,\s*100dvh\)/);
  });

  it("会話の中央列が残りの高さを取り、右の棚は縮む", () => {
    expect(at('.chat-dock .dcol[data-col="center"]')).toMatch(/flex:\s*1 1 0/);
    expect(at('.chat-dock .dcol[data-col="right"]')).toMatch(/flex:\s*0 1 auto/);
    expect(at('.chat-dock .dcol[data-col="right"]')).toMatch(/max-height:/);
  });
});

/* #301: 素の select が UA 既定の灰色の箱で浮く（実測 rgb(107,107,107)）。
 * 裸要素に暗い地を敷いて一括で揃える。クラス付き（.txt / .ctl select / .frow）は
 * 詳細度で勝つので、そちらの見た目とサイズは変えない。 */
/* #304: 細部。(a) 記憶カードのメタ行は語中で折らない (b) 「最新へ」は最終行に被せない
 * (c) textarea の resize 取っ手は既定で出さない。 */
describe("next.css の細部（#304）", () => {
  const css = readFileSync(cssPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const decls = declsOf(css);
  const at = (sel) => decls.get(sel) || "";

  it("記憶カードのメタ行は要素単位で折り返す（語中で割らない）", () => {
    expect(at(".card-meta")).toMatch(/flex-wrap:\s*wrap/);
    const item = at(".card-meta>.meta-item");
    expect(item).toMatch(/white-space:\s*nowrap/);
    expect(item).toMatch(/text-overflow:\s*ellipsis/);
  });

  it("「最新へ」は流れの中（align-self）に置き、絶対配置にしない", () => {
    expect(at(".jump-latest")).toMatch(/align-self:\s*flex-end/);
    expect(css).not.toMatch(/\.jump-latest[^{}]*\{[^{}]*position:\s*absolute/);
    expect(css).not.toMatch(/\.jump-latest[^{}]*\{[^{}]*bottom:/);
  });

  it("textarea の取っ手は既定で出さない（自動拡張のものはそのまま）", () => {
    expect(at(".card textarea")).toMatch(/resize:\s*none/);
    expect(at(".composer-input")).toMatch(/resize:\s*none/);
    // モバイル節にも同名の規則があるので、宣言の最後勝ち（declsOf）ではなく本文で見る。
    expect(css).toMatch(/\.composer-bar \.composer-input \{[^}]*resize:\s*none/);
  });
});

describe("next.css の select（#301）", () => {
  const css = readFileSync(cssPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const bare = declsOf(css).get("select") || "";

  it("裸の select に地・文字色・枠の一括指定がある", () => {
    expect(bare).toMatch(/background:/);
    expect(bare).toMatch(/color:\s*var\(--text-primary\)/);
    expect(bare).toMatch(/border:\s*1px solid var\(--glass-border\)/);
  });

  it("appearance を消すなら矢印を自前で描く", () => {
    if (/appearance:\s*none/.test(bare)) expect(bare).toMatch(/background-image:/);
  });

  it("ネイティブ描画はダークに寄せる（color-scheme: dark がルートにある）", () => {
    expect(css).toMatch(/(:root|html)\s*\{[^}]*color-scheme:\s*dark/);
  });
});


/* #305: 未選択タブの文字が暗い。旧モックの `nav [role="tab"]`（--muted #8b93a7）が
 * 詳細度で .tab-btn に勝っていた。1段強いセレクタで未選択だけ持ち上げる。 */
describe("next.css のタブ（#305）", () => {
  const css = readFileSync(cssPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const at = (sel) => declsOf(css).get(sel) || "";

  it("未選択タブは --text-secondary（旧モックの --muted に勝つ）", () => {
    expect(at(".tab-bar .tab-btn")).toMatch(/color:\s*var\(--text-secondary\)/);
  });

  it("選択中・ホバーは --text-primary のまま（差を残す）", () => {
    expect(css).toMatch(/\.tab-bar \.tab-btn\.active[^{]*\{[^}]*color:\s*var\(--text-primary\)/);
    expect(css).toMatch(/\.tab-bar \.tab-btn:hover[^{]*\{[^}]*color:\s*var\(--text-primary\)/);
  });
});
