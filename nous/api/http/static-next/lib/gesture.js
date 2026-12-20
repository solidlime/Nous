/* 身振り手振り。経過秒数と状態から決まる純関数（乱数禁止）。
 * ParamArmL / ParamArmR は -1..1、エンジンが ±0.25 rad 程度に回す。
 * 振幅は控えめ（1 枚絵パックで過剰にならない範囲）。
 */

const clamp1 = (v) => Math.max(-1, Math.min(1, v));

const STILL_POSES = {
  default: [0, 0],
  happy: [0.32, 0.28],
  focused: [0.08, -0.06],
  amused: [0.22, -0.16],
  sleepy: [-0.06, 0.06],
  shy: [0.12, 0.12],
  surprised: [0.42, 0.42],
  smug: [0.18, -0.1],
};

/** 発話中は非対称にゆっくり腕を振り、うなずきと体の揺れを重ねる。 */
export function gestureParams(sec, { speaking = false, expression = "default" } = {}) {
  const s = Number.isFinite(sec) ? sec : 0;
  if (speaking) {
    const w = s * 2.6;
    return {
      ParamArmL: clamp1(0.35 + 0.3 * Math.sin(w)),
      ParamArmR: clamp1(-0.3 + 0.25 * Math.sin(w + 1.4)),
      ParamAngleY: 0.9 * Math.sin(w * 0.5 + 0.3),
      ParamBodyAngleZ: 0.45 * Math.sin(w * 0.35),
    };
  }
  const [l, r] = STILL_POSES[expression] || STILL_POSES.default;
  return { ParamArmL: l, ParamArmR: r };
}
