import { afterEach, describe, expect, it, vi } from "vitest";

import { audioSrc, emotionLabel, loadMedia, mouthReader } from "./media.js";

describe("audioSrc", () => {
  it("base64 があれば data URL を作る", () => {
    expect(audioSrc({ audio_base64: "AAA", format: "wav" })).toBe("data:audio/wav;base64,AAA");
  });

  it("format が無ければ wav とみなす", () => {
    expect(audioSrc({ audio_base64: "AAA" })).toBe("data:audio/wav;base64,AAA");
  });

  it("base64 が無ければ audio_url を使う", () => {
    expect(audioSrc({ audio_url: "/api/tts/herta/cache/x.wav" })).toBe("/api/tts/herta/cache/x.wav");
  });

  it("どちらも無ければ null", () => {
    expect(audioSrc({})).toBeNull();
    expect(audioSrc(null)).toBeNull();
  });

  // base64 が優先。両方あるときサーバーは URL も返すが、既に手元にある音を
  // 取りに行かせない（キャッシュ HIT の意味が消える）。
  it("両方あるときは base64 を優先する", () => {
    expect(audioSrc({ audio_base64: "AAA", audio_url: "/x.wav" })).toContain("base64");
  });
});

describe("emotionLabel", () => {
  it("感情はそのまま出す", () => {
    expect(emotionLabel("happy")).toBe("happy");
  });

  it("未指定は既定と書く", () => {
    expect(emotionLabel("")).toBe("（既定）");
    expect(emotionLabel(null)).toBe("（既定）");
  });
});

// ---- 器（モック 404–416行の規則） ----
// ここから下は実マウント。ensurePersona が /api/personas を踏むので fetch を差す。
function json(body) {
  return { ok: true, status: 200, statusText: "OK", text: async () => JSON.stringify(body) };
}

function notFound() {
  return {
    ok: false,
    status: 404,
    statusText: "Not Found",
    text: async () => JSON.stringify({ error: { message: "Avatar pack not found" } }),
  };
}

function stubFetch() {
  return vi.fn(async (url) => {
    const u = String(url);
    if (u === "/api/personas") return json({ personas: ["herta"] });
    if (u.includes("/avatar/manifest")) return notFound();
    if (u.endsWith("/avatar/generate")) return json({ available: false, model: "" });
    if (u.includes("/api/v2/overview/")) return json({ context: { emotion: "happy" } });
    return json({});
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

async function mount(ctx) {
  vi.stubGlobal("fetch", stubFetch());
  const root = document.createElement("div");
  document.body.append(root);
  await loadMedia(root, ctx);
  return root;
}

describe("面は .card（見出し h3）", () => {
  it("読み上げとアバターが別々の .card。.glass を直に敷かない", async () => {
    const root = await mount();
    const cards = [...root.querySelectorAll("section.card")];
    expect(cards.map((c) => c.querySelector("h3").textContent)).toEqual(["読み上げ", "アバター"]);
    expect(root.querySelector(".glass")).toBeNull();
  });

  it("画面全体は h2（タブ名）", async () => {
    const root = await mount();
    expect(root.querySelector("h2").textContent).toBe("メディア — ヘルタ");
  });
});

describe("入力欄は .chat-input の器の中（UA 既定の箱を見せない）", () => {
  it("textarea は .chat-input の中にあり、.composer-input を持つ", async () => {
    const root = await mount();
    const box = root.querySelector(".chat-input");
    expect(box).not.toBeNull();
    const ta = box.querySelector("textarea");
    expect(ta).not.toBeNull();
    expect(ta.classList.contains("composer-input")).toBe(true);
  });
});

describe("操作は .actions に並べた button.btn", () => {
  it("読み上げは button.btn。素の button を出さない", async () => {
    const root = await mount();
    const btn = root.querySelector(".actions button");
    expect(btn).not.toBeNull();
    expect(btn.classList.contains("btn")).toBe(true);
    expect(btn.textContent).toBe("読み上げ");
    expect(root.querySelector("button:not(.btn)")).toBeNull();
  });
});

describe("アバターはステージ（manifest 未設定なら静止画 fallback）", () => {
  it("avatar/manifest を読み、未設定なら fallback を出す", async () => {
    const root = await mount();
    await new Promise((r) => setTimeout(r, 0));
    expect(root.querySelector(".avatar-stage")).not.toBeNull();
    expect(root.querySelector(".avatar-stage-fallback")).not.toBeNull();
    expect(root.querySelector(".avatar-stage-status").textContent).toContain("アバター未設定");
    expect(root.querySelector("a[href*=\"/avatar/model\"]")).toBeNull();
  });

  it("ctx.onLeave に dispose が登録され、呼ぶとステージが外れる", async () => {
    let leave = null;
    const root = await mount({ onLeave: (fn) => { leave = fn; } });
    expect(typeof leave).toBe("function");
    expect(root.querySelector(".avatar-stage")).not.toBeNull();
    expect(() => leave()).not.toThrow();
    expect(root.querySelector(".avatar-stage")).toBeNull();
    expect(() => leave()).not.toThrow();
  });
});

describe("mouthReader", () => {
  function b64Wav(seconds, fn, sampleRate = 8000) {
    const frames = Math.round(seconds * sampleRate);
    const buf = new ArrayBuffer(44 + frames * 2);
    const dv = new DataView(buf);
    const u8 = new Uint8Array(buf);
    const str = (off, s) => {
      for (let i = 0; i < s.length; i++) u8[off + i] = s.charCodeAt(i);
    };
    str(0, "RIFF");
    dv.setUint32(4, 36 + frames * 2, true);
    str(8, "WAVE");
    str(12, "fmt ");
    dv.setUint32(16, 16, true);
    dv.setUint16(20, 1, true);
    dv.setUint16(22, 1, true);
    dv.setUint32(24, sampleRate, true);
    dv.setUint32(28, sampleRate * 2, true);
    dv.setUint16(32, 2, true);
    dv.setUint16(34, 16, true);
    str(36, "data");
    dv.setUint32(40, frames * 2, true);
    for (let i = 0; i < frames; i++) {
      const v = fn(i / sampleRate);
      dv.setInt16(44 + i * 2, Math.round(Math.max(-1, Math.min(1, v)) * 32767), true);
    }
    let s = "";
    for (const b of u8) s += String.fromCharCode(b);
    return btoa(s);
  }

  it("WAV の振幅を audio.currentTime で引く", () => {
    const audio_base64 = b64Wav(1.0, (t) => (t >= 0.5 ? 0.8 * Math.sin(2 * Math.PI * 440 * t) : 0));
    const audio = { currentTime: 0.7 };
    const read = mouthReader({ audio_base64 }, audio);
    expect(typeof read).toBe("function");
    expect(read()).toBeGreaterThan(0.5);
    audio.currentTime = 0.1;
    expect(read()).toBe(0);
  });

  it("audio_base64 が無ければ null", () => {
    expect(mouthReader({ audio_url: "/x.wav" }, { currentTime: 0 })).toBeNull();
    expect(mouthReader(null, null)).toBeNull();
  });
});
