/* 群像パネル（S7-5 / #211）。inbox の台帳を会話の形で並べる。読むだけで、ack も expire も走らせない。 */
import { el, get, state } from "../../lib/core.js";
import { assignPatterns, collapseFanout, fromInbox, legend } from "../../lib/group.js";

// inbox の種別・状態の表示名（群像パネル）。timeline.js と同じ語彙にする。
const KIND_LABEL = {
  consult: "相談",
  reply: "返答",
  report: "報告",
  task: "依頼",
  steer: "割込み",
  "follow-up": "継続",
  possess: "憑依",
  chat: "雑談",
};
const STATUS_LABEL_INBOX = {
  pending: "未処理",
  acked: "受領",
  expired: "期限切れ",
  failed: "失敗",
};

// ---- 群像（S7-5 / #211）。3体以上が同じ流れに出るときの見せ方。
// チャットのログは「1ペルソナとの会話」なので、そこに他の人格は出ない。
// 「誰が誰に話したか」は inbox の台帳にしか無いので、それを会話の形で並べる。
// 読むだけで、ack も expire も走らせない（timeline.js と同じ規則）。
function groupPanel() {
  const box = el("div", { class: "grp-list" });
  const note = el("p", { class: "muted" }, "読み込み中…");

  const load = async () => {
    const res = await get("/api/inbox/timeline");
    if (!res.ok) {
      note.textContent = `取得に失敗した: ${res.error}`;
      return;
    }
    const threads = (res.data.threads || []).filter((t) => Array.isArray(t) && t.length);
    if (!threads.length) {
      box.replaceChildren();
      note.textContent = "まだ誰も相談していない。";
      return;
    }
    // 発話者の集合は「この画面に出る全員」。ここで線種を割り当てるので、
    // 同じ画面の中では必ず別の形になる（ハッシュ単体だと衝突する）。
    const people = threads.flatMap((rows) =>
      rows.flatMap((r) => [String(r.sender_id ?? ""), String(r.recipient_id ?? "")]),
    );
    const patterns = assignPatterns(people.filter(Boolean));
    const roles = Object.fromEntries(
      (state.personas || []).map((p) => [typeof p === "string" ? p : p.id, p.role || ""]),
    );

    const cards = threads.map((rows) => {
      const card = el("section", { class: "grp-thread glass" });
      // 凡例は「そのスレッドに出る人」だけ。全員分を各スレッドに繰り返すと、
      // どの名前を追うべきかが見えなくなる（実測で 5 本 × 10 人になっていた）。
      // 線種の割り当てだけは画面全体の集合で決めるので、別スレッドでも同じ形になる。
      const threadPeople = rows.flatMap((r) => [
        String(r.sender_id ?? ""),
        String(r.recipient_id ?? ""),
      ]);
      card.append(
        legend(threadPeople, {
          roles,
          many: new Set(threadPeople).size >= 5,
          patterns,
        }),
      );
      // 宛先ごとに1行ある台帳を、画面では「1回の発言」に畳んで読ませる。
      for (const row of collapseFanout(rows)) {
        card.append(
          fromInbox(row, { kindLabels: KIND_LABEL, statusLabels: STATUS_LABEL_INBOX, roles, patterns }),
        );
      }
      return card;
    });
    box.replaceChildren(...cards);
    note.textContent = `${threads.length} 本の相関（読むだけ）`;
  };

  load();
  return el("div", {}, note, box);
}

export { groupPanel };
