import { state } from "./core.js";

/* 画面全体の小物。app.js とタブの両方から使う。
 * app.js に置くとタブから import した瞬間に app.js が二度評価され、
 * DOMContentLoaded の mount が二重に走って DOM が壊れるので別ファイル。 */

// ---- 在席/不在（ヘッダー右上）。モックと同じ規則: 不在なら応答待ちの質問を取り消す。
// 正本はこのブラウザの localStorage だけ。サーバー側の既定
// （NOUS_PI_DIALOG_DEFAULT=cancel）は env 固定で UI からは変えられない。
const ABSENT_KEY = "nous.absent";

export function isAbsent() {
  return state.absent === true;
}

export function setAbsent(on) {
  state.absent = !!on;
  try {
    localStorage.setItem(ABSENT_KEY, on ? "1" : "");
  } catch {
    // 保存できなくても表示は切り替える
  }
  for (const lbl of document.querySelectorAll("#absent-label"))
    lbl.textContent = on ? "不在" : "在席";
  for (const btn of document.querySelectorAll("#absent-toggle"))
    btn.setAttribute("aria-checked", String(!on));
  for (const wrap of document.querySelectorAll(".absent-wrap"))
    wrap.classList.toggle("is-absent", on);
  window.dispatchEvent(
    new CustomEvent("nous:absent", { detail: { absent: !!on } }),
  );
}

export function restoreAbsent() {
  try {
    state.absent = localStorage.getItem(ABSENT_KEY) === "1";
  } catch {
    state.absent = false;
  }
  return state.absent;
}

// ---- ヘッダーの状態表示（setStatus の受け皿）。
export function setHeaderStatus(text) {
  for (const n of document.querySelectorAll("#hdr-status"))
    n.textContent = String(text ?? "");
}

// ---- SSE 接続表示（.dot の色）。
export function setSseState(ok) {
  const n = document.getElementById("sse-dot");
  if (n) n.className = `dot ${ok ? "on" : "warn"}`;
}

/* ---- pi の UI イベント (notify/setStatus/setWidget)。モックの uiEvent と同じ規則。
 * SSE の ui_event を各タブのハンドラから流す。受け皿の DOM が無ければ何もしない。 ---- */
const ANSI_RE = /\u001b\[[0-9;]*m/g;

// ANSI を剥がして文字列にする (モックの clean と同じ)。
function stripAnsi(s) {
  return String(s ?? "").replace(ANSI_RE, "");
}

// toast を1つ出す。置き場が無ければ捨てる (タブによっては toast-host が無い)。
export function toast(message, level) {
  const host = document.getElementById("toast-host");
  if (!host) return;
  const t = document.createElement("div");
  t.className = "toast" + (level ? " " + level : "");
  t.textContent = stripAnsi(message);
  host.append(t);
  setTimeout(() => t.remove(), 4000);
}

// pi からの UI イベントを捌く。未知の method は無視 (モックと同じ)。
export function uiEvent(method, params) {
  const p = params || {};
  if (method === "notify") {
    toast(p.message, p.level);
  } else if (method === "setStatus") {
    setHeaderStatus(stripAnsi(p.text ?? ""));
  } else if (method === "setWidget") {
    const panel = document.getElementById("dock-widget");
    const body = document.getElementById("widget-body");
    if (!panel || !body) return;
    // 隠しを解く。hidden 運用と style.display 運用のどちらでも開く。
    panel.hidden = false;
    panel.style.display = "";
    const ttl = panel.querySelector(".dhead .t");
    if (ttl && p.title) ttl.textContent = stripAnsi(p.title);
    body.textContent = stripAnsi(p.content ?? "");
  }
}
