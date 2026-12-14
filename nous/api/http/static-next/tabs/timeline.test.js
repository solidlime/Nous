/* 活動タイムラインの器。モック（prototype/webui-mock/index.html 404–416行）の規則に寄せた:
 * 相関1件 = 1枚の .card、見出しは h3、状態は .badge の修飾（.g .gray .r）、
 * 空は .card の中に .muted 1行（#255）、失敗は .err。木の組み方と fetch は変えない。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { state } from "../lib/core.js";
import { loadTimeline } from "./timeline.js";

function json(body) {
  return { ok: true, status: 200, statusText: "OK", text: async () => JSON.stringify(body) };
}

function stubFetch(threads) {
  return vi.fn(async (url) => {
    const u = String(url);
    if (u === "/api/personas") return json({ personas: ["herta"], names: { "doll-003": "ヘルタ人形#003" } });
    if (u === "/api/inbox/timeline") return json({ threads });
    return json({});
  });
}

const ROWS = [
  {
    message_id: 1,
    parent_message_id: null,
    correlation_id: "c-1",
    sender_id: "herta",
    recipient_id: "doll-003",
    kind: "consult",
    status: "pending",
    body_json: JSON.stringify({ message: "lease を 30 秒で切る実装、どこに入れる？" }),
    created_at: "2026-12-02T21:29:46+09:00",
    depth: 0,
  },
  {
    message_id: 2,
    parent_message_id: 1,
    correlation_id: "c-1",
    sender_id: "doll-003",
    recipient_id: "herta",
    kind: "reply",
    status: "failed",
    body_json: JSON.stringify({ message: "sandbox_manager の _kill_group の前段" }),
    created_at: "2026-12-02T21:29:58+09:00",
    depth: 1,
  },
  {
    message_id: 3,
    parent_message_id: null,
    correlation_id: "c-2",
    sender_id: "あなた",
    recipient_id: "herta",
    kind: "consult",
    status: "expired",
    body_json: "{}",
    created_at: "2026-12-02T21:30:14+09:00",
    depth: 0,
  },
];

beforeEach(() => {
  state.persona = null;
  state.personas = [];
  state.personaNames = {};
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

async function mount(threads) {
  vi.stubGlobal("fetch", stubFetch(threads));
  const root = document.createElement("div");
  document.body.append(root);
  await loadTimeline(root);
  return root;
}

describe("相関は1件1枚の .card（モック 404–416行）", () => {
  it("面は .card。.glass を直に敷かない", async () => {
    const root = await mount([ROWS]);
    const card = root.querySelector('.tl-thread[data-correlation-id="c-1"]');
    expect(card).not.toBeNull();
    expect(card.classList.contains("card")).toBe(true);
    expect(card.classList.contains("glass")).toBe(false);
    expect(root.querySelector(".glass")).toBeNull();
  });

  it("カードは h3 見出しを持つ（件数）", async () => {
    const root = await mount([ROWS.slice(0, 2), ROWS.slice(2)]);
    const cards = [...root.querySelectorAll(".tl-thread")];
    expect(cards.length).toBe(2);
    expect(cards[0].querySelector("h3").textContent).toContain("2");
    expect(cards[1].querySelector("h3").textContent).toContain("1");
  });

  it("画面全体は h2 と .muted 1行", async () => {
    const root = await mount([ROWS]);
    expect(root.querySelector("h2").textContent).toBe("活動タイムライン");
    expect(root.querySelector("p.muted")).not.toBeNull();
    // 説明の1行も表示名（#297）。ここが生IDだと見出しと食い違う。
    expect(root.querySelector("p.muted").textContent).toBe("ヘルタ が見ている相関の一覧（読むだけ）。");
  });
});

describe("空状態はカードの枠に入れる（#255）", () => {
  it("相関ゼロでも裸の <p> を root に置かない", async () => {
    const root = await mount([]);
    // 地の <p> は説明の1行だけ。空状態はカードの中に入る。
    expect([...root.children].filter((c) => c.tagName === "P").length).toBe(1);
    const card = root.querySelector(":scope > .card.empty");
    expect(card).not.toBeNull();
    expect(card.querySelector("p.muted").textContent).toBe("まだ誰も相談していない。");
  });
});

describe("状態バッジは .badge の修飾だけを使う（off / err は語彙に無い）", () => {
  it("未処理は .badge.y、失敗は .badge.r、期限切れは .badge.gray", async () => {
    const root = await mount([ROWS]);
    const badges = [...root.querySelectorAll(".tl-node .badge")];
    const byText = (t) => badges.find((b) => b.textContent === t);
    expect(byText("未処理").classList.contains("y")).toBe(true);
    expect(byText("失敗").classList.contains("r")).toBe(true);
    expect(byText("期限切れ").classList.contains("gray")).toBe(true);
    for (const b of badges) {
      const mods = [...b.classList].filter((c) => c !== "badge");
      expect(mods.every((c) => ["y", "g", "r", "p", "gray"].includes(c))).toBe(true);
    }
  });

  it("種別は .badge.gray（状態と混ざらない）", async () => {
    const root = await mount([ROWS]);
    const kind = [...root.querySelectorAll(".tl-node .badge")].find((b) => b.textContent === "相談");
    expect(kind.classList.contains("gray")).toBe(true);
  });
});

describe("発話者は名前で出す（#295）", () => {
  it("生IDを主表示にせず、名前へ寄せる", async () => {
    const root = await mount([ROWS]);
    expect(root.querySelector(".tl-sender").textContent).toBe("ヘルタ");
    expect(root.querySelector(".tl-recipient").textContent).toBe("ヘルタ人形#003");
  });
});

describe("空と失敗", () => {
  it("相関が無ければ空状態カード1枚と .muted 2行（説明 + 空）", async () => {
    const root = await mount([]);
    expect(root.querySelector(".tl-thread")).toBeNull();
    expect(root.querySelectorAll("p.muted").length).toBe(2); // 説明1行 + 空状態1行
    expect(root.querySelector(".err")).toBeNull();
  });

  it("取得に失敗したら .err（嘘のカードを出さない）", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u === "/api/personas") return json({ personas: ["herta"] });
        return { ok: false, status: 500, statusText: "boom", text: async () => "" };
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadTimeline(root);
    expect(root.querySelector(".err")).not.toBeNull();
    expect(root.querySelector(".tl-thread")).toBeNull();
  });
});
