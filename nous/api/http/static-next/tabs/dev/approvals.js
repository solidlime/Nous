/* 承認キュー（S6-4 / #190）と、その到着を知らせる通知（#213 D）。
 * 依頼 → diff 固定 → 承認 → マージ をこの棚だけで閉じる。
 */
import { hashMatches, mergeBlockedReason, shortHash, STATUS_LABEL } from "../../lib/approvalqueue.js";
import { el, get, post, state } from "../../lib/core.js";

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
function focusApprovalsPanel(root = document) {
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
  // フォーカスも移す（バッジから来た人がそのまま操作できるように）。
  const target = p.querySelector('button, [href], input, select, textarea') || p;
  if (target === p) p.tabIndex = -1;
  target.focus?.();
}

export { approvalsPanel, focusApprovalsPanel, notify };
