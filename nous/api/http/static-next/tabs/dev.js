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
import { del, el, ensurePersona, get, post, put, refresh, state, switchPersona, upload } from "../lib/core.js";
import {
  faceFor,
  displayName,
  messageNode,
  node,
  streamingTextSegment,
  stripAnsi,
  systemNode,
  thinkingSegment,
  toolSegment,
} from "../lib/chatmsg.js";
import { mountDock } from "../lib/dock.js";
import { subscribeEvents } from "../lib/events.js";
import { assignPatterns, collapseFanout, fromInbox, legend } from "../lib/group.js";
import { isAbsent, setHeaderStatus, setSseState, uiEvent } from "../lib/shell.js";
import { audioSrc } from "./media.js";
import {
  chunkSrc,
  clampVolume,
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

// inbox の種別・状態の表示名（群像パネル）。timeline.js と同じ語彙にする。
const KIND_LABEL = {
  consult: "相談",
  reply: "返答",
  report: "報告",
  task: "依頼",
  steer: "割込み",
  "follow-up": "継続",
  possess: "憑依",
  chat: "雑談",
};
const STATUS_LABEL_INBOX = {
  pending: "未処理",
  acked: "受領",
  expired: "期限切れ",
  failed: "失敗",
};
// ドックの初期構成。初見の負荷を下げるため、補助の棚（ツリー・群像）は畳んで置く。
// 右列の先頭は承認キュー（「人間の番」が最初に目に入る）。
const DOCK = {
  left: [
    { id: "dock-agents", title: "エージェント" },
    { id: "dock-sessions", title: "セッション一覧" },
    { id: "dock-ftree", title: "ファイルツリー", collapsed: true },
  ],
  center: [
    { id: "dock-chat", title: "チャット" },
    // 群像は「誰が誰に」を読ませるのが仕事なので、幅の要る中央列に置く。
    // 右列（340px）だと 3 体でチップと宛先が折り返して初見で追えなかった。
    { id: "dock-group", title: "群像", collapsed: true },
  ],
  right: [
    { id: "dock-approvals", title: "承認キュー" },
    { id: "dock-kanban", title: "カンバン" },
    // pi の setWidget（lib/shell.js）が開く板。初期は hidden、届いたら開く。
    { id: "dock-widget", title: "ウィジェット", hidden: true },
  ],
};

// 改訂18: statusText には ANSI が混ざる。表示前に剥がす（chatmsg.js の実装を共有）。

function sessionId() {
  return state.session || "main";
}

function bubbleSpeaker(persona) {
  const hit = (state.personas || []).find((p) => (typeof p === "string" ? p === persona : p.id === persona));
  return { persona, role_: (hit && typeof hit === "object" ? hit.role : "") || "" };
}

function bubble(msg, persona) {
  return messageNode(msg, bubbleSpeaker(persona));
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
            if (id === state.persona) return;
            switchPersona(id);
            refresh();
          },
        },
        el("img", {
          class: "avatar-img",
          src: `/static-next/assets/char-${faceFor(id)}.webp`,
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
  // 器はモック 488–505行（.card の中の検索欄 + .sess-mini の行）。
  const box = el("div", { class: "card sess-list" });
  const note = el("p", { class: "muted", style: "font-size:12px" }, "読み込み中…");
  // 検索（#213 C）。サーバーに全文検索の口は無いので、取った一覧をタイトルで
  // 絞る（クライアント側）。中身の検索が要るならサーバーに口を増やす別カード。
  // 器は .chat-input で包む——UA 既定の箱のままだと他の入力欄と揃わない。
  const find = el("input", {
    class: "sess-find",
    type: "text",
    placeholder: "会話を絞る（タイトル）",
  });
  const findRow = el("div", { class: "chat-input" }, find);
  let rows = [];
  const draw = () => {
    const q = find.value.trim().toLowerCase();
    const shown = q ? rows.filter((s) => String(s.title || "").toLowerCase().includes(q)) : rows;
    box.replaceChildren(findRow, note);
    note.textContent = q && !shown.length ? "一致する会話が無い。" : "";
    for (const s of shown) {
      const isCur = s.session_id === sessionId();
      const row = el(
        "div",
        { class: `sess-mini${isCur ? " active" : ""}`, "data-session": s.session_id },
        el(
          "button",
          {
            class: "sess-go",
            type: "button",
            title: s.updated_at,
            onclick: () => {
              if (isCur) return;
              state.session = s.session_id;
              refresh();
            },
          },
          el("b", {}, s.title),
          el("span", { class: "muted" }, ` ${s.count}件`),
          isCur ? el("span", { class: "badge g" }, "表示中") : null,
        ),
        el(
          "button",
          {
            class: "btn ghost tiny",
            type: "button",
            title: "名前を変える",
            onclick: async () => {
              const next = window.prompt("新しい名前", s.title);
              if (!next) return;
              const r = await put(
                `/api/chat/${encodeURIComponent(persona)}/sessions/${encodeURIComponent(s.session_id)}/title`,
                { title: next },
              );
              if (r.ok) await load();
              else sysmsg(`改名に失敗: ${r.error}`);
            },
          },
          "改名",
        ),
        el(
          "button",
          {
            class: "btn ghost tiny",
            type: "button",
            title: "JSON で保存する",
            onclick: () => exportSession(persona, s.session_id),
          },
          "保存",
        ),
        el(
          "button",
          {
            class: "btn ghost tiny danger",
            type: "button",
            title: "削除する",
            onclick: async () => {
              if (!window.confirm(`「${s.title}」を消す？`)) return;
              const r = await del(
                `/api/chat/${encodeURIComponent(persona)}/sessions/${encodeURIComponent(s.session_id)}`,
              );
              if (!r.ok) {
                sysmsg(`削除に失敗: ${r.error}`);
                return;
              }
              if (isCur) state.session = "main";
              refresh();
            },
          },
          "削除",
        ),
      );
      box.append(row);
    }
    box.append(
      el(
        "button",
        {
          class: "btn ghost",
          type: "button",
          onclick: () => {
            state.session = `s${Date.now().toString(36)}`;
            refresh();
          },
        },
        "+ 新しい会話",
      ),
    );
  };
  const load = async () => {
    const res = await get(`/api/chat/${encodeURIComponent(persona)}/sessions`);
    if (!res.ok) {
      box.replaceChildren(findRow, el("p", { class: "muted" }, `一覧を取れない: ${res.error}`));
      return;
    }
    rows = res.data.sessions || [];
    draw();
  };
  // 新規は描画の一部にする。draw が `replaceChildren` で組み直すため。
  find.addEventListener("input", draw);
  load();
  return box;
}

// 添付の上限。サーバーの `max_attachment_bytes` の既定値（10MB）と合わせる。
// 違いはサーバーが 413 で断るので、二重の門として成立する。
const maxAttachBytes = 10 * 1024 * 1024;

/** 添付を workspace に上げる。返る `workspace_path` を本文に足す。 */
async function uploadAttachment(persona, file) {
  return upload(`/api/chat/${encodeURIComponent(persona)}/attachment/upload`, file);
}

// エクスポートはブラウザ側でやる（サーバーに口を増やさない）。
async function exportSession(persona, id) {
  const res = await get(
    `/api/chat/${encodeURIComponent(persona)}/sessions/${encodeURIComponent(id)}`,
  );
  if (!res.ok) {
    sysmsg(`保存に失敗: ${res.error}`);
    return;
  }
  const blob = new Blob([JSON.stringify(res.data, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = el("a", { href: url, download: `${persona}-${id}.json` });
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

let livePending = null; // このモジュールが開いている購読（再入時に自分で閉じる）

/** 承認待ち・相談の到着を知らせる（#213 D）。
 *  タブを見ているときはディスクトップ通知を出さない（バッジで足りる）。
 *  許可はその場で一度だけ取り、拒否されても害は無い。 */
function notify(title, body) {
  try {
    if (typeof Notification === "undefined") return;
    if (!document.hidden) return;
    if (Notification.permission === "default") Notification.requestPermission();
    if (Notification.permission !== "granted") return;
    new Notification(title, { body: String(body || ""), tag: "nous-chat" });
  } catch {}
}

// ---- 承認キュー（S6-4 / #190）。依頼 → diff 固定 → 承認 → マージ をこの棚だけで閉じる。
// マージは「表示している diff_hash をそのまま送る」。書き換えればサーバーが 409 で拒む。
// ---- 群像（S7-5 / #211）。3体以上が同じ流れに出るときの見せ方。
// チャットのログは「1ペルソナとの会話」なので、そこに他の人格は出ない。
// 「誰が誰に話したか」は inbox の台帳にしか無いので、それを会話の形で並べる。
// 読むだけで、ack も expire も走らせない（timeline.js と同じ規則）。
function groupPanel() {
  const box = el("div", { class: "grp-list" });
  const note = el("p", { class: "muted" }, "読み込み中…");

  const load = async () => {
    const res = await get("/api/inbox/timeline");
    if (!res.ok) {
      note.textContent = `取得に失敗した: ${res.error}`;
      return;
    }
    const threads = (res.data.threads || []).filter((t) => Array.isArray(t) && t.length);
    if (!threads.length) {
      box.replaceChildren();
      note.textContent = "まだ誰も相談していない。";
      return;
    }
    // 発話者の集合は「この画面に出る全員」。ここで線種を割り当てるので、
    // 同じ画面の中では必ず別の形になる（ハッシュ単体だと衝突する）。
    const people = threads.flatMap((rows) =>
      rows.flatMap((r) => [String(r.sender_id ?? ""), String(r.recipient_id ?? "")]),
    );
    const patterns = assignPatterns(people.filter(Boolean));
    const roles = Object.fromEntries(
      (state.personas || []).map((p) => [typeof p === "string" ? p : p.id, p.role || ""]),
    );

    const cards = threads.map((rows) => {
      const card = el("section", { class: "grp-thread glass" });
      // 凡例は「そのスレッドに出る人」だけ。全員分を各スレッドに繰り返すと、
      // どの名前を追うべきかが見えなくなる（実測で 5 本 × 10 人になっていた）。
      // 線種の割り当てだけは画面全体の集合で決めるので、別スレッドでも同じ形になる。
      const threadPeople = rows.flatMap((r) => [
        String(r.sender_id ?? ""),
        String(r.recipient_id ?? ""),
      ]);
      card.append(
        legend(threadPeople, {
          roles,
          many: new Set(threadPeople).size >= 5,
          patterns,
        }),
      );
      // 宛先ごとに1行ある台帳を、画面では「1回の発言」に畳んで読ませる。
      for (const row of collapseFanout(rows)) {
        card.append(
          fromInbox(row, { kindLabels: KIND_LABEL, statusLabels: STATUS_LABEL_INBOX, roles, patterns }),
        );
      }
      return card;
    });
    box.replaceChildren(...cards);
    note.textContent = `${threads.length} 本の相関（読むだけ）`;
  };

  load();
  return el("div", {}, note, box);
}

/* カンバン（plans/2026-12-06-nous-kanban.md の UI 節）。3列固定、移動は PUT の部分更新。
 * 取得に失敗したら列を空で埋めず、理由を .muted に出す。 */
const KANBAN_COLUMNS = ["todo", "doing", "done"];
const KANBAN_LABEL = { todo: "TODO", doing: "DOING", done: "DONE" };
const KANBAN_PROJECT_KEY = "nous.kanban.project";

function kanbanProject() {
  let saved = "";
  try {
    saved = localStorage.getItem(KANBAN_PROJECT_KEY) || "";
  } catch {}
  return saved || state.project || "nous";
}

/** cards が null のときは読み込み前。空の列に「空」を出すのは取得後だけ。 */
function kcol(col, cards) {
  let body = null;
  if (cards) body = cards.length ? cards : el("p", { class: "muted" }, "空");
  return el("div", { class: "kcol" }, el("h3", {}, KANBAN_LABEL[col]), body);
}

/* ファイルツリー（#252）。共有 sandbox の /workspace を読む。読むだけで書かない。
 * 1階層ずつ遅延展開する——/workspace には worktrees が溜まるので、丸ごと先読みしない。 */
function filesPanel() {
  const tree = el("ul", { class: "ftree" });
  const note = el("p", { class: "muted" });
  const view = el("pre", { class: "ftree-view" }, "ファイルを選ぶと中身を出す。");
  let loading = false;

  const entryRow = (entry, parent) => {
    const path = parent ? `${parent}/${entry.name}` : entry.name;
    if (entry.type !== "dir") {
      const row = el("li", {}, el("button", { class: "ghost ftree-file", type: "button" }, entry.name));
      row.querySelector("button").onclick = async () => {
        const res = await get(`/api/dev/file?path=${encodeURIComponent(path)}`);
        view.textContent = res.ok ? res.data.text : `開けない: ${res.error}`;
      };
      return row;
    }
    const children = el("ul", {});
    children.hidden = true;
    const btn = el("button", { class: "ghost ftree-dir", type: "button" }, `▸ ${entry.name}`);
    let loaded = false;
    btn.onclick = async () => {
      if (!loaded) {
        const res = await get(`/api/dev/files?path=${encodeURIComponent(path)}`);
        if (!res.ok) {
          note.textContent = `開けない: ${res.error}`;
          return;
        }
        loaded = true;
        const kids = Array.isArray(res.data?.entries) ? res.data.entries : [];
        for (const child of kids) children.append(entryRow(child, path));
        if (!kids.length) children.append(el("li", { class: "muted" }, "空"));
      }
      children.hidden = !children.hidden;
      btn.textContent = `${children.hidden ? "▸" : "▾"} ${entry.name}`;
    };
    return el("li", {}, btn, children);
  };

  const load = async () => {
    if (loading) return;
    loading = true;
    note.textContent = "";
    tree.replaceChildren();
    const res = await get("/api/dev/files");
    loading = false;
    if (!res.ok) {
      note.textContent = `ツリーを読めない: ${res.error}`;
      return;
    }
    // 形が違いを上の層で捨てない——黙って空の木に見せない。
    const entries = Array.isArray(res.data?.entries) ? res.data.entries : null;
    if (!entries) {
      note.textContent = "ツリーの応答が想定と違う（entries が無い）。";
      return;
    }
    // path は空（根）か相対。根のときは parent を渡さない。
    for (const entry of entries) tree.append(entryRow(entry, res.data.path || ""));
    if (!entries.length) {
      note.textContent = res.data.missing
        ? "共有ワークスペースはまだ作られていない（dev_workspace を一度使うと出来る）。"
        : "ワークスペースが空。";
    }
  };

  const bar = el(
    "div",
    { class: "ftree-bar" },
    el("button", { class: "btn ghost", type: "button", onclick: load }, "再読込"),
  );
  load();
  return el("div", { class: "ftree-wrap" }, bar, note, tree, view);
}

function kanbanPanel() {
  const board = el(
    "div",
    { class: "kanban" },
    KANBAN_COLUMNS.map((col) => kcol(col, null)),
  );
  const note = el("p", { class: "muted" }, "読み込み中…");
  const projectInput = el("input", {
    class: "txt",
    type: "text",
    placeholder: "project",
    "aria-label": "project",
    value: kanbanProject(),
  });
  const bodyInput = el("input", {
    class: "txt",
    type: "text",
    placeholder: "やること",
    "aria-label": "新しいカード",
  });
  const addBtn = el("button", { class: "btn", type: "button", "data-act": "add" }, "追加");

  const base = () => `/api/kanban/${encodeURIComponent(projectInput.value.trim() || "nous")}`;
  const cardPath = (card) => `${base()}/cards/${encodeURIComponent(card.id)}`;

  // 成功時だけ取り直す。失敗の理由は消さない（次の操作が成功するまで残す）。
  async function run(btn, work, failText) {
    btn.disabled = true;
    const res = await work();
    btn.disabled = false;
    if (!res.ok) {
      note.textContent = `${failText}: ${res.error}`;
      return false;
    }
    await load();
    return true;
  }

  async function move(card, col, btn) {
    if (await run(btn, () => put(cardPath(card), { col }), "移動に失敗")) note.textContent = "";
  }

  async function remove(card, btn) {
    if (!confirm(`カード #${card.id} を削除する？`)) return;
    if (await run(btn, () => del(cardPath(card)), "削除に失敗")) note.textContent = "";
  }

  function kcard(card, col) {
    const at = KANBAN_COLUMNS.indexOf(col);
    const meta = el(
      "div",
      { class: "meta" },
      el("span", {}, `#${card.id}`),
      card.labels ? el("span", {}, card.labels) : null,
      card.priority ? el("span", {}, `!${card.priority}`) : null,
    );
    const ops = el("div", { class: "actions" });
    // 両端は移動先が無い。押させない（押しても 400 になるだけ）。
    for (const [dir, target, label] of [
      ["prev", KANBAN_COLUMNS[at - 1], "←"],
      ["next", KANBAN_COLUMNS[at + 1], "→"],
    ]) {
      const btn = el(
        "button",
        {
          class: "btn ghost small",
          type: "button",
          "data-move": dir,
          title: target ? `${KANBAN_LABEL[target]} へ` : "",
        },
        label,
      );
      btn.disabled = !target;
      btn.onclick = () => move(card, target, btn);
      ops.append(btn);
    }
    const delBtn = el(
      "button",
      { class: "btn ghost small", type: "button", "data-act": "del" },
      "削除",
    );
    delBtn.onclick = () => remove(card, delBtn);
    ops.append(delBtn);
    return el(
      "div",
      { class: "kcard" },
      el("div", { class: "title" }, card.body),
      meta,
      ops,
    );
  }

  async function load() {
    const res = await get(base());
    if (!res.ok) {
      note.textContent = `カンバンを読めない: ${res.error}`;
      board.replaceChildren(...KANBAN_COLUMNS.map((col) => kcol(col, null)));
      return;
    }
    const cols = res.data?.columns || {};
    board.replaceChildren(
      ...KANBAN_COLUMNS.map((col) => kcol(col, (cols[col] || []).map((c) => kcard(c, col)))),
    );
    note.textContent = "";
  }

  projectInput.addEventListener("change", () => {
    const p = projectInput.value.trim() || "nous";
    projectInput.value = p;
    try {
      localStorage.setItem(KANBAN_PROJECT_KEY, p);
    } catch {}
    note.textContent = "読み込み中…";
    load();
  });

  addBtn.onclick = async () => {
    const body = bodyInput.value.trim();
    if (!body) {
      note.textContent = "本文が空。";
      return;
    }
    const ok = await run(addBtn, () => post(`${base()}/cards`, { body }), "追加に失敗");
    if (!ok) return;
    bodyInput.value = "";
    note.textContent = "";
  };

  const panel = el(
    "div",
    {},
    el("div", { class: "dpanel kanban-bar" }, projectInput, bodyInput, addBtn),
    board,
    note,
  );
  load();
  return panel;
}

function approvalsPanel(persona) {
  const list = el("div", { class: "approvals" });
  const note = el("p", { class: "muted" }, "読み込み中…");

  const project = el("input", {
    type: "text",
    placeholder: "project",
    value: state.project || "",
  });
  const instruction = el("textarea", {
    class: "composer-input",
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

  // モック 597–625行: .card.approval > .grid.three（kv / hash 入力 / 操作）。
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

    const kv = el(
      "dl",
      { class: "kv" },
      el("dt", {}, "project"),
      el("dd", {}, row.project || "—"),
      el("dt", {}, "状態"),
      el(
        "dd",
        {},
        el(
          "span",
          { class: `badge ${row.status === "approved" ? "g" : "gray"}` },
          STATUS_LABEL[row.status] || row.status,
        ),
      ),
      el("dt", {}, "base_commit"),
      el("dd", {}, shortHash(row.base_commit)),
      el("dt", {}, "diff_hash"),
      el("dd", {}, shortHash(row.diff_hash)),
    );

    return el(
      "div",
      { class: "card approval", "data-approval": row.approval_id },
      el(
        "div",
        { class: "grid three" },
        el("div", {}, el("div", { class: "agent-name" }, row.summary || "—"), kv),
        el("div", {}, hash),
        el("div", { class: "actions" }, mergeBtn, allowBtn, denyBtn),
      ),
      blocked ? el("p", { class: "muted" }, blocked) : null,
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
    el("div", { class: "frow" }, el("label", {}, "project"), project),
    el("div", { class: "frow" }, el("label", {}, "依頼内容"), instruction),
    el("div", { class: "actions" }, taskBtn),
    note,
    list,
  );
}

/** 承認キューを開いて見える位置へ。topbar のバッジからは nous:focus-approvals で届く。 */
export function focusApprovalsPanel(root = document) {
  const p = root.querySelector("#dock-approvals");
  if (!p) return;
  // mountDock は hidden 属性と inline display:none の二重がけで隠す。両方外す。
  p.hidden = false;
  p.style.display = "";
  const body = p.querySelector(".dbody");
  if (body) body.style.display = "";
  const cb = p.querySelector("[data-collapse]");
  if (cb) cb.textContent = "─";
  p.scrollIntoView?.({ block: "nearest" });
}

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
    placeholder: "メッセージ（Ctrl+Enter で送信）",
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
              onclick: () => {
                pending.splice(i, 1);
                renderPending();
              },
            },
            "×",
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
  // 送り先を常に出す（#210 B）。ペルソナが複数居ると、どの人格に話しているかが
  // 画面のどこにも無かった。顔と名前をコンポーザの隣に固定して置く。
  // 送り先の選択（#213 B）。以前は固定のパッジで、他の人格に話しかけるには
  // 左の agent-mini に戻るしかなかった。ここを選択にする。
  const toBadge = el("select", { class: "chat-to" });
  for (const p of state.personas || []) {
    const id = typeof p === "string" ? p : p.id;
    const role = typeof p === "object" ? p.role : "";
    const opt = el("option", { value: id }, displayName(id, role));
    if (id === persona) opt.selected = true;
    toBadge.append(opt);
  }
  toBadge.onchange = () => {
    state.persona = toBadge.value;
    state.session = "main";
    refresh();
  };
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
  let textSeg = null;
  let thinkSeg = null;
  const tools = new Map(); // tool_call id → カード

  const openTurn = () => {
    const card = node({ ...bubbleSpeaker(persona), state: "streaming" });
    log.append(card.root);
    turn = card;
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
  let playing = null; // 今の再生（createPlayer / playSequence）。次の読み上げで止める。

  const speakIfEnabled = async (rawText) => {
    const config = await voiceConfig.load();
    if (!shouldAutoPlay(config)) return;
    const text = speechText(rawText);
    if (!text) return;
    const volume = clampVolume(config.voice_volume);

    playing?.stop();
    if (!shouldStream(config)) return speakWhole(text, volume);

    // 逐次再生。文ができた端から鳴らすので、長い応答でも待たされない。
    let player = null;
    try {
      const res = await fetch(`/api/tts/${encodeURIComponent(persona)}/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      if (!res.ok || !res.body) return speakWhole(text, volume);
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let nl;
        while ((nl = buf.indexOf("\n")) >= 0) {
          const evt = parseTtsEvent(buf.slice(0, nl));
          buf = buf.slice(nl + 1);
          const src = evt?.type === "tts_chunk" ? chunkSrc(evt.audio_base64) : null;
          if (!src) continue;
          // 最初の chunk が来た時点で鳴らし始める（全部揃うのを待たない）。
          if (!player) {
            player = createPlayer({ volume });
            playing = player;
          }
          player.push(src);
        }
      }
    } catch {
      // 途中で切れた。鳴っている分はそのまま終わらせる。
    }
    if (player) player.close();
    else await speakWhole(text, volume);
  };

  /** 分割せず一括で合成して鳴らす（逐次が切られたときの後退先）。 */
  const speakWhole = async (text, volume) => {
    const res = await post(`/api/tts/${encodeURIComponent(persona)}`, { text });
    if (!res.ok) return; // 読み上げは本務ではないので、失敗は黙って捨てる。
    const src = audioSrc(res.data);
    if (!src) return;
    playing = playSequence([src], { volume });
  };

  const onEvent = (evt) => {
    switch (evt.type) {
      case "turn_started":
        closeTurn("done");
        if (evt.user_message)
          log.append(messageNode({ role: "user", content: evt.user_message }, { persona }));
        openTurn();
        status.textContent = "応答中…";
        setHeaderStatus("応答中…");
        break;
      case "text_delta":
        ensureText().append(evt.content || "");
        break;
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
        tools.set(String(evt.id || ""), card);
        turn.body.append(card.root);
        break;
      }
      case "tool_result": {
        const card = tools.get(String(evt.id || ""));
        const ok = !(evt.result && typeof evt.result === "object" && evt.result.error);
        if (card) {
          card.settle(ok, evt.result);
        } else if (turn) {
          // 呼び出しを受け取っていない（別セッション・再接続）。結果だけ出す。
          const solo = toolSegment({ name: evt.name, input: null, id: evt.id });
          solo.settle(ok, evt.result);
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
        notify("承認待ち", evt.summary || evt.command || "承認キューを見る");
        showApproval(evt);
        break;
      case "done":
        if (turn) {
          if (evt.usage) turn.setUsage(evt.usage);
          // 本文は closeTurn の前にとる（finalize がテキストノードを Markdown の
          // ノードに差し替えるので、後では読めない）。
          const spoken = textSeg?.text || "";
          closeTurn("done");
          void speakIfEnabled(spoken);
        }
        status.textContent = "待機";
        setHeaderStatus("待機");
        break;
      case "turn_status":
        // setStatus（応答不要）。ANSI を剥がして出すだけ。
        status.textContent = stripAnsi(evt.status ?? evt.text ?? "") || "待機";
        break;
      case "possess":
        renderPossess(evt);
        break;
      case "possess_said":
        // 注入した発話は、サーバーが履歴に書いたものが返ってくる（楽観描画しない）。
        log.append(messageNode({ role: "assistant", content: evt.content }, { persona }));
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
        break;
      case "error":
        closeTurn("error");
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

  // 入力履歴（#210 B）。シェルと違って、行頭/行末の上下で過去の送信문を呼び戻す。
  const sentLog = [];
  let cursor = -1;
  const remember = (text) => {
    if (!text) return;
    if (sentLog[sentLog.length - 1] !== text) sentLog.push(text);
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
    "最新へ ↓",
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

  const chatPanel = el(
    "div",
    { class: "chat-pane" },
    el("header", { class: "chat-head" }, el("strong", {}, persona), status),
    banner,
    log,
    jumpBtn,
    dlgHost,
    pendingBox,
    el(
      "div",
      { class: "chat-input" },
      toBadge,
      attachBtn,
      filePick,
      input,
      sendBtn,
      stopBtn,
      followBtn,
      steerBtn,
      possessBtn,
    ),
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

  mountDock(
    root,
    {
      "dock-agents": agentsPanel(persona),
      "dock-sessions": sessionsPanel(persona),
      "dock-ftree": filesPanel(),
      "dock-chat": chatPanel,
      "dock-kanban": kanbanPanel(),
      "dock-approvals": approvalsPanel(persona),
      "dock-group": groupPanel(),
      "dock-widget": el("div", { id: "widget-body" }),
    },
    DOCK,
  );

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
    node.append(form);
  };

  const withBranch = (node, msg) => {
    if (!msg?.id) return node;
    // 利用者の発言は「書き換える」、エージェントの発言は「ここから分岐する」。
    // どちらも木を非破壊で触るが意味が違うので、ボタンを分ける。
    if (msg.role === "user") {
      node.append(
        el(
          "button",
          {
            class: "btn ghost tiny branch-btn",
            type: "button",
            title: "この発言を書き換える（版が違えば 409 で弾かれる）",
            onclick: () => editMessage(msg, node),
          },
          "編集",
        ),
      );
      return node;
    }
    node.append(
      el(
        "button",
        {
          class: "btn ghost tiny branch-btn",
          type: "button",
          title: "この発言の前で分岐する（以降を送り直す）",
          onclick: () => branchFrom(msg),
        },
        "ここから分岐",
      ),
    );
    return node;
  };

  for (const m of await loadHistory(persona)) log.append(withBranch(bubble(m, persona), m));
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
  const onFocusApprovals = () => {
    window.__nousFocusApprovals = false;
    focusApprovalsPanel(root);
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
}
