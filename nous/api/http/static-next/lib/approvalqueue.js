/* 承認キューの判定をDOMから切り離す。S6-4 / カード#190。
 *
 * サーバーは merge で `approval_id + diff_hash` の一致を要求する（計画書 16.5）。
 * 画面側は「表示した hash をそのまま送る」だけだが、押せない状態を出しておかないと
 * 人間が何度も 409 を踏む。判定規則をここに1本だけ置いて、サーバーの規則と対にする。
 */

export function shortHash(value) {
  const s = String(value ?? "");
  return s.length > 12 ? `${s.slice(0, 12)}…` : s;
}

/** 押せない理由。押せるなら null。サーバーも同じ規則で 409 を返す。 */
export function mergeBlockedReason(row) {
  if (!row) return "承認待ちの項目が無い。";
  if (row.status === "merged") return "既にマージ済み。";
  if (row.status === "rejected") return "拒否済み。";
  if (row.status === "expired") return "期限切れ。";
  if (row.status !== "approved") return "まだ承認されていない。";
  if (!row.diff_hash) return "diff_hash が無い（再収集が要る）。";
  return null;
}

/** 表示した hash と手元の入力が同じか。違えば merge はサーバーで拒否される。 */
export function hashMatches(row, input) {
  return String(row?.diff_hash ?? "") === String(input ?? "").trim();
}

export const STATUS_LABEL = {
  pending: "承認待ち",
  approved: "承認済み",
  rejected: "拒否",
  merged: "マージ済み",
  expired: "期限切れ",
};
