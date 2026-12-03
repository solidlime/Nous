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

// キャッシュを無効にする。サーバーは last-modified/etag だけで cache-control を
// 出さないので、ブラウザは勝手に再利用する。すると編集したのに前の JS を測る
// ことになり、「直したのに PASS のまま」「壊したのに PASS のまま」が起きる
// （実際に両方起きた）。
//
// `Network.enable` を先に送らないと `setCacheDisabled` は**黙って効かない**。
// これだけで 3 回続けて嘘の PASS を出した。
const cdp = await page.context().newCDPSession(page);
await cdp.send("Network.enable");
await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });

// 前回実行の配置（localStorage）を持ち越すと列幅・折りたたみの期待値がぶれる。
// 画面の状態は「初期値から測る」ので、まず消してから読み込む。
//
// **localStorage.clear() を使ってはいけない**。`?token=` は初回の apiToken() が
// history.replaceState で URL から外して localStorage にだけ残す。全部消すと
// reload 後に鍵がどこにも無くなり、全 API が 401 になって以降の検査が落ちる
// （実際にそうなっていて、この検証は一度も通っていなかった）。
// 消すのは画面の状態キー（`nous.` 接頭辞）だけ。
await page.goto(URL, { waitUntil: "domcontentloaded" });
await page.evaluate(() => {
  for (const k of Object.keys(localStorage)) {
    if (k.startsWith("nous.")) localStorage.removeItem(k);
  }
});
await page.reload({ waitUntil: "domcontentloaded" });
await page.waitForTimeout(600);

// グラフの描画検査は「ノードが存在する」ことが前提。空の環境で走らせると
// 正しい空状態を FAIL と誤判定する（実際にそうなった）。
// 足りないときだけ、自分で種を蒔く。既存の記憶は壊さない。
await page.evaluate(async (base) => {
  const key = localStorage.getItem("nousApiKey");
  const h = { "Content-Type": "application/json" };
  if (key) h.Authorization = `Bearer ${key}`;
  const g = await fetch(`${base}/api/graph/herta?limit=200`, { headers: h });
  if (!g.ok) return;
  const cur = await g.json();
  if ((cur.nodes || []).length >= 3) return;
  for (let i = 0; i < 8; i++) {
    await fetch(`${base}/api/memories/herta`, {
      method: "POST",
      headers: h,
      body: JSON.stringify({
        content: `描画検査のための記憶 ${i}。模擬宇宙と星神の観測。`,
        tags: i % 2 ? ["模擬宇宙"] : ["星神"],
        importance: 0.5 + i * 0.02,
      }),
    });
  }
}, new globalThis.URL(URL).origin);

// --- 1. 器: topbar + タブ
check("topbar が出る", (await page.$(".topbar")) !== null);
const tabs = await page.$$eval(".tab-btn", (ns) =>
  ns.map((n) => n.dataset.tab),
);
// 固定リストを等号で比べてはいけない。タブを足すたびに嘘になる
// （6 個で書かれていて、9 個になった時点から永久に落ちていた）。
// 必須の集合が含まれているかを見る。
const REQUIRED_TABS = [
  "agents",
  "dev",
  "housing",
  "memory",
  "equipment",
  "media",
  "timeline",
  "wiki",
  "config",
];
const missingTabs = REQUIRED_TABS.filter((t) => !tabs.includes(t));
check(
  "必須タブが並ぶ",
  missingTabs.length === 0,
  missingTabs.length ? `欠け: ${missingTabs.join(",")}` : `${tabs.length}個`,
);

// --- 2. dpanel（3列ドック）
await page.click('.tab-btn[data-tab="dev"]');
await page.waitForTimeout(400);
const cols = await page.$$eval(".dcol", (ns) => ns.map((n) => n.dataset.col));
check("ドックが3列", cols.join(",") === "left,center,right", cols.join(","));
const panelIds = await page.$$eval(".dpanel", (ns) => ns.map((n) => n.id));
check(
  "dpanel が7枚（左3 + 中1 + 右3）",
  panelIds.length === 7,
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
for (const tab of ["agents", "housing", "memory", "equipment", "media", "timeline", "wiki", "config"]) {
  await page.click(`.tab-btn[data-tab="${tab}"]`);
  await page.waitForTimeout(300);
  const bad = await page.$$eval(`[data-panel="${tab}"] .err`, (ns) =>
    ns.map((n) => n.textContent),
  );
  check(`tab ${tab} が落ちない`, bad.length === 0, bad.join(" | "));
}

// --- 11. 「呼んでいる」ではなく「描かれている」
//
// ここが今回の本題。parity 計器は `/api/graph` の**呼び出し**を見ていて、
// 実際には何も描かれていなくても通していた（関係グラフが 1,600行分まるごと
// 欠けていたのに 4/4 PASS と判定した）。呼び出しの有無は静的に読めるが、
// 描画は読めない。だから実ブラウザでピクセルを見る。
await page.click('.tab-btn[data-tab="memory"]');
await page.waitForTimeout(300);
await page.click('.setnav [data-view="graph"]');
await page.waitForTimeout(1200);

const painted = await page.evaluate(() => {
  const c = document.querySelector("canvas.graph-canvas");
  if (!c) return { ok: false, why: "canvas が無い" };
  const ctx = c.getContext("2d");
  if (!ctx) return { ok: false, why: "2d コンテキストが取れない" };
  const d = ctx.getImageData(0, 0, c.width, c.height).data;
  // 完全に透明でないピクセルを数える。背景を塗る実装なら全ピクセルが
  // 非透明になるので、その場合も「描いた」と判定される。
  let n = 0;
  for (let i = 3; i < d.length; i += 4) if (d[i] !== 0) n++;
  return { ok: n > 1000, why: `${c.width}x${c.height} のうち ${n} px` };
});
check("関係グラフが実際に描かれている", painted.ok, painted.why);
/** ホーム画面が「何も無い」と言っていないか。
 *
 * 0 人環境で作成フォームを出し忘れていたバグ（commit a996234b）と同じ形を
 * 見張る。空状態の文言自体は正しいので、そのときだけ許す。
 */
await page.click('.tab-btn[data-tab="agents"]');
await page.waitForTimeout(300);
const agentsPane = await page.evaluate(() => {
  const p = document.querySelector('[data-panel="agents"]');
  return {
    len: p ? p.textContent.trim().length : -1,
    hasForm: !!p?.querySelector("form, input, button"),
  };
});
check(
  "agents タブが空でない",
  agentsPane.len > 0 && agentsPane.hasForm,
  `文字数 ${agentsPane.len} / 操作要素 ${agentsPane.hasForm ? "あり" : "無し"}`,
);

check("ページ例外なし", errors.length === 0, errors.slice(0, 3).join(" | "));

await page.close();
// browser.close() は呼ばない。connectOverCDP で相乗りしている共有ブラウザを
// 丸ごと落とし、次の実行が「ブラウザが無い」で落ちる。閉じるのは自分のページまで。

const fail = results.filter((r) => !r.ok);
console.log(`\n${results.length - fail.length}/${results.length} PASS`);
process.exit(fail.length ? 1 : 0);
