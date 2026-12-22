/* 会話画面のレイアウト調整。
 * CSS 変数（--chat-avatar-w / --chat-log-top / --chat-log-max）を .chat-body に載せ、
 * ドラッグ用ハンドルと最大幅スライダーを作る。DOM とストレージは注入可能。 */

export const CHAT_LAYOUT_KEY = "nous.chatLayout";

export const CHAT_LAYOUT_DEFAULTS = { avatarWidth: 300, logTop: 0.8, logMax: 0 };

export const CHAT_LAYOUT_LIMITS = {
  avatarWidth: { min: 180, max: 520, step: 16 },
  logTop: { min: 0.5, max: 1, step: 0.05 },
  logMax: { min: 0, max: 1600, step: 20 },
};

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const round2 = (v) => Math.round(v * 100) / 100;
const finite = (v, fallback) => (typeof v === "number" && Number.isFinite(v) ? v : fallback);

export function normalizeChatLayout(raw) {
  const o = raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
  const L = CHAT_LAYOUT_LIMITS;
  return {
    avatarWidth: Math.round(
      clamp(finite(o.avatarWidth, CHAT_LAYOUT_DEFAULTS.avatarWidth), L.avatarWidth.min, L.avatarWidth.max),
    ),
    logTop: round2(clamp(finite(o.logTop, CHAT_LAYOUT_DEFAULTS.logTop), L.logTop.min, L.logTop.max)),
    logMax:
      Math.round(clamp(finite(o.logMax, CHAT_LAYOUT_DEFAULTS.logMax), L.logMax.min, L.logMax.max) / L.logMax.step) *
      L.logMax.step,
  };
}

function readSaved(storage) {
  try {
    return normalizeChatLayout(JSON.parse(storage.getItem(CHAT_LAYOUT_KEY) || "null"));
  } catch {
    return { ...CHAT_LAYOUT_DEFAULTS };
  }
}

function writeSaved(storage, state) {
  try {
    storage.setItem(CHAT_LAYOUT_KEY, JSON.stringify(state));
  } catch {}
}

export function mountChatLayout(chatBody, options = {}) {
  const doc = options.doc || document;
  const storage =
    options.storage !== undefined
      ? options.storage
      : (() => {
          try {
            return globalThis.localStorage;
          } catch {
            return null;
          }
        })();
  const head = options.head || null;
  const getAvatarHeight =
    options.getAvatarHeight ||
    (() => {
      const stage = chatBody.querySelector(".avatar-stage");
      return stage?.getBoundingClientRect?.().height || 0;
    });

  let state = storage ? readSaved(storage) : { ...CHAT_LAYOUT_DEFAULTS };
  let disposed = false;
  let drag = null;

  const makeHandle = (kind, orientation, label) => {
    const h = doc.createElement("div");
    h.className = `chat-resizer chat-resizer-${kind}`;
    h.setAttribute("role", "separator");
    h.setAttribute("aria-orientation", orientation);
    h.setAttribute("aria-label", label);
    h.setAttribute("tabindex", "0");
    chatBody.append(h);
    return h;
  };
  const xHandle = makeHandle("x", "vertical", "アバターの幅を調整");
  const yHandle = makeHandle("y", "horizontal", "ログの重なりを調整");

  const range = doc.createElement("input");
  range.type = "range";
  range.className = "chat-width-range";
  range.min = "0";
  range.max = String(CHAT_LAYOUT_LIMITS.logMax.max);
  range.step = String(CHAT_LAYOUT_LIMITS.logMax.step);
  range.setAttribute("aria-label", "メッセージ列の最大幅");
  const rangeHost = doc.createElement("label");
  rangeHost.className = "chat-width-ctl";
  rangeHost.append(range);
  (head || chatBody).append(rangeHost);

  const apply = () => {
    const s = chatBody.style;
    s.setProperty("--chat-avatar-w", `${state.avatarWidth}px`);
    s.setProperty("--chat-log-top", String(state.logTop));
    if (state.logMax > 0) s.setProperty("--chat-log-max", `${state.logMax}px`);
    else s.removeProperty("--chat-log-max");
    xHandle.setAttribute("aria-valuenow", String(state.avatarWidth));
    xHandle.setAttribute("aria-valuemin", String(CHAT_LAYOUT_LIMITS.avatarWidth.min));
    xHandle.setAttribute("aria-valuemax", String(CHAT_LAYOUT_LIMITS.avatarWidth.max));
    yHandle.setAttribute("aria-valuenow", String(state.logTop));
    yHandle.setAttribute("aria-valuemin", String(CHAT_LAYOUT_LIMITS.logTop.min));
    yHandle.setAttribute("aria-valuemax", String(CHAT_LAYOUT_LIMITS.logTop.max));
    range.value = String(state.logMax);
    range.setAttribute("aria-valuetext", state.logMax > 0 ? `${state.logMax}px` : "無制限");
  };

  const update = (patch) => {
    if (disposed) return;
    state = normalizeChatLayout({ ...state, ...patch });
    apply();
    if (storage) writeSaved(storage, state);
  };

  const samePointer = (a, b) => a === undefined || b === undefined || a === b;
  const endDrag = () => {
    if (!drag) return;
    const active = drag;
    drag = null;
    doc.removeEventListener("pointermove", onMove);
    doc.removeEventListener("pointerup", onUp);
    doc.removeEventListener("pointercancel", onUp);
    try {
      if (active.pointerId !== undefined) active.handle?.releasePointerCapture?.(active.pointerId);
    } catch {}
  };
  const onMove = (e) => {
    if (!drag) return;
    if (!samePointer(drag.pointerId, e.pointerId)) return;
    if (typeof e.buttons === "number" && e.buttons === 0) {
      endDrag();
      return;
    }
    if (drag.kind === "x") {
      update({ avatarWidth: drag.startValue + ((e.clientX || 0) - drag.startX) });
    } else {
      const h = getAvatarHeight();
      if (!(h > 0)) return;
      update({ logTop: drag.startValue + ((e.clientY || 0) - drag.startY) / h });
    }
  };
  const onUp = (e) => {
    if (!drag) return;
    if (!samePointer(drag.pointerId, e?.pointerId)) return;
    endDrag();
  };
  const onLostCapture = (e) => {
    if (!drag) return;
    if (!samePointer(drag.pointerId, e?.pointerId)) return;
    endDrag();
  };
  const startDrag = (kind, handle) => (e) => {
    if (disposed || drag) return;
    if (e.button != null && e.button !== 0) return;
    if (e.isPrimary === false) return;
    e.preventDefault?.();
    drag = {
      kind,
      handle,
      pointerId: e.pointerId,
      startX: e.clientX || 0,
      startY: e.clientY || 0,
      startValue: kind === "x" ? state.avatarWidth : state.logTop,
    };
    try {
      if (e.pointerId !== undefined) handle.setPointerCapture?.(e.pointerId);
    } catch {}
    doc.addEventListener("pointermove", onMove);
    doc.addEventListener("pointerup", onUp);
    doc.addEventListener("pointercancel", onUp);
    handle.focus?.();
  };

  const onXKey = (e) => {
    const step = CHAT_LAYOUT_LIMITS.avatarWidth.step;
    if (e.key === "ArrowLeft") update({ avatarWidth: state.avatarWidth - step });
    else if (e.key === "ArrowRight") update({ avatarWidth: state.avatarWidth + step });
    else return;
    e.preventDefault?.();
  };
  const onYKey = (e) => {
    const step = CHAT_LAYOUT_LIMITS.logTop.step;
    if (e.key === "ArrowUp") update({ logTop: state.logTop - step });
    else if (e.key === "ArrowDown") update({ logTop: state.logTop + step });
    else return;
    e.preventDefault?.();
  };
  const onRangeInput = () => {
    update({ logMax: Number(range.value) || 0 });
  };

  const onXDown = startDrag("x", xHandle);
  const onYDown = startDrag("y", yHandle);
  xHandle.addEventListener("pointerdown", onXDown);
  yHandle.addEventListener("pointerdown", onYDown);
  xHandle.addEventListener("keydown", onXKey);
  yHandle.addEventListener("keydown", onYKey);
  xHandle.addEventListener("lostpointercapture", onLostCapture);
  yHandle.addEventListener("lostpointercapture", onLostCapture);
  range.addEventListener("input", onRangeInput);
  apply();

  return {
    getState: () => ({ ...state }),
    setLogTop: (v) => update({ logTop: v }),
    handles: { x: xHandle, y: yHandle, range },
    dispose() {
      if (disposed) return;
      disposed = true;
      endDrag();
      doc.removeEventListener("pointermove", onMove);
      doc.removeEventListener("pointerup", onUp);
      doc.removeEventListener("pointercancel", onUp);
      xHandle.removeEventListener("pointerdown", onXDown);
      yHandle.removeEventListener("pointerdown", onYDown);
      xHandle.removeEventListener("keydown", onXKey);
      yHandle.removeEventListener("keydown", onYKey);
      xHandle.removeEventListener("lostpointercapture", onLostCapture);
      yHandle.removeEventListener("lostpointercapture", onLostCapture);
      range.removeEventListener("input", onRangeInput);
      chatBody.style.removeProperty("--chat-avatar-w");
      chatBody.style.removeProperty("--chat-log-top");
      chatBody.style.removeProperty("--chat-log-max");
      xHandle.remove();
      yHandle.remove();
      rangeHost.remove();
    },
  };
}
