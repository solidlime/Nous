/* カンバン枠（plans/2026-12-06-nous-kanban.md の UI 節）。3列固定、移動は PUT の部分更新。
 * 取得に失敗したら列を空で埋めず、理由を .muted に出す。
 */
import { del, el, get, post, put, state } from "../../lib/core.js";
import { icon } from "../../lib/icons.js";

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

/** project 入力の value を select にも映す（自由入力で増えた名前は選択肢に足す）。 */
function syncSelect(select, project) {
  if (select.disabled) return;
  if (![...select.options].some((o) => o.value === project)) {
    select.append(el("option", { value: project }, project));
  }
  select.value = project;
}

/** ドラッグ中のカード。drop は dataTransfer を読まずにこれを見る（jsdom でも同じ経路）。 */
let dragging = null;

/** cards が null のときは読み込み前。空の列に「空」を出すのは取得後だけ。
 *  drop はその列へ落とされたときの移動（HTML5 DnD の最小形。←→ ボタンも残す）。 */
function kcol(col, cards, drop) {
  let body = null;
  if (cards) body = cards.length ? cards : el("p", { class: "muted" }, "空");
  const node = el("div", { class: "kcol", "data-col": col }, el("h3", {}, KANBAN_LABEL[col]), body);
  node.addEventListener("dragover", (e) => {
    if (dragging) e.preventDefault();
  });
  node.addEventListener("drop", (e) => {
    e.preventDefault();
    const card = dragging;
    dragging = null;
    if (card && card.col !== col) drop?.(card, col);
  });
  return node;
}

function kanbanPanel() {
  const board = el(
    "div",
    { class: "kanban" },
    KANBAN_COLUMNS.map((col) => kcol(col, null)),
  );
  const note = el("p", { class: "muted" }, "読み込み中…");
  // 一覧は補助。取れなくても select を無効化するだけで、自由入力の道は残す。
  const projectSelect = el("select", { class: "txt", "aria-label": "project 一覧" });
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
  // btn は省略できる（ドラッグ移動には押したボタンが無い）。
  async function run(btn, work, failText) {
    if (btn) btn.disabled = true;
    const res = await work();
    if (btn) btn.disabled = false;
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

  /** カードの中身。編集行から戻すときにも同じものを使う。 */
  function cardView(card, col, node, show) {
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
      ["prev", KANBAN_COLUMNS[at - 1], icon("arrowLeft", 13)],
      ["next", KANBAN_COLUMNS[at + 1], icon("arrowRight", 13)],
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
    const editBtn = el(
      "button",
      { class: "btn ghost small", type: "button", "data-act": "edit", title: "編集" },
      icon("pencil", 13),
    );
    editBtn.onclick = () => node.replaceChildren(editForm(card, show));
    ops.append(editBtn);
    const delBtn = el(
      "button",
      { class: "btn ghost small", type: "button", "data-act": "del" },
      "削除",
    );
    delBtn.onclick = () => remove(card, delBtn);
    ops.append(delBtn);
    return [el("div", { class: "title" }, card.body), meta, ops];
  }

  /** 本文・優先度・ラベルの編集行。保存は PUT の部分更新（move と同じ run()）。 */
  function editForm(card, cancel) {
    const body = el("input", { class: "txt", type: "text", value: card.body, "aria-label": "本文" });
    const priority = el("input", {
      class: "txt",
      type: "number",
      value: String(card.priority || 0),
      "aria-label": "優先度",
    });
    const labels = el("input", { class: "txt", type: "text", value: card.labels || "", "aria-label": "ラベル" });
    const save = el("button", { class: "btn small", type: "button", "data-act": "save" }, "保存");
    const cancelBtn = el("button", { class: "btn ghost small", type: "button", "data-act": "cancel" }, "取消");
    save.onclick = async () => {
      const ok = await run(
        save,
        () =>
          put(cardPath(card), {
            body: body.value.trim(),
            priority: Number(priority.value) || 0,
            labels: labels.value.trim(),
          }),
        "更新に失敗",
      );
      if (ok) note.textContent = "";
    };
    // 取消は取り直さない（サーバは変わっていない）。表示だけ元に戻す。
    cancelBtn.onclick = cancel;
    return el("div", { class: "edit-form" }, body, priority, labels, el("div", { class: "actions" }, save, cancelBtn));
  }

  function kcard(card, col) {
    const node = el("div", { class: "kcard", draggable: "true" });
    node.addEventListener("dragstart", (e) => {
      dragging = card;
      e.dataTransfer?.setData("text/plain", String(card.id));
    });
    node.addEventListener("dragend", () => {
      dragging = null;
    });
    const show = () => node.replaceChildren(...cardView(card, col, node, show));
    show();
    return node;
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
      ...KANBAN_COLUMNS.map((col) =>
        kcol(col, (cols[col] || []).map((c) => kcard(c, col)), (card, to) => move(card, to, null)),
      ),
    );
    note.textContent = "";
  }

  // 入力も select も同じ入口を通す（自由入力で新しい project を作る道を壊さない）。
  function applyProject(project) {
    const p = project.trim() || "nous";
    projectInput.value = p;
    syncSelect(projectSelect, p);
    try {
      localStorage.setItem(KANBAN_PROJECT_KEY, p);
    } catch {}
    note.textContent = "読み込み中…";
    load();
  }

  async function loadProjects() {
    const res = await get("/api/kanban");
    const projects = res.ok && Array.isArray(res.data?.projects) ? res.data.projects : null;
    if (!projects) {
      projectSelect.disabled = true;
      return;
    }
    const current = projectInput.value.trim() || "nous";
    projectSelect.replaceChildren(
      ...[...new Set([current, ...projects])].map((p) => el("option", { value: p }, p)),
    );
    projectSelect.value = current;
  }

  projectInput.addEventListener("change", () => applyProject(projectInput.value));
  projectSelect.addEventListener("change", () => {
    if (projectSelect.value) applyProject(projectSelect.value);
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
    el("div", { class: "dpanel kanban-bar" }, projectSelect, projectInput, bodyInput, addBtn),
    board,
    note,
  );
  loadProjects();
  load();
  return panel;
}

export { kanbanPanel };
