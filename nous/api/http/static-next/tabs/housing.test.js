/* 住居のエリア割当（12.5.8 段階4 / kanban #202）。
 *
 * 実ブラウザで踏んだ壊れ方を固定する: 初期配置がモジュール定数と同一参照で返ると、
 * ドラッグが定数そのものを書き換え、「初期配置に戻す」がドラッグ後の値を復元する。
 * テストが緑でも画面は壊れていた型なので、ここで参照の独立性を直接見る。
 */
import { state } from "../lib/core.js";
import { defaultAreas, loadAreas, loadHousing } from "./housing.js";

function stubFetch() {
  return vi.fn(async (url) => {
    const u = String(url);
    const body = u.includes("/api/personas")
      ? { personas: ["herta", "doll-011"] }
      : u.includes("/overview/herta")
        ? { context: { environment: "ラウンジで休んでいる" }, stats: { fatigue: 0.2, warmth: 0.6, place_since: "2026-01-01T00:00:00" } }
        : { context: { environment: "知らない場所" }, stats: {} };
    return { ok: true, status: 200, text: async () => JSON.stringify(body) };
  });
}

beforeEach(() => {
  localStorage.clear();
  state.persona = null;
  state.personas = [];
  vi.unstubAllGlobals();
});

test("初期配置は呼ぶたびに別の配列を返す（定数を共有しない）", () => {
  const a = defaultAreas();
  const b = defaultAreas();
  expect(a).not.toBe(b);
  expect(a[0]).not.toBe(b[0]);
});

test("返り値を書き換えても、次に呼んだ初期配置は元のまま", () => {
  const first = defaultAreas();
  const original = { ...first[0] };
  first[0].left = 99;
  first[0].top = 99;

  expect(defaultAreas()[0]).toEqual(original);
});

test("localStorage が空なら初期配置に戻る", () => {
  expect(loadAreas()).toEqual(defaultAreas());
});

test("保存済みの配置を読む", () => {
  localStorage.setItem(
    "nous.housing.areas",
    JSON.stringify([{ name: "自室", left: 11, top: 19, width: 22, height: 34 }]),
  );
  const got = loadAreas();
  expect(got).toHaveLength(1);
  expect(got[0].left).toBe(11);
});

test("壊れた JSON でも初期配置に落ちる（画面を空にしない）", () => {
  localStorage.setItem("nous.housing.areas", "{not json");
  expect(loadAreas()).toEqual(defaultAreas());
});

test("空配列は「保存なし」として初期配置を返す", () => {
  localStorage.setItem("nous.housing.areas", "[]");
  expect(loadAreas()).toEqual(defaultAreas());
});

test("モックの2カラム: 左に背景＋いま起きてること、右に状態の表", async () => {
  vi.stubGlobal("fetch", stubFetch());
  const root = document.createElement("div");
  await loadHousing(root);

  const layout = root.querySelector(".housing-layout");
  expect(layout.querySelector(".residence-bg")).not.toBeNull();
  expect(root.querySelector(".area")).not.toBeNull();
  expect(root.querySelector(".card .hnow").textContent).toContain("ラウンジ");

  const right = layout.querySelectorAll(":scope > .card, :scope > div > .card");
  expect(right.length).toBeGreaterThan(0);
  // 在席表の「誰」列は表示名（#297）。名前を持たない id は id のまま落ちる。
  const who = [...layout.querySelectorAll("table tbody td:first-child")].map((td) => td.textContent);
  expect(who).toEqual(["ヘルタ", "doll-011"]);
  expect(layout.querySelector("table").textContent).not.toContain("herta");
});

/* #295: チップの名前は名前だけ。ロールは詳細パネルの従行（属性）に出す。 */
test("チップの札は名前だけを出し、ロールを混ぜない", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url) => {
      const u = String(url);
      const body = u.includes("/api/personas")
        ? {
            personas: ["doll-011"],
            names: { "doll-011": "ヘルタ人形#011" },
            roles: { "doll-011": "ヘルタ人形#011 - 実装・修正" },
          }
        : u.includes("/overview/")
          ? { context: { environment: "ラウンジ" }, stats: {} }
          : {};
      return { ok: true, status: 200, text: async () => JSON.stringify(body) };
    }),
  );
  const root = document.createElement("div");
  await loadHousing(root);

  expect(root.querySelector(".hname").textContent).toBe("ヘルタ人形#011");
  // ロールは消さず、詳細パネルの従行に残す。
  expect(root.querySelector(".hpanel").textContent).toContain("実装・修正");
});

test("エリアに居ないペルソナは「いま起きてること」に残す（消さない）", async () => {
  vi.stubGlobal("fetch", stubFetch());
  const root = document.createElement("div");
  await loadHousing(root);
  const hnow = root.querySelector(".hnow").textContent;
  expect(hnow).toContain("ラウンジ");
  expect(hnow).toContain("知らない場所");
});

/* #306: 在席表の空列。値が1つも無い列は出さない（全行「—」の縦帯を残さない）。
 * バックエンドは warmth / place_since を返す（persona_views.py）ので、値が入れば出る。 */
test("全行が「—」の列は出さない", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url) => {
      const u = String(url);
      const body = u.includes("/api/personas")
        ? { personas: ["doll-011"] }
        : { context: { environment: "ラウンジ" }, stats: { fatigue: 0.2 } };
      return { ok: true, status: 200, text: async () => JSON.stringify(body) };
    }),
  );
  const root = document.createElement("div");
  await loadHousing(root);

  const heads = [...root.querySelectorAll("table thead th")].map((th) => th.textContent);
  expect(heads).toEqual(["誰", "疲労"]);
  for (const tr of root.querySelectorAll("table tbody tr")) {
    expect(tr.children).toHaveLength(2);
  }
});

/* #345: 未割り当てを .actors 内に絶対配置するとプレート幅で重なる。
 * 通常フローの .actors-unplaced に移し、配置済みだけを背景上の .actors に残す。 */
test("未割り当てトークンは .actors-unplaced に入り、配置済みは .actors に残る", async () => {
  vi.stubGlobal("fetch", stubFetch());
  const root = document.createElement("div");
  await loadHousing(root);

  const placed = [...root.querySelectorAll(".actors .tok")].map((n) => n.id);
  const unplaced = [...root.querySelectorAll(".actors-unplaced .tok")].map((n) => n.id);
  expect(placed).toEqual(["htok-herta"]);
  expect(unplaced).toEqual(["htok-doll-011"]);

  const tok = root.querySelector(".actors-unplaced .tok");
  expect(tok.classList.contains("ruan")).toBe(true);
  expect(tok.classList.contains("low")).toBe(false);
  expect(tok.style.left).toBe("");
  expect(tok.style.top).toBe("");
  expect(root.querySelector(".residence-bg .actors-unplaced")).toBeNull();
});

test("値がある列はそのまま出す（温もり・着いてから）", async () => {
  vi.stubGlobal("fetch", stubFetch());
  const root = document.createElement("div");
  await loadHousing(root);

  const heads = [...root.querySelectorAll("table thead th")].map((th) => th.textContent);
  expect(heads).toEqual(["誰", "疲労", "温もり", "着いてから"]);
  const first = [...root.querySelectorAll("table tbody tr")[0].children].map((td) => td.textContent);
  expect(first).toEqual(["ヘルタ", "0.20", "0.60", "00:00"]);
});

