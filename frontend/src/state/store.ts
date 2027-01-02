/** 画面状態の単一ストア。Preact の購読フックと小さな pub/sub だけ。 */
import { useEffect, useState } from "preact/hooks";
import { get } from "../api/client";
import type { HealthResponse, PersonaListResponse } from "../api/types";

export type TabId = "overview" | "memory" | "equipment" | "wiki" | "config";

export interface Toast {
  id: number;
  text: string;
  kind?: "info" | "ok" | "err";
}

export interface AppState {
  personas: Array<string | { id: string }>;
  persona: string | null;
  personaNames: Record<string, string>;
  personaRoles: Record<string, string>;
  personaModels: Record<string, string>;
  personaFaces: Record<string, string>;
  tab: TabId;
  inspectorMemory: unknown;
  inspectorOpen: boolean;
  cmdkOpen: boolean;
  configDirty: boolean;
  health: HealthResponse | null;
  toasts: Toast[];
  refreshKey: number;
}

export function tabFromHash(hash: string): TabId {
  const h = String(hash || "").replace(/^#/, "").toLowerCase();
  if (h === "memory" || h === "equipment" || h === "wiki" || h === "config") return h;
  return "overview"; // #agents もここへ畳む
}

function initialPersona(): string | null {
  try {
    const host = document.getElementById("app");
    const attr = host?.dataset?.persona;
    if (attr) return attr;
  } catch {
    /* noop */
  }
  try {
    return localStorage.getItem("nousPersona") || null;
  } catch {
    return null;
  }
}

export const store: AppState = {
  personas: [],
  persona: initialPersona(),
  personaNames: {},
  personaRoles: {},
  personaModels: {},
  personaFaces: {},
  tab: tabFromHash(typeof location !== "undefined" ? location.hash : ""),
  inspectorMemory: null,
  inspectorOpen: false,
  cmdkOpen: false,
  configDirty: false,
  health: null,
  toasts: [],
  refreshKey: 0,
};

const listeners = new Set<() => void>();

export function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

function emit(): void {
  for (const fn of [...listeners]) fn();
}

export function setState(patch: Partial<AppState>): void {
  Object.assign(store, patch);
  emit();
}

let toastSeq = 0;

export function pushToast(text: string, kind: Toast["kind"] = "info"): number {
  const id = ++toastSeq;
  store.toasts = [...store.toasts, { id, text, kind }];
  emit();
  return id;
}

export function dismissToast(id: number): void {
  store.toasts = store.toasts.filter((t) => t.id !== id);
  emit();
}

export function triggerRefresh(): void {
  store.refreshKey++;
  emit();
}

export function switchPersona(id: string, opts: { resetSession?: boolean } = {}): boolean {
  if (!id) return false;
  const changed = store.persona !== id;
  store.persona = id;
  try {
    localStorage.setItem("nousPersona", id);
  } catch {
    /* noop */
  }
  const host = typeof document !== "undefined" ? document.getElementById("app") : null;
  if (host) host.dataset.persona = id;
  if (changed && opts.resetSession) window.dispatchEvent(new CustomEvent("nous:persona", { detail: { id, changed } }));
  emit();
  return changed;
}

export function setTab(tab: TabId): void {
  if (store.tab === tab) return;
  store.tab = tab;
  emit();
}

export async function ensurePersona(): Promise<string | null> {
  if (!store.personas.length) {
    const list = await get<PersonaListResponse>("/api/personas");
    if (list.ok) {
      store.personas = list.data.personas || [];
      store.personaRoles = list.data.roles || {};
      store.personaModels = list.data.models || {};
      store.personaNames = list.data.names || {};
      store.personaFaces = list.data.faces || {};
    }
  }
  const ids = store.personas.map((p) => (typeof p === "string" ? p : p?.id));
  if (store.persona && ids.length && !ids.includes(store.persona)) store.persona = null;
  if (store.persona) {
    emit();
    return store.persona;
  }
  const first = store.personas[0];
  store.persona = (typeof first === "string" ? first : first?.id) || null;
  emit();
  return store.persona;
}

/** 再描画フック。store の変更で呼び出し側を更新する。 */
export function useStore(): AppState {
  const [, force] = useState(0);
  useEffect(() => subscribe(() => force((n) => n + 1)), []);
  return store;
}
