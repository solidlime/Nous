/* モーダルのフォーカス管理。開いたら中へ、Tab/Shift+Tab は内側で循環、Escape は
 * 渡された閉じる処理へ、閉じたら開き元へ戻す。Escape はここに一本化する
 * （モーダル側で別に keydown を張ると二重に閉じる）。
 */
const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

export function trapFocus(box, { onEscape, initial } = {}) {
  const opener = document.activeElement;
  const items = () =>
    [...box.querySelectorAll(FOCUSABLE)].filter(
      (n) => !n.disabled && !n.hidden && !n.closest("[hidden]") && !n.closest("[inert]"),
    );
  const onKey = (e) => {
    if (e.key === "Escape") {
      if (onEscape) {
        e.preventDefault();
        onEscape(e);
      }
      return;
    }
    if (e.key !== "Tab") return;
    const list = items();
    if (!list.length) {
      e.preventDefault();
      box.focus();
      return;
    }
    const i = list.indexOf(document.activeElement);
    // 端（先頭で Shift+Tab / 末尾で Tab）と、フォーカスが外へ出ているときだけ引き戻す。
    const edge = e.shiftKey ? i <= 0 : i === -1 || i === list.length - 1;
    if (!edge) return;
    e.preventDefault();
    (e.shiftKey ? list[list.length - 1] : list[0]).focus();
  };
  document.addEventListener("keydown", onKey);

  const first = initial || items()[0];
  if (first) first.focus();
  else {
    box.tabIndex = -1;
    box.focus();
  }

  return {
    release() {
      document.removeEventListener("keydown", onKey);
      if (opener && opener !== document.body && document.contains(opener)) opener.focus();
    },
  };
}
