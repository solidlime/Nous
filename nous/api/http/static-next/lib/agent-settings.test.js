/* エージェント設定モーダル（lib/agent-settings.js）。
 * モック index.html:1127–1163 の行構成（モデル/ロール/使用可能ツール/スキル/プロンプト）
 * と、select のプリセットを PUT の本文へ戻す写像を固定する。 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { FACES } from "./chatmsg.js";
import { openAgentSettings } from "./agent-settings.js";

const agent = {
  id: "herta",
  name: "ヘルタ",
  role: "orchestrator",
  model: "claude-opus-4-6",
  system_prompt: "核人格",
  enabled_skills: ["project-workflow"],
  disabled_tools: [],
  face: "doll-011",
};

let sent;
let uploaded;

beforeEach(() => {
  document.body.innerHTML = "";
  sent = [];
  uploaded = [];
  globalThis.fetch = vi.fn(async (url, init) => {
    const u = String(url);
    let body = {};
    if (u.includes("/api/personas"))
      body = { personas: ["herta"], roles: { herta: "orchestrator" }, models: { herta: "claude-opus-4-6" }, names: { herta: "ヘルタ" } };
    else if (u.includes("/api/skills")) body = [{ name: "project-workflow" }, { name: "test-driven-development" }];
    else if (u.includes("/face-upload")) {
      uploaded.push(init.body);
      body = { face: "up-herta-deadbeef", settings: agent };
    } else if (init?.method === "PUT") {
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
      name: "ヘルタ",
      model: "claude-opus-4-6",
      role: "orchestrator",
      disabled_tools: [],
      enabled_skills: ["project-workflow"],
      system_prompt: "核人格",
    });
  });

  it("名前は保存済みの name で初期化し、placeholder に現在の表示名を出す", async () => {
    const back = await open();
    const name = back.querySelector('[name="name"]');
    expect(name.tagName).toBe("INPUT");
    expect(name.value).toBe("ヘルタ");
    expect(name.getAttribute("placeholder")).toBe("ヘルタ");
  });

  it("名前を変えると PUT 本文の name が変わる", async () => {
    const back = await open();
    back.querySelector('[name="name"]').value = " ヘルタ2号 ";
    back.querySelector(".actions button").click();
    await vi.waitFor(() => expect(sent.length).toBe(1));
    expect(sent[0].name).toBe("ヘルタ2号");
  });

  it("ロールは一覧に無い文字列を打ってもそのまま保存される", async () => {
    const back = await open();
    const role = back.querySelector('[name="role"]');
    expect(role.tagName).toBe("INPUT");
    expect(role.value).toBe("orchestrator");
    expect(role.getAttribute("list")).toBe("agent-role-list");
    expect([...back.querySelectorAll("#agent-role-list option")].map((o) => o.value)).toEqual(["orchestrator"]);
    role.value = "新しいロール";
    back.querySelector(".actions button").click();
    await vi.waitFor(() => expect(sent.length).toBe(1));
    expect(sent[0].role).toBe("新しいロール");
  });

  it("キャラチップは保存顔で初期化し、先頭に自動（空値）が居る", async () => {
    const back = await open();
    const sel = back.querySelector('[name="face"]');
    expect(sel.value).toBe("doll-011");
    const opts = [...sel.querySelectorAll("option")];
    expect(opts[0].value).toBe("");
    expect(opts[0].textContent).toBe("（自動）");
    // 選択肢は assets/char-*.webp の顔名そのもの（表示も値も同じ）
    expect(opts.slice(1).map((o) => o.value)).toEqual(FACES);
    expect(opts.slice(1).map((o) => o.textContent)).toEqual(FACES);
  });

  it("顔を選ぶと PUT 本文の face が変わる。自動に戻すと空", async () => {
    const back = await open();
    const sel = back.querySelector('[name="face"]');
    sel.value = "herta";
    back.querySelector(".actions button").click();
    await vi.waitFor(() => expect(sent.length).toBe(1));
    expect(sent[0].face).toBe("herta");
    sel.value = "";
    back.querySelector(".actions button").click();
    await vi.waitFor(() => expect(sent.length).toBe(2));
    expect(sent[1].face).toBe("");
  });

  it("キャラチップの行に画像アップロードの file input が居る", async () => {
    const back = await open();
    const input = back.querySelector('[name="face-file"]');
    expect(input.tagName).toBe("INPUT");
    expect(input.type).toBe("file");
    expect(input.getAttribute("accept")).toBe("image/png,image/jpeg,image/webp");
    expect(input.getAttribute("aria-label")).toBeTruthy();
    expect(input.closest(".ctl").textContent).toContain("512");
  });

  it("ファイル入力は日本語ラベルの btn に包まれて見える", async () => {
    const back = await open();
    const input = back.querySelector('[name="face-file"]');
    const label = input.closest("label");
    expect(label).not.toBeNull();
    expect(label.classList.contains("btn")).toBe(true);
    expect(label.classList.contains("ghost")).toBe(true);
    expect(label.classList.contains("small")).toBe(true);
    expect(label.textContent).toContain("画像を選ぶ");
  });

  it("ファイルを選ぶと multipart で投稿し、新しい顔を選んだ状態にする", async () => {
    const back = await open();
    const input = back.querySelector('[name="face-file"]');
    const file = new File([new Uint8Array([1, 2, 3])], "chip.png", { type: "image/png" });
    Object.defineProperty(input, "files", { value: [file], configurable: true });
    input.dispatchEvent(new Event("change"));
    await vi.waitFor(() => expect(uploaded.length).toBe(1));
    expect(uploaded[0].get("file")).toBe(file);
    const sel = back.querySelector('[name="face"]');
    await vi.waitFor(() => expect(sel.value).toBe("up-herta-deadbeef"));
    expect(sel.selectedOptions[0].textContent).toBe("up-herta-deadbeef");
    expect(back.querySelector('[data-role="face-upload-status"]').textContent).toContain("アップロードした");
    // 選択肢は増えるだけで、既存の顔は消えない
    expect([...sel.querySelectorAll("option")].map((o) => o.value)).toContain("doll-011");
  });

  it("アップロードが失敗したら理由を出す", async () => {
    const back = await open();
    globalThis.fetch = vi.fn(async () => ({
      ok: false,
      status: 415,
      text: async () => JSON.stringify({ error: { message: "Unsupported image" } }),
    }));
    const input = back.querySelector('[name="face-file"]');
    const file = new File([new Uint8Array([0])], "bad.png", { type: "image/png" });
    Object.defineProperty(input, "files", { value: [file], configurable: true });
    input.dispatchEvent(new Event("change"));
    const status = back.querySelector('[data-role="face-upload-status"]');
    await vi.waitFor(() => expect(status.textContent).toBe("Unsupported image"));
    expect(status.className).toBe("err");
    expect(back.querySelector('[name="face"]').value).toBe("doll-011");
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
