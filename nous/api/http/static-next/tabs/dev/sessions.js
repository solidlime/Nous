/* ドック左列（エージェント切替・セッション一覧）と、添付・保存。
 * agentsPanel はセッション一覧と同じ列に並ぶので、同じモジュールに置く。
 */
import { faceFor, mainName } from "../../lib/chatmsg.js";
import { del, el, get, put, refresh, state, switchPersona, upload } from "../../lib/core.js";
import { toast } from "../../lib/shell.js";
import { sessionId } from "./chat-msg.js";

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
          alt: mainName(id),
          loading: "lazy",
        }),
        el("span", {}, mainName(id)),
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

/** sysmsg は loadDev のクロージャが持つ（モジュールスコープには無い）。未注入なら toast。 */
function sessionsPanel(persona, sysmsg = toast) {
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
            onclick: () => exportSession(persona, s.session_id, sysmsg),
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

/** 添付を workspace に上げる。返る `workspace_path` を本文に足す。 */
async function uploadAttachment(persona, file) {
  return upload(`/api/chat/${encodeURIComponent(persona)}/attachment/upload`, file);
}

// エクスポートはブラウザ側でやる（サーバーに口を増やさない）。
async function exportSession(persona, id, sysmsg = toast) {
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

export { agentsPanel, exportSession, sessionsPanel, uploadAttachment };
