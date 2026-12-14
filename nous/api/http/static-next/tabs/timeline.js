/* 活動タイムライン。誰が誰に何を頼んだかを相関（correlation_id）単位の木で出す。
 * 計画書 第6章「記録: 活動タイムラインに correlation_id 単位の木で出す」。
 *
 * 読むだけのタブ。ここで ack や expire を走らせない —— 画面を開いただけで
 * エージェントのキューが動くと、原因の切り分けができなくなる。
 */
import { displayName, mainName } from "../lib/chatmsg.js";
import { el, emptyCard, ensurePersona, get, render } from "../lib/core.js";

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

const STATUS_LABEL = {
  pending: "未処理",
  acked: "受領",
  expired: "期限切れ",
  failed: "失敗",
};

// .badge の修飾子は .y .g .r .p .gray だけ（next.css）。"off" / "err" は
// バッジの語彙に無いので色が付かなかった。未処理は黄、処理済みは緑（group.js の STATUS_BADGE と揃える）。
const STATUS_CLASS = {
  pending: "y",
  acked: "g",
  expired: "gray",
  failed: "r",
};

function shortTime(iso) {
  if (!iso) return "";
  // ISO のままでは読めない。JST の "MM-DD HH:MM" にする。
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 16);
  return d.toLocaleString("ja-JP", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function bodyText(raw) {
  if (!raw) return "";
  let data;
  try {
    data = JSON.parse(raw);
  } catch {
    return String(raw);
  }
  if (typeof data !== "object" || data === null) return String(data);
  // 本文の見え方はサーバー側の形に依存する。よくあるキーを優先し、無ければ畳む。
  return String(data.message ?? data.question ?? data.text ?? data.summary ?? JSON.stringify(data));
}

// 木を組む。親が同じ相関に居ない行（畳まれた・切り詰められた）は根に落とす。
function buildTree(rows) {
  const byId = new Map(rows.map((r) => [r.message_id, r]));
  const children = new Map();
  const roots = [];
  for (const r of rows) {
    const parent = r.parent_message_id && byId.has(r.parent_message_id) ? r.parent_message_id : null;
    if (!parent) roots.push(r);
    else {
      if (!children.has(parent)) children.set(parent, []);
      children.get(parent).push(r);
    }
  }
  return { roots, children };
}

function node(row, children, depth) {
  const kind = KIND_LABEL[row.kind] || row.kind;
  const status = STATUS_LABEL[row.status] || row.status;
  const box = el(
    "div",
    { class: `tl-node depth-${Math.min(depth, 3)}`, "data-message-id": row.message_id },
    el(
      "div",
      { class: "tl-head" },
      // 名前が主。生IDは名前の分からない相手だけの最後の手段（#295）。
      el("span", { class: "tl-sender" }, displayName(row.sender_id)),
      el("span", { class: "tl-arrow" }, "→"),
      el("span", { class: "tl-recipient" }, displayName(row.recipient_id)),
      el("span", { class: "badge gray" }, kind),
      el("span", { class: `badge ${STATUS_CLASS[row.status] || "gray"}` }, status),
      row.depth ? el("span", { class: "tl-depth", title: `深さ ${row.depth}` }, `d${row.depth}`) : null,
      el("span", { class: "tl-time" }, shortTime(row.created_at)),
    ),
    el("div", { class: "tl-body" }, bodyText(row.body_json)),
  );
  const kids = children.get(row.message_id) || [];
  if (kids.length) {
    const wrap = el("div", { class: "tl-children" });
    // サーバーが深さ3で止めるので、ここが無限に伸びることは無い（念のため上限を置く）。
    for (const kid of kids.slice(0, 32)) wrap.append(node(kid, children, depth + 1));
    box.append(wrap);
  }
  return box;
}

function threadCard(rows) {
  const { roots, children } = buildTree(rows);
  const head = rows[0] || {};
  const alive = rows.filter((r) => r.status === "pending").length;
  const card = el(
    "section",
    { class: "card tl-thread", "data-correlation-id": head.correlation_id || "" },
    el(
      "div",
      { class: "tl-thread-head" },
      el("h3", {}, `${rows.length} 件`),
      el("span", { class: "muted" }, shortTime(head.created_at)),
      alive ? el("span", { class: "badge g" }, `未処理 ${alive}`) : null,
      el("span", { class: "tl-cid muted", title: head.correlation_id }, String(head.correlation_id || "").slice(0, 8)),
    ),
  );
  for (const r of roots) card.append(node(r, children, 0));
  return card;
}

export async function loadTimeline(root) {
  const persona = await ensurePersona();
  render(root, el("div", { class: "sk" }));

  // persona が居なくてもタイムラインは見られる（誰も居ないと「誰が誰に」が無いだけ）。
  const res = await get("/api/inbox/timeline");
  if (!res.ok) {
    render(root, el("p", { class: "err" }, `タイムラインの取得に失敗した: ${res.error}`));
    return;
  }

  const threads = (res.data.threads || []).filter((t) => Array.isArray(t) && t.length);
  const head = el("h2", {}, "活動タイムライン");
  const sub = el(
    "p",
    { class: "muted" },
    persona ? `${mainName(persona)} が見ている相関の一覧（読むだけ）。` : "相関の一覧（読むだけ）。",
  );

  if (!threads.length) {
    render(root, head, sub, emptyCard("まだ誰も相談していない。"));
    return;
  }

  // フィルタ（クライアント側）。相関単位で適用し、木の親子関係は壊さない。
  const who = new Set();
  const kinds = new Set();
  for (const rows of threads) for (const r of rows) {
    if (r.sender_id) who.add(r.sender_id);
    if (r.recipient_id) who.add(r.recipient_id);
    if (r.kind) kinds.add(r.kind);
  }
  const whoSel = el("select", { "aria-label": "相手" }, el("option", { value: "" }, "相手: 全員"));
  for (const id of [...who].sort()) whoSel.append(el("option", { value: id }, displayName(id)));
  const kindSel = el("select", { "aria-label": "種別" }, el("option", { value: "" }, "種別: すべて"));
  for (const k of [...kinds].sort()) kindSel.append(el("option", { value: k }, KIND_LABEL[k] || k));
  const onlyPending = el("input", { type: "checkbox", id: "tl-pending-only" });
  const onlyPendingLbl = el("label", { class: "tl-filter-check", for: "tl-pending-only" }, onlyPending, "未処理だけ");
  const count = el("span", { class: "muted", style: "font-size:12px;margin-left:auto" }, "");
  const bar = el("div", { class: "tl-filters" }, whoSel, kindSel, onlyPendingLbl, count);

  const list = el("div", { class: "tl-list" });
  const draw = () => {
    const w = whoSel.value;
    const k = kindSel.value;
    const pending = onlyPending.checked;
    const shown = threads.filter((rows) => {
      if (w && !rows.some((r) => r.sender_id === w || r.recipient_id === w)) return false;
      if (k && !rows.some((r) => r.kind === k)) return false;
      if (pending && !rows.some((r) => r.status === "pending")) return false;
      return true;
    });
    list.replaceChildren();
    if (!shown.length) list.append(emptyCard("この条件に合う相関はない。"));
    for (const rows of shown) list.append(threadCard(rows));
    count.textContent = `${shown.length} / ${threads.length}`;
  };
  whoSel.onchange = draw;
  kindSel.onchange = draw;
  onlyPending.onchange = draw;
  draw();
  render(root, head, sub, bar, list);
}
