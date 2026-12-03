import { describe, expect, it } from "vitest";

import { audioSrc, avatarQuery, emotionLabel } from "./media.js";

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

describe("avatarQuery", () => {
  it("名前が無ければ空", () => {
    expect(avatarQuery("")).toBe("");
    expect(avatarQuery()).toBe("");
  });

  it("名前はエスケープする", () => {
    expect(avatarQuery("a b.vrm")).toBe("?name=a+b.vrm");
    expect(avatarQuery("a&b=1")).toContain("%26");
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
