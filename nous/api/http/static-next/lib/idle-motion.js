/* 待機モーション（live2d-motion-vocabulary の 21 アイドリング / 13 まばたき / 49 呼吸）。
 * 経過秒数から決まる純関数。乱数は使わず、まばたきの間隔は添字から決定的に作る。
 * 振幅はヘルタの現行パック（rig 895x1108）向けの控えめな値。脚は engine の LOWER_BODY が ParamSkirtSway を読まない（vendor 無改造方針）ので体揺れ（ParamBodyAngleZ）のみ。
 */

const BREATH_PERIOD = 3.6;
const SWAY_PERIOD = 9.0;

const BLINK_GAP_MIN = 2.6;
const BLINK_GAP_SPAN = 2.8;
const BLINK_CLOSE = 0.07;
const BLINK_OPEN = 0.13;
const DOUBLE_BLINK_GAP = 0.24;

function rand01(index) {
  let x = Math.imul(index + 1, 2654435761) >>> 0;
  x = (x ^ (x >>> 13)) >>> 0;
  x = Math.imul(x, 1274126177) >>> 0;
  x = (x ^ (x >>> 16)) >>> 0;
  return x / 4294967296;
}

let blinkCache = [];

function buildBlinks() {
  const times = [];
  let t = 0.6 + rand01(0) * 1.6;
  for (let i = 0; times.length < 100000; i++) {
    times.push(t);
    let t2 = t + BLINK_GAP_MIN + rand01(i * 2 + 1) * BLINK_GAP_SPAN;
    if (i % 7 === 6) {
      times.push(t + DOUBLE_BLINK_GAP);
      t2 = t + DOUBLE_BLINK_GAP + BLINK_GAP_MIN + rand01(i * 2 + 2) * BLINK_GAP_SPAN;
    }
    t = t2;
  }
  return times;
}

/** untilSec 未満のまばたき開始時刻。間隔は 2.6〜5.4s、7 回に 1 回は二度まばたき。 */
export function blinkTimes(untilSec) {
  if (!blinkCache.length) blinkCache = buildBlinks();
  const out = [];
  for (const t of blinkCache) {
    if (t >= untilSec) break;
    out.push(t);
  }
  return out;
}

/** 目の開き具合 0..1（1 が全開）。閉じ 0.07s・開き 0.13s の三角波。 */
export function eyeOpenAt(sec) {
  if (!blinkCache.length) blinkCache = buildBlinks();
  const dur = BLINK_CLOSE + BLINK_OPEN;
  const cycle = blinkCache.at(-1);
  const s = ((sec % cycle) + cycle) % cycle;
  let lo = 0;
  let hi = blinkCache.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (blinkCache[mid] <= s) lo = mid;
    else hi = mid - 1;
  }
  const start = blinkCache[lo];
  if (start > s || s >= start + dur) return 1;
  const x = s - start;
  const f = x < BLINK_CLOSE ? x / BLINK_CLOSE : (dur - x) / BLINK_OPEN;
  return Math.max(0, 1 - f);
}

/** 待機モーションのパラメータ一式と、プリセットの目に掛ける開き係数。 */
export function idleMotion(sec) {
  const s = Number.isFinite(sec) ? sec : 0;
  const turn = (s / SWAY_PERIOD) * Math.PI * 2;
  return {
    eyeOpen: eyeOpenAt(s),
    params: {
      ParamBreath: 0.5 + 0.5 * Math.sin((s / BREATH_PERIOD) * Math.PI * 2),
      ParamAngleZ: 1.1 * Math.sin(turn),
      ParamAngleX: 2.2 * Math.sin(turn * 0.75 + 0.9),
      ParamAngleY: 0.8 * Math.sin(turn * 1.2 + 2.1),
      ParamBodyAngleZ: 0.35 * Math.sin(turn * 0.8 + 0.4),
      // 揺れ物（engine の readOnlyPhysics パラメータ）。呼吸・首揺れと位相をずらして控えめに。
      ParamHairFront: 0.3 * Math.sin(turn * 1.3 + 0.6),
      ParamHairSide1: 0.4 * Math.sin(turn * 1.05 + 1.3),
      ParamHairSide2: 0.3 * Math.sin(turn * 1.7 + 2.5),
      ParamHairBack1: 0.28 * Math.sin(turn * 0.9 + 2.0),
      ParamHairBack2: 0.22 * Math.sin(turn * 1.45 + 0.9),
      ParamSkirtSway: 0.3 * Math.sin(turn + 0.2),
      ParamRibbonSway: 0.35 * Math.sin(turn * 1.6 + 1.7),
    },
  };
}
