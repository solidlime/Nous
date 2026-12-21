// @vitest-environment node — node:fs で next.css を読むので jsdom では collect 段階で落ちる
/* モックの CSS が static-next に移ったかを見る回帰網。
 * 画面の見た目はモックが正本（改訂22）。クラス名が消えると操作要件も消える。
 * モックの静的 HTML は持ってこない（データ層を本物に差し替えるため）ので、
 * ここでは「CSS の骨格クラス」だけを固定する。
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const nextCss = readFileSync(resolve(here, "../next.css"), "utf8");

// モックの未移植7点。CSS にこの定義が無ければ「移植していない」。
// prettier が `{` の前に空白を入れるので、宣言そのものを正規表現で見る。
const REQUIRED = [
  "topbar",
  "dcol",
  "dpanel",
  "col-resizer",
  "row-resizer",
  "steer-btn",
  "absent-toggle",
  "agent-mini",
];

test.each(REQUIRED)("モックの操作要件 %s が CSS に有る", (cls) => {
  expect(nextCss).toMatch(new RegExp(`\\.${cls}\\s*\\{`));
});

test("憑依の面影を残さない（#364）", () => {
  expect(nextCss).not.toMatch(/\.possess-/);
});

test("CSS は外部フォント/CDN に依存しない（オフラインでも崩れない）", () => {
  expect(nextCss).not.toMatch(/@import\s+url\(/);
  expect(nextCss).not.toMatch(/fonts\.googleapis|cdn\.jsdelivr|unpkg\.com/);
});
