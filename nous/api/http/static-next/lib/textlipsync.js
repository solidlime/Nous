/* TTS を使わず、応答テキストが流れている間だけ口を動かす口パク。実音声が無い環境向け。 */
export function createTextMouth() {
  let lastAt = -Infinity;
  let phase = 0;
  return {
    /** ストリームで届いた文字を食わせる。空白だけなら無視して活動を延ばさない。 */
    push(text, nowMs) {
      let n = 0;
      for (const ch of String(text || "")) if (!/\s/.test(ch)) n += 1;
      if (!n) return;
      phase += n * 0.55;
      lastAt = Number.isFinite(nowMs) ? nowMs : 0;
    },
    /** 開き具合 0..1。最後の文字から 400ms で閉じる（0 に戻る）。 */
    levelAt(nowMs) {
      const dt = nowMs - lastAt;
      if (!(dt >= 0) || dt > 400) return 0;
      const amp = 1 - dt / 400;
      return amp * (0.35 + 0.65 * Math.abs(Math.sin(phase + dt * 0.02)));
    },
  };
}
