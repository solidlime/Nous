import { describe, expect, it, vi } from "vitest";
import {
  clampSpeed,
  createChibiTts,
  encodeWavPcm16,
  resolveVoiceName,
  splitSentences,
  toDataUrl,
} from "./chibi-tts.js";

const textOf = (u8) => new TextDecoder().decode(u8);

describe("encodeWavPcm16", () => {
  it("RIFF/WAVE ヘッダとモノラル16bit PCM を書く", () => {
    const wav = encodeWavPcm16(new Float32Array([0, 0.5, -0.25]), 24000);
    const view = new DataView(wav.buffer);
    expect(textOf(wav.subarray(0, 4))).toBe("RIFF");
    expect(view.getUint32(4, true)).toBe(36 + 6);
    expect(textOf(wav.subarray(8, 16))).toBe("WAVEfmt ");
    expect(view.getUint16(20, true)).toBe(1);
    expect(view.getUint16(22, true)).toBe(1);
    expect(view.getUint32(24, true)).toBe(24000);
    expect(view.getUint32(28, true)).toBe(48000);
    expect(view.getUint16(32, true)).toBe(2);
    expect(view.getUint16(34, true)).toBe(16);
    expect(textOf(wav.subarray(36, 40))).toBe("data");
    expect(view.getUint32(40, true)).toBe(6);
    expect(view.getInt16(44, true)).toBe(0);
    expect(view.getInt16(46, true)).toBe(Math.round(0.5 * 32767));
    expect(view.getInt16(48, true)).toBe(Math.round(-0.25 * 32767));
  });

  it("[-1,1] の外は clamp する", () => {
    const wav = encodeWavPcm16(new Float32Array([2, -2]), 24000);
    const view = new DataView(wav.buffer);
    expect(view.getInt16(44, true)).toBe(32767);
    expect(view.getInt16(46, true)).toBe(-32767);
  });
});

describe("toDataUrl", () => {
  it("data:audio/wav;base64 にする", () => {
    const wav = encodeWavPcm16(new Float32Array([0, 1]), 24000);
    const url = toDataUrl(wav);
    expect(url.startsWith("data:audio/wav;base64,")).toBe(true);
    const bin = atob(url.slice("data:audio/wav;base64,".length));
    expect(bin.length).toBe(wav.length);
    expect(bin.charCodeAt(0)).toBe(wav[0]);
  });
});

describe("resolveVoiceName", () => {
  it("voices にあればそれを返す", () => {
    expect(resolveVoiceName(["yamato", "mio", "herta"], "mio")).toBe("mio");
  });

  it("未知なら herta、herta が無ければ先頭に落とす", () => {
    expect(resolveVoiceName(["yamato", "mio", "herta"], "nope")).toBe("herta");
    expect(resolveVoiceName(["yamato", "mio", "herta"], undefined)).toBe("herta");
    expect(resolveVoiceName(["yamato", "mio"], "nope")).toBe("yamato");
    expect(resolveVoiceName(["yamato"], undefined)).toBe("yamato");
  });
});

describe("splitSentences", () => {
  it("日本語の複数文に分ける", () => {
    expect(splitSentences("こんにちは。元気ですか？テスト！")).toEqual([
      "こんにちは。",
      "元気ですか？",
      "テスト！",
    ]);
  });

  it("空文字なら空配列", () => {
    expect(splitSentences("")).toEqual([]);
  });
});

describe("clampSpeed", () => {
  it("0.25..4.0 に clamp し、NaN は 1", () => {
    expect(clampSpeed(1)).toBe(1);
    expect(clampSpeed(0)).toBe(0.25);
    expect(clampSpeed(99)).toBe(4.0);
    expect(clampSpeed(NaN)).toBe(1);
    expect(clampSpeed(undefined)).toBe(1.0);
  });
});

function fakeEnv({ voices = ["yamato", "mio", "herta"], speak, loadYomi, loadTts } = {}) {
  let fetches = 0;
  const fetchImpl = vi.fn(async (url) => {
    fetches += 1;
    const u = String(url);
    if (u.endsWith("words.tsv")) {
      return { ok: true, status: 200, text: async () => "yomi\t読み\n" };
    }
    return { ok: true, status: 200, arrayBuffer: async () => new ArrayBuffer(4) };
  });
  const speaker = {
    voices,
    speak:
      speak ||
      vi.fn(() => ({ audio: new Float32Array([0.5]), sampleRate: 24000, phonemes: [] })),
  };
  const reader = {};
  const yomi = {
    load: loadYomi || vi.fn(async () => reader),
  };
  const tts = {
    load: loadTts || vi.fn(async () => speaker),
  };
  const importModules = vi.fn(async () => ({ yomi, tts }));
  return { fetchImpl, importModules, speaker, yomi, tts, reader, fetches: () => fetches };
}

describe("createChibiTts", () => {
  it("初回だけロードし、文ごとに onChunk を呼ぶ", async () => {
    const env = fakeEnv();
    const chibi = createChibiTts({ base: "http://x/vendor/chibi/", fetchImpl: env.fetchImpl, importModules: env.importModules });
    const chunks = [];

    const n = await chibi.speak("一文目。二文目。", {
      voice: "mio",
      speed: 2,
      onChunk: (src) => chunks.push(src),
    });
    await chibi.speak("三文目。", { voice: "mio", onChunk: (src) => chunks.push(src) });

    expect(n).toBe(2);
    expect(env.importModules).toHaveBeenCalledTimes(1);
    expect(env.fetchImpl).toHaveBeenCalledTimes(3);
    expect(env.fetchImpl.mock.calls.map((c) => String(c[0]))).toContain("http://x/vendor/chibi/models/herta.gguf");
    expect(env.yomi.load).toHaveBeenCalledTimes(1);
    expect(env.tts.load).toHaveBeenCalledTimes(1);
    expect(env.speaker.speak).toHaveBeenCalledWith("一文目。", { voice: "mio", speed: 2 });
    expect(chunks).toHaveLength(3);
    expect(chunks[0].startsWith("data:audio/wav;base64,")).toBe(true);
  });

  it("未知の voice は既定 voice に落ちる", async () => {
    const env = fakeEnv();
    const chibi = createChibiTts({ base: "http://x/vendor/chibi/", fetchImpl: env.fetchImpl, importModules: env.importModules });

    await chibi.speak("あ。", { voice: "nope" });

    expect(env.speaker.speak).toHaveBeenCalledWith("あ。", { voice: "herta", speed: 1 });
  });

  it("文単位の throw を握りつぶして後続を読む", async () => {
    const env = fakeEnv({
      speak: vi.fn((sentence) => {
        if (sentence.startsWith("だめ")) throw new Error("reads Japanese sentences only");
        return { audio: new Float32Array([0.25]), sampleRate: 24000 };
      }),
    });
    const chibi = createChibiTts({ base: "http://x/vendor/chibi/", fetchImpl: env.fetchImpl, importModules: env.importModules });
    const chunks = [];

    const n = await chibi.speak("だめな文。よい文。", { onChunk: (src) => chunks.push(src) });

    expect(n).toBe(1);
    expect(chunks).toHaveLength(1);
  });

  it("空の audio はスキップする", async () => {
    const env = fakeEnv({
      speak: vi.fn(() => ({ audio: new Float32Array(0), sampleRate: 24000 })),
    });
    const chibi = createChibiTts({ base: "http://x/vendor/chibi/", fetchImpl: env.fetchImpl, importModules: env.importModules });
    const chunks = [];

    const n = await chibi.speak("無音。", { onChunk: (src) => chunks.push(src) });

    expect(n).toBe(0);
    expect(chunks).toHaveLength(0);
  });

  it("ロード失敗後はキャッシュを捨てて次回再試行する", async () => {
    let fail = true;
    const reader = {};
    const speaker = { voices: ["yamato"], speak: vi.fn(() => ({ audio: new Float32Array([0.1]), sampleRate: 24000 })) };
    const yomi = { load: vi.fn(async () => reader) };
    const tts = { load: vi.fn(async () => speaker) };
    const importModules = vi.fn(async () => {
      if (fail) throw new Error("network down");
      return { yomi, tts };
    });
    const fetchImpl = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () => "",
      arrayBuffer: async () => new ArrayBuffer(4),
    }));
    const chibi = createChibiTts({ base: "http://x/vendor/chibi/", fetchImpl, importModules });

    await expect(chibi.speak("あ。")).rejects.toThrow("network down");
    fail = false;
    expect(await chibi.speak("あ。")).toBe(1);
    expect(importModules).toHaveBeenCalledTimes(2);
  });
});

