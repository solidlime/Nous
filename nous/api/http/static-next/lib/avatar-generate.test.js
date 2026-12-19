import { afterEach, describe, expect, it, vi } from "vitest";

import { createAvatarGenerator } from "./avatar-generate.js";

const BASE = "/api/chat/herta/avatar/generate";

function makeContainer() {
  const root = document.createElement("div");
  document.body.append(root);
  return root;
}

function setFile(input, file) {
  Object.defineProperty(input, "files", { value: [file], configurable: true });
}

const flush = () => new Promise((r) => setTimeout(r, 0));

afterEach(() => {
  document.body.innerHTML = "";
});

describe("createAvatarGenerator", () => {
  it("available:false なら DOM を作らない", async () => {
    const root = makeContainer();
    const get = vi.fn(async () => ({ ok: true, data: { available: false, model: "x" } }));
    const gen = createAvatarGenerator(root, { persona: "herta", get });
    await gen.ready;
    expect(get).toHaveBeenCalledWith(BASE);
    expect(root.childNodes.length).toBe(0);
    gen.dispose();
  });

  it("get 失敗時も DOM を作らない", async () => {
    const root = makeContainer();
    const get = vi.fn(async () => ({ ok: false, status: 500, error: "boom" }));
    const gen = createAvatarGenerator(root, { persona: "herta", get });
    await gen.ready;
    expect(root.childNodes.length).toBe(0);
    gen.dispose();
  });

  it("available:true なら details/input/button/status を作る", async () => {
    const root = makeContainer();
    const get = vi.fn(async () => ({ ok: true, data: { available: true, model: "gemini" } }));
    const gen = createAvatarGenerator(root, { persona: "herta", get });
    await gen.ready;
    const details = root.querySelector("details.avatar-generate");
    expect(details).not.toBeNull();
    expect(details.querySelector("summary").textContent).toBe("1枚絵からアバターを生成");
    const input = details.querySelector("input[type=file]");
    expect(input.getAttribute("accept")).toBe("image/png,image/jpeg,image/webp");
    const btn = details.querySelector("button");
    expect(btn.classList.contains("btn")).toBe(true);
    expect(btn.classList.contains("small")).toBe(true);
    expect(btn.textContent).toBe("生成");
    const status = details.querySelector("p.muted");
    expect(status.getAttribute("aria-live")).toBe("polite");
    gen.dispose();
  });

  it("ファイル未選択で生成押下なら upload を呼ばず案内を出す", async () => {
    const root = makeContainer();
    const get = vi.fn(async () => ({ ok: true, data: { available: true, model: "gemini" } }));
    const upload = vi.fn();
    const gen = createAvatarGenerator(root, { persona: "herta", get, upload });
    await gen.ready;
    root.querySelector("button").click();
    await flush();
    expect(upload).not.toHaveBeenCalled();
    expect(root.querySelector("p.muted, p.err").textContent).toBe("画像を選んで");
    gen.dispose();
  });

  it("正常フロー: upload → queued → running(3/6) → done", async () => {
    const root = makeContainer();
    const polls = [
      { job_id: "j1", status: "queued", step: 0, total: 6, error: null },
      { job_id: "j1", status: "running", step: 3, total: 6, error: null },
      { job_id: "j1", status: "done", step: 6, total: 6, error: null },
    ];
    const seen = [];
    const get = vi.fn(async (url) => {
      if (url === BASE) return { ok: true, data: { available: true, model: "gemini" } };
      const next = polls.shift();
      seen.push(url);
      return { ok: true, data: next };
    });
    const upload = vi.fn(async () => ({ ok: true, data: { job_id: "j1" } }));
    const onDone = vi.fn();
    const gen = createAvatarGenerator(root, {
      persona: "herta",
      get,
      upload,
      wait: async () => {},
      onDone,
    });
    await gen.ready;
    setFile(root.querySelector("input"), new File(["x"], "a.png", { type: "image/png" }));
    root.querySelector("button").click();
    await flush();

    expect(upload).toHaveBeenCalledTimes(1);
    expect(upload.mock.calls[0][0]).toBe(BASE);
    expect(seen).toEqual([`${BASE}/j1`, `${BASE}/j1`, `${BASE}/j1`]);
    expect(root.querySelector("p.muted, p.err").textContent).toBe("アバターを更新した");
    expect(onDone).toHaveBeenCalledTimes(1);
    expect(root.querySelector("button").disabled).toBe(false);
    expect(root.querySelector("input").disabled).toBe(false);
    gen.dispose();
  });

  it("failed 応答は err 表示・onDone は呼ばれない・button は戻る", async () => {
    const root = makeContainer();
    const get = vi.fn(async (url) => {
      if (url === BASE) return { ok: true, data: { available: true, model: "gemini" } };
      return { ok: true, data: { job_id: "j1", status: "failed", step: 2, total: 6, error: "画像が読めない" } };
    });
    const upload = vi.fn(async () => ({ ok: true, data: { job_id: "j1" } }));
    const onDone = vi.fn();
    const gen = createAvatarGenerator(root, {
      persona: "herta",
      get,
      upload,
      wait: async () => {},
      onDone,
    });
    await gen.ready;
    setFile(root.querySelector("input"), new File(["x"], "a.png", { type: "image/png" }));
    root.querySelector("button").click();
    await flush();

    const status = root.querySelector("p.err");
    expect(status).not.toBeNull();
    expect(status.textContent).toBe("画像が読めない");
    expect(onDone).not.toHaveBeenCalled();
    expect(root.querySelector("button").disabled).toBe(false);
    gen.dispose();
  });

  it("upload が !ok（409）なら error 表示・ポーリングしない", async () => {
    const root = makeContainer();
    const get = vi.fn(async () => ({ ok: true, data: { available: true, model: "gemini" } }));
    const upload = vi.fn(async () => ({ ok: false, status: 409, error: "生成中だ" }));
    const gen = createAvatarGenerator(root, { persona: "herta", get, upload, wait: async () => {} });
    await gen.ready;
    setFile(root.querySelector("input"), new File(["x"], "a.png", { type: "image/png" }));
    root.querySelector("button").click();
    await flush();

    expect(root.querySelector("p.err").textContent).toBe("生成中だ");
    expect(get).toHaveBeenCalledTimes(1);
    expect(root.querySelector("button").disabled).toBe(false);
    gen.dispose();
  });

  it("ポーリング中の 404 は指定文言の err で停止する", async () => {
    const root = makeContainer();
    let polls = 0;
    const get = vi.fn(async (url) => {
      if (url === BASE) return { ok: true, data: { available: true, model: "gemini" } };
      polls++;
      return { ok: false, status: 404, error: "not found" };
    });
    const upload = vi.fn(async () => ({ ok: true, data: { job_id: "j1" } }));
    const gen = createAvatarGenerator(root, {
      persona: "herta",
      get,
      upload,
      wait: async () => {},
    });
    await gen.ready;
    setFile(root.querySelector("input"), new File(["x"], "a.png", { type: "image/png" }));
    root.querySelector("button").click();
    await flush();

    expect(polls).toBe(1);
    expect(root.querySelector("p.err").textContent).toBe(
      "生成ジョブが見つからない（サーバが再起動した？）",
    );
    expect(root.querySelector("button").disabled).toBe(false);
    gen.dispose();
  });

  it("dispose 後はポーリングで get が追加で呼ばれない", async () => {
    const root = makeContainer();
    let releaseWait;
    const wait = vi.fn(
      () =>
        new Promise((r) => {
          releaseWait = r;
        }),
    );
    let polls = 0;
    const get = vi.fn(async (url) => {
      if (url === BASE) return { ok: true, data: { available: true, model: "gemini" } };
      polls++;
      return { ok: true, data: { job_id: "j1", status: "queued", step: 0, total: 6, error: null } };
    });
    const upload = vi.fn(async () => ({ ok: true, data: { job_id: "j1" } }));
    const gen = createAvatarGenerator(root, { persona: "herta", get, upload, wait });
    await gen.ready;
    setFile(root.querySelector("input"), new File(["x"], "a.png", { type: "image/png" }));
    root.querySelector("button").click();
    await flush();
    releaseWait();
    await flush();
    expect(polls).toBe(1);

    gen.dispose();
    releaseWait();
    await flush();
    expect(polls).toBe(1);
    expect(wait).toHaveBeenCalledTimes(2);
  });
});
