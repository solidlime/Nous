/* チャットの読み上げ（#222 / #223）。
 *
 * 旧画面（`static/chat/chat-tts.js`）の移植。旧画面は DOM 要素
 * （`#chat-voice-auto-play` / `#chat-voice-volume`）から設定を読んでいたが、
 * 新画面にその要素は無い。設定は `/api/chat/{persona}/config` が返す
 * `voice_enabled` / `voice_auto_play` / `voice_volume` を直接読む。
 *
 * 方針:
 *   - 読み上げは**応答が終わってから**（done）。ストリーミング中の部分読みはしない。
 *     途中で読み始めると、文が切れたところで音声が不自然に終わる。
 *   - 自動再生はブラウザに止められることがある。止められたら黙って諦める
 *     （利用者の操作なしに再試行しても同じ結果になる）。
 *   - 音量は Audio 要素の volume。0〜1 の外は丸める。
 */

/** TTS に渡す前に Markdown を落とす。記号を読み上げると耳障りなだけ。 */
export function stripForSpeech(text) {
  return String(text ?? "")
    .replace(/<time_context>[\s\S]*?<\/time_context>/g, "")
    .replace(/<!-- msg_at:.*?-->/g, "")
    .replace(/```[\s\S]*?```/g, "")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/[*_~>#]/g, "")
    .replace(/^\s*[-+]\s+/gm, "")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/[「」（）]/g, "")
    .replace(/[―─—]/g, "。")
    .trim();
}

/** 設定から「今この応答を自動で読むか」を決める。 */
export function shouldAutoPlay(config) {
  return Boolean(config?.voice_enabled) && Boolean(config?.voice_auto_play);
}

/** 逐次再生するか。既定は有効（旧画面の checkbox と同じく false のときだけ切る）。 */
export function shouldStream(config) {
  return config?.voice_streaming !== false;
}

/**
 * TTS の SSE 1行を解釈する。`tts_chunk` / `tts_done` / `tts_error` 以外と
 * 壊れた行は null（1行のせいで読み上げ全体を止めない）。
 */
export function parseTtsEvent(line) {
  const s = String(line ?? "").trim();
  if (!s.startsWith("data:")) return null;
  try {
    const obj = JSON.parse(s.slice(5).trim());
    if (!obj || typeof obj !== "object") return null;
    if (!["tts_chunk", "tts_done", "tts_error"].includes(obj.type)) return null;
    return obj;
  } catch {
    return null;
  }
}

/** TTS 応答から再生できる URL を作る。base64 が無ければ audio_url を使う。 */
export function audioSrc(payload) {
  if (!payload) return null;
  if (payload.audio_base64) {
    const fmt = payload.format || "wav";
    return `data:audio/${fmt};base64,${payload.audio_base64}`;
  }
  return payload.audio_url || null;
}

/** chunk の base64 を再生できる data URL にする。 */
export function chunkSrc(audioBase64) {
  if (!audioBase64) return null;
  return `data:audio/wav;base64,${audioBase64}`;
}

/**
 * src を順に再生する。1 つ終わってから次を鳴らす（重ねると読めない）。
 *
 * ストリーミングで後から届く chunk を扱えるよう `push()` を持つ。
 * `close()` を呼ぶまで、キューが空になっても終わらない。
 *
 * `makeAudio` を差し替えられるのは、DOM 無しで順序を検査するため。
 */
export function createPlayer({ volume = 1.0, makeAudio = (src) => new Audio(src) } = {}) {
  const queue = [];
  let closed = false;
  let stopped = false;
  let current = null;
  let resolveCurrent = null; // stop() でも playOne を解決させるため。
  let wake = null;
  let finished = null;

  const notify = () => {
    const w = wake;
    wake = null;
    w?.();
  };

  const playOne = (src) =>
    new Promise((resolve) => {
      const audio = makeAudio(src);
      audio.volume = volume;
      current = audio;
      resolveCurrent = resolve;
      const done = () => resolve();
      audio.addEventListener("ended", done, { once: true });
      audio.addEventListener("error", done, { once: true });
      // 自動再生はブラウザに止められる。止められたら黙って諦めて再生を終える。
      Promise.resolve(audio.play()).catch(() => {
        stopped = true;
        queue.length = 0;
        notify();
        done();
      });
    });

  const run = async () => {
    for (;;) {
      if (stopped) return;
      if (!queue.length) {
        if (closed) return;
        await new Promise((r) => {
          wake = r;
        });
        continue;
      }
      await playOne(queue.shift());
    }
  };

  finished = run();

  return {
    finished,
    push(src) {
      if (src) queue.push(src);
      notify();
    },
    close() {
      closed = true;
      notify();
    },
    stop() {
      stopped = true;
      queue.length = 0;
      current?.pause();
      resolveCurrent?.();
      notify();
    },
  };
}

/** 揃った src をまとめて鳴らす簡便形。 */
export function playSequence(srcs, options = {}) {
  const player = createPlayer(options);
  for (const src of srcs) player.push(src);
  player.close();
  return player;
}

/** 音量を 0〜1 に丸める。壊れた値は 1.0（無音にしない）。 */
export function clampVolume(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return 1.0;
  return Math.min(1, Math.max(0, n));
}

/** 読み上げ本文を作る。空になったら null（呼ばない）。 */
export function speechText(assistantText) {
  const text = stripForSpeech(assistantText);
  return text ? text : null;
}

/** 再生済みのメッセージ id を localStorage に覚える（再読込のリプレイで鳴らし直さない）。 */
export function createPlayedStore(storage) {
  const KEY = "nous.tts.played";
  const MAX = 500;
  const memory = new Set(); // storage が使えない環境でも同一ページ内の重複を止める。
  if (storage === undefined) {
    try {
      storage = globalThis.localStorage;
    } catch {
      storage = null; // ゲッターが投げる環境（Cookie 全拒否など）でも落ちない。
    }
  }
  const read = () => {
    try {
      const arr = JSON.parse(storage?.getItem(KEY) ?? "[]");
      return Array.isArray(arr) ? arr.filter((x) => typeof x === "string") : [];
    } catch {
      return [];
    }
  };
  const write = (ids) => {
    try {
      storage?.setItem(KEY, JSON.stringify(ids));
    } catch {
      // 読み上げは本務ではないので、保存に失敗しても黙って諦める。
    }
  };
  return {
    has(id) {
      const key = String(id);
      return memory.has(key) || read().includes(key);
    },
    mark(id) {
      const key = String(id);
      memory.add(key);
      if (memory.size > MAX) memory.delete(memory.values().next().value);
      const ids = read();
      if (ids.includes(key)) return;
      ids.push(key);
      if (ids.length > MAX) ids.splice(0, ids.length - MAX);
      write(ids);
    },
  };
}

/**
 * 設定を 1 度だけ読んで覚える。ペルソナが変わったら読み直す。
 * `get` は lib/core.js の get（`{ ok, data, error }` を返す）。
 */
export function createVoiceConfig(get, persona) {
  let cached = null;
  let cachedFor = null;
  return {
    async load() {
      if (cached && cachedFor === persona) return cached;
      const res = await get(`/api/chat/${encodeURIComponent(persona)}/config`);
      if (!res.ok) return null;
      cached = res.data || {};
      cachedFor = persona;
      return cached;
    },
    /** 設定画面で保存した直後に呼ぶ。次回の done で読み直す。 */
    invalidate() {
      cached = null;
      cachedFor = null;
    },
  };
}
