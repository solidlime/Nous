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

  it("HUDはアバター枠内の下端、ステータスは上端に重ねる", () => {
    const base = declsOf(css);
    expect(base.get(".avatar-status")).toMatch(/position:\s*absolute/);
    expect(base.get(".avatar-status")).toMatch(/bottom:\s*8px/);
    expect(base.get(".avatar-stage-status")).toMatch(/top:\s*8px/);
  });

  it("会話の中央列が残りの高さを取り、右の棚は横1行で潰れない", () => {
    expect(at('.chat-dock .dcol[data-col="center"]')).toMatch(/flex:\s*1 1 0/);
    const right = at('.chat-dock .dcol[data-col="right"]');
    expect(right).toMatch(/flex-direction:\s*row/);
    expect(right).toMatch(/flex-wrap:\s*wrap/);
    expect(right).toMatch(/max-height:\s*none/);
    const panel = at('.chat-dock .dcol[data-col="right"] .dpanel');
    expect(panel).toMatch(/flex:\s*1 1 0/);
    expect(panel).toMatch(/min-width:\s*0/);
    const open = at('.chat-dock .dcol[data-col="right"] .dpanel:not(.collapsed)');
    expect(open).toMatch(/position:\s*fixed/);
    expect(open).not.toMatch(/flex:/);
    expect(open).not.toMatch(/100%/);
    expect(open).toMatch(/left:\s*8px/);
    expect(open).toMatch(/right:\s*8px/);
    expect(open).toMatch(/bottom:\s*8px/);
    expect(open).toMatch(/z-index:\s*50/);
    expect(open).toMatch(/max-height:\s*min\(60vh,\s*420px\)/);
  });

  it("ユーザー発話: モバイルは重複ヘッダと行リサイザを落とし、右棚とコンポーザを1行に収める（#353）", () => {
    expect(at("#dock-chat > .dhead")).toMatch(/display:\s*none/);
    expect(at("#dock-chat > .row-resizer")).toMatch(/display:\s*none/);
    expect(at("#dock-chat > .dbody")).toMatch(/padding:\s*8px/);
    expect(at(".chat-pane .chat-head")).toMatch(/margin-bottom:\s*6px/);
    expect(at(".chat-pane .chat-head .status")).toMatch(/display:\s*none/);

    expect(at(".composer-bar")).toMatch(/margin-top:\s*6px/);
    expect(at(".composer-bar .chat-input")).toMatch(/flex-wrap:\s*nowrap/);
    expect(at(".composer-bar .chat-input")).toMatch(/align-items:\s*flex-end/);
    expect(at(".composer-bar .composer-input")).toMatch(/order:\s*0/);
    expect(at(".composer-bar .composer-input")).toMatch(/flex:\s*1 1 auto/);
    expect(at(".composer-bar .composer-input")).toMatch(/height:\s*44px/);
    expect(at(".composer-bar .composer-input")).toMatch(/min-height:\s*44px/);
    expect(at(".composer-bar .chat-input > .btn")).toMatch(/order:\s*0/);

    const dhead = at('.chat-dock .dcol[data-col="right"] .dhead');
    expect(dhead).toMatch(/padding:\s*6px/);
    expect(dhead).toMatch(/gap:\s*2px/);
    const title = at('.chat-dock .dcol[data-col="right"] .dhead .t');
    expect(title).toMatch(/text-overflow:\s*ellipsis/);
    expect(title).toMatch(/white-space:\s*nowrap/);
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


/* #345: レイアウト破綻の回帰網（フッター重なり / 会話ドック / タブ列 / 住居 / タップ領域）。 */
describe("next.css のレイアウト修正（#345）", () => {
  const css = readFileSync(cssPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const all = declsOf(css);
  const at = (sel) => all.get(sel) || "";
  const mobile = mediaBlocks(css, "@media (max-width: 640px)").join("\n");
  const mdecls = declsOf(mobile);
  const mat = (sel) => mdecls.get(sel) || "";
  const d1080 = declsOf(mediaBlocks(css, "@media (max-width:1080px)").join("\n"));
  const at1080 = (sel) => d1080.get(sel) || "";
  const m1100 = mediaBlocks(css, "@media(max-width:1100px)").join("\n");

  it("main は縦スクロールし、フッターを押し出さない", () => {
    expect(at("#app.nous-shell > main")).toMatch(/overflow-y:\s*auto/);
    expect(at("#app.nous-shell > main")).toMatch(/overscroll-behavior:\s*contain/);
    expect(css).toMatch(/main\{[^}]*overflow-x:clip/);
    expect(at(".app-footer")).toMatch(/font-size:\s*12px/);
  });

  it("1100pxのドック縦積みは .chat-dock を巻き込まない", () => {
    expect(m1100).toMatch(/\.dock:not\(\.chat-dock\)\s*\{[^}]*flex-direction:\s*column/);
    expect(m1100).toMatch(/\.dock:not\(\.chat-dock\)\s+\.dcol\[data-col\]\s*\{[^}]*flex:\s*1 1 auto/);
    expect(m1100).not.toMatch(/(^|\})\s*\.dock\s*\{[^}]*flex-direction:\s*column/);
  });

  it("タブ列は常に1行横スクロールで、1080px以下は全幅の2段目にし、はみ出し時だけ右をフェードする", () => {
    const bar = at(".tab-bar");
    expect(bar).toMatch(/flex-wrap:\s*nowrap/);
    expect(bar).toMatch(/overflow-x:\s*auto/);
    expect(at1080(".topbar .tab-bar")).toMatch(/flex:\s*1 0 100%/);
    expect(at1080(".topbar .tab-btn")).toMatch(/min-height:\s*40px/);
    expect(css).toMatch(/\.topbar \.tab-bar\[data-overflow="true"\]:not\(\[data-at-end="true"\]\)\s*\{[^}]*mask-image:\s*linear-gradient/);
  });

  it("モバイルのタブ列もスクロールバーを隠さない", () => {
    expect(mobile).not.toMatch(/scrollbar-width:\s*none/);
    expect(mobile).not.toMatch(/\.tab-bar::-webkit-scrollbar\s*\{[^}]*display:\s*none/);
    expect(mat(".topbar .tab-btn")).toMatch(/min-height:\s*44px/);
  });

  it("901–1100pxの狭い中央列でもコンポーザの入力欄を潰さない", () => {
    const m = mediaBlocks(css, "@media (min-width: 901px) and (max-width: 1100px)").join("\n");
    expect(m).toMatch(/\.composer-bar \.composer-input\s*\{[^}]*flex:\s*1 1 100%/);
    expect(m).toMatch(/\.composer-bar \.chat-input\s*\{[^}]*flex-wrap:\s*wrap/);
  });

  it("900px以下は会話ドックを縦積みにし、901–1239pxはアバターを帯にする", () => {
    const m900 = mediaBlocks(css, "@media (max-width: 900px)").join("\n");
    expect(m900).toMatch(/\.chat-dock\s*\{[^}]*flex-direction:\s*column/);
    expect(m900).toMatch(/\.chat-dock \.col-resizer\s*\{[^}]*display:\s*none/);
    const mid = css.match(/@media \(max-width: 640px\), \(min-width: 901px\) and \(max-width: 1239px\)\s*\{([\s\S]*?)\n\}/);
    expect(mid?.[1] || "").toMatch(/\.chat-pane \.chat-body\s*\{[^}]*flex-direction:\s*column/);
    expect(mid?.[1] || "").toMatch(/\.chat-pane \.avatar-stage\s*\{[^}]*width:\s*100%/);
  });

  it("360px以下の住居は詳細パネルをクリップせず、会話を開くボタンを押せる", () => {
    const m360 = mediaBlocks(css, "@media (max-width: 360px)").join("\n");
    expect(m360).toMatch(/\.residence-bg\s*\{[^}]*overflow:\s*visible/);
    expect(m360).toMatch(/\.actors,\s*\.actors-unplaced\s*\{[^}]*padding:\s*8px 98px/);
    expect(m360).toMatch(/\.actors \.tok \.hpanel[^{]*\{[^}]*top:\s*calc\(100% \+ 6px\)/);
    expect(m360).toMatch(/\.actors \.tok \.hpanel[^{]*\{[^}]*bottom:\s*auto/);
    expect(m360).toMatch(
      /\.actors \.tok \.hpanel[^{]*\{[^}]*width:\s*min\(196px,\s*calc\(100vw - 24px\)\)/,
    );
    expect(m360).toMatch(/\.actors-unplaced \.tok \.hpanel[^{]*\{[^}]*top:\s*calc\(100% \+ 6px\)/);
    expect(m360).toMatch(/\.actors-unplaced \.tok \.hpanel[^{]*\{[^}]*width:\s*min\(196px,\s*calc\(100vw - 24px\)\)/);
    expect(css).toMatch(/\.htosts\{[^}]*top:\s*100%/);
    expect(css).toMatch(/\.tok:hover \.hpanel,\.tok\.pinned \.hpanel\{[^}]*pointer-events:\s*auto/);
  });

  it("住居の未割り当て行は通常フローで重ならない", () => {
    expect(at(".actors-unplaced")).toMatch(/display:\s*flex/);
    expect(at(".actors-unplaced")).toMatch(/flex-wrap:\s*wrap/);
    expect(at(".actors-unplaced .tok")).toMatch(/position:\s*relative/);
    expect(at(".hplate")).toMatch(/font-size:\s*12px/);
    expect(mat(".hplate")).toMatch(/font-size:\s*12px/);
  });

  it("12px未満の主要ラベルを12pxに揃える", () => {
    expect(at(".pinfo .prole")).toMatch(/font-size:\s*12px/);
    expect(at(".sysmsg, .msg.sys")).toMatch(/font-size:\s*12px/);
    expect(at(".sysmsg")).toMatch(/font-size:\s*12px/);
    expect(at(".absent-wrap .lbl")).toMatch(/font-size:\s*12px/);
    expect(mat(".absent-wrap .lbl")).toMatch(/font-size:\s*12px/);
    expect(at(".hud-lbl")).toMatch(/font-size:\s*12px/);
    expect(mat(".topstatus")).toMatch(/font-size:\s*12px/);
    expect(css).not.toMatch(/\.badge\s*\{[^{}]*font-size:\s*11px/);
  });

  it("タップ領域とチェックボックスを広げる", () => {
    expect(at(".absent-toggle")).toMatch(/width:\s*44px/);
    expect(at(".absent-toggle")).toMatch(/height:\s*44px/);
    expect(at(".absent-toggle::before")).toMatch(/height:\s*26px/);
    expect(at(".absent-toggle::after")).toMatch(/width:\s*20px/);
    expect(at(".absent-toggle::after")).toMatch(/height:\s*20px/);
    expect(css).toMatch(/\.absent-toggle\[aria-checked="true"\]::after\s*\{[^}]*translateX\(20px\)/);
    expect(css).toMatch(/\.dhead \.ops button\{[^}]*min-width:36px/);
    expect(css).toMatch(/\.dhead \.ops button\{[^}]*min-height:36px/);
    expect(mat(".dhead .ops button")).toMatch(/min-width:\s*44px/);
    expect(mat(".dhead .ops button")).toMatch(/min-height:\s*44px/);
    expect(css).not.toMatch(/\.chat-to/);
    expect(at('.ctl input[type="checkbox"], .tl-filter-check input[type="checkbox"]')).toMatch(/width:\s*20px/);
    expect(css).toMatch(/\.tl-filter-check\{[^}]*min-height:32px/);
    expect(mat(".tl-filter-check")).toMatch(/min-height:\s*44px/);
    expect(at("input.journal-toggle")).toMatch(/width:\s*20px/);
    expect(mat(".composer-tools .btn")).toMatch(/min-height:\s*44px/);
  });

  it("モバイルのコンポーザは44px基準、設定サブナビは2列", () => {
    const input = mat(".composer-bar .composer-input");
    expect(input).toMatch(/height:\s*44px/);
    expect(input).toMatch(/min-height:\s*44px/);
    expect(input).toMatch(/overflow:\s*auto/);
    expect(mat(".settings-layout .setnav")).toMatch(/display:\s*grid/);
    expect(mat(".settings-layout .setnav")).toMatch(/grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/);
    expect(mat(".settings-layout .setnav button")).toMatch(/min-height:\s*40px/);
  });

  it("ペルソナボタンの情報は1行に並べる", () => {
    const pinfo = at(".persona-btn .pinfo");
    expect(pinfo).toMatch(/flex-direction:\s*row/);
    expect(pinfo).toMatch(/align-items:\s*baseline/);
    expect(at(".pinfo .pname")).toMatch(/text-overflow:\s*ellipsis/);
    expect(at(".pinfo .prole")).toMatch(/text-overflow:\s*ellipsis/);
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
