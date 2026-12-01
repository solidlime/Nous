// chat-display-verify.mjs — #210 (S7-4) A 群の実ブラウザ確認。
// 使い方: node tests/e2e/chat-display-verify.mjs [url] [outdir]
// 既存の browser-use Chromium に CDP で相乗りする（新規起動はメモリ不足で落ちる）。
//
// 履歴と SSE は route で差し替える。LLM を叩かないので何度でも回せる。
// 差し替えるのは「サーバーが返す形」だけであり、描画は実物の JS が行う。
import { chromium } from "playwright";

const URL = process.argv[2] || "http://127.0.0.1:8796/next/herta";
const OUT = process.argv[3] || "/tmp/chat-display";
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? ` — ${detail}` : ""}`);
};

const THINK = "まず履歴を数える。1件ずつ数えると遅いので、DB に任せる。";
const MD = [
  "## 数え終わった",
  "",
  "- 全 **1000** 件、欠けなし",
  "- 差分は `+12 −0`",
  "",
  "| 列 | 値 |",
  "| --- | --- |",
  "| 件数 | 1000 |",
  "| 所要 | 41ms |",
  "",
  "```python",
  "print(len(rows))",
  "```",
].join("\n");

const HISTORY = [
  { role: "user", content: "履歴を数えて", time: "05:01", ts: "2026-12-02T05:01:00" },
  {
    role: "assistant",
    content: MD,
    time: "05:02",
    ts: "2026-12-02T05:02:00",
    usage: { prompt_tokens: 3140, completion_tokens: 212, total_tokens: 3352 },
    segments: [
      { type: "thinking", content: THINK },
      { type: "tool_call", name: "bash", input: { cmd: "sqlite3 x 'select count(*) from m'" }, id: "t1" },
      { type: "tool_result", name: "bash", result: { output: "1000" }, id: "t1" },
      { type: "text", content: MD },
    ],
    tool_calls: [{ id: "t1" }],
  },
];
const MANY = Array.from({ length: 1000 }, (_, i) =>
  i % 2
    ? {
        role: "assistant",
        content: `**${i}** 件目。\`ok\` と出た。`,
        time: "05:00",
        ts: "2026-12-02T05:00:00",
      }
    : { role: "user", content: `${i} 件目まで数えた？`, time: "05:00", ts: "2026-12-02T05:00:00" },
);

const browser = await chromium.connectOverCDP(process.env.CDP_URL || "http://127.0.0.1:9333");
// 共有プロファイルを使うと、前回のドラッグで保存された dock の寸法（inline flex）が
// 残っていてレイアウトの判定を誤る。検証は毎回まっさらな文脈で行う。
const ctx = await browser.newContext({ viewport: { width: 1680, height: 1000 } });
const page = await ctx.newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));

const historyPayload = (msgs) => ({ session_id: "main", messages: msgs, total: msgs.length, ok: true });

// --- 1. 履歴の描画（名前・チップ・Markdown・thinking・ツール・usage）
await page.route("**/api/chat/*/sessions/*", (r) =>
  r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(historyPayload(HISTORY)) }),
);
await page.route("**/api/personas", (r) =>
  r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ personas: ["herta"] }) }),
);
await page.goto(URL, { waitUntil: "domcontentloaded" });
await page.waitForTimeout(600);
await page.click('.tab-btn[data-tab="dev"]');
await page.waitForTimeout(800);

const names = await page.$$eval(".msg-chip .chip-name", (ns) => ns.map((n) => n.textContent));
check("発言者名が出る（あなた / ヘルタ）", names.join(",") === "あなた,ヘルタ", names.join(","));

const chip = await page.$eval(".msg.agent img.chip-face", (n) => ({
  src: n.getAttribute("src"),
  w: n.naturalWidth,
}));
check(
  "キャラチップの画像が実際に読める",
  chip.src === "/static-next/assets/char-herta.webp" && chip.w > 0,
  `${chip.src} (${chip.w}px)`,
);
check("人間側は中立アイコン（画像を取りに行かない）", (await page.$$(".msg.user img.chip-face")).length === 0);

const md = await page.$eval(".msg.agent .seg-text", (n) => ({
  h2: n.querySelectorAll("h2").length,
  li: n.querySelectorAll("li").length,
  strong: n.querySelectorAll("strong").length,
  code: n.querySelectorAll("code").length,
  table: n.querySelectorAll("table th, table td").length,
  pre: n.querySelectorAll("pre").length,
}));
check(
  "Markdown が構造化される（見出し/リスト/強調/コード/表）",
  md.h2 >= 1 && md.li >= 2 && md.strong >= 1 && md.code >= 1 && md.table >= 4 && md.pre >= 1,
  JSON.stringify(md),
);

const think = await page.$eval(".seg-think", (n) => ({
  tag: n.tagName,
  open: n.hasAttribute("open"),
  label: n.querySelector("summary").textContent,
}));
check("thinking は折り畳み（既定 closed）", think.tag === "DETAILS" && !think.open, think.label);
await page.click(".seg-think summary");
check("thinking は開ける", await page.$eval(".seg-think", (n) => n.hasAttribute("open")));

const tool = await page.$eval(".seg-tool", (n) => ({
  name: n.querySelector(".tool-name").textContent,
  args: n.querySelector(".tool-args").textContent,
  state: n.querySelector(".tool-state").textContent,
  took: n.querySelector(".tool-took").textContent,
  out: n.querySelector(".tool-out").textContent,
  ok: n.classList.contains("ok"),
}));
check(
  "ツール呼び出しに名前・引数・成否・所要時間が出る",
  tool.name === "bash" && tool.args.includes("sqlite3") && tool.state === "✓" && /\d/.test(tool.took) && tool.ok,
  `${tool.name} ${tool.args} ${tool.state} ${tool.took}`,
);

const usage = await page.$eval(".msg.agent .chip-usage", (n) => n.textContent);
check("usage が出る", usage === "↑3.1k ↓212 · 3.4k tok", usage);

const state = await page.$eval(".msg.agent", (n) => n.getAttribute("data-state"));
check("ターン状態が属性で出る", state === "done", state);

await page.screenshot({ path: `${OUT}-1-history.png`, fullPage: false });

// --- 2. 1000件。描画・スクロール・追従の実測
// （追従は「溢れている」ことが前提なので、2件ではなくこの段で見る）
const t0 = Date.now();
await page.unroute("**/api/chat/*/sessions/*");
await page.route("**/api/chat/*/sessions/*", (r) =>
  r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(historyPayload(MANY)) }),
);
await page.reload({ waitUntil: "domcontentloaded" });
await page.waitForTimeout(400);
await page.click('.tab-btn[data-tab="dev"]');
// 描画完了は件数で待つ（画面外の行は cheaper なので visibility では待てない）。
await page.waitForFunction(() => document.querySelectorAll(".msg").length === 1000, null, {
  timeout: 20000,
});
const renderMs = Date.now() - t0;
const count = (await page.$$(".msg")).length;
check("1000往復が全部出る", count === 1000, `${count} 件 / 描画 ${renderMs}ms`);

const scroll = await page.evaluate(async () => {
  const log = document.querySelector(".msgs");
  const frames = [];
  let last = performance.now();
  const marks = [];
  const onFrame = () => {
    const now = performance.now();
    frames.push(now - last);
    last = now;
    marks.push(now);
  };
  let raf = requestAnimationFrame(function loop() {
    onFrame();
    raf = requestAnimationFrame(loop);
  });
  // 底から上へ 40 段、1段ごとに 1 フレーム待つ。
  for (let i = 0; i < 40; i++) {
    log.scrollTop = (log.scrollHeight - log.clientHeight) * (1 - i / 40);
    await new Promise((r) => requestAnimationFrame(r));
  }
  cancelAnimationFrame(raf);
  frames.sort((a, b) => a - b);
  const p = (q) => frames[Math.floor(frames.length * q)] ?? 0;
  return { n: frames.length, p50: p(0.5), p95: p(0.95), max: frames[frames.length - 1] ?? 0 };
});
check(
  "1000件でもスクロールが引っかからない（p95 < 50ms）",
  scroll.p95 < 50,
  `frames ${scroll.n} / p50 ${scroll.p50.toFixed(1)}ms / p95 ${scroll.p95.toFixed(1)}ms / max ${scroll.max.toFixed(1)}ms`,
);
await page.screenshot({ path: `${OUT}-2-many.png` });

// --- 3. スクロール追従と「最新へ」（溢れている状態で見る）
// content-visibility / センチネルの可視性は非同期に更新される。同期で測らず、
// 条件が満たされるまで待つ（テスト側で待つのは「実装が遅い」ではなく「通知が遅い」）。
await page.waitForFunction(() => !document.querySelector(".jump-latest").hidden, null, {
  timeout: 3000,
});
const follow = await page.evaluate(() => {
  const log = document.querySelector(".msgs");
  return { overflow: log.scrollHeight - log.clientHeight };
});
check("上に遡ると「最新へ」が出る", true, `overflow ${Math.round(follow.overflow)}px`);
await page.click(".jump-latest");
await page.waitForFunction(() => document.querySelector(".jump-latest").hidden, null, {
  timeout: 3000,
});
const back = await page.evaluate(() => {
  const log = document.querySelector(".msgs");
  return log.scrollHeight - log.scrollTop - log.clientHeight;
});
check("「最新へ」を押すと底に戻ってボタンが消える", back <= 32, `${Math.round(back)}px`);

check("宛先の人格がコンポーザに出ている", (await page.$$(".chat-to .chip-name")).length === 1, await page.textContent(".chat-to .chip-name"));

// 入力履歴（#210 B）。送った文が上キーで戻る。
await page.fill(".chat-input textarea", "一つ目の文");
await page.click(".chat-input .btn:not(.ghost)");
await page.waitForTimeout(150);
await page.fill(".chat-input textarea", "二つ目の文");
await page.click(".chat-input .btn:not(.ghost)");
await page.waitForTimeout(150);
await page.click(".chat-input textarea");
await page.keyboard.press("ArrowUp");
const hist1 = await page.inputValue(".chat-input textarea");
await page.keyboard.press("ArrowUp");
const hist2 = await page.inputValue(".chat-input textarea");
check("入力履歴が上下キーで戻る", hist1 === "二つ目の文" && hist2 === "一つ目の文", `${hist1} / ${hist2}`);

check("ページエラーが無い", errors.length === 0, errors.slice(0, 2).join(" | "));

await page.close();
const bad = results.filter((r) => !r.ok);
console.log(`\n${results.length - bad.length}/${results.length} PASS`);
process.exit(bad.length ? 1 : 0);
