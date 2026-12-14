/* 群像（カード #211 / S7-5）の固定。
 *
 * ここで守るのは「色と左右に頼らずに誰が誰か読める」こと。だからテストも
 * 見た目ではなく**手掛かりの数と一貫性**を固定する。
 */
import { PATTERNS, addresseeText, assignPatterns, chipWidth, clock, collapseFanout, fromInbox, isHumanId, legend, monogramOf, pendingRow, speakerChip, speakerMark } from "./group.js";

const CAST = ["herta", "ruan-mei", "doll-003", "doll-011", "あなた"];

describe("assignPatterns", () => {
  it("画面に出る全員に別の線種を割り当てる（5人まで）", () => {
    const p = assignPatterns(CAST);
    expect(new Set(CAST.map((id) => p.get(id))).size).toBe(CAST.length);
  });

  it("同じ集合なら何度呼んでも同じ割り当て（画面ごとに変わらない）", () => {
    const a = [...assignPatterns(CAST)];
    const b = [...assignPatterns([...CAST].reverse())];
    expect(new Map(a)).toEqual(new Map(b));
  });

  it("ハッシュ単体では衝突する実面子でも、集合割り当てなら分かれる", () => {
    // herta / ruan-mei / doll-042 は hash % 6 が同じ dashed に落ちる（実測）。
    const collide = ["herta", "ruan-mei", "doll-042"];
    const naive = collide.map((id) => speakerMark(id).pattern);
    expect(new Set(naive).size).toBeLessThan(collide.length);
    const p = assignPatterns(collide);
    expect(new Set(collide.map((id) => p.get(id))).size).toBe(collide.length);
  });

  it("型の数（6）を超えたら巡回する。落ちない・例外を投げない", () => {
    const many = Array.from({ length: 11 }, (_, i) => `doll-${100 + i}`);
    const p = assignPatterns(many);
    expect(p.size).toBe(11);
    for (const v of p.values()) expect(PATTERNS).toContain(v);
  });
});

describe("monogramOf", () => {
  it("人形は番号。全員 d になると区別できない", () => {
    expect(monogramOf("doll-042")).toBe("042");
    expect(monogramOf("doll-003")).toBe("003");
  });

  it("英字名は頭文字、人間は あ、空は ?", () => {
    expect(monogramOf("herta")).toBe("H");
    expect(monogramOf("あなた")).toBe("あ");
    expect(monogramOf("")).toBe("?");
    expect(monogramOf(null)).toBe("?");
  });
});

describe("chipWidth", () => {
  it("多人数のときは短く切る。切ったことは呼び出し側に伝える", () => {
    expect(chipWidth("doll-003", { many: false })).toEqual({ text: "doll-003", clipped: false });
    const tight = chipWidth("ルアン・メェイ長すぎる名前", { many: true });
    expect(tight.clipped).toBe(true);
    expect([...tight.text].length).toBeLessThanOrEqual(8);
  });
});

describe("addresseeText", () => {
  it("宛先は必ず → 名前。自分宛と空は出さない（情報ではない）", () => {
    expect(addresseeText("doll-003", "herta")).toBe("→ doll-003");
    // 既知の名前は displayName を通る（herta → ヘルタ）。id をそのまま出さない。
    expect(addresseeText("herta", "doll-003")).toBe("→ ヘルタ");
    expect(addresseeText("herta", "herta")).toBe("");
    expect(addresseeText("", "herta")).toBe("");
  });

  it("人間の宛先は『あなた』に寄せる", () => {
    expect(addresseeText("あなた", "herta")).toBe("→ あなた");
    expect(addresseeText("human", "herta")).toBe("→ あなた");
  });
});

describe("speakerChip", () => {
  it("名前・モノグラム・線種・スクリーンリーダー用の名前を持つ（3重の手掛かり）", () => {
    const chip = speakerChip({ id: "doll-003", to: "herta", patterns: assignPatterns(CAST) });
    expect(chip.querySelector(".grp-name").textContent).toBe("doll-003");
    expect(chip.querySelector(".grp-mono").textContent).toBe("003");
    expect(chip.querySelector(".grp-rail").dataset.pattern).toBeTruthy();
    expect(chip.querySelector(".sr-only").textContent).toContain("doll-003");
    expect(chip.querySelector(".grp-to").textContent).toBe("→ ヘルタ");
  });

  /* #295: チップの名前は名前だけ（ロールは行の高さを食うので混ぜない）。 */
  it("role を渡されてもチップの名前は名前だけ", () => {
    const chip = speakerChip({ id: "doll-003", role: "実装", patterns: assignPatterns(CAST) });
    expect(chip.querySelector(".grp-name").textContent).toBe("doll-003");
    expect(chip.querySelector(".sr-only").textContent).toBe("doll-003 の発言。");
  });

  it("宛先が無ければ grp-to を作らない", () => {
    const chip = speakerChip({ id: "herta", patterns: assignPatterns(CAST) });
    expect(chip.querySelector(".grp-to")).toBeNull();
  });

  it("人間は顔画像ではなくモノグラムだけ", () => {
    const chip = speakerChip({ id: "あなた", patterns: assignPatterns(CAST) });
    expect(chip.querySelector("img")).toBeNull();
    expect(chip.querySelector(".grp-name").textContent).toBe("あなた");
  });
});

describe("pendingRow", () => {
  it("『名 + が考えている』で待ち手を名前と結びつける", () => {
    const row = pendingRow({ id: "doll-003", patterns: assignPatterns(CAST) });
    expect(row.getAttribute("role")).toBe("status");
    expect(row.querySelector(".grp-pending-text").textContent).toBe("doll-003 が考えている…");
  });
});

describe("clock", () => {
  it("ISO を時:分に。壊れた値は空文字（Invalid Date を出さない）", () => {
    expect(clock("2026-12-02T21:07:00+09:00")).toMatch(/^\d{2}:\d{2}$/);
    expect(clock("not-a-date")).toBe("");
    expect(clock(null)).toBe("");
  });
});

describe("legend", () => {
  it("出ている人だけを重複なく並べる", () => {
    const box = legend(["herta", "doll-003", "herta"]);
    expect(box.querySelectorAll(".grp-chip").length).toBe(2);
  });
});


const ROWS = [
  { sender_id: "herta", recipient_id: "doll-003", kind: "consult", status: "pending",
    body_json: JSON.stringify({ message: "lease を 30 秒で切る実装、どこに入れる？" }),
    created_at: "2026-12-02T21:29:46+09:00" },
  { sender_id: "doll-003", recipient_id: "herta", kind: "reply", status: "pending",
    body_json: JSON.stringify({ message: "sandbox_manager の _kill_group の前段が小さいよ" }),
    created_at: "2026-12-02T21:29:58+09:00" },
  { sender_id: "あなた", recipient_id: "herta", kind: "consult", status: "pending",
    body_json: JSON.stringify({ message: "並列で 3 体が同じ画面に出るの、どう見せる？" }),
    created_at: "2026-12-02T21:30:14+09:00" },
];

describe("群像パネル（実データ形）", () => {
  const people = ROWS.flatMap((r) => [r.sender_id, r.recipient_id]);
  const patterns = assignPatterns(people);

  it("3人が別々の線種になる", () => {
    const uniq = new Set(["herta", "doll-003", "あなた"].map((id) => patterns.get(id)));
    expect(uniq.size).toBe(3);
  });

  it("各行が発話者・宛先・本文を持つ", () => {
    const nodes = ROWS.map((r) => fromInbox(r, { patterns, kindLabels: { consult: "相談", reply: "返答" } }));
    expect(nodes[0].querySelector(".grp-name").textContent).toBe("ヘルタ");
    expect(nodes[0].querySelector(".grp-to").textContent).toBe("→ doll-003");
    expect(nodes[0].querySelector(".grp-body").textContent).toContain("lease");
    expect(nodes[1].querySelector(".grp-to").textContent).toBe("→ ヘルタ");
    expect(nodes[2].querySelector(".grp-name").textContent).toBe("あなた");
    expect(nodes[2].classList.contains("grp-me")).toBe(true);
  });

  it("未返答の相談だけが『考えている』を出す", () => {
    const consult = fromInbox(ROWS[0], { patterns });
    expect(consult.querySelector(".grp-pending")).not.toBeNull();
    const reply = fromInbox(ROWS[1], { patterns });
    expect(reply.querySelector(".grp-pending")).toBeNull();
  });

  it("凡例は3人を並べ、線種をそれぞれ出す", () => {
    const box = legend(people, { patterns });
    const chips = [...box.querySelectorAll(".grp-chip")];
    expect(chips.length).toBe(3);
    expect(chips.map((c) => c.dataset.pattern).join(",")).toBe(
      ["herta", "doll-003", "あなた"].map((id) => patterns.get(id)).join(","),
    );
  });
});

describe("実データの形（inbox）に耐える", () => {
  it("human:＜名前＞ も人間として扱う（生 ID を画面に出さない）", () => {
    expect(isHumanId("human:rausraus")).toBe(true);
    expect(isHumanId("herta")).toBe(false);
    // 生 ID が出ると「誰」が読めない。実測で踏んだ形をそのまま固定する。
    const chip = speakerChip({ id: "human:rausraus", to: "herta" });
    expect(chip.querySelector(".grp-name").textContent).toBe("あなた");
    expect(chip.classList.contains("grp-chip")).toBe(true);
  });

  it("宛先が human:＜名前＞ なら「あなた」と出す", () => {
    expect(addresseeText("human:rausraus", "herta")).toBe("→ あなた");
  });

  it("扇状送信は1行に畳み、宛先を連結する", () => {
    const base = { sender_id: "herta", kind: "consult", body_json: JSON.stringify({ message: "同じ相談" }), status: "acked" };
    const rows = [
      { ...base, recipient_id: "doll-003" },
      { ...base, recipient_id: "doll-042" },
      { sender_id: "doll-003", kind: "reply", recipient_id: "herta", status: "pending",
        body_json: JSON.stringify({ message: "返事" }) },
    ];
    const out = collapseFanout(rows);
    expect(out.length).toBe(2);
    expect(out[0].recipient_id).toBe("doll-003,doll-042");
    expect(addresseeText(out[0].recipient_id, out[0].sender_id)).toBe("→ doll-003・doll-042");
  });

  it("扇状のうち1つでも未処理なら待ちのまま見せる", () => {
    const base = { sender_id: "herta", kind: "consult", body_json: "{}" };
    const out = collapseFanout([
      { ...base, recipient_id: "doll-003", status: "acked" },
      { ...base, recipient_id: "doll-042", status: "pending" },
    ]);
    expect(out.length).toBe(1);
    expect(out[0].status).toBe("pending");
  });
});

describe("待ちの主体", () => {
  it("宛先が複数のときは名前を出さず『返事待ち』にする（考えているのは誰か特定できない）", () => {
    const row = pendingRow({ id: "doll-003,doll-042" });
    expect(row.querySelector(".grp-chip")).toBeNull();
    expect(row.querySelector(".grp-pending-text").textContent).toBe("返事待ち…");
  });

  it("宛先が1人なら名前で出す（誰が考えているか言える）", () => {
    const row = pendingRow({ id: "doll-003" });
    expect(row.querySelector(".grp-pending-text").textContent).toBe("doll-003 が考えている…");
  });
});


/* 状態はモックの語彙（.badge + 修飾 .y .g .r .p .gray）で出す。next.css の
   .grp-status はそのまま残す（線種や余白の上書きは .grp-status 側が持つ）。 */
describe("状態バッジの語彙", () => {
  const badgeOf = (status) =>
    fromInbox({ ...ROWS[0], status }, { statusLabels: { pending: "未処理", failed: "失敗", acked: "受領" } })
      .querySelector(".grp-status");

  it("pending は .badge.y、acked は .badge.g、failed は .badge.r", () => {
    expect(badgeOf("pending").classList.contains("badge")).toBe(true);
    expect(badgeOf("pending").classList.contains("y")).toBe(true);
    expect(badgeOf("acked").classList.contains("g")).toBe(true);
    expect(badgeOf("failed").classList.contains("r")).toBe(true);
  });

  it("知らない状態は .badge.gray（色を発明しない）", () => {
    const b = fromInbox({ ...ROWS[0], status: "read" }, { statusLabels: { read: "既読" } }).querySelector(".grp-status");
    expect(b.classList.contains("badge")).toBe(true);
    expect(b.classList.contains("gray")).toBe(true);
  });

  it("修飾子は .y .g .r .p .gray のどれか1つだけ", () => {
    for (const s of ["pending", "acked", "failed", "expired"]) {
      const mods = [...badgeOf(s).classList].filter((c) => ["y", "g", "r", "p", "gray"].includes(c));
      expect(mods.length).toBe(1);
    }
  });
});
