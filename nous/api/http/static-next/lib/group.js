/* 群像（カード #211 / S7-5）。3体以上のペルソナが同じ流れに出るときの「読める」規則。
 *
 * 単一ペルソナの表示は chatmsg.js が持っている（#210）。ここが足すのは
 * **同時に複数居る**ときにだけ要る情報:
 *
 * - 発話者の識別を色と左右に頼らない。色覚差でも、吹き出しの寄せが変わっても読めること。
 *   → 3つの冗長な手掛かりを必ず同時に出す:
 *       1. 名前（文字。最終的な拠り所）
 *       2. モノグラム（顔写真が読めない環境でも効く）
 *       3. 左のレールの**線種**（実線・破線・点線・二重線…）。色ではなく形で区別する
 * - 誰が誰に話しているかを明示する。宛先は必ず「→ 名前」で出す。
 * - 応答待ちを「doll03 が考えている…」として出す（状態が名前と結びつく）。
 * - チップは長い名前・多人数でも崩れない（省略規則は chipWidth 側）。
 *
 * 識別子から形を決めるのは意図的。サーバーの順序や並び順に依存させると、
 * 同じペルソナの色が画面ごとに変わって「覚えられない」ものになる。
 */
import { el } from "./core.js";
import { displayName, faceFor, mainName } from "./chatmsg.js";

// 線種は色に依存しない。6種で足りない人数は巡回させる（10体同時は想定しない）。
export const PATTERNS = ["solid", "dashed", "dotted", "double", "groove", "ridge"];

// 人間は「あなた」1人だけ。ペルソナと同じ扱いにすると宛先が読めなくなる。
const HUMAN = "あなた";

/** 文字列 → 安定した非負整数。暗号強度は要らない（見た目の割り当てだけ）。 */
export function hash(s) {
  let h = 2166136261;
  const text = String(s ?? "");
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/** その画面に出る人たちに線種を割り当てる。
 *
 * ハッシュだけでは足りない。実在の面子（herta / ruan-mei / doll-001…）で測ったら
 * 6 種に対して herta と ruan-mei と doll-042 が全部 dashed に落ちた。人数が
 * 型の数を超えれば衝突は数学的に避けられないので、**見えている集合の中で**
 * 重複しないように割り当てる。ハッシュは「誰から先に埋めるか」の順序にだけ使う。
 *
 * 同じ集合なら何度描いても同じ割り当てになる（画面ごとに色が変わらない）。
 * 7人以上は 6 種で巡回する —— その場合は名前とモノグラムが主たる手掛かりになる。
 */
export function assignPatterns(ids) {
  const people = [...new Set([...ids].filter(Boolean).map(String))].sort(
    (a, b) => hash(a) - hash(b) || a.localeCompare(b),
  );
  const out = new Map();
  people.forEach((id, i) => out.set(id, PATTERNS[i % PATTERNS.length]));
  return out;
}

/** 発話者の見た目の割り当て。
 *
 * ``patterns`` を渡せばその画面の割り当てに従う（推奨）。渡さなければ
 * ハッシュ単体に落ちる —— 単発の表示（履歴の1件だけなど）では集合が無いので、
 * そのときはハッシュでよい。
 */
/** 人間かどうか。``human:rausraus`` のような接頭辞付きの id も人間として扱う。
 *  実データ（inbox）は ``human:＜名前＞`` を送ってくるので、``human`` 完全一致だけを
 *  見ると画面に生 ID が出て「誰」が読めなくなる（実測で踏んだ）。
 */
export function isHumanId(id) {
  const key = String(id ?? "");
  return key === HUMAN || key === "human" || key === "user" || key.startsWith("human:");
}

export function speakerMark(id, patterns = null) {
  const key = String(id ?? "");
  return {
    pattern: patterns?.get(key) || PATTERNS[hash(key) % PATTERNS.length],
    monogram: monogramOf(key),
    // 人間かどうかは id で決める（推測しない）。
    human: isHumanId(key),
  };
}

/** モノグラム。人形は番号（doll-042 → 42）にしないと全員 "D" で区別できない。 */
export function monogramOf(id) {
  const key = String(id ?? "").trim();
  if (!key) return "?";
  if (isHumanId(key)) return "あ";
  const doll = /^doll-?(\d+)$/i.exec(key);
  if (doll) return doll[1];
  // 英字で始まる名前は頭文字。日本語名は1文字目をそのまま使う（読み手が知っている字）。
  return [...key][0].toUpperCase();
}

/** チップの幅規則。名前は最大 n 文字で省略し、多人数のときは顔を小さくする。
 *  5体並ぶと 1人あたり 20% しか無いので、名前を切らないと折り返して読めなくなる。
 */
export function chipWidth(name, { many = false } = {}) {
  const limit = many ? 8 : 14;
  const text = String(name ?? "");
  if (text.length <= limit) return { text, clipped: false };
  return { text: `${text.slice(0, limit - 1)}…`, clipped: true };
}

/** 宛先の表示。空・自分自身は出さない（「→ 自分」は情報ではない）。
 *  宛先はカンマ区切りで複数受ける（扇状送信を1行に畳んだとき）。
 */
export function addresseeText(to, from) {
  const dst = String(to ?? "").trim();
  if (!dst) return "";
  const names = dst
    .split(",")
    .map((s) => s.trim())
    .filter((s) => s && s !== String(from ?? ""))
    .map((s) => (isHumanId(s) ? HUMAN : displayName(s)));
  if (!names.length) return "";
  return `→ ${names.join("・")}`;
}

/** 扇状送信（同じ本文を複数の宛先へ）を 1 行に畳む。
 *
 * inbox は宛先ごとに1行なので、3人へ相談すると同じ本文が3回並ぶ。画面では
 * 「1回の発言を3人が聞いた」と読ませたいので、発話者と本文が同じ行をまとめて
 * 宛先を連結する（行を消すのではなく、見え方を変えるだけ）。
 */
export function collapseFanout(rows) {
  const out = [];
  const seen = new Map();
  for (const row of Array.isArray(rows) ? rows : []) {
    const key = `${row?.sender_id ?? ""}\u0000${row?.kind ?? ""}\u0000${row?.body_json ?? ""}`;
    const hit = seen.get(key);
    if (hit === undefined) {
      seen.set(key, out.length);
      out.push({ ...row, recipient_id: String(row?.recipient_id ?? "") });
      continue;
    }
    const prev = out[hit];
    const to = String(row?.recipient_id ?? "");
    if (to && !prev.recipient_id.split(",").includes(to)) {
      prev.recipient_id = prev.recipient_id ? `${prev.recipient_id},${to}` : to;
    }
    // 1つでも未処理があれば待ちのまま見せる（配信済みと未配信が混ざるので）。
    if (String(row?.status ?? "") === "pending") prev.status = "pending";
  }
  return out;
}

/** 発話者チップ。名前・モノグラム・（あれば）宛先を持つ。 */
export function speakerChip({
  id = "",
  role = "",
  to = "",
  many = false,
  shot = "",
  patterns = null,
} = {}) {
  const mark = speakerMark(id, patterns);
  // チップは名前が主（#295）。ロールまで入れると折り返して誰か読めなくなる。
  const name = mark.human ? HUMAN : mainName(id);
  const { text, clipped } = chipWidth(name, { many });

  const face = mark.human
    ? el("span", { class: "grp-mono grp-mono-me", "aria-hidden": "true" }, mark.monogram)
    : el(
        "span",
        { class: "grp-face" },
        el("img", {
          class: "grp-img",
          src: `/static-next/assets/char-${faceFor(id)}.webp`,
          alt: "",
          loading: "lazy",
          decoding: "async",
        }),
        el("span", { class: "grp-mono", "aria-hidden": "true" }, mark.monogram),
      );

  const body = [
    face,
    // 色に頼らない手掛かりのうち、最も確実なもの（文字）。
    el("span", { class: "grp-name", title: clipped ? name : "" }, text),
    // 面影だけに頼らない: スクリーンリーダーにも発話者名を読ませる。
    el("span", { class: "sr-only" }, `${name} の発言。`),
    el("span", { class: "grp-rail", "aria-hidden": "true", "data-pattern": mark.pattern }),
  ];
  const toText = addresseeText(to, id);
  if (toText) body.push(el("span", { class: "grp-to" }, toText));
  if (shot) body.push(el("span", { class: "grp-shot" }, shot));

  return el("div", { class: "grp-chip", "data-speaker": id, "data-pattern": mark.pattern }, ...body);
}

/** 「doll03 が考えている…」のような応答待ち。名前に結びつけるのが目的。 */
export function pendingRow({ id = "", role = "", to = "", many = false, patterns = null } = {}) {
  const mark = speakerMark(id, patterns);
  const name = mark.human ? HUMAN : mainName(id);
  const { text } = chipWidth(name, { many });
  const toText = addresseeText(to, id);
  // 扇状送信を畳むと宛先が複数になる。そのとき「A,B が考えている」は嘘になる
  // （考えているのは送った側で、待っているのは複数の相手）。誰も特定できないので
  // 名前を出さず、行そのものが「待ち」だと分かる形にする。
  const fanout = String(id ?? "").includes(",");
  return el(
    "div",
    { class: "grp-pending", "data-speaker": id, "data-pattern": mark.pattern, role: "status" },
    fanout ? null : speakerChip({ id, role, to, many, patterns }),
    el("span", { class: "grp-dots", "aria-hidden": "true" }, "•••"),
    el("span", { class: "grp-pending-text" }, fanout ? "返事待ち…" : `${text} が考えている…`),
    toText ? el("span", { class: "muted" }, toText) : null,
  );
}

/** 状態 → .badge の修飾子。next.css の .badge が持つ語彙は .y .g .r .p .gray
 *  だけなので、知らない状態は gray に落とす（色を発明すると凡例と食い違う）。 */
const STATUS_BADGE = { pending: "y", acked: "g", expired: "r", failed: "r" };

/** 発言1件。rows は inbox の行でも、画面で作った行でも同じ形で渡せる。
 *
 * ``{ from, to, text, kind, status, at }``:
 * - ``from``: 発話者の persona id（人間は HUMAN）
 * - ``to``: 宛先。無ければ宛先ラベルを出さない（独り言・報告）
 * - ``kindLabel``: consult / reply / report / chat … の表示名（辞書は呼び出し側が持つ）
 * - ``at``: 時刻。Date か ISO 文字列
 */
function groupRow({
  from = "",
  to = "",
  text = "",
  kindLabel = "",
  status = "",
  statusLabel = "",
  at = null,
  role = "",
  many = false,
  pending = false,
  patterns = null,
} = {}) {
  const mark = speakerMark(from, patterns);
  const root = el("article", {
    class: `grp-msg${mark.human ? " grp-me" : ""}${pending ? " grp-waiting" : ""}`,
    "data-speaker": from,
    "data-pattern": mark.pattern,
  });
  root.append(speakerChip({ id: from, role, to, many, patterns }));

  const meta = el("div", { class: "grp-meta" });
  if (kindLabel) meta.append(el("span", { class: "grp-kind" }, kindLabel));
  if (statusLabel) {
    meta.append(el("span", { class: `badge ${STATUS_BADGE[status] || "gray"} grp-status ${status}` }, statusLabel));
  }
  const time = clock(at);
  if (time) meta.append(el("time", { class: "grp-time", datetime: isoOf(at) }, time));
  if (meta.childElementCount) root.append(meta);

  if (text) root.append(el("div", { class: "grp-body" }, text));
  if (pending) root.append(pendingRow({ id: to || from, role, many, patterns }));
  return root;
}

function isoOf(at) {
  if (!at) return "";
  const d = at instanceof Date ? at : new Date(at);
  return Number.isNaN(d.getTime()) ? "" : d.toISOString();
}

/** inbox の1行（`sender_id` / `recipient_id` / `body_json` …）を会話の行にする。
 *
 * `body_json` の本文はサーバーの形に依存するので、よくあるキーを優先し、
 * 無ければ畳む（timeline.js と同じ規則。違う見え方にすると同じ台帳が2通りに読める）。
 */
export function fromInbox(row, { kindLabels = {}, statusLabels = {}, roles = {}, patterns = null } = {}) {
  return groupRow({
    from: String(row?.sender_id ?? ""),
    to: String(row?.recipient_id ?? ""),
    text: inboxText(row?.body_json),
    kindLabel: kindLabels[row?.kind] || String(row?.kind ?? ""),
    status: String(row?.status ?? ""),
    statusLabel: statusLabels[row?.status] || String(row?.status ?? ""),
    at: row?.created_at || null,
    role: roles[row?.sender_id] || "",
    patterns,
    // 返答がまだ来ていない相談は「待ち」として見せる（沈黙と区別する）。
    pending: row?.kind === "consult" && row?.status === "pending",
  });
}

/** `body_json` から本文を取り出す。JSON が壊れていても文字列として出す。 */
function inboxText(raw) {
  if (!raw) return "";
  if (typeof raw !== "string") return String(raw.message ?? raw.text ?? JSON.stringify(raw));
  let data;
  try {
    data = JSON.parse(raw);
  } catch {
    return raw;
  }
  if (typeof data !== "object" || data === null) return String(data);
  return String(data.message ?? data.question ?? data.text ?? data.summary ?? JSON.stringify(data));
}

/** 時刻。1日の中の会話なので時:分だけでよい（日付はスレッドの頭に1回出す）。 */
export function clock(at) {
  if (!at) return "";
  const d = at instanceof Date ? at : new Date(at);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString("ja-JP", { hour: "2-digit", minute: "2-digit" });
}

/** 話者の一覧（凡例）。多人数のとき、色ではなくこの対応表で覚えてもらう。 */export function legend(ids, { roles = {}, many = null, patterns = null } = {}) {
  const list = [...new Set(ids.filter(Boolean))];
  const assigned = patterns || assignPatterns(list);
  const box = el("div", { class: "grp-legend" });
  const crowd = many ?? list.length >= 5;
  for (const id of list) {
    box.append(speakerChip({ id, role: roles[id] || "", many: crowd, patterns: assigned }));
  }
  return box;
}
