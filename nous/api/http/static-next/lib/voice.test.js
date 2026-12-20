import { describe, expect, it, vi } from "vitest";
import {
  audioSrc,
  chunkSrc,
  clampVolume,
  createPlayedStore,
  createPlayer,
  createVoiceConfig,
  parseTtsEvent,
  shouldAutoPlay,
  speechText,
  stripForSpeech,
} from "./voice.js";

describe("stripForSpeech", () => {
  it("Markdown の記号を落とす", () => {
    expect(stripForSpeech("**強い** と _弱い_")).toBe("強い と 弱い");
  });

  it("コードブロックは読まない", () => {
    expect(stripForSpeech("前\n```js\nconst x = 1;\n```\n後")).toBe("前\n\n後");
  });

  it("インラインコードは中身だけ残す", () => {
    expect(stripForSpeech("`nous recall` が動く")).toBe("nous recall が動く");
  });

  it("リンクは文字だけ残す", () => {
    expect(stripForSpeech("[ここ](https://example.com/a?b=c) を見て")).toBe("ここ を見て");
  });

  it("time_context は読ませない（時刻を音声で読み上げても意味がない）", () => {
    expect(stripForSpeech("<time_context>2026-12-03</time_context>本文")).toBe("本文");
  });

  it("見出しと箇条書きの記号を落とす", () => {
    expect(stripForSpeech("## 見出し\n- 一項目\n- 二項目")).toBe("見出し\n一項目\n二項目");
  });

  it("null / undefined で落ちない", () => {
    expect(stripForSpeech(null)).toBe("");
    expect(stripForSpeech(undefined)).toBe("");
  });
});

describe("speechText", () => {
  it("記号だけなら null（無音の合成を投げない）", () => {
    expect(speechText("**")).toBeNull();
    expect(speechText("")).toBeNull();
    expect(speechText("   ")).toBeNull();
  });

  it("本文があれば整形して返す", () => {
    expect(speechText("**やあ**")).toBe("やあ");
  });
});

describe("shouldAutoPlay", () => {
  it("voice_enabled と voice_auto_play の両方が要る", () => {
    expect(shouldAutoPlay({ voice_enabled: true, voice_auto_play: true })).toBe(true);
    expect(shouldAutoPlay({ voice_enabled: true, voice_auto_play: false })).toBe(false);
    expect(shouldAutoPlay({ voice_enabled: false, voice_auto_play: true })).toBe(false);
  });

  it("設定が無ければ読まない", () => {
    expect(shouldAutoPlay(null)).toBe(false);
    expect(shouldAutoPlay(undefined)).toBe(false);
    expect(shouldAutoPlay({})).toBe(false);
  });
});

describe("clampVolume", () => {
  it("0〜1 に丸める", () => {
    expect(clampVolume(0.5)).toBe(0.5);
    expect(clampVolume(-1)).toBe(0);
    expect(clampVolume(2)).toBe(1);
  });

  it("壊れた値は 1.0（無音にしない）", () => {
    expect(clampVolume(undefined)).toBe(1.0);
    expect(clampVolume("abc")).toBe(1.0);
    expect(clampVolume(NaN)).toBe(1.0);
  });

  it("文字列の数値は受ける", () => {
    expect(clampVolume("0.3")).toBe(0.3);
  });
});

describe("createVoiceConfig", () => {
  it("同じペルソナでは1度しか取りに行かない", async () => {
    const get = vi.fn().mockResolvedValue({ ok: true, data: { voice_enabled: true } });
    const cfg = createVoiceConfig(get, "herta");

    await cfg.load();
    await cfg.load();

    expect(get).toHaveBeenCalledTimes(1);
  });

  it("ペルソナが変われば取り直す", async () => {
    const get = vi.fn().mockResolvedValue({ ok: true, data: {} });
    const a = createVoiceConfig(get, "herta");
    await a.load();

    const b = createVoiceConfig(get, "raurau");
    await b.load();

    expect(get).toHaveBeenCalledTimes(2);
    expect(get.mock.calls[1][0]).toContain("raurau");
  });

  it("invalidate の次は取り直す（設定を保存した直後のため）", async () => {
    const get = vi.fn().mockResolvedValue({ ok: true, data: {} });
    const cfg = createVoiceConfig(get, "herta");
    await cfg.load();
    cfg.invalidate();
    await cfg.load();

    expect(get).toHaveBeenCalledTimes(2);
  });

  it("取得に失敗したら null を返し、次の機会に再試行する", async () => {
    const get = vi.fn().mockResolvedValue({ ok: false, error: "boom" });
    const cfg = createVoiceConfig(get, "herta");

    expect(await cfg.load()).toBeNull();
    await cfg.load();

    expect(get).toHaveBeenCalledTimes(2);
  });
});

describe("parseTtsEvent", () => {
  it("tts_chunk を解釈する", () => {
    expect(parseTtsEvent('data: {"type":"tts_chunk","seq":0,"audio_base64":"AAA"}')).toEqual({
      type: "tts_chunk",
      seq: 0,
      audio_base64: "AAA",
    });
  });

  it("空行と data: 以外は null", () => {
    expect(parseTtsEvent("")).toBeNull();
    expect(parseTtsEvent(": keep-alive")).toBeNull();
    expect(parseTtsEvent("event: ping")).toBeNull();
  });

  it("壊れた JSON は null（1行で全体を止めない）", () => {
    expect(parseTtsEvent("data: {oops")).toBeNull();
  });

  it("知らない type は null", () => {
    expect(parseTtsEvent('data: {"type":"unknown"}')).toBeNull();
  });
});

describe("chunkSrc", () => {
  it("wav の data URL にする", () => {
    expect(chunkSrc("AAA")).toBe("data:audio/wav;base64,AAA");
  });

  it("空なら null", () => {
    expect(chunkSrc("")).toBeNull();
    expect(chunkSrc(null)).toBeNull();
  });
});

/** ended を手で発火できる偽 Audio。`makeAudio` に差し込んで順序を見る。 */
function fakeAudio({ rejectPlay = false } = {}) {
  const made = [];
  const makeAudio = (src) => {
    const listeners = {};
    const audio = {
      src,
      volume: 1,
      played: false,
      paused: false,
      addEventListener: (name, fn) => {
        listeners[name] = fn;
      },
      play() {
        this.played = true;
        return rejectPlay ? Promise.reject(new Error("blocked")) : Promise.resolve();
      },
      pause() {
        this.paused = true;
      },
      finish() {
        listeners.ended?.();
      },
    };
    made.push(audio);
    return audio;
  };
  return { makeAudio, made };
}

const tick = () => new Promise((r) => setTimeout(r, 0));
const settles = (p) => Promise.race([p.then(() => true), tick().then(() => false)]);

describe("createPlayer", () => {
  it("push した順に1つずつ鳴らす（重ならない）", async () => {
    const { makeAudio, made } = fakeAudio();
    const player = createPlayer({ makeAudio });

    player.push("a.wav");
    await tick();
    player.push("b.wav");
    await tick();

    expect(made.map((a) => a.src)).toEqual(["a.wav"]);
    made[0].finish();
    await tick();
    expect(made.map((a) => a.src)).toEqual(["a.wav", "b.wav"]);
  });

  it("後から届いた chunk も鳴らす（ストリーミング）", async () => {
    const { makeAudio, made } = fakeAudio();
    const player = createPlayer({ makeAudio });

    player.push("a.wav");
    await tick();
    made[0].finish();
    await tick();
    // 全部鳴り終わった後で届く
    player.push("b.wav");
    await tick();

    expect(made.map((a) => a.src)).toEqual(["a.wav", "b.wav"]);
  });

  it("close で終わる", async () => {
    const { makeAudio, made } = fakeAudio();
    const player = createPlayer({ makeAudio });
    player.push("a.wav");
    player.close();
    await tick();
    made[0].finish();

    await expect(player.finished).resolves.toBeUndefined();
  });

  it("stop で今のを止め、以降を捨てる", async () => {
    const { makeAudio, made } = fakeAudio();
    const player = createPlayer({ makeAudio });
    player.push("a.wav");
    player.push("b.wav");
    await tick();

    player.stop();
    made[0].finish();
    await tick();

    expect(made[0].paused).toBe(true);
    expect(made.map((a) => a.src)).toEqual(["a.wav"]);
  });

  it("play が reject したら黙って諦め、close 前でも finished が解決する", async () => {
    const { makeAudio, made } = fakeAudio({ rejectPlay: true });
    const player = createPlayer({ makeAudio });
    player.push("a.wav");
    player.push("b.wav");

    expect(await settles(player.finished)).toBe(true);
    expect(made.map((a) => a.src)).toEqual(["a.wav"]);

    // 以後 push した chunk は鳴らない。
    player.push("c.wav");
    await tick();
    expect(made.map((a) => a.src)).toEqual(["a.wav"]);
  });

  it("stop でも finished が解決する（ended が来ない）", async () => {
    const { makeAudio, made } = fakeAudio();
    const player = createPlayer({ makeAudio });
    player.push("a.wav");
    await tick();
    player.stop();

    expect(await settles(player.finished)).toBe(true);
    expect(made.map((a) => a.src)).toEqual(["a.wav"]);
  });

  it("音量を反映する", async () => {
    const { makeAudio, made } = fakeAudio();
    const player = createPlayer({ makeAudio, volume: 0.4 });
    player.push("a.wav");
    await tick();
    expect(made[0].volume).toBe(0.4);
  });
});

describe("audioSrc", () => {
  it("audio_base64 は data URL にする", () => {
    expect(audioSrc({ audio_base64: "AAA", format: "wav" })).toBe("data:audio/wav;base64,AAA");
  });

  it("format が無ければ wav 扱い", () => {
    expect(audioSrc({ audio_base64: "AAA" })).toBe("data:audio/wav;base64,AAA");
  });

  it("base64 が無ければ audio_url を使う", () => {
    expect(audioSrc({ audio_url: "/api/tts/herta/cache/x.wav" })).toBe("/api/tts/herta/cache/x.wav");
  });

  it("空・null は null", () => {
    expect(audioSrc({})).toBeNull();
    expect(audioSrc(null)).toBeNull();
  });

  it("base64 と url の両方なら base64 を優先する", () => {
    expect(audioSrc({ audio_base64: "AAA", audio_url: "/x.wav" })).toContain("base64");
  });
});

describe("createPlayedStore", () => {
  const fakeStorage = () => {
    const map = new Map();
    return {
      getItem: (k) => (map.has(k) ? map.get(k) : null),
      setItem: (k, v) => map.set(k, String(v)),
      dump: () => map.get("nous.tts.played"),
    };
  };

  it("mark した id は has で true になる", () => {
    const st = fakeStorage();
    const played = createPlayedStore(st);
    expect(played.has("m1")).toBe(false);
    played.mark("m1");
    expect(played.has("m1")).toBe(true);
    expect(JSON.parse(st.dump())).toEqual(["m1"]);
  });

  it("同じ id を重複して mark しない", () => {
    const st = fakeStorage();
    const played = createPlayedStore(st);
    played.mark("m1");
    played.mark("m1");
    expect(JSON.parse(st.dump())).toEqual(["m1"]);
  });

  it("500 件を超えたら古い順に捨てる", () => {
    const st = fakeStorage();
    const played = createPlayedStore(st);
    for (let i = 0; i < 501; i++) played.mark("m" + i);
    const ids = JSON.parse(st.dump());
    expect(ids).toHaveLength(500);
    expect(ids[0]).toBe("m1");
    expect(played.has("m0")).toBe(false);
    expect(played.has("m500")).toBe(true);
  });

  it("壊れた JSON は空として扱う", () => {
    const st = fakeStorage();
    st.setItem("nous.tts.played", "{oops");
    const played = createPlayedStore(st);
    expect(played.has("m1")).toBe(false);
    played.mark("m1");
    expect(played.has("m1")).toBe(true);
  });

  it("storage が無い・setItem が投げても落ちず、メモリで重複を止める", () => {
    const none = createPlayedStore(null);
    expect(none.has("m1")).toBe(false);
    expect(() => none.mark("m1")).not.toThrow();
    expect(none.has("m1")).toBe(true);
    const broken = createPlayedStore({
      getItem: () => "[]",
      setItem: () => {
        throw new Error("quota");
      },
    });
    expect(() => broken.mark("m1")).not.toThrow();
    expect(broken.has("m1")).toBe(true);
  });

  it("localStorage ゲッターが投げても落ちず、メモリで重複を止める", () => {
    const desc = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      get() {
        throw new Error("denied");
      },
    });
    try {
      const played = createPlayedStore();
      expect(played.has("g1")).toBe(false);
      expect(() => played.mark("g1")).not.toThrow();
      expect(played.has("g1")).toBe(true);
    } finally {
      if (desc) Object.defineProperty(globalThis, "localStorage", desc);
      else delete globalThis.localStorage;
    }
  });
});
