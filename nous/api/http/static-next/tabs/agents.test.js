/* エージェントのカードとモーダル (記憶/状態/日記/設定)。
 * モック prototype/webui-mock/index.html:416 と同じ4種＋チャット。データは
 * この画面が既に取った overview のみ。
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

const timeline = {
  threads: [
    [
      {
        message_id: "m-1",
        sender_id: "herta",
        recipient_id: "doll-011",
        kind: "report",
        body_json: JSON.stringify({ message: "diff を承認キューに積んだ" }),
        created_at: "2026-12-05T22:31:00",
      },
    ],
  ],
};

/** personas / overview / recent / timeline / relationships / metrics を捌く最小の fetch。 */
function stubFetch() {
  return vi.fn(async (url) => {
    const u = String(url);
    let body = {};
    if (u.includes("/api/personas")) body = { personas: ["herta"], roles: { herta: "orchestrator" }, models: { herta: "opus" } };
    else if (u.includes("/api/v2/overview/")) body = overview;
    else if (u.includes("/api/v2/recent/")) body = recent;
    else if (u.includes("/api/inbox/timeline")) body = timeline;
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

  it("一覧は .grid.agents のカード群で出す", async () => {
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    // モック 410 行目の器。単列の .cards ではない。
    expect(root.querySelector(".grid.agents")).not.toBeNull();
    expect(root.querySelector('.grid.agents [data-agent="herta"]')).not.toBeNull();
  });

  it("カードに記憶/状態/日記/設定の4口を出す", async () => {
    // モック 416 行目の文言に寄せた（相談→記憶、日誌→日記）。検証の意図は同じ：
    // カードから4種のモーダルが開けること。
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    const labels = [...root.querySelectorAll('[data-agent="herta"] button[data-modal]')].map((b) => b.textContent);
    expect(labels).toEqual(["記憶", "状態", "日記", "設定"]);
  });

  it("カード頭は顔画像＋名前＋種別バッジ、本文は dl.kv", async () => {
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    const card = root.querySelector('[data-agent="herta"]');
    const img = card.querySelector("img.avatar-img");
    expect(img).not.toBeNull();
    expect(img.getAttribute("src")).toContain("char-herta.webp");
    expect(card.querySelector(".agent-name").textContent).toContain("本体");
    const dts = [...card.querySelectorAll("dl.kv dt")].map((d) => d.textContent);
    expect(dts).toEqual(["場所", "感情", "モデル", "記憶", "Wiki"]);
  });

  /* #295: 名前が主、ロールは従。以前は名前とロールが同じ行に並び、
   * ロール行が「{id} - {ロール}」でIDを繰り返していた。 */
  it("カードの見出しは名前が主で、ロールは従行にだけ出す", async () => {
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    const card = root.querySelector('[data-agent="herta"]');
    const name = card.querySelector(".agent-name").textContent;
    expect(name.startsWith("ヘルタ")).toBe(true);
    expect(name).not.toContain("orchestrator");
    // ID を繰り返さない（従行はロールだけ）。
    expect(card.querySelector(".agent-role").textContent).toBe("orchestrator");
  });

  it("関係と使用量の見出しも名前で出す（生IDを主表示にしない）", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        let body = {};
        if (u.includes("/api/personas"))
          body = {
            personas: ["herta", "doll-011"],
            names: { "doll-011": "ヘルタ人形#011" },
            roles: { herta: "orchestrator", "doll-011": "ヘルタ人形#011 - 実装・修正" },
            models: { herta: "opus" },
          };
        else if (u.includes("/api/v2/overview/")) body = overview;
        else if (u.includes("/api/inbox/timeline")) body = { threads: [] };
        else if (u.includes("/api/v2/relationships/herta"))
          body = {
            relationships: [
              { peer_id: "doll-011", current: true, trust: 62, affinity: 55, status: "doll-011 とは公的な話が中心。" },
            ],
          };
        else if (u.includes("/api/v2/relationships/")) body = { relationships: [] };
        else if (u.includes("/api/metrics/")) body = { search: { count: 2 }, tools: { count: 3 }, wiki: {} };
        return { ok: true, status: 200, text: async () => JSON.stringify(body) };
      }),
    );
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    const section = (t) => [...root.querySelectorAll("section.card")].find((s) => s.querySelector("h3")?.textContent === t);
    expect(section("関係").querySelector(".agent-name").textContent).toBe("ヘルタ - orchestrator");
    // 相手も名前で出す（id そのままを主表示にしない）。
    expect(section("関係").querySelector(".relation-peer").textContent).toBe("ヘルタ人形#011");
    // 本文（status）はバックエンドの自由文。IDが混ざっていても名前で出す。
    expect(section("関係").querySelector(".relation-status").textContent).toBe("ヘルタ人形#011 とは公的な話が中心。");
    expect(section("使用量").querySelector(".agent-name").textContent).toBe("ヘルタ - orchestrator");
  });

  it("先頭に直近イベントのカードを出す（取れない時は出さない）", async () => {
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    // timeline スタブが1件あるので .sysmsg が1行出る。
    const sysmsgs = [...root.querySelectorAll(".sysmsg")];
    expect(sysmsgs.length).toBeGreaterThan(0);
    expect(root.textContent).toContain("直近イベント");
    expect(sysmsgs[0].textContent).toContain("diff を承認キューに積んだ");
    // 地の文も見出しと同じ名前で出す（#297: ID の羅列をやめる）。
    expect(sysmsgs[0].textContent).toContain("ヘルタ → doll-011");
  });

  it("直近イベントが空ならカード自体を出さない", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        let body = {};
        if (u.includes("/api/personas"))
          body = { personas: ["herta"], roles: { herta: "orchestrator" }, models: { herta: "opus" } };
        else if (u.includes("/api/v2/overview/")) body = overview;
        else if (u.includes("/api/inbox/timeline")) body = { threads: [] };
        return { ok: true, status: 200, text: async () => JSON.stringify(body) };
      }),
    );
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    expect(root.textContent).not.toContain("直近イベント");
  });

  it("関係と使用量は .grid.two の2枚に畳む", async () => {
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    expect(root.querySelector(".grid.two")).not.toBeNull();
    const heads = [...root.querySelectorAll(".grid.two h3")].map((h) => h.textContent);
    expect(heads).toEqual(["関係", "使用量"]);
  });

  it("ペルソナ追加は .chat-input の器（input＋作成ボタン）", async () => {
    const { loadAgents } = await import("./agents.js");
    const root = document.createElement("div");

    await loadAgents(root);

    const box = root.querySelector(".chat-input");
    expect(box).not.toBeNull();
    expect(box.querySelector("input")).not.toBeNull();
    expect(box.querySelector("button.btn").textContent).toBe("作成");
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
    expect(back.textContent).toContain("記憶 — ヘルタ");
    expect(back.textContent).toContain("3 件");
    expect(back.textContent).toContain("運用規約");
    expect(back.querySelector('[role="dialog"]').getAttribute("aria-modal")).toBe("true");
    back.querySelector(".modal-head button").click();
    expect(document.querySelector(".modal-back")).toBeNull();
  });

  it("state: overview の場所と体の記憶を出す", async () => {
    const back = await openViaCard("state");
    expect(back.textContent).toContain("状態 — ヘルタ");
    expect(back.textContent).toContain("談話室");
    expect(back.textContent).toContain("肩が軽い");
  });

  it("diary: recent の本文を出し、backdrop 押下で閉じる", async () => {
    const back = await openViaCard("diary");
    expect(back.textContent).toContain("日記 — ヘルタ");
    expect(back.textContent).toContain("diff を承認キューに積んだ");
    back.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(document.querySelector(".modal-back")).toBeNull();
  });

  it("settings: 設定モーダル（モックと同じ行）を開き、Esc で閉じる", async () => {
    await openViaCard("settings");
    // 設定モーダルは API を読んでから開く（読み取り専用の器は廃止した）。
    const back = await vi.waitFor(() => {
      const n = document.querySelector(".modal-back");
      if (!n) throw new Error("まだ開いていない");
      return n;
    });
    expect(back.textContent).toContain("設定 — ");
    const labels = [...back.querySelectorAll(".frow > label")].map((n) => n.textContent);
    expect(labels).toEqual([
      "名前",
      "モデル",
      "ロール",
      "キャラチップ",
      "使用可能ツール",
      "スキル",
      "MCPサーバ",
      "プロンプト（核人格・本人と人間のみ）",
    ]);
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
    expect(document.querySelector(".modal-back").textContent).toContain("状態 — ヘルタ");
  });
});


/** 指定セレクタ（完全一致）を持つ規則のうち、最後に来るもの＝後勝ちの実際の値。
 *  node:fs を静的に import すると jsdom 環境の collect 段階で落ちるので、
 *  vitest の解決を通らない process.getBuiltinModule で取る（このファイルは jsdom が要る）。 */
const { readFileSync } = process.getBuiltinModule("node:fs");
const cssText = readFileSync("nous/api/http/static-next/next.css", "utf8"); // vitest の root = repo 直下

function lastRuleFor(sel) {
  const text = cssText.replace(/\/\*[\s\S]*?\*\//g, "");
  const rules = [...text.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => ({
    sels: m[1].split(",").map((x) => x.trim()),
    decls: m[2],
  }));
  return rules.filter((r) => r.sels.includes(sel)).at(-1);
}

/* ---- CSS と JS の一致（143e7b5f の退行の再発防止） ----
 * 既存テストは DOM と本文しか見ていなかったので、モック移植層が後勝ちで
 * 「display:none / max-height」を上書きしたことに気づけなかった。jsdom は外部
 * スタイルシートのカスケードを計算しない（getComputedStyle が効かない）ので、
 * next.css の規則順序と宣言を機械的に判定する。 */
describe("CSS と JS の一致", () => {
  it("モーダルは DOM 挿入で見える（.modal-back を display:none にする規則が無い）", async () => {
    const back = await openViaCard("mem");
    // JS 側は .open を付けない流儀（開いている間だけ DOM に置く）。
    expect(back.classList.contains("open")).toBe(false);
    // その流儀で最後に勝つ規則が display:flex であること（後段の display:none を許さない）。
    expect(lastRuleFor(".modal-back").decls).toMatch(/display\s*:\s*flex/);
  });

  it("ドックの .msgs は高さを縛らない（max-height で頭打ちにしない）", () => {
    expect(lastRuleFor(".msgs").decls).not.toMatch(/max-height/);
  });
});
