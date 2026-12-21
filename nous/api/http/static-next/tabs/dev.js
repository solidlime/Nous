/* 開発タブ。改訂22 の3列ドック（モック 484–600行の構成）をそのまま使う。
 * 左=エージェント/セッション/ファイルツリー、中=チャット（+承認/ダイアログ/steer）、右=カンバン枠。
 * 送信は POST /api/chat/{persona} で 202 を受け、本文は SSE で流れてくる（E3 チャット分離）。
 *
 * パネルは tabs/dev/ に分けてある（純粋な移動）。ここに残るのは loadDev と DOCK、
 * チャット本体のクロージャだけ。
 */
import { createApprovalGate, sendApproval } from "../lib/approval.js";
import { el, ensurePersona, get, post, put, refresh, state } from "../lib/core.js";
import {
  faceSrc,
  mainName,
  messageNode,
  node,
  roleSuffix,
  streamingTextSegment,
  stripAnsi,
  systemNode,
  thinkingSegment,
  timeLabel,
  toolSegment,
} from "../lib/chatmsg.js";
import { createAvatarGenerator } from "../lib/avatar-generate.js";
import { createAvatarStage } from "../lib/avatar-stage.js";
import { mountDock } from "../lib/dock.js";
import { clampSpeed, createChibiTts } from "../lib/chibi-tts.js";
import { subscribeEvents } from "../lib/events.js";
import { trapFocus } from "../lib/focus-trap.js";
import { createStatusHud, hudStateFromOverview } from "../lib/status-hud.js";
import { createTextMouth } from "../lib/textlipsync.js";
import { icon } from "../lib/icons.js";
import { isAbsent, setHeaderStatus, setSseState, uiEvent } from "../lib/shell.js";
import { approvalsPanel, focusApprovalsPanel, notify } from "./dev/approvals.js";
import { bubble, bubbleSpeaker, loadHistory, sessionId } from "./dev/chat-msg.js";
import { filesPanel } from "./dev/files.js";
import { groupPanel } from "./dev/group.js";
import { kanbanPanel } from "./dev/kanban.js";
import { terminalPanel } from "./dev/terminal.js";
import { agentsPanel, sessionsPanel, uploadAttachment } from "./dev/sessions.js";
import {
  audioSrc,
  chunkSrc,
  clampVolume,
  createPlayedStore,
  createPlayer,
  createVoiceConfig,
  parseTtsEvent,
  playSequence,
  shouldAutoPlay,
  shouldStream,
  speechText,
} from "../lib/voice.js";

const METHOD_LABEL = {
  select: "選択",
  confirm: "確認",
  input: "入力",
  editor: "編集",
};
const APPROVAL_LABEL = { bash: "シェル", sandbox: "隔離シェル" };

// ブラウザ内 TTS。モジュールレベルに1つだけ持ち、モデルのロードを共有する。
const chibiTts = createChibiTts();
// 再生済みと合成中は再入（タブ往復）を跨いで共有する。loadDev のローカルにすると
// 旧インスタンスの合成完了と新インスタンスのリプレイが二重に鳴る。
const played = createPlayedStore();
const inFlight = new Set(); // 同一メッセージの同時再生を防ぐ（mark 前の窓）。

// 会話タブ（#294）。チャットを主役にするので中央に全高で置き、左は会話の一覧と補助の棚。
// 群像は左の最下部へ。右にはツリー・カンバン・端末・ウィジェットを畳んで逃がし、
// 承認キューはドックから出して drawer（#approval-drawer / 「人の番」バッジ）に移した。
const DOCK = {
  left: [
    { id: "dock-sessions", title: "会話" },
    { id: "dock-agents", title: "エージェント", collapsed: true },
    { id: "dock-group", title: "群像", collapsed: true },
  ],
  center: [{ id: "dock-chat", title: "チャット" }],
  right: [
    { id: "dock-ftree", title: "ファイル", collapsed: true },
    { id: "dock-kanban", title: "カンバン", collapsed: true },
    { id: "dock-term", title: "端末", collapsed: true },
    // pi の setWidget（lib/shell.js）が開く板。初期は hidden、届いたら開く。
    { id: "dock-widget", title: "ウィジェット", hidden: true },
  ],
};

// 改訂18: statusText には ANSI が混ざる。表示前に剥がす（chatmsg.js の実装を共有）。

// 添付の上限。サーバーの `max_attachment_bytes` の既定値（10MB）と合わせる。
// 違いはサーバーが 413 で断るので、二重の門として成立する。
const maxAttachBytes = 10 * 1024 * 1024;

let livePending = null; // このモジュールが開いている購読（再入時に自分で閉じる）

export async function loadDev(root, ctx) {
  const persona = await ensurePersona();
  if (!persona) {
    root.replaceChildren(
      el("p", { class: "muted" }, "先に上のペルソナ切替かエージェント一覧で相手を選ぶ。"),
    );
    return;
  }

  const log = el("div", { class: "msgs" });
  const status = el("span", { class: "status muted" }, "接続中…");
  const input = el("textarea", {
    class: "composer-input",
    rows: "2",
    placeholder: "入力（Ctrl+Enterで送信）",
  });
  const sendBtn = el("button", { class: "btn", type: "button" }, "送信");

  // 添付（#213 B）。画像は vision に渡るので base64 で本文と一緒に送る。
  // PDF / テキストは本文に載せる口が無いので、workspace に上げてパスを本文に足す。
  const pending = [];
  let lastSent = null;
  const readPendingImages = async () =>
    pending.filter((a) => a.mime.startsWith("image/")).map((a) => ({
      mime_type: a.mime,
      base64_data: a.base64,
    }));
  const clearPending = () => {
    pending.length = 0;
    renderPending();
  };
  const toBase64 = (file) =>
    new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result).split(",", 2)[1] || "");
      r.onerror = () => reject(r.error);
      r.readAsDataURL(file);
    });
  const pendingBox = el("div", { class: "attach-strip", hidden: true });
  const renderPending = () => {
    pendingBox.hidden = !pending.length;
    pendingBox.replaceChildren(
      ...pending.map((a, i) =>
        el(
          "span",
          { class: "attach-chip" },
          a.mime.startsWith("image/")
            ? el("img", { class: "attach-thumb", src: a.dataUrl, alt: a.name })
            : el("span", { class: "attach-name" }, a.name),
          el(
            "button",
            {
              class: "btn ghost tiny",
              type: "button",
              title: "外す",
              "aria-label": "外す",
              onclick: () => {
                pending.splice(i, 1);
                renderPending();
              },
            },
            icon("x", 12),
          ),
        ),
      ),
    );
  };
  const addFiles = async (files) => {
    for (const file of files || []) {
      if (file.size > maxAttachBytes) {
        sysmsg(`${file.name} は上限（${Math.round(maxAttachBytes / 1048576)}MB）を超えている。`);
        continue;
      }
      const mime = file.type || "application/octet-stream";
      if (mime.startsWith("image/")) {
        const [b64, dataUrl] = await Promise.all([
          toBase64(file),
          new Promise((res) => {
            const r = new FileReader();
            r.onload = () => res(String(r.result));
            r.readAsDataURL(file);
          }),
        ]);
        pending.push({ name: file.name, mime, base64: b64, dataUrl, file });
      } else {
        pending.push({ name: file.name, mime, file });
      }
    }
    renderPending();
  };
  const filePick = el("input", { type: "file", multiple: true, hidden: true });
  filePick.onchange = async () => {
    await addFiles(filePick.files);
    filePick.value = "";
  };
  const attachBtn = el(
    "button",
    {
      class: "btn ghost attach-btn",
      type: "button",
      title: "ファイルを添付（画像は本文と一緒に渡る）",
      onclick: () => filePick.click(),
    },
    "添付",
  );
  // 起動中プロセスへの割込み。走っているターンが無ければ 409 で断られる。
  const steerBtn = el(
    "button",
    {
      class: "btn ghost steer-btn",
      type: "button",
      title: "起動中プロセスへの割込み指示（ターンが動いている時だけ効く）",
    },
    "steer",
  );
  // 憑依（S6-3/S6-4、#253）。idle → requested → active → idle。状態は SSE でも届く。
  let possess = { state: "idle" };
  const possessBtn = el(
    "button",
    { class: "btn ghost possess-btn", type: "button", title: "次の発話をエージェントとして履歴に差し込む" },
    "憑依",
  );
  const dlgHost = el("div", { class: "dlg-host" });
  const banner = el("div", { class: "possess-banner", hidden: true });

  // 状態の描画と遷移。押した結果を信じず、サーバーが返した state を正にする。
  const renderPossess = (next) => {
    if (next && next.state) possess = { ...possess, ...next };
    const state = possess.state || "idle";
    banner.hidden = state === "idle";
    banner.dataset.state = state;
    possessBtn.textContent = { idle: "憑依", requested: "依頼中", active: "解除" }[state] || "憑依";
    possessBtn.classList.toggle("on", state !== "idle");
    if (state === "requested") {
      banner.replaceChildren(
        el("span", {}, "凭依の依頼中（承認待ち）"),
        el("button", { class: "btn ghost tiny", type: "button", onclick: () => possessAct("approve") }, "承認"),
        el("button", { class: "btn ghost tiny", type: "button", onclick: () => possessAct("release") }, "取り下げ"),
      );
    } else if (state === "active") {
      banner.replaceChildren(
        el("span", {}, "凭依中 — ここに入れた文は彼女の発話として履歴に入る"),
        el("button", { class: "btn ghost tiny", type: "button", onclick: () => possessAct("release") }, "解除"),
      );
    } else {
      banner.replaceChildren();
    }
  };
  const possessAct = async (action) => {
    const res = await post(`/api/dev/possess/${encodeURIComponent(persona)}/${action}`, {});
    if (res.ok) renderPossess(res.data);
    else sysmsg(`凭依: ${res.error}`);
  };
  void get(`/api/dev/possess/${encodeURIComponent(persona)}`).then((res) => {
    if (res.ok) renderPossess(res.data);
  });

  const answered = new Set(); // 応答済みダイアログ id（epoch 全量再生で蘇るのを弾く）

  const sysmsg = (text, cls = "glass") => {
    log.append(systemNode(text, cls));
    follow();
  };

  // ---- 受信。1イベント = 1 DOM 更新。 ----
  // ターンの中身（本文・思考・ツール）は「ターン枠」に積む。枠を毎回作り直さないので
  // スクロールは飛ばず、ツール結果は id で呼び出し側に戻せる。
  let turn = null;
  let turnText = "";
  let textSeg = null;
  let thinkSeg = null;
  let userRow = null;
  let userText = "";
  const tools = new Map(); // tool_call id → カード

  const openTurn = () => {
    const card = node({ ...bubbleSpeaker(persona), state: "streaming" });
    log.append(decorateRow(card.root, nowLabel()));
    turn = card;
    turnText = "";
    textSeg = null;
    thinkSeg = null;
    tools.clear();
    return card;
  };

  const ensureText = () => {
    if (!turn) openTurn();
    if (!textSeg) {
      textSeg = streamingTextSegment();
      turn.body.append(textSeg.root);
    }
    return textSeg;
  };

  const closeTurn = (state) => {
    if (!turn) return;
    textSeg?.finalize();
    for (const card of tools.values()) if (!card.settled) card.abandon();
    turn.setState(state);
    turn = null;
    textSeg = null;
    thinkSeg = null;
    tools.clear();
  };

  // ---- 読み上げ（#222）。応答が終わってから、設定が許すときだけ読む。 ----
  const voiceConfig = createVoiceConfig(get, persona);
  // 自動再生が ON のときは音声再生だけに口パクを任せる（テキスト連動と二重にしない）。
  let voiceOn = true;
  try {
    voiceOn = localStorage.getItem("nous.voice") !== "0";
  } catch {
    // 保存できない環境では既定の ON。
  }
  let voiceAuto = false;
  const refreshVoiceAuto = async () => {
    if (!voiceOn) {
      voiceAuto = false;
      return;
    }
    try {
      const config = await voiceConfig.load();
      // await の間に OFF へ切られたら、古い取得結果で上書きしない。
      voiceAuto = voiceOn && shouldAutoPlay(config);
    } catch {
      // 設定が読めない環境ではテキスト口パクのまま。
    }
  };
  void refreshVoiceAuto();
  let playing = null; // 今の再生（createPlayer / playSequence）。次の読み上げで止める。
  let speakSeq = 0; // 読み上げの世代。await をまたいだ古い呼び出しを門番で止める。
  let left = false; // タブを離れた後は再生を始めない。

  const speakNow = async (text, config) => {
    if (left || !voiceOn) return false;
    const volume = clampVolume(config?.voice_volume);
    const seq = ++speakSeq;

    if (playing) {
      // 古い再生を止めた時点で口パクも一度落とす（次の再生が始まれば付け直す）。
      playing.stop();
      playing = null;
      audioSpeaking = false;
      applySpeaking();
    }
    const engine = config?.voice_engine === "irodori" ? "irodori" : "chibi";
    if (engine === "chibi") return speakChibi(text, config, volume, seq);
    if (!shouldStream(config)) return speakWhole(text, volume, seq);

    // 逐次再生。文ができた端から鳴らすので、長い応答でも待たされない。
    let player = null;
    try {
      const res = await fetch(`/api/tts/${encodeURIComponent(persona)}/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      if (seq !== speakSeq) return true;
      if (!res.ok || !res.body) return speakWhole(text, volume, seq);
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (seq !== speakSeq) {
          try {
            await reader.cancel();
          } catch {
            // 破棄に失敗しても読み上げは本務ではないので無視。
          }
          return true;
        }
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        for (;;) {
          const nl = buf.indexOf("\n");
          if (nl < 0) break;
          const evt = parseTtsEvent(buf.slice(0, nl));
          buf = buf.slice(nl + 1);
          const src = evt?.type === "tts_chunk" ? chunkSrc(evt.audio_base64) : null;
          if (!src) continue;
          // 最初の chunk が来た時点で鳴らし始める（全部揃うのを待たない）。
          if (!player) {
            player = createPlayer({ volume });
            playing = player;
            trackPlayback(player);
          }
          player.push(src);
        }
      }
    } catch {
      // 途中で切れた。鳴っている分はそのまま終わらせる。
    }
    if (seq !== speakSeq) return true;
    if (player) {
      player.close();
      return true;
    }
    return speakWhole(text, volume, seq);
  };

  const speakIfEnabled = async (rawText, msgId) => {
    if (!voiceOn) return;
    if (msgId && (played.has(msgId) || inFlight.has(msgId))) return;
    if (msgId) inFlight.add(msgId);
    try {
      const config = await voiceConfig.load();
      if (!shouldAutoPlay(config)) return;
      const text = speechText(rawText);
      if (!text) return;
      const ok = await speakNow(text, config);
      if (ok && msgId) played.mark(msgId);
    } finally {
      if (msgId) inFlight.delete(msgId);
    }
  };

  const speakManual = async (rawText, msgId) => {
    if (!voiceOn) return;
    if (msgId && inFlight.has(msgId)) return;
    if (msgId) inFlight.add(msgId);
    try {
      const config = await voiceConfig.load();
      const text = speechText(rawText);
      if (!text) return;
      const ok = await speakNow(text, config);
      if (ok && msgId) played.mark(msgId);
    } finally {
      if (msgId) inFlight.delete(msgId);
    }
  };

  const actionButton = (iconName, label, onClick, cls = "") =>
    el(
      "button",
      {
        class: `msg-act${cls ? ` ${cls}` : ""}`,
        type: "button",
        title: label,
        "aria-label": label,
        onclick: onClick,
      },
      icon(iconName, 14),
    );

  const replayButton = (text, msgId) => {
    if (!speechText(text)) return null;
    return actionButton("volume", "この発言を読み上げる", () => void speakManual(text, msgId));
  };

  const copyButton = (text) => {
    let timer = null;
    const fallback = () => {
      let ta = null;
      try {
        ta = el("textarea", { style: "position:fixed;opacity:0" }, text);
        document.body.append(ta);
        ta.select();
        return !!document.execCommand("copy");
      } catch {
        return false;
      } finally {
        ta?.remove();
      }
    };
    const btn = actionButton("copy", "メッセージをコピー", () => {
      const settle = (ok) => {
        clearTimeout(timer);
        btn.replaceChildren(icon(ok ? "check" : "x", 14));
        btn.classList.toggle("ok", ok);
        timer = setTimeout(() => {
          btn.replaceChildren(icon("copy", 14));
          btn.classList.remove("ok");
        }, 1200);
      };
      let p = null;
      try {
        if (typeof navigator.clipboard?.writeText === "function") {
          p = Promise.resolve().then(() => navigator.clipboard.writeText(text));
        }
      } catch {
        p = null;
      }
      if (p) p.then(() => settle(true), () => settle(fallback()));
      else settle(fallback());
    });
    return btn;
  };

  /** ブラウザ内 chibi-tts で鳴らす。文ごとに合成できた端から鳴らす。 */
  const speakChibi = async (text, config, volume, seq) => {
    const opts = {
      voice: config.voice_model,
      speed: clampSpeed(config.voice_speed),
    };
    let enqueued = false;
    try {
      if (!shouldStream(config)) {
        const srcs = [];
        await chibiTts.speak(text, { ...opts, onChunk: (src) => srcs.push(src) });
        if (seq !== speakSeq) return true;
        if (srcs.length) {
          playing = playSequence(srcs, { volume });
          trackPlayback(playing);
          enqueued = true;
        }
        return enqueued;
      }
      const player = createPlayer({ volume });
      playing = player;
      try {
        await chibiTts.speak(text, {
          ...opts,
          onChunk: (src) => {
            if (!src) return;
            // 置き換えられた古い再生の chunk は捨てる（口パクを開きっぱなしにしない）。
            if (seq !== speakSeq || playing !== player) return;
            // 最初の音声が届いてから口を動かす（合成待ちの間は閉じておく）。
            if (!enqueued) trackPlayback(player);
            enqueued = true;
            player.push(src);
          },
        });
      } finally {
        player.close();
      }
      return seq === speakSeq ? enqueued : true;
    } catch {
      // 読み上げは本務ではないので、失敗は黙って捨てる。
      return seq === speakSeq ? enqueued : false;
    }
  };

  /** 分割せず一括で合成して鳴らす（逐次が切られたときの後退先）。 */
  const speakWhole = async (text, volume, seq) => {
    try {
      const res = await post(`/api/tts/${encodeURIComponent(persona)}`, { text });
      if (seq !== speakSeq) return true;
      if (!res.ok) return false; // 読み上げは本務ではないので、失敗は黙って捨てる。
      const src = audioSrc(res.data);
      if (!src) return false;
      playing = playSequence([src], { volume });
      trackPlayback(playing);
      return true;
    } catch {
      return false;
    }
  };

  const onEvent = (evt) => {
    switch (evt.type) {
      case "turn_started":
        closeTurn("done");
        endMouth();
        void refreshVoiceAuto();
        userRow = null;
        userText = "";
        if (evt.user_message) {
          userText = evt.user_message;
          userRow = decorateRow(
            messageNode({ role: "user", content: evt.user_message }, { persona }),
            nowLabel(),
          );
          log.append(userRow);
        }
        openTurn();
        status.textContent = "応答中…";
        setHeaderStatus("応答中…");
        break;
      case "text_delta": {
        ensureText().append(evt.content || "");
        turnText += evt.content || "";
        if (!voiceAuto) {
          const now = performance.now();
          textMouth.push(evt.content || "", now);
          if (textMouth.levelAt(now) > 0) beginMouth();
        }
        break;
      }
      case "thinking_delta":
        if (!turn) openTurn();
        if (!thinkSeg) {
          thinkSeg = thinkingSegment();
          // 思考は本文の前に置く（後段の text が append されるので、先頭に挿す）。
          turn.body.prepend(thinkSeg.root);
        }
        thinkSeg.append(evt.content || "");
        break;
      case "tool_call": {
        if (!turn) openTurn();
        // 本文の途中でツールが動いたら、そこで本文を区切る（順序を保つため）。
        textSeg?.finalize();
        textSeg = null;
        const card = toolSegment({ name: evt.name, input: evt.input, id: evt.id });
        card.fold = foldTool(card.root);
        tools.set(String(evt.id || ""), card);
        turn.body.append(card.root);
        break;
      }
      case "tool_result": {
        const card = tools.get(String(evt.id || ""));
        const ok = !(evt.result && typeof evt.result === "object" && evt.result.error);
        if (card) {
          card.settle(ok, evt.result);
          card.fold?.(); // settle は結果を開いてしまうので、畳んだ状態に戻す
        } else if (turn) {
          // 呼び出しを受け取っていない（別セッション・再接続）。結果だけ出す。
          const solo = toolSegment({ name: evt.name, input: null, id: evt.id });
          solo.settle(ok, evt.result);
          foldTool(solo.root);
          turn.body.append(solo.root);
        }
        break;
      }
      case "dialog_request":
        notify("ダイアログが届いた", evt.title || evt.message || "確認待ち");
        showDialog(evt);
        break;
      case "approval_requested":
        if (turn) turn.setAwaiting("承認待ち");
        void refreshBadge();
        notify("承認待ち", evt.summary || evt.command || "承認キューを見る");
        showApproval(evt);
        break;
      case "done": {
        // 本文は closeTurn の前にとる（finalize がテキストノードを Markdown の
        // ノードに差し替えるので、後では読めない）。
        // ツール呼び出しで textSeg が切れてもターン全文を渡すため累積を使う。
        const spoken = turn ? stripAnsi(turnText) : "";
        if (turn) {
          if (evt.usage) turn.setUsage(evt.usage);
          attachActions(turn.root, {
            id: evt.assistant_msg_id || "",
            role: "assistant",
            content: spoken,
          });
        }
        if (userRow)
          attachActions(userRow, { id: evt.user_msg_id || "", role: "user", content: userText });
        if (turn) {
          closeTurn("done");
          void speakIfEnabled(spoken, evt.assistant_msg_id);
        }
        userRow = null;
        userText = "";
        stopMouthSoon();
        status.textContent = "待機";
        setHeaderStatus("待機");
        void refreshHud(true);
        break;
      }
      case "turn_status":
        // setStatus（応答不要）。ANSI を剥がして出すだけ。
        status.textContent = stripAnsi(evt.status ?? evt.text ?? "") || "待機";
        break;
      case "possess":
        renderPossess(evt);
        break;
      case "possess_said":
        // 注入した発話は、サーバーが履歴に書いたものが返ってくる（楽観描画しない）。
        log.append(
          decorateRow(
            messageNode({ role: "assistant", content: evt.content }, { persona }),
            nowLabel(),
          ),
        );
        break;
      case "ui_event":
        // モックの uiEvent と同じ受け口（notify / setStatus / setWidget）。
        uiEvent(evt.method, evt.params);
        break;
      case "turn_cancelled":
        // 止めた。バブルは done で閉じる（サーバーが「（中断）」と done を続けて流す）。
        // ここで閉じると、後続の text_delta が新しいバブルを開いてしまう。
        // turn が無い（done が先に来た）ときに書くと「中断」のまま固まるので触らない。
        if (turn) {
          status.textContent = "中断";
          setHeaderStatus("中断");
        }
        stopMouthSoon();
        break;
      case "error":
        closeTurn("error");
        stopMouthSoon();
        status.textContent = "エラー";
        log.append(systemNode(evt.message || "エラー", "err"));
        break;
      default:
        break;
    }
    follow();
    if (evt.type === "turn_status") setHeaderStatus(status.textContent);
  };

  // ---- 応答必須ダイアログ（改訂18/19）。必ず答える。同時に2件来たらキューに積む
  // （前を上書きすると、応答しないままターンが 120 秒止まる）。
  const dlgQueue = [];

  // ---- 承認（改訂23 / #194 の削除ゲート 1群）。
  // サーバーは 120秒で deny に落ちるので、返答が遅れてもターンは止まらない。
  // 回答済み再送（epoch 全量再生）は弾く。判定は lib/approval.js のテスト済みの関数に任せる。
  const gate = createApprovalGate();

  function showApproval(evt) {
    const id = String(evt.approval_id || "");
    if (!gate.isNew(id)) return;
    const who = APPROVAL_LABEL[evt.tool_name] || "ファイル操作";
    // 回答したら消す。期限切れ(404)でも消す——古いカードを残すと押せるように見える。
    const decide = (allow) => {
      card.remove();
      sendApproval(post, persona, id, allow);
    };
    const card = el(
      "div",
      { class: "dlg glass wait" },
      el(
        "div",
        { class: "dlg-head" },
        el("span", { class: "badge y" }, "承認待ち"),
        el("span", {}, `承認 — ${who}`),
      ),
      evt.detail ? el("div", { class: "dlg-msg" }, String(evt.detail)) : null,
      el(
        "div",
        { class: "dlg-opts" },
        el(
          "button",
          { class: "btn", type: "button", onclick: () => decide(true) },
          "許可",
        ),
        el(
          "button",
          { class: "btn ghost", type: "button", onclick: () => decide(false) },
          "拒否",
        ),
      ),
    );
    dlgHost.append(card);
  }

  function showDialog(evt) {
    // 応答済みの再送（epoch 切替時の全量再生）は出さない。
    if (answered.has(String(evt.id))) return;
    // 不在なら聞かない。cancel を返して「答えが無かった」ことにし、ターンを待たせない。
    if (isAbsent()) {
      answered.add(String(evt.id));
      post(`/api/chat/${encodeURIComponent(persona)}/dialog`, {
        id: evt.id,
        cancelled: true,
      });
      sysmsg(
        `不在のため取り消した（${METHOD_LABEL[evt.method] || evt.method}）`,
        "off",
      );
      return;
    }
    dlgQueue.push(evt);
    if (dlgQueue.length === 1) renderDialog();
  }

  // 器はモック 549–560行:
  // .dlg.wait > .dlg-head(.badge + 種別) + .dlg-title + .dlg-opts(.dlg-opt) + .dlg-input + .dlg-foot
  function renderDialog() {
    const evt = dlgQueue[0];
    if (!evt) {
      dlgHost.replaceChildren();
      return;
    }
    const opts = Array.isArray(evt.options) ? evt.options : [];
    const answer = (body) => {
      answered.add(String(evt.id));
      post(`/api/chat/${encodeURIComponent(persona)}/dialog`, {
        id: evt.id,
        ...body,
      });
      dlgQueue.shift();
      renderDialog();
    };

    // 選択肢は .dlg-opt（番号 + ラベル + 補足）。素の button を画面に出さない。
    const opt = (n, label, onclick, desc) =>
      el(
        "button",
        { class: "dlg-opt", type: "button", onclick },
        el("span", { class: "num" }, String(n)),
        el(
          "span",
          {},
          label,
          desc ? el("span", { class: "desc" }, ` — ${desc}`) : null,
        ),
      );

    let field;
    if (evt.method === "confirm") {
      field = el(
        "div",
        { class: "dlg-opts" },
        opt(1, "はい", () => answer({ confirmed: true })),
        opt(2, "いいえ", () => answer({ confirmed: false })),
      );
    } else if (evt.method === "select" && opts.length) {
      const pick = (o) => (typeof o === "string" ? { label: o, value: o } : (o || {}));
      field = el(
        "div",
        { class: "dlg-opts" },
        opts.map((raw, i) => {
          const o = pick(raw);
          const label = o.label ?? o.value ?? "";
          return opt(i + 1, label, () => answer({ value: o.value ?? label }), o.description);
        }),
      );
    } else if (evt.method === "editor") {
      const ta = el("textarea", { rows: "6" }, evt.prefill || "");
      field = el(
        "div",
        {},
        el("div", { class: "dlg-input" }, ta),
        el(
          "div",
          { class: "dlg-foot" },
          el("button", { class: "btn", type: "button", onclick: () => answer({ value: ta.value }) }, "送る"),
        ),
      );
    } else {
      const inp = el("input", {
        type: "text",
        placeholder: evt.placeholder || "",
        value: evt.prefill || "",
      });
      field = el(
        "div",
        {},
        el(
          "div",
          { class: "dlg-input" },
          inp,
          el("button", { class: "btn", type: "button", onclick: () => answer({ value: inp.value }) }, "送る"),
        ),
      );
    }

    dlgHost.replaceChildren(
      el(
        "div",
        { class: "dlg glass wait" },
        el(
          "div",
          { class: "dlg-head" },
          el("span", { class: "badge" }, "応答待ち"),
          el("span", {}, `${METHOD_LABEL[evt.method] || evt.method} — ${evt.title || ""}`),
          el(
            "span",
            { style: "margin-left:auto" },
            dlgQueue.length > 1 ? `ターン停止中（他 ${dlgQueue.length - 1} 件待ち）` : "ターン停止中",
          ),
        ),
        evt.title ? el("div", { class: "dlg-title" }, evt.title) : null,
        evt.message ? el("div", { class: "dlg-msg" }, evt.message) : null,
        field,
        el(
          "div",
          { class: "dlg-foot" },
          el("span", { class: "dlg-note" }, "未応答のまま 120 秒で自動取消"),
          el(
            "button",
            { class: "btn ghost small", type: "button", onclick: () => answer({ cancelled: true }) },
            "キャンセル",
          ),
        ),
      ),
    );
  }

  // 入力履歴（#210 B）。シェルと違って、行頭/行末の上下で過去の送信を呼び戻す。
  const sentLog = [];
  let cursor = -1;
  const remember = (text) => {
    if (!text) return;
    if (sentLog.at(-1) !== text) sentLog.push(text);
    cursor = -1;
  };
  input.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
    if (!sentLog.length) return;
    const atStart = input.selectionStart === 0;
    const atEnd = input.selectionStart === input.value.length;
    // 履歴をたどっている間はケアット位置を見ない（代入直後は常に末尾にあるため）
    if (cursor < 0) {
      if (e.key === "ArrowUp" && !atStart) return;
      if (e.key === "ArrowDown" && !atEnd) return;
    }
    e.preventDefault();
    if (e.key === "ArrowUp") cursor = cursor < 0 ? sentLog.length - 1 : Math.max(0, cursor - 1);
    else cursor = cursor < 0 ? -1 : cursor + 1;
    if (cursor < 0) {
      input.value = "";
    } else {
      input.value = sentLog[cursor] ?? "";
      input.setSelectionRange(input.value.length, input.value.length);
    }
  });

  const send = async () => {
    const message = input.value.trim();
    if (!message && !pending.length) return;
    if (possess.state === "active" && !pending.length) {
      // 凭依中は「彼女として喋る」。画像は載せられないので、添付がある時だけ通常送信に落とす。
      const res = await post(`/api/dev/possess/${encodeURIComponent(persona)}/say`, {
        text: message,
        session_id: sessionId(),
      });
      if (res.ok) {
        input.value = "";
        remember(message);
        sysmsg(`凭依として差し込んだ: ${message}`);
      } else {
        sysmsg(`差し込めなかった: ${res.error}`);
      }
      return;
    }
    const images = await readPendingImages();
    const text = message || "（添付を送る）";
    input.value = "";
    remember(text);
    // 画像以外は workspace に上げ、パスを本文に足す（サーバーの本文には画像しか載らない）。
    const others = pending.filter((a) => !a.mime.startsWith("image/"));
    let bodyText = text;
    for (const a of others) {
      const up = await uploadAttachment(persona, a.file);
      if (up.ok) bodyText += `\n\n[添付] ${a.name}\n${up.data.workspace_path}`;
      else sysmsg(`${a.name} を上げられなかった: ${up.error}`);
    }
    clearPending();
    lastSent = { message: bodyText };
    const body = { message: bodyText, session_id: sessionId() };
    if (images.length) body.images = images;
    const res = await post(`/api/chat/${encodeURIComponent(persona)}`, body);
    if (!res.ok) {
      const box = el(
        "div",
        { class: "msg sys sysmsg err" },
        res.status === 409 ? "前のターンがまだ終わっていない。" : res.error,
      );
      // 失敗ターンの再試行（#213 C）。送った文を入れ直すだけでは添付が消えるので、
      // 「同じ内容でもう一度」をここに置く。
      box.append(
        el(
          "button",
          {
            class: "btn ghost tiny",
            type: "button",
            onclick: async () => {
              if (!lastSent) return;
              input.value = lastSent.message;
              lastSent = null;
              await send();
            },
          },
          "再試行",
        ),
      );
      log.append(box);
      status.textContent = "エラー";
      follow();
    }
  };
  sendBtn.onclick = send;

  // 停止（#254）。サーバーは Pi に abort を送り、降りなければプロセスごと落とす。
  // 途中までの本文は履歴に残る（done は止めた後で普通に届く）。
  const stopBtn = el(
    "button",
    { class: "btn ghost stop-btn", type: "button", title: "走っているターンを止める（途中までの本文は残る）" },
    "停止",
  );
  stopBtn.onclick = async () => {
    const res = await post(`/api/chat/${encodeURIComponent(persona)}/turn/current/cancel`, {});
    if (res.ok) {
      sysmsg("停止を頼んだ。途中までの本文は残る。");
      return;
    }
    sysmsg(
      res.status === 409
        ? "走っているターンが無い（停止は応答中だけ効く）。"
        : `停止に失敗: ${res.error}`,
    );
  };

  // 送信・停止・steer・follow-up の使い分け（#210 B / #254）。
  // 停止はターンを取り消す。follow-up は走っているターンが終わった後に続けて渡す。
  const followBtn = el(
    "button",
    {
      class: "btn ghost follow-btn",
      type: "button",
      title: "走っているターンが終わった後に続けて渡す",
    },
    "follow-up",
  );
  followBtn.onclick = async () => {
    const text = input.value.trim();
    if (!text) {
      sysmsg("follow-up する文を入れてから押す。");
      return;
    }
    const res = await post(`/api/chat/${encodeURIComponent(persona)}/follow_up`, {
      message: text,
    });
    if (res.ok) {
      input.value = "";
      remember(text);
      sysmsg(`follow-up を積んだ: ${text}`);
    } else {
      sysmsg(
        res.status === 409
          ? "走っているターンが無い（follow-up は応答中だけ効く）。"
          : `follow-up に失敗: ${res.error}`,
      );
    }
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) send();
  });

  // 割込み。本文は送らない——走っているターンに「指示」を差し込む口。
  steerBtn.onclick = async () => {
    const text = input.value.trim();
    if (!text) {
      sysmsg("steer する文を入れてから押す。");
      return;
    }
    const res = await post(`/api/chat/${encodeURIComponent(persona)}/steer`, {
      message: text,
    });
    if (res.ok) {
      input.value = "";
      sysmsg(`割込みを送った: ${text}`);
    } else {
      sysmsg(
        res.status === 409
          ? "走っているターンが無い（steer は応答中だけ効く）。"
          : `steer に失敗: ${res.error}`,
      );
    }
  };

  // 依頼 → 承認 → 解除。requested のまま押されたら取り下げる（行き止まりを作らない）。
  possessBtn.onclick = () => void possessAct(possess.state === "idle" ? "request" : "release");

  // 最新へ追従。ユーザーが上に遡って読んでいる間は掴まない（#210 A のスクロール追従）。
  // 「底に居るか」はセンチネルの可視性で見る。scrollHeight をスクロール毎に読むと
  // その場でレイアウトを取り直すことになり、1000件で 1フレーム 80ms 台まで落ちた（実測）。
  let pinned = true;
  const endMark = el("div", { class: "msgs-end", "aria-hidden": "true" });
  const jumpBtn = el(
    "button",
    {
      class: "btn ghost jump-latest",
      type: "button",
      hidden: true,
      onclick: () => {
        pinned = true;
        jumpBtn.hidden = true;
        log.scrollTop = log.scrollHeight;
      },
    },
    "最新へ ",
    icon("arrowDown", 12),
  );
  new IntersectionObserver(
    ([e]) => {
      pinned = e.isIntersecting;
      jumpBtn.hidden = pinned;
    },
    { root: log, rootMargin: "0px 0px 32px 0px" },
  ).observe(endMark);
  log.append(endMark);
  const follow = () => {
    if (pinned) log.scrollTop = log.scrollHeight;
  };

  // 話者は名前を主・ロールを従に割り、時刻を足す（#294）。chatmsg.js は名前を1本の文字列で
  // 入れるので割るのはここ（DOM）だけ。名前が mainName で始まる行だけ触る（「あなた」は対象外）。
  const decorateRow = (row, time) => {
    const nameEl = row.querySelector(".chip-name");
    const sp = bubbleSpeaker(persona);
    // /api/personas の personas は文字列配列で、role は personaRoles 側に居る。
    const own = sp.role_ || state.personaRoles?.[persona] || "";
    const role = roleSuffix(sp.persona, own);
    const main = mainName(sp.persona);
    if (nameEl && role && nameEl.textContent.trim().startsWith(main)) {
      nameEl.textContent = main;
      nameEl.after(el("span", { class: "chip-role" }, role));
    }
    if (time) row.querySelector(".who")?.append(el("time", { class: "msg-time" }, time));
    return row;
  };
  const nowLabel = () => timeLabel(new Date().toISOString());

  // ツール行は「名前・状態・所要」の1行に畳み、ヘッダを押した時だけ結果を開く（#294）。
  // settle() が .tool-out の hidden を外すので、開閉の正は data-open に持たせる。
  const foldTool = (seg) => {
    const out = seg?.querySelector(".tool-out");
    const head = seg?.querySelector(".tool-head");
    if (!out || !head) return null;
    const apply = () => {
      out.hidden = out.dataset.open !== "1";
    };
    const toggle = () => {
      if (!out.textContent) return; // 結果がまだ無いうちは開く意味が無い
      out.dataset.open = out.dataset.open === "1" ? "" : "1";
      apply();
    };
    head.tabIndex = 0;
    head.setAttribute("role", "button");
    head.addEventListener("click", toggle);
    head.addEventListener("keydown", (e) => {
      if (e.target !== head) return;
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        toggle();
      }
    });
    apply();
    return apply;
  };

  // 左レールは 900px 未満で drawer に畳む（細部は #293。ここは開閉の口だけ）。
  root.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const dock = root.querySelector(".dock");
    // 右サイドバーは trapFocus 側が Escape を扱う（二重に閉じない）。
    if (!dock || dock.classList.contains("right-open")) return;
    dock.classList.remove("rail-open");
  });
  const railToggle = el(
    "button",
    {
      class: "btn ghost tiny rail-toggle",
      type: "button",
      "aria-label": "会話の一覧を開閉する",
    },
    icon("menu", 18),
  );
  const badge = el(
    "button",
    {
      class: "btn ghost tiny approvals-badge",
      type: "button",
      hidden: true,
      title: "承認待ちを開く",
      onclick: () => openDrawer(),
    },
    "",
  );
  // 「人の番」の件数は承認キューと同じ口（承認待ちだけが返る）から取る。
  const refreshBadge = async () => {
    const res = await get("/api/dev/approvals");
    const n = res.ok ? (res.data?.approvals || []).length : 0;
    badge.hidden = n === 0;
    badge.textContent = n ? `人の番 ${n}` : "";
  };

  // 承認キューは drawer（#294）。id は focusApprovalsPanel が探すので据え置く。
  const drawerBody = el("div", { id: "dock-approvals", class: "drawer-body" });
  const drawer = el(
    "aside",
    { id: "approval-drawer", class: "drawer", hidden: true, "aria-label": "承認キュー" },
    el(
      "div",
      { class: "drawer-head" },
      el("strong", {}, "承認キュー"),
      el(
        "button",
        { class: "btn ghost tiny", type: "button", "aria-label": "閉じる", onclick: () => closeDrawer() },
        icon("x", 14),
      ),
    ),
    drawerBody,
  );
  let trap = null;
  function closeDrawer() {
    if (drawer.hidden) return;
    drawer.hidden = true;
    trap?.release();
    trap = null;
    void refreshBadge();
  }
  function openDrawer() {
    drawer.hidden = false;
    trap = trapFocus(drawer, { onEscape: closeDrawer });
    focusApprovalsPanel(root);
  }

  // 入力を広く取るため、主の列は「入力・送信・停止」だけにする。添付は道具の列へ（#304）。
  // ペルソナ切り替えはページヘッダー側に置く（入力欄からは外した）。
  // steer / follow-up / 凭依 は副の列へ逃がす（機能は据え置き）。
  const composer = el(
    "div",
    { class: "composer-bar" },
    pendingBox,
    el("div", { class: "chat-input" }, filePick, input, sendBtn, stopBtn),
    el("div", { class: "composer-tools" }, attachBtn, followBtn, steerBtn, possessBtn),
  );
  // 入力欄は中身に合わせて伸ばす（上限は CSS の max-height:160px）。
  input.addEventListener("input", () => {
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight || 0, 160)}px`;
  });

  // 会話タブのアバター（#327 / #331）。左ステージ + 右メッセージ列。
  const chatMain = el("div", { class: "chat-main" }, log, jumpBtn);
  const chatBody = el("div", { class: "chat-body" }, chatMain);
  const genHost = el("div", { class: "avatar-gen-host" });
  const hud = createStatusHud();
  let hudState = null;
  let hudLoaded = false;
  let stage = null;
  const mountStage = () => {
    stage?.dispose();
    const holder = el("div");
    const next = createAvatarStage(holder, { persona, get, faceSrc });
    const fig = holder.firstElementChild;
    if (fig) {
      const frame = fig.querySelector(".avatar-stage-frame");
      frame?.append(hud.el);
      fig.append(genHost);
      chatBody.prepend(fig);
    }
    stage = next;
    if (hudState) stage.setState({ emotion: hudState.emotion });
  };
  mountStage();
  const gen = createAvatarGenerator(genHost, {
    persona,
    onDone: () => {
      mountStage();
      // 発話中に作り直したら、残りのターンでも口パクを続ける。
      applySpeaking();
    },
  });

  let hudSeq = 0;
  const refreshHud = async (animate) => {
    const seq = ++hudSeq;
    try {
      const res = await get(`/api/v2/overview/${encodeURIComponent(persona)}`);
      if (!res.ok || seq !== hudSeq) return;
      const next = hudStateFromOverview(res.data);
      hud.update(next, { animate: animate && hudLoaded });
      hudLoaded = true;
      hudState = next;
      stage?.setState({ emotion: next.emotion });
    } catch {
      // overview が落ちていても画面は壊さない（前回の表示を残す）。
    }
  };
  void refreshHud(false);
  const onVisibility = () => {
    if (!document.hidden) void refreshHud(true);
  };
  document.addEventListener("visibilitychange", onVisibility);

  const storedFlag = (key) => {
    try {
      return localStorage.getItem(key) !== "0";
    } catch {
      return true;
    }
  };
  const saveFlag = (key, on) => {
    try {
      localStorage.setItem(key, on ? "1" : "0");
    } catch {
      // 保存できない環境でも切替はそのまま効く。
    }
  };
  const avatarOn = storedFlag("nous.avatar");
  const iconToggle = (cls, iconName, label, on) =>
    el(
      "button",
      {
        class: `chat-icon-btn ${cls}`,
        type: "button",
        title: label,
        "aria-label": label,
        "aria-pressed": String(on),
      },
      icon(iconName, 16),
    );
  const avatarToggle = iconToggle("avatar-toggle", "user", "アバター ON/OFF", avatarOn);
  avatarToggle.addEventListener("click", () => {
    const next = chatPanel.dataset.avatar === "0";
    chatPanel.dataset.avatar = next ? "1" : "0";
    avatarToggle.setAttribute("aria-pressed", String(next));
    saveFlag("nous.avatar", next);
  });
  const toolsToggle = el(
    "button",
    { class: "chat-icon-btn tools-toggle", type: "button", "aria-label": "ファイル・カンバン・端末を開閉する", "aria-expanded": "false", "aria-controls": "dev-dock-right", title: "ファイル・カンバン・端末" },
    icon("panelRight", 16),
  );
  const voiceToggle = iconToggle("voice-toggle", "volume", "ボイス ON/OFF", voiceOn);
  voiceToggle.addEventListener("click", () => {
    voiceOn = !voiceOn;
    voiceToggle.setAttribute("aria-pressed", String(voiceOn));
    saveFlag("nous.voice", voiceOn);
    if (!voiceOn) stopSpeech();
    void refreshVoiceAuto();
  });

  const textMouth = createTextMouth();
  let mouthTimer = null;
  const mouth = () => textMouth.levelAt(performance.now());
  let mouthOn = false;
  let audioSpeaking = false;
  // 口の状態はテキスト口パクと音声再生のどちらか一方だけから決める。
  // 音声再生中は mouth リーダを外して stage の sin 波フォールバックに任せる。
  const applySpeaking = () => {
    if (audioSpeaking) stage.setState({ speaking: true, mouth: null });
    else if (mouthOn) stage.setState({ speaking: true, mouth });
    else stage.setState({ speaking: false });
  };
  const stopSpeech = () => {
    speakSeq += 1; // await 中の読み上げも世代で止める。
    if (playing) {
      playing.stop();
      playing = null;
    }
    audioSpeaking = false;
    applySpeaking();
  };
  const trackPlayback = (player) => {
    if (playing !== player) return; // 置き換えられた古い再生では口パクを立てない。
    audioSpeaking = true;
    applySpeaking();
    const done = () => {
      if (playing !== player) return; // 古い再生の終了で新しい再生の口パクを消さない。
      playing = null;
      audioSpeaking = false;
      applySpeaking();
    };
    Promise.resolve(player.finished).then(done, done);
  };
  const beginMouth = () => {
    clearTimeout(mouthTimer);
    mouthTimer = null;
    if (!mouthOn) {
      mouthOn = true;
      applySpeaking();
    }
  };
  const endMouth = () => {
    clearTimeout(mouthTimer);
    mouthTimer = null;
    if (!mouthOn) return;
    mouthOn = false;
    applySpeaking();
  };
  const stopMouthSoon = () => {
    clearTimeout(mouthTimer);
    mouthTimer = setTimeout(endMouth, 450);
  };

  const chatPanel = el(
    "div",
    { class: "chat-pane", "data-avatar": avatarOn ? "1" : "0" },
    el(
      "header",
      { class: "chat-head" },
      railToggle,
      // 見出しは表示名（#297）。生IDは宛先の内部値でしか使わない。
      el("strong", { class: "grow" }, mainName(persona)),
      badge,
      toolsToggle,
      avatarToggle,
      voiceToggle,
      status,
    ),
    chatBody,
    banner,
    dlgHost,
    composer,
  );

  // ドラッグ&ドロップとペースト（#213 B）。添付ボタンと同じ経路に流す。
  const dropZone = el("div", { class: "drop-veil", hidden: true }, "ここに落とす");
  chatPanel.append(dropZone);
  let dragDepth = 0;
  const hasFiles = (e) => Array.from(e.dataTransfer?.types || []).includes("Files");
  chatPanel.addEventListener("dragenter", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth += 1;
    dropZone.hidden = false;
  });
  chatPanel.addEventListener("dragover", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  });
  chatPanel.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) dropZone.hidden = true;
  });
  chatPanel.addEventListener("drop", async (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth = 0;
    dropZone.hidden = true;
    await addFiles(e.dataTransfer.files);
  });
  // 画像のペースト。クリップボードのファイルだけ拾う（テキストは通常入力に任せる）。
  input.addEventListener("paste", async (e) => {
    const files = Array.from(e.clipboardData?.files || []);
    if (!files.length) return;
    e.preventDefault();
    await addFiles(files);
  });

  // 旧保存の掃除と群像パネルの左カラム移設（#349）。mountDock が読む前に正規化する。
  // 一度移したら nous.dock.groupMoved を立て、以後のユーザー操作による移動は尊重する。
  const normalizeDockStorage = () => {
    // localStorage が投げる環境（プライベートモード等）や破損JSONは黙って諦める。
    try {
      const raw = localStorage.getItem("nous.dock");
      if (raw === null) {
        localStorage.setItem("nous.dock.groupMoved", "1");
        return;
      }
      const saved = JSON.parse(raw);
      if (!saved) {
        localStorage.setItem("nous.dock.groupMoved", "1");
        return;
      }
      const ids = new Set([...DOCK.left, ...DOCK.center, ...DOCK.right].map((p) => p.id));
      let changed = false;
      if (!saved.cols) saved.cols = [];
      const cols = saved.cols;
      for (const c of cols) {
        const before = c.panels || [];
        const next = before.filter((id) => ids.has(id));
        if (next.length !== before.length) {
          c.panels = next;
          changed = true;
        }
      }
      if (!localStorage.getItem("nous.dock.groupMoved")) {
        for (const c of cols) {
          const before = c.panels || [];
          const next = before.filter((id) => id !== "dock-group");
          if (next.length !== before.length) {
            c.panels = next;
            changed = true;
          }
        }
        let left = cols.find((c) => c.col === "left");
        if (!left) {
          left = { col: "left", panels: [] };
          cols.push(left);
        }
        left.panels = [...(left.panels || []), "dock-group"];
        changed = true;
        localStorage.setItem("nous.dock.groupMoved", "1");
      }
      if (changed) localStorage.setItem("nous.dock", JSON.stringify(saved));
    } catch {}
  };
  normalizeDockStorage();
  mountDock(
    root,
    {
      "dock-agents": agentsPanel(persona),
      "dock-sessions": sessionsPanel(persona, sysmsg),
      "dock-ftree": filesPanel(),
      "dock-chat": chatPanel,
      "dock-kanban": kanbanPanel(),
      "dock-term": terminalPanel(),
      "dock-group": groupPanel(),
      "dock-widget": el("div", { id: "widget-body" }),
    },
    DOCK,
  );
  drawerBody.append(approvalsPanel(persona));
  root.append(drawer);
  root.querySelector(".dock")?.classList.add("chat-dock");
  void refreshBadge();

  // 分岐（#210 C）。pi-web の "Edit from here" は木の active_leaf を戻すだけで済む
  // （ロールバックは非破壊で、ノードを消さない）。各行の右に小さく置く。
  const branchFrom = async (msg) => {
    if (!msg?.id) return;
    const res = await post(
      `/api/chat/${encodeURIComponent(persona)}/sessions/${encodeURIComponent(sessionId())}/rollback`,
      { from_id: msg.id },
    );
    if (res.ok) {
      sysmsg(`ここから分岐した（以降は送り直しになる）。`);
      state.session = sessionId(); // 同じセッションのまま
      refresh();
    } else {
      sysmsg(`分岐に失敗: ${res.error}`);
    }
  };
  // 利用者の発言を書き換える（#219 群3の残り）。木のノードを置き換えるだけなので
  // 非破壊だが、CD が同時に送っている場合に備えて版を渡す。409 は黙って飲まない。
  const editMessage = async (msg, node) => {
    if (!msg?.id) return;
    const box = el("textarea", { rows: "3" }, String(msg.content ?? ""));
    const save = el("button", { class: "btn small", type: "button" }, "保存");
    const cancel = el("button", { class: "btn ghost small", type: "button" }, "取消");
    const form = el("div", { class: "edit-form" }, box, el("div", { class: "actions" }, save, cancel));

    save.addEventListener("click", async () => {
      const text = box.value.trim();
      if (!text) return;
      save.disabled = true;
      const res = await put(
        `/api/chat/${encodeURIComponent(persona)}/sessions/${encodeURIComponent(sessionId())}/messages/${encodeURIComponent(msg.id)}`,
        { content: text },
      );
      save.disabled = false;
      if (!res.ok) {
        // 409 は「別の書き込みが先に入った」。上書きせずに再読込させる。
        sysmsg(res.status === 409 ? "先に別の更新が入った。読み直してから書いて。" : `編集に失敗: ${res.error}`);
        return;
      }
      refresh();
    });
    cancel.addEventListener("click", () => form.remove());
    (node.querySelector(".msg-body") ?? node).append(form);
  };

  function attachActions(row, msg) {
    const foot = row?.querySelector(".msg-foot");
    if (!foot) return row;
    if (foot.querySelector(".msg-acts")) return row;
    const buttons = [];
    // 利用者の発言は「書き換える」、エージェントの発言は「ここから分岐する」。
    // どちらも木を非破壊で触るが意味が違うので、ボタンを分ける。id が無い
    // 旧形式の履歴では分岐・編集はできないので、読み上げとコピーだけを出す。
    if (msg?.id) {
      if (msg.role === "user") {
        buttons.push(
          actionButton("pencil", "この発言を書き換える（版が違えば 409 で弾かれる）", () =>
            editMessage(msg, row),
          ),
        );
      } else {
        buttons.push(
          actionButton("branch", "この発言の前で分岐する（以降を送り直す）", () => branchFrom(msg)),
        );
      }
    }
    if (msg?.role !== "user") {
      const replay = replayButton(String(msg?.content ?? ""), msg?.id);
      if (replay) buttons.push(replay);
    }
    const text = String(msg?.content ?? "");
    if (text.trim()) buttons.push(copyButton(text));
    if (!buttons.length) return row;
    const acts = el("span", { class: "msg-acts" }, ...buttons);
    foot.prepend(acts);
    foot.hidden = false;
    return row;
  }

  const withBranch = (node, msg) => {
    attachActions(node, msg);
    return node;
  };

  for (const m of await loadHistory(persona)) {
    const row = decorateRow(bubble(m, persona), timeLabel(m.ts, m.time));
    for (const seg of row.querySelectorAll(".seg-tool")) foldTool(seg);
    log.append(withBranch(row, m));
  }
  log.scrollTop = log.scrollHeight;
  status.textContent = "待機";

  // 不在に切り替わった瞬間、応答待ちを全部取り消す（モックの .dlg.off と同じ規則）。
  const onAbsent = (e) => {
    if (!e.detail?.absent) return;
    dlgQueue.length = 0; // 全部「答えが無かった」ことにする（再描画せずに捨てる）
    dlgHost.replaceChildren();
  };
  window.addEventListener("nous:absent", onAbsent);
  ctx?.onLeave?.(() => window.removeEventListener("nous:absent", onAbsent));

  // topbar の承認バッジ（app.js）はここを叩く。app.js 側は event を投げるだけ。
  // topbar の承認バッジからは drawer を開く（中身の先頭へ focus は focusApprovalsPanel）。
  const onFocusApprovals = () => {
    window.__nousFocusApprovals = false;
    openDrawer();
  };
  window.addEventListener("nous:focus-approvals", onFocusApprovals);
  ctx?.onLeave?.(() => window.removeEventListener("nous:focus-approvals", onFocusApprovals));
  if (window.__nousFocusApprovals) onFocusApprovals();

  // 再入（タブ往復で前回の loadDev が fetch 待ちのまま残る）で購読が漏れるので、
  // leave フックに頼らずここでも前回分を閉じる。
  livePending?.close();
  const sub = subscribeEvents(persona, onEvent, (s) => {
    setSseState(s === "open");
    if (s === "open") status.textContent = "待機";
  });
  livePending = sub;
  // タブを離れたら購読を止める（重複接続を防ぐ）。
  ctx?.onLeave?.(() => sub.close());
  ctx?.onLeave?.(() => {
    left = true;
    playing?.stop();
    playing = null;
    speakSeq += 1;
    clearTimeout(mouthTimer);
    mouthOn = false;
    audioSpeaking = false;
    document.removeEventListener("visibilitychange", onVisibility);
    gen.dispose();
    hud.dispose();
    stage.dispose();
  });
}
