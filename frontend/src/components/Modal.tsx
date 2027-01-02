import { useEffect, useRef, useState } from "preact/hooks";
import type { ComponentChildren } from "preact";
import { Icon } from "../lib/icons";

const STACK: number[] = [];
let seq = 0;

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export interface ModalProps {
  open: boolean;
  title: string;
  onClose: () => void;
  width?: number | string;
  children?: ComponentChildren;
  footer?: ComponentChildren;
  wide?: boolean;
}

export function Modal({ open, title, onClose, width, children, footer, wide }: ModalProps) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const [id] = useState(() => ++seq);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    if (!open) return;
    STACK.push(id);
    const prev = document.activeElement as HTMLElement | null;
    const dialog = dialogRef.current;
    const first = dialog?.querySelector<HTMLElement>(FOCUSABLE);
    (first || dialog)?.focus();

    const onKey = (e: KeyboardEvent) => {
      if (STACK[STACK.length - 1] !== id) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeRef.current();
        return;
      }
      if (e.key !== "Tab") return;
      const root = dialogRef.current;
      if (!root) return;
      const items = Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
        (el) => !el.hasAttribute("disabled") && el.tabIndex !== -1,
      );
      if (!items.length) {
        e.preventDefault();
        root.focus();
        return;
      }
      const firstEl = items[0];
      const lastEl = items[items.length - 1];
      const active = document.activeElement;
      if (e.shiftKey) {
        if (active === firstEl || active === root || !root.contains(active)) {
          e.preventDefault();
          lastEl.focus();
        }
      } else if (active === lastEl) {
        e.preventDefault();
        firstEl.focus();
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      const at = STACK.indexOf(id);
      if (at >= 0) STACK.splice(at, 1);
      if (prev && typeof prev.focus === "function" && document.contains(prev)) prev.focus();
    };
  }, [open, id]);

  if (!open) return null;
  const style = width !== undefined ? { width: typeof width === "number" ? `${width}px` : width, maxWidth: "100%" } : undefined;
  return (
    <div
      class="modal-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        class={wide ? "modal-dialog wide" : "modal-dialog"}
        style={style}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        tabIndex={-1}
        ref={dialogRef}
      >
        <div class="modal-head">
          <h2>{title}</h2>
          <button class="btn ghost small icon-only" type="button" aria-label="閉じる" onClick={onClose}>
            <Icon name="close" size={14} />
          </button>
        </div>
        <div class="modal-body">{children}</div>
        {footer ? <div class="modal-foot">{footer}</div> : null}
      </div>
    </div>
  );
}

export interface ConfirmModalProps {
  open: boolean;
  title: string;
  message: ComponentChildren;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
  requireText?: string;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmModal({
  open,
  title,
  message,
  confirmLabel = "確定",
  cancelLabel = "やめる",
  danger,
  requireText,
  busy,
  onConfirm,
  onCancel,
}: ConfirmModalProps) {
  const [typed, setTyped] = useState("");
  useEffect(() => {
    if (open) setTyped("");
  }, [open]);
  const blocked = Boolean(requireText) && typed !== requireText;
  return (
    <Modal
      open={open}
      title={title}
      onClose={onCancel}
      width={460}
      footer={
        <>
          <button class="btn ghost" type="button" onClick={onCancel} disabled={busy}>
            {cancelLabel}
          </button>
          <button
            class={danger ? "btn danger" : "btn primary"}
            type="button"
            disabled={busy || blocked}
            onClick={onConfirm}
          >
            {confirmLabel}
          </button>
        </>
      }
    >
      <div class="stack">{message}</div>
      {requireText ? (
        <label class="field" style="margin-top:10px">
          <span>
            確認のため <b class="mono">{requireText}</b> を入力
          </span>
          <input
            type="text"
            value={typed}
            aria-label="確認文字列"
            autocomplete="off"
            onInput={(e) => setTyped((e.currentTarget as HTMLInputElement).value)}
          />
        </label>
      ) : null}
    </Modal>
  );
}

export default Modal;
