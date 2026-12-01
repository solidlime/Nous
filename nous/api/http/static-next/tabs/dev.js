/* 開発タブ。改訂22 の3列ドック（モック 484–600行の構成）をそのまま使う。
 * 左=エージェント/セッション/ファイルツリー、中=チャット（+承認/ダイアログ/steer）、右=カンバン枠。
 * 送信は POST /api/chat/{persona} で 202 を受け、本文は SSE で流れてくる（E3 チャット分離）。
 */
import { createApprovalGate, sendApproval } from "../lib/approval.js";
import {
  hashMatches,
  mergeBlockedReason,
  shortHash,
  STATUS_LABEL,
} from "../lib/approvalqueue.js";
import { el, ensurePersona, get, post, refresh, state } from "../lib/core.js";
import { mountDock } from "../lib/dock.js";
import { subscribeEvents } from "../lib/events.js";
import { isAbsent, setHeaderStatus, setSseState } from "../lib/shell.js";

const METHOD_LABEL = {
  select: "選択",
  confirm: "確認",
  input: "入力",
  editor: "編集",
};
const APPROVAL_LABEL = { bash: "シェル", sandbox: "隔離シェル" };
// ドックの右列。承認キューはカンバンの下に置く（どちらも「人間の番」を並べる棚）。
const DOCK = {
  left: [
    { id: "dock-agents", title: "エージェント" },
    { id: "dock-sessions", title: "セッション一覧" },
    { id: "dock-ftree", title: "ファイルツリー" },
  ],
  center: [{ id: "dock-chat", title: "チャット" }],
  right: [
    { id: "dock-kanban", title: "カンバン" },
    { id: "dock-approvals", title: "承認キュー" },
  ],
};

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
    el(
      "div",
      { class: "msg-role" },
      msg.role === "user" ? "あなた" : "エージェント",
    ),
    el("div", { class: "msg-body" }, msg.content ?? ""),
  );
}

async function loadHistory(persona) {
  const res = await get(
    `/api/chat/${encodeURIComponent(persona)}/sessions/${encodeURIComponent(sessionId())}`,
  );
  return res.ok ? res.data.messages || [] : [];
}

// ---- ドックの左列。モックの .agent-mini / .sess-mini と同じ見た目。 ----
function agentsPanel(persona) {
  const list = el("div", { class: "agent-mini-list" });
  for (const id of state.personas) {
    list.append(
      el(
        "button",
        {
          class: `agent-mini${id === persona ? " active" : ""}`,
          type: "button",
          "data-persona-mini": id,
          onclick: () => {
            state.persona = id;
            refresh();
          },
        },
        el("img", {
          class: "avatar-img",
          src: `/static-next/assets/char-${id}.webp`,
          alt: id,
          loading: "lazy",
        }),
        el("span", {}, id),
        el(
          "span",
          { class: `badge ${id === persona ? "g" : "gray"}` },
          id === persona ? "選択中" : "待機",
        ),
      ),
    );
  }
  if (!state.personas.length)
    list.append(el("p", { class: "muted" }, "ペルソナが居ない。"));
  return list;
}

function sessionsPanel(persona) {
  return el(
    "div",
    {},
    el(
      "div",
      { class: "sess-mini" },
      el("b", {}, sessionId()),
      ` ${persona} — 現在のセッション`,
      el("span", { class: "badge g" }, "running"),
    ),
    // セッション一覧 API はまだ無い（ブリッジは main 固定）。あるように見せない。
    el(
      "p",
      { class: "muted", style: "font-size:12px;margin-top:8px" },
      "複数セッションの一覧は S6 で繋ぐ。",
    ),
  );
}

let livePending = null; // このモジュールが開いている購読（再入時に自分で閉じる）

// ---- 承認キュー（S6-4 / #190）。依頼 → diff 固定 → 承認 → マージ をこの棚だけで閉じる。
// マージは「表示している diff_hash をそのまま送る」。書き換えればサーバーが 409 で拒む。
function approvalsPanel(persona) {
  const list = el("div", { class: "approvals" });
  const note = el("p", { class: "muted" }, "読み込み中…");

  const project = el("input", {
    type: "text",
    placeholder: "project",
    value: state.project || "",
  });
  const instruction = el("textarea", {
    rows: "2",
    placeholder: "依頼内容（開発ワーカーに渡す）",
  });
  const taskBtn = el("button", { class: "btn", type: "button" }, "依頼");

  taskBtn.onclick = async () => {
    const p = project.value.trim();
    const text = instruction.value.trim();
    if (!p || !text) {
      note.textContent = "project と依頼内容の両方が要る。";
      return;
    }
    taskBtn.disabled = true;
    const res = await post("/api/dev/task", {
      persona,
      project: p,
      instruction: text,
    });
    taskBtn.disabled = false;
    if (res.ok) {
      instruction.value = "";
      note.textContent = `依頼を積んだ: ${res.data.job_id}`;
      reload();
    } else {
      note.textContent =
        res.status === 409
          ? "ワーカーが塞がっている。"
          : `依頼に失敗: ${res.error}`;
    }
  };

  async function act(row, path, body, okText) {
    const res = await post(
      `/api/dev/approvals/${encodeURIComponent(row.approval_id)}/${path}`,
      body,
    );
    if (res.ok) note.textContent = okText;
    else if (res.status === 409) note.textContent = `拒否された: ${res.error}`;
    else if (res.status === 410) note.textContent = "期限切れ。";
    else if (res.status === 422) note.textContent = "検証に失敗した。";
    else note.textContent = `失敗: ${res.error}`;
    reload();
  }

  function rowNode(row) {
    const blocked = mergeBlockedReason(row);
    // hash は「表示した値をそのまま送る」ため、入力欄の初期値にも diff_hash を入れる。
    const hash = el("input", { type: "text", value: row.diff_hash || "" });
    const mergeBtn = el(
      "button",
      {
        class: "btn",
        type: "button",
        title: blocked || "承認した内容を正本へ入れる",
        "aria-disabled": blocked ? "true" : "false",
      },
      "マージ",
    );
    mergeBtn.onclick = () => {
      if (blocked) return;
      if (!hashMatches(row, hash.value)) {
        note.textContent = "hash が表示と違う。マージは拒否される。";
        return;
      }
      act(row, "merge", { diff_hash: hash.value.trim() }, "マージした。");
    };

    const decideBtn = (allow) =>
      el(
        "button",
        { class: "btn ghost", type: "button" },
        allow ? "許可" : "拒否",
      );
    const allowBtn = decideBtn(true);
    const denyBtn = decideBtn(false);
    allowBtn.onclick = () =>
      act(
        row,
        "decide",
        { decision: "allow", reviewer: persona },
        "承認した。",
      );
    denyBtn.onclick = () =>
      act(row, "decide", { decision: "deny", reviewer: persona }, "拒否した。");

    return el(
      "div",
      { class: "approval", "data-approval": row.approval_id },
      el(
        "div",
        { class: "dhead" },
        el(
          "span",
          { class: `badge ${row.status === "approved" ? "g" : "gray"}` },
          STATUS_LABEL[row.status] || row.status,
        ),
        el("span", { class: "t" }, row.project || ""),
      ),
      el("div", { class: "msg-body" }, row.summary || ""),
      el(
        "p",
        { class: "muted", style: "font-size:12px" },
        `base ${shortHash(row.base_commit)} / diff ${shortHash(row.diff_hash)}`,
      ),
      hash,
      el("div", { class: "dlg-opts" }, allowBtn, denyBtn, mergeBtn),
      blocked
        ? el("p", { class: "muted", style: "font-size:12px" }, blocked)
        : null,
    );
  }

  async function reload() {
    const res = await get("/api/dev/approvals");
    if (!res.ok) {
      note.textContent = `読めない: ${res.error}`;
      return;
    }
    const rows = res.data.approvals || [];
    list.replaceChildren(...rows.map(rowNode));
    note.textContent = rows.length ? "" : "承認待ちは無い。";
  }

  reload();
  return el(
    "div",
    {},
    el("div", { class: "dlg-row" }, project, taskBtn),
    instruction,
    note,
    list,
  );
}

export async function loadDev(root, ctx) {
  const persona = await ensurePersona();
  if (!persona) {
    root.replaceChildren(
      el("p", { class: "muted" }, "先にエージェントタブで相手を選ぶ。"),
    );
    return;
  }

  const log = el("div", { class: "msgs" });
  const status = el("span", { class: "status muted" }, "接続中…");
  const input = el("textarea", {
    class: "composer-input",
    rows: "2",
    placeholder: "メッセージ（Ctrl+Enter で送信）",
  });
  const sendBtn = el("button", { class: "btn", type: "button" }, "送信");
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
  // 憑依はサーバー側の状態機械がまだ無い（S6-3/S6-4）。押せないことを見た目でも示す。
  const possessBtn = el(
    "button",
    {
      class: "btn ghost possess-btn",
      type: "button",
      "aria-disabled": "true",
      title: "憑依（次の発話をエージェントとして注入）は S6-3/S6-4 で実装する",
    },
    "憑依",
  );
  const dlgHost = el("div", { class: "dlg-host" });
  const banner = el("div", { class: "possess-banner" });

  let streaming = null;
  const answered = new Set(); // 応答済みダイアログ id（epoch 全量再生で蘇るのを弾く）

  const sysmsg = (text, cls = "glass") => {
    log.append(el("div", { class: `msg sys ${cls}` }, text));
    log.scrollTop = log.scrollHeight;
  };

  // ---- 受信。1イベント = 1 DOM 更新。 ----
  const onEvent = (evt) => {
    switch (evt.type) {
      case "turn_started":
        if (evt.user_message)
          log.append(bubble({ role: "user", content: evt.user_message }));
        streaming = bubble({ role: "assistant", content: "" });
        log.append(streaming);
        status.textContent = "応答中…";
        setHeaderStatus("応答中…");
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
        setHeaderStatus("待機");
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
      { class: "dlg glass" },
      el("div", { class: "dlg-head" }, `承認 — ${who}`),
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

    let field;
    if (evt.method === "confirm") {
      field = el(
        "div",
        { class: "dlg-opts" },
        el(
          "button",
          {
            class: "btn",
            type: "button",
            onclick: () => answer({ confirmed: true }),
          },
          "はい",
        ),
        el(
          "button",
          {
            class: "btn ghost",
            type: "button",
            onclick: () => answer({ confirmed: false }),
          },
          "いいえ",
        ),
      );
    } else if (evt.method === "select" && opts.length) {
      const labels = opts.map((o) =>
        typeof o === "string" ? o : (o.label ?? o.value ?? ""),
      );
      field = el(
        "div",
        { class: "dlg-opts" },
        labels.map((label, i) =>
          el(
            "button",
            {
              class: "btn ghost",
              type: "button",
              onclick: () => answer({ value: opts[i]?.value ?? label }),
            },
            label,
          ),
        ),
      );
    } else if (evt.method === "editor") {
      const ta = el("textarea", { rows: "6" }, evt.prefill || "");
      field = el(
        "div",
        {},
        ta,
        el(
          "button",
          {
            class: "btn",
            type: "button",
            onclick: () => answer({ value: ta.value }),
          },
          "送る",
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
        { class: "dlg-row" },
        inp,
        el(
          "button",
          {
            class: "btn",
            type: "button",
            onclick: () => answer({ value: inp.value }),
          },
          "送る",
        ),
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
        el(
          "button",
          {
            class: "btn ghost small",
            type: "button",
            onclick: () => answer({ cancelled: true }),
          },
          "キャンセル",
        ),
      ),
    );
  }

  const send = async () => {
    const message = input.value.trim();
    if (!message) return;
    input.value = "";
    const res = await post(`/api/chat/${encodeURIComponent(persona)}`, {
      message,
      session_id: sessionId(),
    });
    if (!res.ok) {
      log.append(
        el(
          "div",
          { class: "msg err" },
          res.status === 409 ? "前のターンがまだ終わっていない。" : res.error,
        ),
      );
      status.textContent = "エラー";
    }
  };
  sendBtn.onclick = send;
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

  // 憑依は未実装。押されたら理由を出す（黙って何もしないのが一番悪い）。
  possessBtn.onclick = () =>
    sysmsg("憑依は未実装（サーバー側の状態機械が無い。S6-3/S6-4）。");

  const chatPanel = el(
    "div",
    { class: "chat-pane" },
    el("header", { class: "chat-head" }, el("strong", {}, persona), status),
    banner,
    log,
    dlgHost,
    el("div", { class: "chat-input" }, input, sendBtn, steerBtn, possessBtn),
  );

  mountDock(
    root,
    {
      "dock-agents": agentsPanel(persona),
      "dock-sessions": sessionsPanel(persona),
      "dock-ftree": el(
        "p",
        { class: "muted" },
        "ファイルツリーは S6 で繋ぐ（API 未実装）。",
      ),
      "dock-chat": chatPanel,
      "dock-kanban": el("p", { class: "muted" }, "カンバンは S6 で繋ぐ。"),
      "dock-approvals": approvalsPanel(persona),
    },
    DOCK,
  );

  for (const m of await loadHistory(persona)) log.append(bubble(m));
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
}
