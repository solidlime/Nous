/* 開発タブ。3列ドック: 左=セッション、中=チャット（+承認/ダイアログ）、右=カンバン枠。
 * 送信は POST /api/chat/{persona} で 202 を受け、本文は SSE で流れてくる（E3 チャット分離）。
 */
import { createApprovalGate, sendApproval } from "../lib/approval.js";
import { el, ensurePersona, get, post, refresh, render, state } from "../lib/core.js";
import { subscribeEvents } from "../lib/events.js";

const METHOD_LABEL = { select: "選択", confirm: "確認", input: "入力", editor: "編集" };
const APPROVAL_LABEL = { bash: "シェル", sandbox: "隔離シェル" };

// 改訂18: statusText には ANSI が混ざる。表示前に剥がす。
const ANSI = /\u001b\[[0-9;]*[A-Za-z]/g;
const stripAnsi = (t) => String(t ?? "").replace(ANSI, "");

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

let livePending = null; // このモジュールが開いている購読（再入時に自分で閉じる）

export async function loadDev(root, ctx) {
  const persona = await ensurePersona();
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
  const answered = new Set(); // 応答済みダイアログ id（epoch 全量再生で蘇るのを弾く）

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
      case "approval_requested":
        showApproval(evt);
        break;
      case "done":
        streaming = null;
        status.textContent = "待機";
        break;
      case "turn_status":
        // setStatus（応答不要）。ANSI を剥がして出すだけ。
        status.textContent = stripAnsi(evt.status ?? evt.text ?? "") || "待機";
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
      { class: "dlg glass" },
      el("div", { class: "dlg-head" }, `承認 — ${who}`),
      evt.detail ? el("div", { class: "dlg-msg" }, String(evt.detail)) : null,
      el(
        "div",
        { class: "dlg-opts" },
        el("button", { class: "btn", type: "button", onclick: () => decide(true) }, "許可"),
        el("button", { class: "btn ghost", type: "button", onclick: () => decide(false) }, "拒否"),
      ),
    );
    dlgHost.append(card);
  }

  function showDialog(evt) {
    // 応答済みの再送（epoch 切替時の全量再生）は出さない。
    if (answered.has(String(evt.id))) return;
    dlgQueue.push(evt);
    if (dlgQueue.length === 1) renderDialog();
  }

  function renderDialog() {
    const evt = dlgQueue[0];
    if (!evt) {
      dlgHost.replaceChildren();
      return;
    }
    const opts = Array.isArray(evt.options) ? evt.options : [];
    const answer = (body) => {
      answered.add(String(evt.id));
      post(`/api/chat/${encodeURIComponent(persona)}/dialog`, { id: evt.id, ...body });
      dlgQueue.shift();
      renderDialog();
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
        el(
          "div",
          { class: "dlg-head" },
          `${METHOD_LABEL[evt.method] || evt.method} — ${evt.title || ""}${dlgQueue.length > 1 ? `（他 ${dlgQueue.length - 1} 件待ち）` : ""}`,
        ),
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

  // 再入（タブ往復で前回の loadDev が fetch 待ちのまま残る）で購読が漏れるので、
  // leave フックに頼らずここでも前回分を閉じる。
  livePending?.close();
  const sub = subscribeEvents(persona, onEvent, (s) => {
    if (s === "open") status.textContent = "待機";
  });
  livePending = sub;
  // タブを離れたら購読を止める（重複接続を防ぐ）。
  ctx?.onLeave?.(() => sub.close());}
