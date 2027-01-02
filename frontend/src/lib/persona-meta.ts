/** ペルソナの表示メタ（chatmsg.js / agents.js / equipment.js / wiki.js から移植）。 */
import { store } from "../state/store";

export const FACES = [
  "herta",
  "ruan-mei",
  "doll-001",
  "doll-009",
  "doll-011",
  "doll-042",
  "doll-057",
];

const DOLLS = FACES.filter((f) => f.startsWith("doll-"));
const ALIAS: Record<string, string> = { oracle: "ruan-mei" };

export function faceFor(id: string | null | undefined): string {
  const raw = String(id ?? "");
  const saved = (store.personaFaces || {})[raw];
  if (saved && FACES.includes(saved)) return saved;
  const key = ALIAS[raw] || raw;
  if (FACES.includes(key)) return key;
  const idx = (store.personas || []).findIndex(
    (p) => (typeof p === "string" ? p : p?.id) === key,
  );
  if (idx >= 0) return DOLLS[idx % DOLLS.length];
  let sum = 0;
  for (let i = 0; i < key.length; i++) sum += key.charCodeAt(i);
  return DOLLS[sum % DOLLS.length];
}

export function faceSrc(id: string | null | undefined): string {
  return `/static-next/assets/char-${faceFor(id || "herta")}.webp`;
}

const NAME: Record<string, string> = { herta: "ヘルタ", "ruan-mei": "ルアン・メェイ" };

export function mainName(id: string | null | undefined): string {
  const key = String(id ?? "");
  return store.personaNames[key] || NAME[key] || key || "エージェント";
}

export function roleSuffix(id: string, role: string | null | undefined): string {
  const main = mainName(id);
  const r = String(role ?? "");
  return r.startsWith(`${main} - `) ? r.slice(main.length + 3) : r;
}

export function nameInText(text: unknown): string {
  const ids = [...new Set([...Object.keys(NAME), ...Object.keys(store.personaNames || {})])].filter(
    (id) => /^[a-z0-9][a-z0-9_-]*$/i.test(id),
  );
  if (!ids.length) return String(text ?? "");
  const re = new RegExp(`(?<![\\w-])${ids.join("|")}(?![\\w-])`, "gi");
  return String(text ?? "").replace(re, (m) => mainName(m.toLowerCase()));
}

export function displayName(id: string, role?: string | null): string {
  const main = mainName(id);
  const suffix = role ? roleSuffix(id, role) : "";
  return suffix ? `${main} - ${suffix}` : main;
}

export const EMOTION_LABEL: Record<string, string> = {
  neutral: "平静",
  joy: "喜び",
  sadness: "悲しみ",
  anger: "怒り",
  fear: "恐れ",
  surprise: "驚き",
  disgust: "嫌悪",
  trust: "信頼",
  anticipation: "期待",
};

export const SLOTS = [
  "top",
  "bottom",
  "shoes",
  "outer",
  "head",
  "accessory_1",
  "accessory_2",
  "accessory_3",
] as const;

export const SLOT_LABEL: Record<string, string> = {
  top: "トップス",
  bottom: "ボトムス",
  shoes: "靴",
  outer: "アウター",
  head: "頭",
  accessory_1: "アクセサリ1",
  accessory_2: "アクセサリ2",
  accessory_3: "アクセサリ3",
  body: "胴体",
  hand: "手",
  back: "背中",
  legs: "脚",
  feet: "足",
  accessory: "アクセサリ",
};

export function slotLabel(slot: string | null | undefined): string {
  return (slot && SLOT_LABEL[slot]) || String(slot ?? "");
}

export const CATEGORY_ORDER = ["journal", "project", "persona", "other"] as const;

export const CATEGORY_LABELS: Record<string, string> = {
  journal: "日記",
  project: "プロジェクト",
  persona: "人柄",
  other: "その他",
};

export function formatUpdated(updated: unknown): string {
  const s = String(updated ?? "").trim();
  if (!s) return "";
  const iso = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(s) ? s : `${s.replace(" ", "T")}Z`;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return s;
  const jst = new Date(d.getTime() + 9 * 3600 * 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${jst.getUTCFullYear()}-${p(jst.getUTCMonth() + 1)}-${p(jst.getUTCDate())} ${p(jst.getUTCHours())}:${p(jst.getUTCMinutes())}`;
}
