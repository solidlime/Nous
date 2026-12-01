// next-verify.mjs — 新画面(/next)の実ブラウザ確認（改訂22 の7点が効くか）
// 使い方: node tests/e2e/next-verify.mjs [url]
// 既存の browser-use Chromium に CDP で相乗りする（新規起動はメモリ不足で落ちる）。
import { chromium } from "playwright";

const URL = process.argv[2] || "http://127.0.0.1:8796/next/herta";
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? ` — ${detail}` : ""}`);
};

const browser = await chromium.connectOverCDP(
  process.env.CDP_URL || "http://127.0.0.1:9333",
);
const ctx = browser.contexts()[0] || (await browser.newContext());
const page = await ctx.newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));

// 前回実行の配置（localStorage）を持ち越すと列幅・折りたたみの期待値がぶれる。
// 画面の状態は「初期値から測る」ので、まず消してから読み込む。
await page.goto(URL, { waitUntil: "domcontentloaded" });
await page.evaluate(() => localStorage.clear());
await page.reload({ waitUntil: "domcontentloaded" });
await page.waitForTimeout(600);

// --- 1. 器: topbar + 5タブ
check("topbar が出る", (await page.$(".topbar")) !== null);
const tabs = await page.$$eval(".tab-btn", (ns) =>
  ns.map((n) => n.dataset.tab),
);
check(
  "6タブが並ぶ",
  tabs.join(",") === "agents,dev,housing,timeline,wiki,config",
  tabs.join(","),
);

// --- 2. dpanel（3列ドック）
await page.click('.tab-btn[data-tab="dev"]');
await page.waitForTimeout(400);
const cols = await page.$$eval(".dcol", (ns) => ns.map((n) => n.dataset.col));
check("ドックが3列", cols.join(",") === "left,center,right", cols.join(","));
const panelIds = await page.$$eval(".dpanel", (ns) => ns.map((n) => n.id));
check(
  "dpanel が6枚（左3 + 中1 + 右2）",
  panelIds.length === 6,
  panelIds.join(","),
);

// --- 3. 列リサイザ（実寸ドラッグ）
const w0 = await page.$eval(
  '.dcol[data-col="center"]',
  (n) => n.getBoundingClientRect().width,
);
const rz = await page.$(".col-resizer");
const box = await rz.boundingBox();
await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
await page.mouse.down();
// 左列は既に最小幅(180px)。中央を縮めるには右へ引く。
await page.mouse.move(box.x + 120, box.y + box.height / 2, { steps: 8 });
await page.mouse.up();
const w1 = await page.$eval(
  '.dcol[data-col="center"]',
  (n) => n.getBoundingClientRect().width,
);
check(
  "列リサイザで幅が変わる",
  Math.abs(w1 - w0) > 60,
  `${Math.round(w0)}px → ${Math.round(w1)}px`,
);

// --- 4. 行リサイザ
const chatH0 = await page.$eval(
  "#dock-chat",
  (n) => n.getBoundingClientRect().height,
);
const rrz = await page.$("#dock-chat .row-resizer");
if (rrz) {
  const rb = await rrz.boundingBox();
  await page.mouse.move(rb.x + rb.width / 2, rb.y + rb.height / 2);
  await page.mouse.down();
  await page.mouse.move(rb.x + rb.width / 2, rb.y + 80, { steps: 6 });
  await page.mouse.up();
}
const chatH1 = await page.$eval(
  "#dock-chat",
  (n) => n.getBoundingClientRect().height,
);
check(
  "行リサイザで高さが変わる",
  Math.abs(chatH1 - chatH0) > 30,
  `${Math.round(chatH0)}px → ${Math.round(chatH1)}px`,
);

// --- 5. 折りたたみ + localStorage 復元
await page.click("#dock-kanban [data-collapse]");
const hidden = await page.$eval(
  "#dock-kanban .dbody",
  (n) => n.style.display === "none",
);
check("dpanel が折りたためる", hidden);
const saved = await page.evaluate(() => localStorage.getItem("nous.dock"));
check(
  "dock 配置が localStorage に残る",
  !!saved,
  saved ? `${saved.length} bytes` : "null",
);
await page.reload({ waitUntil: "domcontentloaded" });
await page.waitForTimeout(500);
await page.click('.tab-btn[data-tab="dev"]');
await page.waitForTimeout(400);
const restored = await page.$eval(
  "#dock-kanban .dbody",
  (n) => n.style.display === "none",
);
check("再読込で折りたたみが戻る", restored);

// --- 6. agent-mini
const minis = await page.$$eval(".agent-mini", (ns) =>
  ns.map((n) => n.textContent.trim()),
);
check("agent-mini が並ぶ", minis.length > 0, minis.join(" / "));

// --- 6b. 承認キューの棚（S6-4）。API が無い環境でも「読めない」と出すだけで落ちない。
check("承認キューのパネルがある", (await page.$("#dock-approvals")) !== null);
const devForm = await page.$$eval(
  "#dock-approvals textarea, #dock-approvals input",
  (ns) => ns.map((n) => n.getAttribute("placeholder") || n.type),
);
check(
  "依頼フォーム（project / 依頼内容）がある",
  devForm.includes("project") &&
    devForm.includes("依頼内容（開発ワーカーに渡す）"),
  devForm.join("|"),
);
const approvalNote = await page.$eval("#dock-approvals .muted", (n) =>
  n.textContent.trim(),
);
check(
  "API 不在なら理由を出す（黙らない）",
  approvalNote.includes("読めない") || approvalNote.includes("承認待ちは無い"),
  approvalNote,
);

// --- 7. steer ボタン（空なら理由を出す / 実送信は 409 でも理由が出る）
await page.fill(".composer-input", "");
await page.click(".steer-btn");
await page.waitForTimeout(200);
const sysmsg = await page.$$eval(".msg.sys", (ns) =>
  ns.map((n) => n.textContent),
);
check(
  "steer が空入力で理由を出す",
  sysmsg.some((t) => t.includes("steer")),
  sysmsg.join(" | "),
);

// --- 8. 在席トグル
const lbl0 = await page.$eval("#absent-label", (n) => n.textContent);
await page.click("#absent-toggle");
await page.waitForTimeout(150);
const lbl1 = await page.$eval("#absent-label", (n) => n.textContent);
check("在席トグルが切り替わる", lbl0 !== lbl1, `${lbl0} → ${lbl1}`);
await page.reload({ waitUntil: "domcontentloaded" });
await page.waitForTimeout(400);
const lbl2 = await page.$eval("#absent-label", (n) => n.textContent);
check("不在が再読込でも残る", lbl2 === lbl1, `${lbl1} → ${lbl2}`);
await page.click("#absent-toggle"); // 戻す

// --- 9. 憑依ボタン（未実装を黙って飲まない）
await page.click('.tab-btn[data-tab="dev"]');
await page.waitForTimeout(400);
// aria-disabled は Playwright の actionability 判定に引っかかるが、実ブラウザでは押せる。
// 「押せない」ではなく「押したら理由が出る」が要件なので force で踏む。
await page.click(".possess-btn", { force: true });
await page.waitForTimeout(150);
const sys2 = await page.$$eval(".msg.sys", (ns) =>
  ns.map((n) => n.textContent),
);
check(
  "憑依ボタンが未実装を明示する",
  sys2.some((t) => t.includes("憑依")),
  sys2.join(" | "),
);

// --- 10. 他タブが生きている
for (const tab of ["agents", "housing", "timeline", "wiki", "config"]) {
  await page.click(`.tab-btn[data-tab="${tab}"]`);
  await page.waitForTimeout(300);
  const bad = await page.$$eval(`[data-panel="${tab}"] .err`, (ns) =>
    ns.map((n) => n.textContent),
  );
  check(`tab ${tab} が落ちない`, bad.length === 0, bad.join(" | "));
}

check("ページ例外なし", errors.length === 0, errors.slice(0, 3).join(" | "));

await page.close();
await browser.close();

const fail = results.filter((r) => !r.ok);
console.log(`\n${results.length - fail.length}/${results.length} PASS`);
process.exit(fail.length ? 1 : 0);
