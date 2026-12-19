/* 口パク用の振幅エンベロープ。
 *
 * AnalyserNode ではなく WAV の base64 から作る。data: URL の <audio> を
 * createMediaElementSource に繋ぐとブラウザ次第で無音になる（CORS 扱いが
 * 実装依存）ため。再生位置だけで決まるのでシークにも強い。
 */

const clamp01 = (v) => (v < 0 ? 0 : v > 1 ? 1 : v);

function readTag(u8, off, tag) {
  return (
    u8[off] === tag.charCodeAt(0) &&
    u8[off + 1] === tag.charCodeAt(1) &&
    u8[off + 2] === tag.charCodeAt(2) &&
    u8[off + 3] === tag.charCodeAt(3)
  );
}

function u16(u8, off) {
  return u8[off] | (u8[off + 1] << 8);
}

function u32(u8, off) {
  return (u8[off] | (u8[off + 1] << 8) | (u8[off + 2] << 16) | (u8[off + 3] << 24)) >>> 0;
}

/** WAV (PCM / IEEE float) を mono の -1..1 Float32Array にする。解析不能なら null。 */
export function wavToMono(bytes) {
  if (!(bytes instanceof Uint8Array) || bytes.length < 12) return null;
  if (!readTag(bytes, 0, "RIFF") || !readTag(bytes, 8, "WAVE")) return null;

  let fmt = null;
  let dataOff = -1;
  let dataLen = 0;
  let off = 12;
  while (off + 8 <= bytes.length) {
    const id = String.fromCharCode(bytes[off], bytes[off + 1], bytes[off + 2], bytes[off + 3]);
    const size = u32(bytes, off + 4);
    const start = off + 8;
    if (id === "fmt " && start + 16 <= bytes.length) {
      fmt = {
        format: u16(bytes, start),
        channels: u16(bytes, start + 2),
        sampleRate: u32(bytes, start + 4),
        bits: u16(bytes, start + 14),
      };
    } else if (id === "data") {
      dataOff = start;
      dataLen = Math.min(size, bytes.length - start);
    }
    off = start + size + (size & 1);
  }
  if (!fmt || dataOff < 0) return null;

  const { format, channels, sampleRate, bits } = fmt;
  if (!(channels >= 1) || !(sampleRate > 0) || dataLen <= 0) return null;

  const bytesPerSample =
    format === 1 && (bits === 8 || bits === 16 || bits === 24 || bits === 32)
      ? bits / 8
      : format === 3 && bits === 32
        ? 4
        : 0;
  if (!bytesPerSample) return null;

  const frameBytes = bytesPerSample * channels;
  const frames = Math.floor(dataLen / frameBytes);
  if (frames <= 0) return null;

  const view = new DataView(bytes.buffer, bytes.byteOffset + dataOff, frames * frameBytes);
  const samples = new Float32Array(frames);
  for (let f = 0; f < frames; f++) {
    let sum = 0;
    for (let c = 0; c < channels; c++) {
      const o = (f * channels + c) * bytesPerSample;
      let v;
      if (format === 3) {
        v = view.getFloat32(o, true);
      } else if (bits === 8) {
        v = (view.getUint8(o) - 128) / 128;
      } else if (bits === 16) {
        v = view.getInt16(o, true) / 32768;
      } else if (bits === 24) {
        v = ((view.getUint8(o) | (view.getUint8(o + 1) << 8) | (view.getInt8(o + 2) << 16)) / 8388608);
      } else {
        v = view.getInt32(o, true) / 2147483648;
      }
      sum += v;
    }
    samples[f] = sum / channels;
  }
  return { sampleRate, samples };
}

/** base64 WAV から fps バケットの口開きエンベロープを作る。使えなければ null。 */
export function createMouthEnvelope(audioBase64, { fps = 60 } = {}) {
  if (typeof audioBase64 !== "string" || !audioBase64) return null;
  let bin;
  try {
    bin = atob(audioBase64);
  } catch {
    return null;
  }
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  const decoded = wavToMono(bytes);
  if (!decoded) return null;
  const { sampleRate, samples } = decoded;

  const win = Math.max(1, Math.round(sampleRate / fps));
  const count = Math.ceil(samples.length / win);
  const rms = new Float32Array(count);
  for (let i = 0; i < count; i++) {
    const start = i * win;
    const end = Math.min(samples.length, start + win);
    let sum = 0;
    for (let j = start; j < end; j++) sum += samples[j] * samples[j];
    rms[i] = Math.sqrt(sum / Math.max(1, end - start));
  }

  const sorted = Array.from(rms).sort((a, b) => a - b);
  const ref = sorted[Math.floor((sorted.length - 1) * 0.95)];
  if (!(ref > 0) || !Number.isFinite(ref)) return null;

  const levels = new Float32Array(count);
  let cur = 0;
  for (let i = 0; i < count; i++) {
    const target = clamp01((rms[i] / ref - 0.03) / 0.97) ** 0.6;
    cur += (target - cur) * (target > cur ? 0.55 : 0.28);
    levels[i] = cur;
  }

  const duration = samples.length / sampleRate;
  return {
    fps,
    duration,
    levelAt(sec) {
      if (!Number.isFinite(sec) || sec < 0) return 0;
      const idx = Math.floor(sec * fps);
      if (idx < 0 || idx >= levels.length) return 0;
      return clamp01(levels[idx]);
    },
  };
}
