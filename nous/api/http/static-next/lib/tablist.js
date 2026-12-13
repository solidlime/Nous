/* タブバーのキーボード操作（WAI-ARIA tabs・手動アクティベーション）。
 * 矢印/Home/End はフォーカス移動だけで、選択は素の button の Enter/Space に任せる。
 * 自動アクティベーションにすると app.js の show() が毎回タブを取り直し SSE を張り直す。
 * roving tabindex は付けない: 全タブを Tab で辿れる現状を保つ。
 */
const KEYS = ["ArrowLeft", "ArrowRight", "Home", "End"];

export function attachTablist(nav) {
  nav.addEventListener("keydown", (e) => {
    if (!KEYS.includes(e.key) || e.altKey || e.ctrlKey || e.metaKey) return;
    const tabs = [...nav.querySelectorAll('[role="tab"]')].filter((t) => !t.disabled && !t.hidden);
    const i = tabs.indexOf(document.activeElement);
    if (i < 0) return;
    e.preventDefault();
    let next;
    if (e.key === "Home") next = tabs[0];
    else if (e.key === "End") next = tabs.at(-1);
    else {
      const step = e.key === "ArrowRight" ? 1 : -1;
      next = tabs[(i + step + tabs.length) % tabs.length];
    }
    next.focus();
  });
}
