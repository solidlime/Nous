/** 設定保存のガード（config.js から純関数部分を移植）。 */
export interface ControlLike {
  type?: string;
  checked?: boolean;
  value?: string;
  dataset?: { json?: string };
}

export type SettingValue =
  | string
  | number
  | boolean
  | null
  | SettingValue[]
  | { [k: string]: SettingValue };

export interface SaveEntry {
  promise: Promise<unknown> | null;
  result: { ok: boolean; authority?: unknown } | null;
}

export const MASKED_MSG =
  "マスク済みの値を含む項目はこの画面から保存できない（実値を入力して置き換えるか、据え置く）";

/** 入力の生値を、サーバーが期待する型へ寄せる。 */
export function coerce(ctl: ControlLike, value: string): SettingValue {
  if (ctl.type === "checkbox") return Boolean(ctl.checked);
  if (ctl.type === "number") {
    const n = Number(value);
    return Number.isFinite(n) ? n : value;
  }
  if (ctl.dataset?.json === "1") return JSON.parse(value) as SettingValue;
  return value;
}

/** マスクが残っているか。object/array は再帰で見る。 */
export function isMaskValue(v: unknown): boolean {
  if (typeof v === "string") return v === "***" || /\*{4}$/.test(v);
  if (Array.isArray(v)) return v.some(isMaskValue);
  if (v && typeof v === "object") return Object.values(v as Record<string, unknown>).some(isMaskValue);
  return false;
}

/** 元の JSON のマスク葉が保存後も同じ位置・同じ値で残っているか。 */
export function masksLost(orig: unknown, next: unknown): boolean {
  if (typeof orig === "string") return isMaskValue(orig) && next !== orig;
  if (Array.isArray(orig))
    return !Array.isArray(next) || orig.some((v, i) => masksLost(v, (next as unknown[])[i]));
  if (orig && typeof orig === "object")
    return (
      !next ||
      typeof next !== "object" ||
      Object.entries(orig as Record<string, unknown>).some(([k, v]) =>
        masksLost(v, (next as Record<string, unknown>)[k]),
      )
    );
  return false;
}

export function isSecretKey(k: string): boolean {
  return k === "api_key" || k.endsWith("_api_key");
}

export function sameShape(orig: unknown, next: unknown): boolean {
  if (Array.isArray(orig)) return Array.isArray(next);
  return typeof next === "object" && next !== null && !Array.isArray(next);
}

export const SAME = (a: unknown, b: unknown): boolean => JSON.stringify(a) === JSON.stringify(b);

const inflight = new Map<string, SaveEntry>();

export function getInflight(uid: string): SaveEntry | undefined {
  return inflight.get(uid);
}

export function setInflight(uid: string, entry: SaveEntry): void {
  inflight.set(uid, entry);
}

export function deleteInflight(uid: string): void {
  inflight.delete(uid);
}

export function settleSaves(): Promise<PromiseSettledResult<unknown>[]> {
  return Promise.allSettled([...inflight.values()].map((e) => e.promise));
}
