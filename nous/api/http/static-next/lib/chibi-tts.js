/* ブラウザ内 TTS（chibi-tts）。既定の読み上げエンジン。
 *
 * モデルは vendor/chibi/models/ に同梱したファイルを自分で fetch して
 * `load(bytes, ...)` に渡す。`load("chibi-tts")` は crypto.subtle（secure
 * context 必須）と Cache Storage を使うので、http://nas で配信される Nous では使えない。
 */
import { finished, sentences } from "../vendor/chibi/js/frontend.js";

/** モノラル 16bit PCM の RIFF/WAVE を作る。 [-1,1] に clamp して *32767。 */
export function encodeWavPcm16(audio, sampleRate) {
  const samples = audio.length;
  const dataLen = samples * 2;
  const out = new Uint8Array(44 + dataLen);
  const view = new DataView(out.buffer);
  const writeStr = (offset, s) => {
    for (let i = 0; i < s.length; i++) out[offset + i] = s.charCodeAt(i);
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + dataLen, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, dataLen, true);
  for (let i = 0; i < samples; i++) {
    const v = Number.isFinite(audio[i]) ? audio[i] : 0;
    const clamped = Math.max(-1, Math.min(1, v));
    view.setInt16(44 + i * 2, Math.round(clamped * 32767), true);
  }
  return out;
}

/** wav を data URL にする。btoa の引数上限を避けてチャンクで結合する。 */
export function toDataUrl(wav) {
  let binary = "";
  const CHUNK = 0x8000;
  for (let i = 0; i < wav.length; i += CHUNK) {
    binary += String.fromCharCode(...wav.subarray(i, i + CHUNK));
  }
  return `data:audio/wav;base64,${btoa(binary)}`;
}

/** wanted が voices にあればそれ、無ければ herta、それも無ければ voices[0]。 */
export function resolveVoiceName(voices, wanted) {
  const list = Array.isArray(voices) ? voices : [];
  if (list.includes(wanted)) return wanted;
  return list.includes("herta") ? "herta" : list[0];
}

/** 文分割。chibi の frontend と同じ規則（漢字・かなを含む文だけ残す）。 */
export function splitSentences(text) {
  return sentences(finished(String(text ?? "")));
}

/** 速度を 0.25..4.0 に clamp。壊れた値は 1.0。 */
export function clampSpeed(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return 1.0;
  return Math.min(4.0, Math.max(0.25, n));
}

/**
 * chibi-tts のクロージャ。初回の speak でだけモデルをロードする。
 * モデル取得に失敗したらキャッシュを捨て、次の speak で再試行する。
 */
export function createChibiTts({
  base = new URL("../vendor/chibi/", import.meta.url).href,
  fetchImpl = fetch,
  importModules,
} = {}) {
  const loadModules =
    importModules ||
    (async () => {
      const [yomi, tts] = await Promise.all([
        import(new URL("js/yomi.mjs", base).href),
        import(new URL("js/tts.mjs", base).href),
      ]);
      return { yomi, tts };
    });

  let speaker = null;
  let pending = null;

  const ensureSpeaker = () => {
    if (speaker) return Promise.resolve(speaker);
    if (!pending) {
      pending = (async () => {
        try {
          const { yomi, tts } = await loadModules();
          const get = async (name) => {
            const res = await fetchImpl(new URL(`models/${name}`, base).href);
            if (!res.ok) throw new Error(`${name}: ${res.status} ${res.statusText || ""}`);
            return res;
          };
          const yomiRes = await get("chibi-yomi-int4.gguf");
          const yomiBytes = new Uint8Array(await yomiRes.arrayBuffer());
          const wordsRes = await get("words.tsv");
          const words = await wordsRes.text();
          const ttsRes = await get("herta.gguf");
          const ttsBytes = new Uint8Array(await ttsRes.arrayBuffer());
          const reader = await yomi.load(yomiBytes, { words });
          speaker = await tts.load(ttsBytes, { reader });
          return speaker;
        } catch (err) {
          pending = null;
          throw err;
        }
      })();
    }
    return pending;
  };

  return {
    /** 文ごとに合成して onChunk に data URL を渡す。鳴らしたチャンク数を返す。 */
    async speak(text, { voice, speed, onChunk } = {}) {
      const sp = await ensureSpeaker();
      const parts = splitSentences(text);
      const spd = clampSpeed(speed);
      const chosen = resolveVoiceName(sp.voices || [], voice);
      let count = 0;
      for (const sentence of parts) {
        try {
          const { audio, sampleRate } = sp.speak(sentence, { voice: chosen, speed: spd });
          if (!audio || !audio.length) continue;
          const src = toDataUrl(encodeWavPcm16(audio, sampleRate));
          await onChunk?.(src);
          count += 1;
        } catch {
          // 読み上げは本務ではない。1文の失敗で残りを止めない。
        }
      }
      return count;
    },
  };
}

