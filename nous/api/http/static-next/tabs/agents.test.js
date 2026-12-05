/* エージェントのカードとモーダル (相談/状態/日誌/設定)。
 * モックの openModal と同じ4種。データはこの画面が既に取った overview のみ。
 * `api()` は `res.text()` を読むので、`json()` ではなく `text()` を返す。 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const overview = {
  stats: { total_count: 3, linked_ratio: 0.5, place_since: null },
  context: {
    environment: "談話室",
    emotion: "joy",
    emotion_intensity: 0.79,
    appearance: "星の髪飾り",
    fatigue: 6,
    heart_rate: 50,
    last_conversation_time: "2026-12-01T00:00:00",
  },
  state_memories: {
    physical_state: { content: "肩が軽い" },
    mental_state: { content: "好奇心いっぱい" },
  },
  wiki: { pages: 2, projects: 1, reading: [{ slug: "ops", title: "運用規約" }] },
};

const recent = {
  recent: [{ key: "e-1", content: "diff を承認キューに積んだ", created_at: "11-28" }],
};

/** personas / overview / recent / relationships / metrics を捌く最小の fetch。 */
function stubFetch() {
  return vi.fn(async (url) => {
    const u = String(url);
    let body = {};
    if (u.includes("/api/personas")) body = { personas: ["herta"], roles: { herta: "orchestrator" }, models: { herta: "opus" } };
    else if (u.includes("/api/v2/overview/")) body = overview;
    else if (u.includes("/api/v2/recent/")) body = recent;
    return { ok: true, status: 200, text: async () => JSON.stringify(body) };
  });
}

beforeEach(() => {
  document.body.innerHTML = "";
  vi.stubGlobal("fetch", stubFetch());
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe("loadAgents", () => {
  it("ペルソナが0人でも作成フォームを出す", async () => {
    // ここが空になると、/ を新画面に切り替えた瞬間に最初の1人を作れなくなる
    // （旧 / の setup ページが唯一の入口だった）。
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, text: async () => JSON.stringify({ personas: [] }) })));
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    expect(root.textContent).toContain("エージェント");
    expect(root.querySelector("input")).not.toBeNull();
    expect(root.textContent).toContain("作成");
  });

  it("ペルソナが居れば作成フォームと一覧の両方を出す", async () => {
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    expect(root.querySelector("input")).not.toBeNull();
    expect(root.querySelector('[data-agent="herta"]')).not.toBeNull();
  });

  it("カードに相談/状態/日誌/設定の4口を出す", async () => {
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    const labels = [...root.querySelectorAll('[data-agent="herta"] button[data-modal]')].map((b) => b.textContent);
    expect(labels).toEqual(["相談", "状態", "日誌", "設定"]);
  });
});

async function openViaCard(kind) {
  const { loadAgents } = await import("./agents.js");
  const root = document.createElement("div");
  document.body.append(root);
  await loadAgents(root);
  root.querySelector(`[data-modal="${kind}"]`).click();
  await new Promise((r) => setTimeout(r, 0));
  return document.querySelector(".modal-back");
}

describe("openModal", () => {
  it("mem: overview の件数と読み物を出し、閉じるで消す", async () => {
    const back = await openViaCard("mem");
    expect(back).not.toBeNull();
    expect(back.textContent).toContain("記憶 — herta");
    expect(back.textContent).toContain("3 件");
    expect(back.textContent).toContain("運用規約");
    expect(back.querySelector('[role="dialog"]').getAttribute("aria-modal")).toBe("true");
    back.querySelector(".modal-head button").click();
    expect(document.querySelector(".modal-back")).toBeNull();
  });

  it("state: overview の場所と体の記憶を出す", async () => {
    const back = await openViaCard("state");
    expect(back.textContent).toContain("状態 — herta");
    expect(back.textContent).toContain("談話室");
    expect(back.textContent).toContain("肩が軽い");
  });

  it("diary: recent の本文を出し、backdrop 押下で閉じる", async () => {
    const back = await openViaCard("diary");
    expect(back.textContent).toContain("日記 — herta");
    expect(back.textContent).toContain("diff を承認キューに積んだ");
    back.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(document.querySelector(".modal-back")).toBeNull();
  });

  it("settings: roles/models を出し、Esc で閉じる", async () => {
    const back = await openViaCard("settings");
    expect(back.textContent).toContain("設定 — herta");
    expect(back.textContent).toContain("orchestrator");
    expect(back.textContent).toContain("opus");
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(document.querySelector(".modal-back")).toBeNull();
  });

  it("二度開いても器は1つだけ", async () => {
    const { loadAgents, openModal } = await import("./agents.js");
    const root = document.createElement("div");
    document.body.append(root);
    await loadAgents(root);
    await openModal("mem", "herta");
    await openModal("state", "herta");
    expect(document.querySelectorAll(".modal-back")).toHaveLength(1);
    expect(document.querySelector(".modal-back").textContent).toContain("状態 — herta");
  });
});
