/* 破壊的操作の確認モーダル。window.confirm は使わない（Playwright で不安定）。
 * agent-settings.js と同じ .modal-back / trapFocus パターンを最小形で使う。 */
import { el } from "./core.js";
import { trapFocus } from "./focus-trap.js";

/** message を出して「削除する」で true、「やめる」/Esc/背景クリックで false。 */
export function confirmAction(message, { okLabel = "削除する" } = {}) {
  return new Promise((resolve) => {
    let trap = null;
    let done = false;
    const modal = el("div", { class: "modal-back open" });
    const finish = (v) => {
      if (done) return;
      done = true;
      trap?.release();
      modal.remove();
      resolve(v);
    };
    const box = el(
      "div",
      { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": "確認" },
      el("div", { class: "modal-head" }, el("span", {}, "確認")),
      el(
        "div",
        { class: "modal-body" },
        el("p", {}, message),
        el(
          "div",
          { class: "actions" },
          el("button", { class: "btn", type: "button", onclick: () => finish(true) }, okLabel),
          el("button", { class: "btn ghost", type: "button", onclick: () => finish(false) }, "やめる"),
        ),
      ),
    );
    modal.append(box);
    modal.addEventListener("click", (e) => {
      if (e.target === modal) finish(false);
    });
    document.body.append(modal);
    trap = trapFocus(box, { onEscape: () => finish(false) });
  });
}
