/* カンバン枠（plans/2026-12-06-nous-kanban.md の UI 節）。3列固定、移動は PUT の部分更新。
 * 取得に失敗したら列を空で埋めず、理由を .muted に出す。
 */
import { del, el, get, post, put, state } from "../../lib/core.js";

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

export { kanbanPanel };
