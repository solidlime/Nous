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
