/* 開発タブ。3列ドック: 左=セッション、中=チャット（+承認/ダイアログ）、右=カンバン枠。
 * 送信は POST /api/chat/{persona} で 202 を受け、本文は SSE で流れてくる（E3 チャット分離）。
 */
import { el, get, post, refresh, render, state } from "../lib/core.js";
import { subscribeEvents } from "../lib/events.js";

const METHOD_LABEL = { select: "選択", confirm: "確認", input: "入力", editor: "編集" };

function sessionId() {
  return state.session || "main";
}

function bubble(msg) {
  return el(
    "div",
    { class: `msg ${msg.role}` },
    el("div", { class: "msg-role" }, msg.role === "user" ? "あなた" : "エージェント"),
    el("div", { class: "msg-body" }, msg.content ?? ""),
  );
}

async function loadHistory(persona) {
  const res = await get(`/api/chat/${encodeURIComponent(persona)}/sessions/${encodeURIComponent(sessionId())}`);
  return res.ok ? res.data.messages || [] : [];
}

export async function loadDev(root, ctx) {
  const persona = state.persona;
  if (!persona) {
    render(root, el("p", { class: "muted" }, "先にエージェントタブで相手を選ぶ。"));
    return;
  }

  const log = el("div", { class: "msgs" });
  const status = el("span", { class: "status muted" }, "接続中…");
  const input = el("textarea", { class: "composer-input", rows: "3", placeholder: "メッセージ（Ctrl+Enter で送信）" });
  const sendBtn = el("button", { class: "btn", type: "button" }, "送信");
  const dlgHost = el("div", { class: "dlg-host" });

  let streaming = null;
  let pending = null;

  // ---- 受信。1イベント = 1 DOM 更新。 ----
  const onEvent = (evt) => {
    switch (evt.type) {
      case "turn_started":
        if (evt.user_message) log.append(bubble({ role: "user", content: evt.user_message }));
        streaming = bubble({ role: "assistant", content: "" });
        log.append(streaming);
        status.textContent = "応答中…";
        break;
      case "text_delta":
        if (!streaming) {
          streaming = bubble({ role: "assistant", content: "" });
          log.append(streaming);
        }
        streaming.lastElementChild.textContent += evt.content || "";
        break;
      case "thinking_delta":
        break;
      case "dialog_request":
        showDialog(evt);
        break;
      case "done":
        streaming = null;
        status.textContent = "待機";
        break;
      case "error":
        streaming = null;
        status.textContent = "エラー";
        log.append(el("div", { class: "msg err" }, evt.message || "エラー"));
        break;
      default:
        break;
    }
    log.scrollTop = log.scrollHeight;
  };

  // ---- 応答必須ダイアログ（改訂18/19）。必ず答える。 ----
  function showDialog(evt) {
    const opts = Array.isArray(evt.options) ? evt.options : [];
    const answer = (body) => {
      post(`/api/chat/${encodeURIComponent(persona)}/dialog`, { id: evt.id, ...body });
      dlgHost.replaceChildren();
    };

    let field;
    if (evt.method === "confirm") {
      field = el(
        "div",
        { class: "dlg-opts" },
        el("button", { class: "btn", type: "button", onclick: () => answer({ confirmed: true }) }, "はい"),
        el("button", { class: "btn ghost", type: "button", onclick: () => answer({ confirmed: false }) }, "いいえ"),
      );
    } else if (evt.method === "select" && opts.length) {
      const labels = opts.map((o) => (typeof o === "string" ? o : o.label ?? o.value ?? ""));
      field = el(
        "div",
        { class: "dlg-opts" },
        labels.map((label, i) =>
          el("button", { class: "btn ghost", type: "button", onclick: () => answer({ value: opts[i]?.value ?? label }) }, label),
        ),
      );
    } else if (evt.method === "editor") {
      const ta = el("textarea", { rows: "6" }, evt.prefill || "");
      field = el("div", {}, ta, el("button", { class: "btn", type: "button", onclick: () => answer({ value: ta.value }) }, "送る"));
    } else {
      const inp = el("input", { type: "text", placeholder: evt.placeholder || "", value: evt.prefill || "" });
      field = el(
        "div",
        { class: "dlg-row" },
        inp,
        el("button", { class: "btn", type: "button", onclick: () => answer({ value: inp.value }) }, "送る"),
      );
    }

    dlgHost.replaceChildren(
      el(
        "div",
        { class: "dlg glass" },
        el("div", { class: "dlg-head" }, `${METHOD_LABEL[evt.method] || evt.method} — ${evt.title || ""}`),
        evt.message ? el("div", { class: "dlg-msg" }, evt.message) : null,
        field,
        el("button", { class: "btn ghost small", type: "button", onclick: () => answer({ cancelled: true }) }, "キャンセル"),
      ),
    );
  }

  const send = async () => {
    const message = input.value.trim();
    if (!message) return;
    input.value = "";
    const res = await post(`/api/chat/${encodeURIComponent(persona)}`, { message, session_id: sessionId() });
    if (!res.ok) {
      log.append(el("div", { class: "msg err" }, res.status === 409 ? "前のターンがまだ終わっていない。" : res.error));
      status.textContent = "エラー";
    }
  };
  sendBtn.onclick = send;
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) send();
  });

  render(
    root,
    el(
      "div",
      { class: "dev-dock" },
      el(
        "aside",
        { class: "pane", "data-pane": "left" },
        el("h3", {}, "セッション"),
        el("div", { class: "session-list" }, el("button", { class: "sess active", type: "button" }, sessionId())),
        el("h3", {}, "エージェント"),
        el(
          "div",
          { class: "session-list" },
          state.personas.map((id) =>
            el(
              "button",
              { class: `sess${id === persona ? " active" : ""}`, type: "button", onclick: () => { state.persona = id; refresh(); } },
              id,
            ),
          ),
        ),
      ),
      el(
        "main",
        { class: "pane", "data-pane": "center" },
        el("header", { class: "chat-head" }, el("strong", {}, persona), status),
        log,
        dlgHost,
        el("div", { class: "composer" }, input, sendBtn),
      ),
      el("aside", { class: "pane", "data-pane": "right" }, el("h3", {}, "カンバン"), el("p", { class: "muted" }, "カンバンは S6 で繋ぐ。")),
    ),
  );

  for (const m of await loadHistory(persona)) log.append(bubble(m));
  log.scrollTop = log.scrollHeight;
  status.textContent = "待機";

  pending = subscribeEvents(persona, onEvent, (s) => {
    if (s === "open") status.textContent = "待機";
  });
  // タブを離れたら購読を止める（重複接続を防ぐ）。
  ctx?.onLeave?.(() => pending?.close());
}
