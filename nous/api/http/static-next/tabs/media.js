/* メディアタブ。読み上げ（TTS）とアバター（VRM）の取得。
 *
 * どちらも「画面で音を出す・モデルを出す」だけの入口で、正本はサーバー。
 * TTS はキャッシュ済みなら audio_base64 がそのまま返る（再合成しない）。
 * アバターは GET がファイル配信なので、JSON としてではなく URL として扱う
 * （core.js の get() を通すと JSON パースで落ちる）。
 */
import { mainName } from "../lib/chatmsg.js";
import { el, emptyCard, ensurePersona, get, post, render } from "../lib/core.js";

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

/** アバターの取得先。name が空ならサーバーが既定を解決する。
 *  リンクは `href` で直接叩く（core.js の get() は JSON を前提にしていて、
 *  VRM のバイナリを食わせるとパースで落ちる）。 */
export function avatarQuery(name) {
  const q = new URLSearchParams();
  if (name) q.set("name", name);
  const s = q.toString();
  return s ? `?${s}` : "";
}

export async function loadMedia(root) {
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
    out.replaceChildren(
      audio,
      el("div", { class: "muted" }, `感情: ${emotionLabel(res.data.emotion)}`),
      res.data.caption ? el("div", { class: "muted" }, res.data.caption) : null,
    );
    audio.play().catch(() => {
      // 自動再生はブラウザに止められることがある。操作は利用者に委ねる。
    });
  });

  // ---- アバター ----
  // .avatar は 38px の丸アイコン（agents 用）。ここは面の器なので別名。
  const avatarBox = el("div", { class: "avatar-box" });
  const paintAvatar = async () => {
    const modelsRes = await get(`/api/chat/${encodeURIComponent(persona)}/avatar/models`);
    const models = modelsRes.ok ? modelsRes.data?.models || [] : [];
    const chosen = models[0]?.name || "";
    // VRM はそのままでは表示できない（three.js が要る）。ここでは「取得できること」と
    // 「どれが既定か」だけを見せる。3D 表示は別カードの仕事。
    let summary;
    if (!models.length) {
      summary = "モデルが無い（同梱の sample.vrm が返る）。";
    } else {
      summary = `モデル ${models.length} 件（既定: ${chosen || "sample.vrm"}）`;
    }
    avatarBox.replaceChildren(
      el("p", { class: "muted" }, summary),
      el(
        "div",
        { class: "actions" },
        el(
          "a",
          // 経路のリテラルを href の隣に置き、クエリは足し算で外に出す。
          // 計器（scripts/parity_dashboard.py）は href を GET として読むので、
          // 組み立てを関数に隠したり `model${q}` のように経路の末尾に連接したりすると
          // セグメントが崩れて偽陰性になる。
          {
            class: "btn ghost",
            href: `/api/chat/${encodeURIComponent(persona)}/avatar/model` + avatarQuery(chosen),
            target: "_blank",
            rel: "noreferrer",
          },
          "既定モデルを取得",
        ),
      ),
      models.length
        ? el(
            "dl",
            { class: "kv" },
            // el() の kids.flat() は1段だけ。配列の配列を渡すと文字列になる。
            models.flatMap((m) => [
              el("dt", {}, m.name),
              el("dd", {}, m.size ? `${m.size} bytes` : "—"),
            ]),
          )
        : null,
    );
  };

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
    el("section", { class: "card" }, el("h3", {}, "アバター"), avatarBox),
  );
  await paintAvatar();
}
