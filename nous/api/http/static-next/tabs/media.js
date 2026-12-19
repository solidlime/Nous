/* メディアタブ。読み上げ（TTS）とアバター（Live2D 風）の表示。
 *
 * TTS はキャッシュ済みなら audio_base64 がそのまま返る（再合成しない）。
 * アバターの実体は lib/avatar-stage.js が持ち、ここは器と読み上げ連携だけ。
 */
import { faceSrc, mainName } from "../lib/chatmsg.js";
import { createAvatarGenerator } from "../lib/avatar-generate.js";
import { createAvatarStage } from "../lib/avatar-stage.js";
import { createMouthEnvelope } from "../lib/lipsync.js";
import { el, emptyCard, ensurePersona, get, post, render, upload } from "../lib/core.js";

/** 応答から再生できる URL を作る。base64 が無ければ audio_url を使う。 */
export function audioSrc(payload) {
  if (!payload) return null;
  if (payload.audio_base64) {
    const fmt = payload.format || "wav";
    return `data:audio/${fmt};base64,${payload.audio_base64}`;
  }
  return payload.audio_url || null;
}

/** 感情の表示名。サーバーの語彙をそのまま出す（勝手に和訳しない）。 */
export function emotionLabel(emotion) {
  return emotion ? String(emotion) : "（既定）";
}

/** TTS 応答の WAV から口パクの開き具合リーダを作る。WAV が無ければ null（sin フォールバック）。 */
export function mouthReader(payload, audio) {
  const voice = createMouthEnvelope(payload?.audio_base64);
  if (!voice) return null;
  return () => voice.levelAt(audio?.currentTime ?? 0);
}

export async function loadMedia(root, ctx) {
  const persona = await ensurePersona();
  if (!persona) return render(root, emptyCard("ペルソナがまだ居ない。"));

  // ---- 読み上げ ----
  const text = el("textarea", { class: "composer-input", rows: "3", placeholder: "読み上げる文" });
  const out = el("div", { class: "ttsout" });
  const speakBtn = el("button", { class: "btn small", type: "button" }, "読み上げ");
  speakBtn.addEventListener("click", async () => {
    const body = text.value.trim();
    if (!body) return;
    speakBtn.disabled = true;
    out.replaceChildren(el("span", { class: "muted" }, "合成中…"));
    const res = await post(`/api/tts/${encodeURIComponent(persona)}`, { text: body });
    speakBtn.disabled = false;
    if (!res.ok) {
      out.replaceChildren(el("p", { class: "err" }, `合成に失敗した: ${res.error}`));
      return;
    }
    const src = audioSrc(res.data);
    if (!src) {
      out.replaceChildren(el("p", { class: "err" }, "音声が返らなかった。"));
      return;
    }
    const audio = el("audio", { controls: "controls", src });
    stage.setState({ mouth: mouthReader(res.data, audio) });
    out.replaceChildren(
      audio,
      el("div", { class: "muted" }, `感情: ${emotionLabel(res.data.emotion)}`),
      res.data.caption ? el("div", { class: "muted" }, res.data.caption) : null,
    );
    audio.addEventListener("play", () => stage.setState({ speaking: true }));
    const notSpeaking = () => stage.setState({ speaking: false });
    audio.addEventListener("ended", notSpeaking);
    audio.addEventListener("pause", notSpeaking);
    audio.addEventListener("error", notSpeaking);
    audio
      .play()
      .then(() => stage.setState({ speaking: true }))
      .catch(() => {
        // 自動再生はブラウザに止められることがある。操作は利用者に委ねる。
      });
  });

  // ---- アバター ----
  // .avatar は 38px の丸アイコン（agents 用）。ここは面の器なので別名。
  const avatarBox = el("div", { class: "avatar-box" });
  let stage;
  const mountStage = () => {
    stage = createAvatarStage(avatarBox, { persona, get, faceSrc });
  };
  mountStage();

  const readEmotion = async () => {
    const res = await get(`/api/v2/overview/${encodeURIComponent(persona)}`);
    if (!res?.ok) return;
    const data = res.data || {};
    const context = data.context || {};
    const emotion =
      data.emotion ?? data.current_emotion ?? context.emotion ?? context.current_emotion;
    if (emotion) stage.setState({ emotion });
  };

  const genBox = el("div", { class: "avatar-generate-box" });
  const generator = createAvatarGenerator(genBox, {
    persona,
    get,
    upload,
    onDone: () => {
      stage.dispose();
      mountStage();
      readEmotion();
    },
  });
  let left = false;
  const onRefresh = () => {
    if (!left) readEmotion();
  };
  const onVisible = () => {
    if (!left && !document.hidden) readEmotion();
  };
  window.addEventListener("nous:refresh", onRefresh);
  document.addEventListener("visibilitychange", onVisible);
  ctx?.onLeave?.(() => {
    left = true;
    window.removeEventListener("nous:refresh", onRefresh);
    document.removeEventListener("visibilitychange", onVisible);
    generator.dispose();
    stage.dispose();
  });

  render(
    root,
    el("h2", {}, `メディア — ${mainName(persona)}`),
    el(
      "section",
      { class: "card" },
      el("h3", {}, "読み上げ"),
      el("div", { class: "chat-input" }, text),
      out,
      el("div", { class: "actions" }, speakBtn),
    ),
    el("section", { class: "card" }, el("h3", {}, "アバター"), avatarBox, genBox),
  );
  await readEmotion();
}
