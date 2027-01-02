/** API クライアント。失敗は例外にせず {ok:false} を返し、画面側で出す。 */
import type { HealthResponse } from "./types";

export type ApiResult<T> =
  | { ok: true; data: T }
  | { ok: false; status: number; error: string };

const KEY = "nousApiKey";

export function saveToken(token: string): void {
  try {
    localStorage.setItem(KEY, token);
  } catch {
    /* 保存不可でも続ける */
  }
}

export function clearToken(): void {
  try {
    localStorage.removeItem(KEY);
  } catch {
    /* noop */
  }
}

export function apiToken(): string {
  try {
    const saved = (localStorage.getItem(KEY) || "").trim();
    if (saved) return saved;
  } catch {
    /* noop */
  }
  try {
    const m = /[?&]token=([^&#]+)/.exec(location.search || "");
    if (!m) return "";
    const t = decodeURIComponent(m[1]).trim();
    if (!t) return "";
    saveToken(t);
    try {
      const u = new URL(location.href);
      u.searchParams.delete("token");
      history.replaceState(history.state, "", u.pathname + u.search + u.hash);
    } catch {
      /* noop */
    }
    return t;
  } catch {
    return "";
  }
}

/** 対話的に鍵を聞く。キャンセルや非対応環境では空文字。 */
export function promptToken(): string {
  try {
    if (typeof window === "undefined" || typeof window.prompt !== "function") return "";
    const t = (window.prompt("API トークンを入力") || "").trim();
    if (t) saveToken(t);
    return t;
  } catch {
    return "";
  }
}

function errText(body: unknown): string {
  if (!body) return "";
  if (typeof body === "object") {
    const b = body as { error?: unknown; detail?: unknown };
    const e = b.error;
    if (e && typeof e === "object") return String((e as { message?: unknown }).message ?? "");
    if (typeof e === "string") return e;
    if (typeof b.detail === "string") return b.detail;
  }
  return typeof body === "string" ? body : "";
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  retried = false,
): Promise<ApiResult<T>> {
  try {
    const token = apiToken();
    const headers = new Headers(init.headers);
    if (!headers.has("Accept")) headers.set("Accept", "application/json");
    if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const res = await fetch(path, { ...init, headers });
    const text = await res.text();
    const data = text ? JSON.parse(text) : null;
    if (res.status === 401 && !retried) {
      clearToken();
      const next = apiToken() || promptToken();
      if (next) return request<T>(path, init, true);
    }
    if (!res.ok) return { ok: false, status: res.status, error: errText(data) || res.statusText };
    return { ok: true, data: data as T };
  } catch (err) {
    const e = err as Error;
    return { ok: false, status: 0, error: e?.name === "AbortError" ? "aborted" : String(e?.message ?? e) };
  }
}

export function get<T>(path: string, signal?: AbortSignal): Promise<ApiResult<T>> {
  return request<T>(path, { signal });
}

export function post<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<ApiResult<T>> {
  return request<T>(path, { method: "POST", body: JSON.stringify(body ?? {}), signal });
}

export function put<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<ApiResult<T>> {
  return request<T>(path, { method: "PUT", body: JSON.stringify(body ?? {}), signal });
}

export function del<T>(path: string, signal?: AbortSignal): Promise<ApiResult<T>> {
  return request<T>(path, { method: "DELETE", signal });
}

/** multipart 投稿。401 も1回だけ再送する（#16 の修正）。 */
export async function upload<T>(
  path: string,
  file: Blob | File,
  field = "file",
  signal?: AbortSignal,
): Promise<ApiResult<T>> {
  const send = (retried: boolean): Promise<ApiResult<T>> => {
    const form = new FormData();
    form.append(field, file);
    const token = apiToken();
    const headers: Record<string, string> = { Accept: "application/json" };
    if (token) headers.Authorization = `Bearer ${token}`;
    return fetch(path, { method: "POST", headers, body: form, signal })
      .then(async (res) => {
        const text = await res.text();
        const data = text ? JSON.parse(text) : null;
        if (res.status === 401 && !retried) {
          clearToken();
          const next = apiToken() || promptToken();
          if (next) return send(true);
        }
        if (!res.ok) return { ok: false as const, status: res.status, error: errText(data) || res.statusText };
        return { ok: true as const, data: data as T };
      })
      .catch((err: Error) => ({
        ok: false as const,
        status: 0,
        error: err?.name === "AbortError" ? "aborted" : String(err?.message ?? err),
      }));
  };
  return send(false);
}

export async function fetchHealth(signal?: AbortSignal): Promise<HealthResponse | null> {
  const r = await get<HealthResponse>("/health", signal);
  return r.ok ? r.data : null;
}
