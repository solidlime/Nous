/* 名前付きモーション（頷き・横振り・首かしげ・お辞儀・手を振る・びくっ）。
 * 正規化時間 t (0..1) から idle/gesture に加算するパラメータ差分を返す純関数。
 * 両端で 0 に戻るエンベロープを掛ける。振幅は 1 枚絵パックで破綻しない控えめな値。
 */

/** 0..1 の台形エンベロープ。t=0 と t=1 で厳密に 0。 */
function envelope(t, attack = 0.18, release = 0.28) {
  if (t <= 0 || t >= 1) return 0;
  if (t < attack) {
    const s = t / attack;
    return s * s * (3 - 2 * s);
  }
  if (t > 1 - release) {
    const s = (1 - t) / release;
    return s * s * (3 - 2 * s);
  }
  return 1;
}

const TWO_BEAT = 4 * Math.PI; // 2 拍
const THREE_BEAT = 6 * Math.PI; // 3 拍

function wave(side) {
  const sign = side === "R" ? 1 : -1;
  const armKey = side === "R" ? "ParamArmR" : "ParamArmL";
  const otherKey = side === "R" ? "ParamArmL" : "ParamArmR";
  return {
    duration: 1.4,
    params(t) {
      const env = envelope(t, 0.2, 0.3);
      const swing = Math.sin(THREE_BEAT * t);
      return {
        [armKey]: env * (0.7 + 0.18 * swing),
        [otherKey]: -0.12 * env,
        ParamBodyAngleZ: sign * 1.2 * swing * env,
        ParamAngleZ: sign * 1.8 * swing * env,
        ParamRibbonSway: sign * 0.35 * Math.sin(THREE_BEAT * t - 0.6) * env,
      };
    },
  };
}

export const MOTIONS = {
  // 頷き 2 回。ParamAngleY 負 = 下。
  nod: {
    duration: 0.85,
    params(t) {
      const env = envelope(t, 0.15, 0.25);
      const dip = (1 - Math.cos(TWO_BEAT * t)) / 2;
      const hairDip = (1 - Math.cos(TWO_BEAT * (t - 0.08))) / 2;
      return {
        ParamAngleY: -6 * dip * env,
        ParamBodyAngleY: -0.8 * dip * env,
        ParamHairFront: -0.3 * hairDip * env,
      };
    },
  },
  // 横振り 2 往復。
  shake: {
    duration: 0.9,
    params(t) {
      const env = envelope(t, 0.15, 0.25);
      const s = Math.sin(TWO_BEAT * t);
      return {
        ParamAngleX: 7 * s * env,
        ParamAngleZ: 1.5 * s * env,
        ParamHairSide1: -0.4 * s * env,
        ParamHairSide2: -0.3 * s * env,
      };
    },
  },
  // 首かしげ（保持して戻す）。
  tilt: {
    duration: 1.4,
    params(t) {
      const env = envelope(t, 0.25, 0.35);
      return {
        ParamAngleZ: 9 * env,
        ParamAngleX: 1.5 * env,
      };
    },
  },
  // お辞儀（深めに下げて保持して戻す）。
  bow: {
    duration: 1.2,
    params(t) {
      const env = envelope(t, 0.2, 0.3);
      return {
        ParamAngleY: -14 * env,
        ParamBodyAngleY: -2 * env,
      };
    },
  },
  wave: wave("R"),
  wave_L: wave("L"),
  // びくっ。
  surprise: {
    duration: 0.6,
    params(t) {
      const env = envelope(t, 0.12, 0.3);
      return {
        ParamAngleY: 8 * env,
        ParamBodyAngleY: 1.2 * env,
        ParamArmL: 0.25 * env,
        ParamArmR: 0.25 * env,
      };
    },
  },
  // 近づく（カメラのみ。zoom は倍率の増分、panY は clip 空間の加算）。
  approach: {
    duration: 2.0,
    params() {
      return {};
    },
    camera(t) {
      const env = envelope(t, 0.3, 0.35); // 0.6s かけて寄る → 0.7s 保持 → 0.7s で戻る
      return { zoom: 0.28 * env, panX: 0, panY: -0.07 * env };
    },
  },
};

/** 差し替え時の旧モーション減衰時間（秒）。 */
const CROSSFADE_SEC = 0.12;

/** 再生中のモーション。差し替え時は旧モーションを 0.12 秒でクロスフェードする。 */
export function createMotionPlayer() {
  let name = null;
  let startSec = 0;
  let outgoing = null; // { name, startSec, fadeStart }
  const paramsAt = (entry, s) => {
    const t = (s - entry.startSec) / MOTIONS[entry.name].duration;
    if (t >= 1) return null;
    return MOTIONS[entry.name].params(Math.max(0, t));
  };
  const add = (out, p, gain = 1) => {
    for (const [k, v] of Object.entries(p)) out[k] = (out[k] ?? 0) + v * gain;
  };
  const cameraAt = (entry, s) => {
    const def = MOTIONS[entry.name];
    if (!def.camera) return null;
    const t = (s - entry.startSec) / def.duration;
    if (t >= 1) return null;
    return def.camera(Math.max(0, t));
  };
  const addCamera = (out, c, gain = 1) => {
    out.zoom += (c.zoom ?? 0) * gain;
    out.panX += (c.panX ?? 0) * gain;
    out.panY += (c.panY ?? 0) * gain;
  };
  return {
    play(next, sec) {
      if (!Object.hasOwn(MOTIONS, next)) return false;
      const s = Number.isFinite(sec) ? sec : 0;
      if (name) outgoing = { name, startSec, fadeStart: s };
      name = next;
      startSec = s;
      return true;
    },
    update(sec) {
      const s = Number.isFinite(sec) ? sec : 0;
      const out = {};
      if (outgoing) {
        const gain = Math.max(0, 1 - (s - outgoing.fadeStart) / CROSSFADE_SEC);
        const p = gain > 0 ? paramsAt(outgoing, s) : null;
        if (p) add(out, p, gain);
        if (!p || gain <= 0) outgoing = null;
      }
      if (name) {
        const p = paramsAt({ name, startSec }, s);
        if (p) add(out, p);
        else name = null;
      }
      return out;
    },
    camera(sec) {
      const s = Number.isFinite(sec) ? sec : 0;
      const out = { zoom: 0, panX: 0, panY: 0 };
      if (outgoing) {
        const gain = Math.max(0, 1 - (s - outgoing.fadeStart) / CROSSFADE_SEC);
        const c = gain > 0 ? cameraAt(outgoing, s) : null;
        if (c) addCamera(out, c, gain);
        if (gain <= 0) outgoing = null;
      }
      if (name) {
        const c = cameraAt({ name, startSec }, s);
        if (c) addCamera(out, c);
      }
      return out;
    },
    cancel() {
      name = null;
      outgoing = null;
    },
    active(sec) {
      if (!name) return null;
      if (Number.isFinite(sec) && (sec - startSec) / MOTIONS[name].duration >= 1) return null;
      return name;
    },
  };
}

export const EMOTION_MOTIONS = {
  neutral: null,
  default: null,
  calm: null,
  happy: "wave",
  joy: "wave",
  glad: "wave",
  amused: "tilt",
  focused: null,
  angry: "shake",
  sleepy: "nod",
  sad: "nod",
  shy: "tilt",
  love: "tilt",
  surprised: "surprise",
  smug: "tilt",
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
  loneliness: null,
  nostalgia: "nod",
  pride: "tilt",
  relief: "nod",
  sadness: "nod",
  shame: "tilt",
  surprise: "surprise",
  trust: "nod",
};

/** 感情文字列 → モーション名 or null（#378 のイベント連携で使う）。 */
export function motionForEmotion(emotion) {
  const key = String(emotion ?? "").trim().toLowerCase();
  return Object.hasOwn(EMOTION_MOTIONS, key) ? EMOTION_MOTIONS[key] : null;
}
