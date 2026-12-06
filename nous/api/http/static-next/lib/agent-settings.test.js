/* エージェント設定モーダル（lib/agent-settings.js）。
 * モック index.html:1127–1163 の行構成（モデル/ロール/使用可能ツール/スキル/プロンプト）
 * と、select のプリセットを PUT の本文へ戻す写像を固定する。 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { openAgentSettings } from "./agent-settings.js";

const agent = {
  id: "herta",
  name: "ヘルタ",
  role: "orchestrator",
  model: "claude-opus-4-6",
  system_prompt: "核人格",
  enabled_skills: ["project-workflow"],
  disabled_tools: [],
};

let sent;

beforeEach(() => {
  document.body.innerHTML = "";
  sent = [];
  globalThis.fetch = vi.fn(async (url, init) => {
    const u = String(url);
    let body = {};
    if (u.includes("/api/personas")) body = { personas: ["herta"], roles: { herta: "orchestrator" }, models: { herta: "claude-opus-4-6" } };
    else if (u.includes("/api/skills")) body = [{ name: "project-workflow" }, { name: "test-driven-development" }];
    else if (init?.method === "PUT") {
      sent.push(JSON.parse(init.body));
      body = { saved: true, settings: agent };
    } else body = agent;
    return { ok: true, status: 200, text: async () => JSON.stringify(body) };
  });
});

const open = async () => {
  await openAgentSettings("herta");
  return document.querySelector(".modal-back");
};

describe("openAgentSettings", () => {
  it("モックと同じ行と見出しを出す", async () => {
    const back = await open();
    expect(back.classList.contains("open")).toBe(true);
    expect(document.getElementById("modal-title").textContent).toBe("設定 — ヘルタ");
    const labels = [...back.querySelectorAll(".frow > label")].map((n) => n.textContent);
    expect(labels).toEqual(["モデル", "ロール", "使用可能ツール", "スキル", "プロンプト（核人格・本人と人間のみ）"]);
    expect(back.querySelector(".modal-body > .muted").textContent).toContain("config/agents/herta/agent.yaml");
  });

  it("無効ツールが空なら「全ツール（既定）」を選んだ状態で開く", async () => {
    const back = await open();
    expect(back.querySelector('[name="tools"]').value).toBe("全ツール（既定）");
    expect(back.querySelector('[name="tools"]').closest(".ctl").querySelector("textarea").hidden).toBe(true);
  });

  it("保存で現在値をそのまま PUT する", async () => {
    const back = await open();
    back.querySelector(".actions button").click();
    await vi.waitFor(() => expect(sent.length).toBe(1));
    expect(sent[0]).toMatchObject({
      model: "claude-opus-4-6",
      role: "orchestrator",
      disabled_tools: [],
      enabled_skills: ["project-workflow"],
      system_prompt: "核人格",
    });
  });

  it("「read のみ」を選ぶと無効ツール3つに落ちる", async () => {
    const back = await open();
    const sel = back.querySelector('[name="tools"]');
    sel.value = "read のみ（読取専用）";
    sel.dispatchEvent(new Event("change"));
    back.querySelector(".actions button").click();
    await vi.waitFor(() => expect(sent.length).toBe(1));
    expect(sent[0].disabled_tools).toEqual(["bash", "edit", "write"]);
  });

  it("カスタムを選ぶと textarea が出て、そこから無効ツールを読む", async () => {
    const back = await open();
    const sel = back.querySelector('[name="tools"]');
    sel.value = "カスタム（個別指定）";
    sel.dispatchEvent(new Event("change"));
    const ta = sel.closest(".ctl").querySelector("textarea");
    expect(ta.hidden).toBe(false);
    ta.value = "bash\nsandbox";
    back.querySelector(".actions button").click();
    await vi.waitFor(() => expect(sent.length).toBe(1));
    expect(sent[0].disabled_tools).toEqual(["bash", "sandbox"]);
  });

  it("Esc で閉じる", async () => {
    const back = await open();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(back.isConnected).toBe(false);
  });
});
