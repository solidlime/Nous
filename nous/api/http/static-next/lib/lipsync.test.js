import { describe, expect, it } from "vitest";

import { createMouthEnvelope, wavToMono } from "./lipsync.js";

function base64Of(bytes) {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s);
}

function pcm16Wav(samples, sampleRate = 8000, channels = 1) {
  const frameCount = samples.length / channels;
  const dataBytes = samples.length * 2;
  const buf = new ArrayBuffer(44 + dataBytes);
  const dv = new DataView(buf);
  const u8 = new Uint8Array(buf);
  const str = (off, s) => {
    for (let i = 0; i < s.length; i++) u8[off + i] = s.charCodeAt(i);
  };
  str(0, "RIFF");
  dv.setUint32(4, 36 + dataBytes, true);
  str(8, "WAVE");
  str(12, "fmt ");
  dv.setUint32(16, 16, true);
  dv.setUint16(20, 1, true);
  dv.setUint16(22, channels, true);
  dv.setUint32(24, sampleRate, true);
  dv.setUint32(28, sampleRate * channels * 2, true);
  dv.setUint16(32, channels * 2, true);
  dv.setUint16(34, 16, true);
  str(36, "data");
  dv.setUint32(40, dataBytes, true);
  for (let i = 0; i < samples.length; i++) {
    const v = Math.max(-1, Math.min(1, samples[i]));
    dv.setInt16(44 + i * 2, Math.round(v * 32767), true);
  }
  return { bytes: u8, sampleRate, frameCount };
}

function buildWav(seconds, fn, sampleRate = 8000, channels = 1) {
  const frames = Math.round(seconds * sampleRate);
  const samples = new Float32Array(frames * channels);
  for (let i = 0; i < frames; i++) {
    const v = fn(i / sampleRate);
    for (let c = 0; c < channels; c++) samples[i * channels + c] = v;
  }
  return base64Of(pcm16Wav(samples, sampleRate, channels).bytes);
}

function halfSilenceHalfSine(channels = 1) {
  return buildWav(
    1.0,
    (t) => (t >= 0.5 ? 0.8 * Math.sin(2 * Math.PI * 440 * t) : 0),
    8000,
    channels,
  );
}

describe("createMouthEnvelope", () => {
  it("無音 WAV は null", () => {
    expect(createMouthEnvelope(buildWav(0.5, () => 0))).toBeNull();
  });

  it("前半無音・後半 sine のエンベロープが時刻どおりに開く", () => {
    const env = createMouthEnvelope(halfSilenceHalfSine());
    expect(env).not.toBeNull();
    expect(env.fps).toBe(60);
    expect(env.duration).toBeCloseTo(1.0, 2);
    expect(env.levelAt(0.1)).toBe(0);
    expect(env.levelAt(0.7)).toBeGreaterThan(0.5);
    expect(env.levelAt(1.2)).toBe(0);
    expect(env.levelAt(-1)).toBe(0);
    expect(env.levelAt(Number.NaN)).toBe(0);
  });

  it("stereo WAV でも mono と同じく動く", () => {
    const env = createMouthEnvelope(halfSilenceHalfSine(2));
    expect(env).not.toBeNull();
    expect(env.levelAt(0.1)).toBe(0);
    expect(env.levelAt(0.7)).toBeGreaterThan(0.5);
  });

  it("不正 base64 / 非 WAV / 空は null", () => {
    expect(createMouthEnvelope("")).toBeNull();
    expect(createMouthEnvelope(null)).toBeNull();
    expect(createMouthEnvelope("!!!!not base64!!!!")).toBeNull();
    expect(createMouthEnvelope(base64Of(new Uint8Array([1, 2, 3, 4])))).toBeNull();
  });
});

describe("wavToMono", () => {
  it("16bit PCM を -1..1 の mono に変換する", () => {
    const { bytes, sampleRate } = pcm16Wav(new Float32Array([0.5, -0.5]), 8000);
    const out = wavToMono(bytes);
    expect(out.sampleRate).toBe(8000);
    expect(out.samples.length).toBe(2);
    expect(out.samples[0]).toBeCloseTo(0.5, 2);
    expect(out.samples[1]).toBeCloseTo(-0.5, 2);
  });

  it("壊れた入力で例外を投げず null", () => {
    expect(wavToMono(new Uint8Array([0, 1, 2]))).toBeNull();
    expect(wavToMono(null)).toBeNull();
  });
});
