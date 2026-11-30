// mock-verify.mjs — モック(prototype/webui-mock/index.html)の実ブラウザ完動確認
// 使い方: node tests/e2e/mock-verify.mjs [url]
// jsdom では出せない「実寸のドラッグ・リサイズ」と「localStorage を跨いだ再現」を実ブラウザで確かめる。
import { chromium } from "playwright";

const URL = process.argv[2] || "http://127.0.0.1:8795/index.html";
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? ` — ${detail}` : ""}`);
}

// 環境には browser-use ラッパーが CDP 付きで Chromium を立てている(AGENTS.md)。
// 新規起動はメモリ不足でコードが落ちるので、既存ブラウザに接続する。
const CDP = process.env.CDP_URL || "http://127.0.0.1:9333";
const browser = await chromium.connectOverCDP(CDP);
void chromium.launch;
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });

await page.goto(URL, { waitUntil: "load" });

// --- 1. 5タブが切り替わる
for (const [tab, sel] of [["agents", "#tab-agents"], ["dev", "#tab-dev"], ["housing", "#tab-housing"], ["wiki", "#tab-wiki"], ["settings", "#tab-settings"]]) {
  await page.click(`.tab-btn[data-tab="${tab}"]`);
  const active = await page.$eval(sel, (el) => el.classList.contains("active"));
  check(`tab ${tab} が active`, active);
}
await page.click('.tab-btn[data-tab="dev"]');

// --- 2. dock の列リサイザが実寸で効く
const chatW0 = await page.$eval('.dcol[data-col="center"]', (el) => el.getBoundingClientRect().width);
const rz = await page.$(".col-resizer");
const rzBox = await rz.boundingBox();
await page.mouse.move(rzBox.x + rzBox.width / 2, rzBox.y + rzBox.height / 2);
await page.mouse.down();
await page.mouse.move(rzBox.x - 120, rzBox.y + rzBox.height / 2, { steps: 8 });
await page.mouse.up();
const chatW1 = await page.$eval('.dcol[data-col="center"]', (el) => el.getBoundingClientRect().width);
check("dock リサイズで幅が変わる", Math.abs(chatW1 - chatW0) > 60, `${Math.round(chatW0)}px → ${Math.round(chatW1)}px`);

// --- 3. dock 折りたたみ → localStorage 保存 → 再読込で復元
const KBODY = '#dock-kanban .dbody';
await page.click('#dock-kanban [data-collapse]');
const collapsed = await page.$eval(KBODY, (el) => el.style.display === "none");
check("kanban パネルが折りたたまれる", collapsed);
const saved = await page.evaluate(() => localStorage.getItem("nous.dock"));
check("dock レイアウトが localStorage に保存される", !!saved, saved ? `${saved.length} bytes` : "null");
await page.reload({ waitUntil: "load" });
await page.click('.tab-btn[data-tab="dev"]');
const restored = await page.$eval(KBODY, (el) => el.style.display === "none");
const chatW2 = await page.$eval('.dcol[data-col="center"]', (el) => el.getBoundingClientRect().width);
check("再読込で折りたたみが復元される", restored);
check("再読込でチャット幅が復元される", Math.abs(chatW2 - chatW1) < 12, `${Math.round(chatW1)}px → ${Math.round(chatW2)}px`);

// --- 4. 拡張UI: 応答待ち → 回答 → ターン再開
const dlgState0 = await page.$eval("#dlg-live", (el) => el.className);
check("ダイアログが応答待ちで出す", dlgState0.includes("wait"));
await page.click('#dlg-opts .dlg-opt[data-answer="Blue"]');
const dlgState1 = await page.$eval("#dlg-live", (el) => el.className);
const dlgResult = await page.$eval("#dlg-live .dlg-result", (el) => el.textContent);
check("回答で「回答済み」に変わる", !dlgState1.includes("wait"), dlgState1);
check("応答形が value で返る", dlgResult.includes('"value":"Blue"'), dlgResult.trim());
const resumedMsg = await page.$$eval("#chat-msgs .body", (els) => els.map((e) => e.textContent).join(" | "));
check("ターン再開が会話に現れる", resumedMsg.includes("Blue で進めます"), "");

// --- 5. 不在にすると取消(cancelled: true)になる
await page.click("#absent-toggle"); // 回答済み→まず在席に戻す動線も兼ねる
const afterToggle = await page.$eval("#absent-toggle", (el) => el.getAttribute("aria-checked"));
check("不在トグルで状態が反転する", afterToggle === "false", `aria-checked=${afterToggle}`);
const off = await page.$eval("#dlg-live", (el) => el.className);
const offText = await page.$eval("#dlg-live .dlg-result", (el) => el.textContent).catch(() => "");
check("不在でダイアログが取消になる", off.includes("off"), off);
check("取消の理由が cancelled として示される", offText.includes("cancelled: true"), offText.slice(0, 60));
await page.click("#absent-toggle");

// --- 6. 住居: エリアの移動・リサイズ・改名（実寸）
await page.click('.tab-btn[data-tab="housing"]');
const areaSel = '#housing-map .area[data-area="lounge"]';
const before = await page.$eval(areaSel, (el) => el.getBoundingClientRect());
const body = await page.$eval(areaSel, (el) => el.parentElement.getBoundingClientRect());
void body;
// 移動: 枠の内側を掴んで動かす（トークンが乗っている所は避ける — トークンが上にあるのが正しい）
const grab = await page.$eval(areaSel, (el) => {
  const r = el.getBoundingClientRect();
  for (let fy = 0.15; fy <= 0.85; fy += 0.1) {
    for (let fx = 0.15; fx <= 0.85; fx += 0.1) {
      const x = r.x + r.width * fx, y = r.y + r.height * fy;
      const t = document.elementFromPoint(x, y);
      if (t === el || el.contains(t)) return { x, y };
    }
  }
  return null;
});
check("エリアを掴める点がある", !!grab);
await page.mouse.move(grab.x, grab.y);
await page.mouse.down();
await page.mouse.move(grab.x + 60, grab.y + 30, { steps: 10 });
await page.mouse.up();
const moved = await page.$eval(areaSel, (el) => el.getBoundingClientRect());
check("エリアがドラッグで動く", Math.abs(moved.x - before.x) > 20 || Math.abs(moved.y - before.y) > 10,
  `x ${Math.round(before.x)}→${Math.round(moved.x)} / y ${Math.round(before.y)}→${Math.round(moved.y)}`);
// リサイズ: grip を掴んで広げる
const grip = await page.$(`${areaSel} .grip`);
const gb = await grip.boundingBox();
await page.mouse.move(gb.x + gb.width / 2, gb.y + gb.height / 2);
await page.mouse.down();
await page.mouse.move(gb.x + gb.width / 2 + 50, gb.y + gb.height / 2 + 40, { steps: 10 });
await page.mouse.up();
const resized = await page.$eval(areaSel, (el) => el.getBoundingClientRect());
check("エリアが grip でリサイズされる", Math.abs(resized.width - moved.width) > 20 || Math.abs(resized.height - moved.height) > 15,
  `${Math.round(moved.width)}x${Math.round(moved.height)} → ${Math.round(resized.width)}x${Math.round(resized.height)}`);
// 全部のエリアが背景の内側に収まっている
const inside = await page.$$eval("#housing-map .area", (els, b) => els.every((el) => {
  const r = el.getBoundingClientRect();
  return r.x >= b.x - 2 && r.y >= b.y - 2 && r.right <= b.right + 2 && r.bottom <= b.bottom + 2;
}), body);
check("エリアが背景からはみ出さない", inside);

// --- 7. 設定の保存
await page.click('.tab-btn[data-tab="settings"]');
await page.click('.setnav button[data-set="appearance"]');
await page.selectOption("#in-density", "compact");
await page.click("#set-save");
const saveLabel = await page.textContent("#set-save");
check("設定保存で保存済みの表示になる", (saveLabel || "").includes("保存しました"), (saveLabel || "").trim());

// ===== 2周目: 残りの操作面 =====

// --- 9. プロジェクト切替 → 承認キューとバッジが追従する
await page.click('.tab-btn[data-tab="dev"]');
await page.selectOption("#proj-sel", "dotfiles");
const badge = await page.textContent(".proj-badge");
check("プロジェクト切替でバッジが追従する", (badge || "").includes("dotfiles"), (badge || "").trim());
const approvalScope = await page.$$eval("#dev-approval .card.approval", (els) =>
  els.filter((e) => e.style.display !== "none").map((e) => e.dataset.proj),
);
check("別プロジェクトでは自プロジェクトの承認だけが残る",
  !approvalScope.includes("nous") && approvalScope.includes("dotfiles"),
  approvalScope.join(",") || "なし");
await page.selectOption("#proj-sel", "nous");
const approvalBack = await page.$eval("#dev-approval", (el) => el.style.display !== "none");
check("戻すと承認が再表示される", approvalBack);

// --- 10. 承認 → キューから消える
await page.click("#approve-btn");
const approvalGone = await page.$eval("#dev-approval", (el) => el.style.display === "none");
check("承認するとキューから消える", approvalGone);

// --- 11. エージェントタブのモーダル(記憶/状態/日記/設定)が開閉
await page.click('.tab-btn[data-tab="agents"]');
for (const kind of ["mem", "state", "diary", "settings"]) {
  await page.click(`[data-modal="${kind}"][data-agent="herta"]`);
  const open = await page.$eval("#modal-back", (el) => el.classList.contains("open"));
  const title = await page.textContent("#modal-title");
  check(`モーダル ${kind} が開く`, open && (title || "").length > 0, (title || "").trim());
  await page.click("#modal-close");
  const closed = await page.$eval("#modal-back", (el) => !el.classList.contains("open"));
  check(`モーダル ${kind} が閉じる`, closed);
}

// --- 12. wiki の検索とページ切替
await page.click('.tab-btn[data-tab="wiki"]');
await page.fill("#wiki-search", "招集");
const visible = await page.$$eval(".wiki-item", (els) => els.filter((e) => e.style.display !== "none").length);
check("wiki 検索で絞られる", visible === 1, `${visible} 件表示`);
await page.fill("#wiki-search", "");
await page.click('.wiki-item[data-wiki="depth"]');
const wikiTitle = await page.textContent("#wiki-title");
check("wiki ページが切り替わる", (wikiTitle || "").includes("招集"), (wikiTitle || "").trim());

// --- 13. ターミナル
await page.click('.tab-btn[data-tab="dev"]');
await page.fill("#term-in", "npm test");
await page.press("#term-in", "Enter");
const term = await page.textContent("#term-out");
check("ターミナルが既定の応答を返す", (term || "").includes("2489 passed"));

// --- 14. チャット送信と UI イベントの受け皿(notify/setStatus/setWidget)
await page.fill("#chatbox", "テスト発話");
await page.press("#chatbox", "Enter");
const chatted = await page.$$eval("#chat-msgs .body", (els) => els.map((e) => e.textContent).join(" | "));
check("チャット送信が会話に追記される", chatted.includes("テスト発話"));
const hdr = await page.textContent("#hdr-status");
check("setStatus がヘッダに反映される", (hdr || "").includes("ターン実行中"), (hdr || "").trim());
const toastTxt = await page.textContent("#toast-host");
check("notify がトーストに出る", (toastTxt || "").includes("turn.completed"), (toastTxt || "").trim().slice(0, 40));
const widget = await page.$eval("#dock-widget", (el) => el.style.display !== "none");
const widgetTxt = await page.textContent("#widget-body");
check("setWidget がパネルを出す", widget && (widgetTxt || "").includes("トークン"));

// --- 15. 憑依バナーと解除
await page.click('.tab-btn[data-tab="agents"]');
await page.click('#tab-agents .possess-btn');
const banner = await page.$eval("#possess-banner", (el) => el.style.display !== "none");
check("憑依でバナーが出る", banner);
await page.click("#possess-end");
const bannerGone = await page.$eval("#possess-banner", (el) => el.style.display === "none");
check("憑依解除でバナーが消える", bannerGone);

// --- 16. 住居の雑談差し込み
await page.click('.tab-btn[data-tab="housing"]');
await page.fill("#loungebox", "差し込みテスト");
await page.press("#loungebox", "Enter");
const lounge = await page.textContent("#lounge-msgs");
check("雑談に差し込みが入る", (lounge || "").includes("差し込みテスト"));

// --- 17. 設定の拡張トグル
await page.click('.tab-btn[data-tab="settings"]');
await page.click('.setnav button[data-set="plugins"]');
const toggleSel = '#set-plugins .ext-toggle';
const toggleBefore = await page.getAttribute(toggleSel, "aria-pressed");
await page.click(toggleSel);
const toggleAfter = await page.getAttribute(toggleSel, "aria-pressed");
check("拡張トグルが反転する", toggleBefore !== toggleAfter, `${toggleBefore} → ${toggleAfter}`);

// --- 18. コンソール/ページエラーが無い（404 も許さない — 素材欠損は無言で常態化する）
check("コンソール/ページエラーが無い", errors.length === 0, errors.slice(0, 3).join(" / "));

await page.screenshot({ path: "/tmp/mock-verify.png", fullPage: false });
await browser.close();

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} PASS`);
process.exit(failed.length ? 1 : 0);
