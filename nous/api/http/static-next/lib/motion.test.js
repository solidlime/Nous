// @vitest-environment node
import { describe, expect, it } from "vitest";

import { EMOTION_IDS } from "./avatar-stage.js";
import { EMOTION_MOTIONS, MOTIONS, createMotionPlayer, motionForEmotion } from "./motion.js";

const sample = (name, n = 40) => {
  const out = [];
  for (let i = 0; i <= n; i++) out.push(MOTIONS[name].params(i / n));
  return out;
};

const range = (frames, key) => {
  let min = Infinity;
  let max = -Infinity;
  for (const f of frames) {
    const v = f[key] ?? 0;
    min = Math.min(min, v);
    max = Math.max(max, v);
  }
  return { min, max };
};

describe("motion", () => {
  it("全モーションが t=0 と t=1 で 0 に戻り、中間で params か camera が非ゼロになる", () => {
    for (const [name, def] of Object.entries(MOTIONS)) {
      expect(def.duration, name).toBeGreaterThan(0);
      for (const t of [0, 1]) {
        for (const [k, v] of Object.entries(def.params(t))) {
          expect(Math.abs(v), `${name}@${t} ${k}`).toBeLessThan(1e-9);
        }
        if (def.camera) {
          for (const [k, v] of Object.entries(def.camera(t))) {
            expect(Math.abs(v), `${name}@${t} camera ${k}`).toBeLessThan(1e-9);
          }
        }
      }
      const frames = sample(name);
      const anyParams = frames.some((f) =>
        Object.values(f).some((v) => Math.abs(v) > 0.05),
      );
      const anyCamera = def.camera
        ? Array.from({ length: 41 }, (_, i) => def.camera(i / 40)).some((c) =>
            Object.values(c).some((v) => Math.abs(v) > 0.05),
          )
        : false;
      expect(anyParams || anyCamera, name).toBe(true);
    }
  });

  it("全パラメータが有限で控えめな範囲に収まる", () => {
    for (const name of Object.keys(MOTIONS)) {
      for (const frame of sample(name)) {
        for (const [k, v] of Object.entries(frame)) {
          expect(Number.isFinite(v), `${name} ${k}`).toBe(true);
          let limit = 1.2;
          if (k.startsWith("ParamArm")) limit = 1;
          else if (k.startsWith("ParamAngle") || k.startsWith("ParamBodyAngleY")) limit = 30;
          else if (k.startsWith("ParamBodyAngleZ")) limit = 12;
          expect(Math.abs(v), `${name} ${k}`).toBeLessThanOrEqual(limit);
        }
      }
    }
  });

  it("nod は ParamAngleY が負に 2 拍振れ、体と前髪も連動する", () => {
    const frames = sample("nod");
    const y = range(frames, "ParamAngleY");
    expect(y.min).toBeLessThan(-3);
    expect(y.max).toBeLessThanOrEqual(1e-9);
    // 2 拍: 負のピークが 2 回
    let peaks = 0;
    for (let i = 1; i < frames.length - 1; i++) {
      const a = frames[i - 1].ParamAngleY;
      const b = frames[i].ParamAngleY;
      const c = frames[i + 1].ParamAngleY;
      if (b < a && b <= c && b < -2) peaks++;
    }
    expect(peaks).toBeGreaterThanOrEqual(2);
    expect(range(frames, "ParamBodyAngleY").min).toBeLessThan(-0.1);
    expect(range(frames, "ParamHairFront").min).toBeLessThan(-0.1);
  });

  it("shake は ParamAngleX が正負に振れ、横髪が逆方向に連動する", () => {
    const frames = sample("shake");
    const x = range(frames, "ParamAngleX");
    expect(x.max).toBeGreaterThan(2);
    expect(x.min).toBeLessThan(-2);
    const hair = range(frames, "ParamHairSide1");
    expect(hair.max).toBeGreaterThan(0.1);
    expect(hair.min).toBeLessThan(-0.1);
    const idx = frames.findIndex((f) => (f.ParamAngleX ?? 0) > 2);
    expect(frames[idx].ParamHairSide1).toBeLessThan(0);
  });

  it("tilt は ParamAngleZ が正に上がり、bow は ParamAngleY が深く下がる", () => {
    const tilt = sample("tilt");
    expect(range(tilt, "ParamAngleZ").max).toBeGreaterThan(3);
    expect(range(tilt, "ParamAngleX").max).toBeGreaterThan(0.2);
    const bow = sample("bow");
    expect(range(bow, "ParamAngleY").min).toBeLessThan(-6);
    expect(range(bow, "ParamBodyAngleY").min).toBeLessThan(-0.2);
  });

  it("wave は ParamArmR が正で 3 回振れ、wave_L は左右反転する", () => {
    const frames = sample("wave");
    const r = range(frames, "ParamArmR");
    expect(r.max).toBeLessThanOrEqual(1);
    // 中央（t=0.5）では腕が上がっている
    expect(frames[20].ParamArmR).toBeGreaterThan(0.6);
    // 3 回振れ: 山が 3 つ以上
    let peaks = 0;
    for (let i = 1; i < frames.length - 1; i++) {
      const a = frames[i - 1].ParamArmR ?? 0;
      const b = frames[i].ParamArmR ?? 0;
      const c = frames[i + 1].ParamArmR ?? 0;
      if (b > a && b >= c) peaks++;
    }
    expect(peaks).toBeGreaterThanOrEqual(3);
    expect(frames[20].ParamArmL).toBeLessThan(0);

    const left = sample("wave_L");
    expect(left[20].ParamArmL).toBeGreaterThan(0.6);
    expect(left[20].ParamArmR).toBeLessThan(0);
    const w = frames[10];
    const l = left[10];
    expect(l.ParamArmL).toBeCloseTo(w.ParamArmR, 6);
    expect(l.ParamArmR).toBeCloseTo(w.ParamArmL, 6);
    expect(l.ParamAngleZ ?? 0).toBeCloseTo(-(w.ParamAngleZ ?? 0), 6);
  });

  it("surprise は ParamAngleY が正に一瞬上がり、両腕が開く", () => {
    const frames = sample("surprise");
    expect(range(frames, "ParamAngleY").max).toBeGreaterThan(1);
    expect(range(frames, "ParamArmL").max).toBeGreaterThan(0.05);
    expect(range(frames, "ParamArmR").max).toBeGreaterThan(0.05);
  });

  it("approach は camera で寄り、player.camera が再生中のみ非ゼロを返す", () => {
    const def = MOTIONS.approach;
    expect(def.duration).toBe(2.0);
    for (const t of [0, 1]) {
      const c = def.camera(t);
      expect(Math.abs(c.zoom)).toBeLessThan(1e-9);
      expect(Math.abs(c.panX)).toBeLessThan(1e-9);
      expect(Math.abs(c.panY)).toBeLessThan(1e-9);
    }
    const mid = def.camera(0.5);
    expect(mid.zoom).toBeCloseTo(0.28, 6);
    expect(mid.panX).toBe(0);
    expect(mid.panY).toBeCloseTo(-0.07, 6);

    const p = createMotionPlayer();
    expect(p.camera(0)).toEqual({ zoom: 0, panX: 0, panY: 0 });
    expect(p.play("approach", 0)).toBe(true);
    const c = p.camera(1.0);
    expect(c.zoom).toBeCloseTo(0.28, 6);
    expect(c.panY).toBeCloseTo(-0.07, 6);
    expect(p.camera(2.5)).toEqual({ zoom: 0, panX: 0, panY: 0 });
    p.cancel();
    expect(p.camera(1.0)).toEqual({ zoom: 0, panX: 0, panY: 0 });
  });

  it("camera はモーション差し替えでクロスフェードする（飛ばない）", () => {
    const p = createMotionPlayer();
    p.play("approach", 0);
    p.update(1.0);
    expect(p.camera(1.0).zoom).toBeCloseTo(0.28, 6);
    p.play("nod", 1.0);
    expect(p.camera(1.0).zoom).toBeCloseTo(0.28, 6);
    expect(p.camera(1.06).zoom).toBeCloseTo(0.14, 2);
    expect(p.camera(1.2).zoom).toBe(0);

    const q = createMotionPlayer();
    q.play("nod", 0);
    q.update(0.3);
    q.play("approach", 0.3);
    expect(q.camera(0.3).zoom).toBe(0);
    expect(q.camera(0.8).zoom).toBeGreaterThan(0);
  });

  it("決定的（同入力同出力）", () => {
    for (const name of Object.keys(MOTIONS)) {
      expect(MOTIONS[name].params(0.37)).toEqual(MOTIONS[name].params(0.37));
    }
  });

  it("player は play / update / cancel / 置き換え / 終了を扱う", () => {
    const p = createMotionPlayer();
    expect(p.active(0)).toBeNull();
    expect(p.update(0)).toEqual({});
    expect(p.play("nope", 0)).toBe(false);
    expect(p.active(0)).toBeNull();

    expect(p.play("nod", 10)).toBe(true);
    expect(p.active(10.1)).toBe("nod");
    const mid = p.update(10.1);
    expect(mid.ParamAngleY).toBeLessThan(0);

    // 置き換え
    expect(p.play("tilt", 11)).toBe(true);
    expect(p.active(11.1)).toBe("tilt");
    expect(p.update(11.1).ParamAngleZ).toBeGreaterThan(0);

    // 終了
    const dur = MOTIONS.tilt.duration;
    expect(p.update(11 + dur + 0.01)).toEqual({});
    expect(p.active(11 + dur + 0.01)).toBeNull();
    expect(p.update(11 + dur + 0.02)).toEqual({});

    // cancel
    expect(p.play("shake", 20)).toBe(true);
    p.cancel();
    expect(p.active(20.1)).toBeNull();
    expect(p.update(20.1)).toEqual({});
  });

  it("プロトタイプキーのモーション名・感情名を拒否する", () => {
    const p = createMotionPlayer();
    expect(p.play("constructor", 0)).toBe(false);
    expect(p.play("__proto__", 0)).toBe(false);
    expect(p.active(0)).toBeNull();
    expect(p.update(0)).toEqual({});
    expect(motionForEmotion("constructor")).toBeNull();
    expect(motionForEmotion("__proto__")).toBeNull();
  });

  it("再生中のモーション差し替えは約 0.12 秒でクロスフェードする", () => {
    const p = createMotionPlayer();
    expect(p.play("nod", 0)).toBe(true);
    expect(p.play("wave", 0.2)).toBe(true);
    expect(p.update(0.2).ParamAngleY).toBeLessThan(-1);
    expect(p.update(0.35).ParamAngleY ?? 0).toBe(0);
  });

  it("正準25感情すべてが既知モーション名か null を返す", () => {
    const expected = {
      anger: "shake",
      anticipation: null,
      anxiety: "nod",
      awe: "surprise",
      contempt: "tilt",
      contentment: "nod",
      curiosity: "tilt",
      disgust: "shake",
      envy: null,
      excitement: "wave",
      fear: "shake",
      frustration: "shake",
      gratitude: "nod",
      guilt: "nod",
      joy: "wave",
      loneliness: null,
      love: "tilt",
      neutral: null,
      nostalgia: "nod",
      pride: "tilt",
      relief: "nod",
      sadness: "nod",
      shame: "tilt",
      surprise: "surprise",
      trust: "nod",
    };
    expect(Object.keys(expected)).toHaveLength(25);
    for (const [emotion, motion] of Object.entries(expected)) {
      const actual = motionForEmotion(emotion);
      expect(actual, emotion).toBe(motion);
      expect(actual === null || Object.hasOwn(MOTIONS, actual), emotion).toBe(true);
    }
  });

  it("motionForEmotion は EMOTION_IDS のキーを網羅する", () => {
    for (const key of Object.keys(EMOTION_IDS)) {
      const m = motionForEmotion(key);
      expect(m === null || typeof MOTIONS[m] === "object", key).toBe(true);
    }
    expect(motionForEmotion("happy")).toBe("wave");
    expect(motionForEmotion("joy")).toBe("wave");
    expect(motionForEmotion("glad")).toBe("wave");
    expect(motionForEmotion("surprised")).toBe("surprise");
    expect(motionForEmotion("amused")).toBe("tilt");
    expect(motionForEmotion("smug")).toBe("tilt");
    expect(motionForEmotion("angry")).toBe("shake");
    expect(motionForEmotion("shy")).toBe("tilt");
    expect(motionForEmotion("love")).toBe("tilt");
    expect(motionForEmotion("sad")).toBe("nod");
    expect(motionForEmotion("sleepy")).toBe("nod");
    expect(motionForEmotion("neutral")).toBeNull();
    expect(motionForEmotion("unknown")).toBeNull();
    expect(motionForEmotion(null)).toBeNull();
    expect(Object.keys(EMOTION_MOTIONS).sort()).toEqual(Object.keys(EMOTION_IDS).sort());
  });
});
