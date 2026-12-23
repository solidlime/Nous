/* チャット1件の組み立ての固定（カード #210）。
 * 「誰の発言か分かる」ことが主目的なので、名前・チップ・状態を先に固定する。
 */
import { describe, expect, it } from "vitest";

import {
  FACES,
  displayName,
  faceFor,
  imagesIn,
  messageNode,
  nameInText,
  node,
  resultText,
  roleSuffix,
  summarizeInput,
  systemNode,
  textSegment,
  thinkingSegment,
  timeLabel,
  toolSegment,
  usageText,
} from "./chatmsg.js";
import { state } from "./core.js";

describe("faceFor", () => {
  const dolls = FACES.filter((f) => f.startsWith("doll-"));

  it("assets に居る絵はそのまま、空は doll-001", () => {
    expect(faceFor("herta")).toBe("herta");
    expect(faceFor("doll-042")).toBe("doll-042");
    expect(faceFor("")).toBe("doll-001");
    expect(faceFor(null)).toBe("doll-001");
  });

  it("oracle はルアン・メェイの絵を借りる（稼働名との別名）", () => {
    expect(faceFor("oracle")).toBe("ruan-mei");
    expect(faceFor("ruan-mei")).toBe("ruan-mei");
  });

  it("未知の id も人形の顔のどれかで、同じ id は常に同じ顔", () => {
    expect(dolls).toContain(faceFor("doll-999"));
    expect(faceFor("doll-999")).toBe(faceFor("doll-999"));
    expect(dolls).toContain(faceFor("workshop-7"));
  });

  it("ペルソナ一覧の先頭5体は互いに異なる顔になる", () => {
    const before = state.personas;
    state.personas = ["herta", "doll-a", "doll-b", "doll-c", "doll-d", "doll-e"];
    try {
      const faces = state.personas.filter((id) => !FACES.includes(id)).map(faceFor);
      expect(faces).toHaveLength(dolls.length);
      expect(new Set(faces).size).toBe(faces.length);
      for (const f of faces) expect(f.startsWith("doll-")).toBe(true);
    } finally {
      state.personas = before;
    }
  });

  it("agent.yaml の保存顔は最優先（oracle の別名や並び順より強い）", () => {
    const before = state.personaFaces;
    state.personaFaces = { oracle: "doll-042", herta: "ruan-mei" };
    try {
      expect(faceFor("oracle")).toBe("doll-042");
      expect(faceFor("herta")).toBe("ruan-mei");
    } finally {
      state.personaFaces = before;
    }
  });

  it("FACES に無い保存値（手書き yaml 等）は無視して従来の規則に落ちる", () => {
    const before = state.personaFaces;
    state.personaFaces = { herta: "no-such-face", oracle: "../../etc/passwd" };
    try {
      expect(faceFor("herta")).toBe("herta");
      expect(faceFor("oracle")).toBe("ruan-mei");
    } finally {
      state.personaFaces = before;
    }
  });

  it("保存顔が空なら自動割り当て（従来どおり）", () => {
    const before = state.personaFaces;
    state.personaFaces = { oracle: "" };
    try {
      expect(faceFor("oracle")).toBe("ruan-mei");
    } finally {
      state.personaFaces = before;
    }
  });

  it("一覧の外の未知 id は id のハッシュで安定割り当て", () => {
    const before = state.personas;
    state.personas = [];
    try {
      expect(dolls).toContain(faceFor("ghost"));
      expect(faceFor("ghost")).toBe(faceFor("ghost"));
    } finally {
      state.personas = before;
    }
  });
});

describe("displayName", () => {
  it("既知は日本語名、役割があれば添える", () => {
    expect(displayName("herta")).toBe("ヘルタ");
    expect(displayName("herta", "オーケストレーター")).toBe("ヘルタ - オーケストレーター");
    expect(displayName("doll-011")).toBe("doll-011");
    expect(displayName("doll-011", "実装")).toBe("doll-011 - 実装");
  });

  it("agent.yaml の保存名があればそれを優先し、無ければ決め打ち表に落ちる", () => {
    state.personaNames = { herta: "マダム・ヘルタ", "doll-011": "#011" };
    try {
      expect(displayName("herta")).toBe("マダム・ヘルタ");
      expect(displayName("herta", "オーケストレーター")).toBe("マダム・ヘルタ - オーケストレーター");
      expect(displayName("doll-011")).toBe("#011");
      // 保存名が空の既存ペルソナは見た目を変えない（決め打ち表へ）
      state.personaNames["doll-011"] = "";
      expect(displayName("doll-011")).toBe("doll-011");
      // 決め打ち表にも保存名にも無いものは id
      expect(displayName("doll-042", "実装")).toBe("doll-042 - 実装");
      // ロールが名前接頭辞込みで来ても重複しない（稼働データの形）
      state.personaNames["doll-011"] = "ヘルタ人形#011";
      expect(displayName("doll-011", "ヘルタ人形#011 - 実装・修正")).toBe("ヘルタ人形#011 - 実装・修正");
      expect(roleSuffix("doll-011", "ヘルタ人形#011 - 実装・修正")).toBe("実装・修正");
    } finally {
      state.personaNames = {};
    }
  });
});

describe("nameInText", () => {
  it("自由文に混ざったペルソナIDを表示名に置き換える", () => {
    expect(nameInText("herta → ruan-mei: 日常の応援。")).toBe("ヘルタ → ルアン・メェイ: 日常の応援。");
    // 名前が無い id はそのまま（壊さない）
    expect(nameInText("doll-011 とは公的な話が中心。")).toBe("doll-011 とは公的な話が中心。");
    expect(nameInText("")).toBe("");
  });

  it("agent.yaml の保存名があればそれに寄せる", () => {
    state.personaNames = { "doll-011": "#011" };
    try {
      expect(nameInText("doll-011 → herta")).toBe("#011 → ヘルタ");
      // 未知の id はそのまま
      expect(nameInText("doll-012 は未知")).toBe("doll-012 は未知");
    } finally {
      state.personaNames = {};
    }
  });
});

describe("node", () => {
  it("assistant はペルソナ名と顔画像を持つ", () => {
    const card = node({ persona: "herta", role_: "オーケストレーター" });
    expect(card.root.querySelector(".chip-name").textContent).toBe("ヘルタ - オーケストレーター");
    const img = card.root.querySelector("img.chip-face");
    expect(img.getAttribute("src")).toBe("/static-next/assets/char-herta.webp");
  });

  it("user は「あなた」と中立アイコン（画像を読みに行かない）", () => {
    const card = node({ role: "user" });
    expect(card.root.classList.contains("user")).toBe(true);
    expect(card.root.querySelector(".chip-name").textContent).toBe("あなた");
    expect(card.root.querySelector("img.chip-face")).toBeNull();
    expect(card.root.querySelector(".chip-me")).not.toBeNull();
  });

  it("状態は data-state とバッジの両方に出る", () => {
    const card = node({ persona: "herta", state: "streaming" });
    expect(card.root.getAttribute("data-state")).toBe("streaming");
    expect(card.root.querySelector(".chip-state").textContent).toBe("応答中");
    card.setState("error");
    expect(card.root.getAttribute("data-state")).toBe("error");
    expect(card.root.querySelector(".chip-state").textContent).toBe("失敗");
  });

  it("usage は .msg-foot の .chip-usage に出し、.who には入れない", () => {
    const card = node({ persona: "herta" });
    expect(card.root.querySelector(".who .chip-usage")).toBeNull();
    expect(card.root.querySelector(".msg-foot .chip-usage")).not.toBeNull();
    card.setUsage(null);
    expect(card.root.querySelector(".chip-usage").textContent).toBe("");
    card.setUsage({ prompt_tokens: 1200, completion_tokens: 34, total_tokens: 1234 });
    expect(card.root.querySelector(".chip-usage").textContent).toBe("↑1.2k ↓34");
  });

  it("承認待ちは data-state も awaiting に動かす（バッジだけでなく）", () => {
    const card = node({ persona: "herta", state: "streaming" });
    card.setAwaiting("承認待ち");
    // 以前はバッジの文字だけ差し替えていて、.state-awaiting の色が当たらなかった。
    expect(card.root.getAttribute("data-state")).toBe("awaiting");
    expect(card.root.classList.contains("state-awaiting")).toBe(true);
    expect(card.root.querySelector(".chip-state").textContent).toBe("承認待ち");
  });

  it("setAwaiting の引数無しは既定のラベル", () => {
    const card = node({ persona: "herta" });
    card.setAwaiting();
    expect(card.root.getAttribute("data-state")).toBe("awaiting");
    expect(card.root.querySelector(".chip-state").textContent).toBe("承認待ち");
  });
});

describe("node の外枠（モック 519–543行の .msg 構造）", () => {
  it("顔 .avatar-img と .body > .who を持ち、本文は .who の後ろに積む", () => {
    const card = node({ persona: "herta", role_: "オーケストレーター" });
    expect(card.root.querySelector("img.avatar-img")).not.toBeNull();
    const body = card.root.querySelector(".body");
    expect(body).not.toBeNull();
    expect(body.firstElementChild.className).toContain("who");
    expect(body.querySelector(".who").textContent).toContain("ヘルタ - オーケストレーター");
    const seg = textSegment("本文");
    card.body.append(seg);
    expect(card.body.lastElementChild).toBe(seg);
  });

  it("利用者の発言は .msg.me（モックの色分け規則）", () => {
    const card = node({ role: "user" });
    expect(card.root.classList.contains("me")).toBe(true);
    expect(card.root.querySelector("span.avatar-img")).not.toBeNull();
  });

  it("状態を変えても .me / .body の器は失わない", () => {
    const card = node({ role: "user", state: "streaming" });
    card.setState("done");
    expect(card.root.classList.contains("me")).toBe(true);
    expect(card.root.querySelector(".body")).toBe(card.body);
  });
});

describe("usageText", () => {
  it("input/output の別名も受ける", () => {
    expect(usageText({ input_tokens: 5, output_tokens: 6 })).toBe("↑5 ↓6");
    expect(usageText({})).toBe("");
    expect(usageText(undefined)).toBe("");
  });

  it("単価があれば金額を添える（#213 A）", () => {
    expect(usageText({ prompt_tokens: 1000, completion_tokens: 0, cost_usd: 0.003 })).toBe(
      "↑1.0k ↓0 $0.0030",
    );
    // 小さい額は桁を残す（0.000 に丸めると「無料」に見える）。
    expect(usageText({ prompt_tokens: 10, completion_tokens: 0, cost_usd: 0.0004 })).toContain("$0.0004");
  });

  it("極小の額は $0.0000 に丸めず下限表記にする", () => {
    expect(usageText({ cost_usd: 0.0000004 })).toBe("<$0.0001");
  });

  it("cost_usd が無ければ金額を出さない——0 と「分からない」を混ぜない", () => {
    expect(usageText({ prompt_tokens: 5, completion_tokens: 6 })).toBe("↑5 ↓6");
    expect(usageText({ prompt_tokens: 5, completion_tokens: 6, cost_usd: 0 })).toBe("↑5 ↓6");
    expect(usageText({ prompt_tokens: 5, cost_usd: null })).toBe("↑5 ↓0");
  });

  it("トークンが無くても金額だけなら出す", () => {
    expect(usageText({ cost_usd: 0.5 })).toBe("$0.500");
  });

  it("添付の形式: ↑入力 ↓出力 Rキャッシュ読み $金額", () => {
    expect(
      usageText({
        prompt_tokens: 3900,
        completion_tokens: 847,
        cache_read_tokens: 121000,
        cost_usd: 0.0014,
      }),
    ).toBe("↑3.9k ↓847 R121k $0.0014");
  });

  it("キャッシュ書き W を出す", () => {
    expect(
      usageText({ prompt_tokens: 100, completion_tokens: 50, cache_write_tokens: 2000 }),
    ).toBe("↑100 ↓50 W2.0k");
  });

  it("数値の丸めは pi と同じ（k/M）", () => {
    expect(usageText({ prompt_tokens: 12345, completion_tokens: 1500000 })).toBe("↑12k ↓1.5M");
    expect(usageText({ prompt_tokens: 15000000, completion_tokens: 999 })).toBe("↑15M ↓999");
  });
});

describe("summarizeInput", () => {
  it("鍵つきで1行に畳む", () => {
    expect(summarizeInput({ path: "/a/b", n: 3 })).toBe("path=/a/b, n=3");
    expect(summarizeInput("plain")).toBe("plain");
    expect(summarizeInput(null)).toBe("");
  });

  it("長い値は切る", () => {
    const s = summarizeInput({ q: "x".repeat(200) });
    expect(s.length).toBeLessThanOrEqual(120);
    expect(s.endsWith("…")).toBe(true);
  });
});

describe("resultText / imagesIn", () => {
  it("output/text/content の順に拾い、object は JSON にする", () => {
    expect(resultText({ output: "ok" })).toBe("ok");
    expect(resultText({ text: "t" })).toBe("t");
    expect(resultText("raw")).toBe("raw");
    expect(resultText({ a: 1 })).toContain('"a":1');
  });

  it("画像だけの結果は本文を空にする（base64 を矕らさない）", () => {
    expect(resultText({ images: [{ base64: "AAA" }] })).toBe("");
    expect(resultText({ images: [{ base64: "AAA" }], output: "saved" })).toBe("saved");
  });

  it("画像は data URL に正規化する（素体・data URL の両方）", () => {
    expect(imagesIn({ images: [{ base64: "AAA" }] })).toEqual(["data:image/png;base64,AAA"]);
    expect(imagesIn({ images: ["data:image/webp;base64=BB"] })).toEqual([
      "data:image/webp;base64=BB",
    ]);
    expect(imagesIn({ images: [] })).toEqual([]);
    expect(imagesIn("x")).toEqual([]);
  });
});

describe("textSegment / thinkingSegment", () => {
  it("text は Markdown を通す", () => {
    const seg = textSegment("**強い** と `code`");
    expect(seg.querySelector("strong").textContent).toBe("強い");
    expect(seg.querySelector("code").textContent).toBe("code");
  });

  it("thinking は既定で畳まれている（open 属性を付けない）", () => {
    const seg = thinkingSegment("考えた");
    expect(seg.root.tagName).toBe("DETAILS");
    expect(seg.root.hasAttribute("open")).toBe(false);
    expect(seg.root.querySelector("summary").textContent).toBe("思考");
  });
});

describe("toolSegment", () => {
  it("実行中は … で、成否は線画と所要時間が後から入る", () => {
    const card = toolSegment({ name: "bash", input: { cmd: "ls" } });
    expect(card.root.querySelector(".tool-name").textContent).toBe("bash");
    expect(card.root.querySelector(".tool-args").textContent).toBe("cmd=ls");
    expect(card.root.querySelector(".tool-state").textContent).toBe("…");
    card.settle(true, { output: "a\nb" });
    expect(card.root.classList.contains("ok")).toBe(true);
    // 成否はフォントに依存しない線画（#302）。
    expect(card.root.querySelector(".tool-state svg").dataset.icon).toBe("check");
    expect(card.root.querySelector(".tool-state").textContent).toBe("");
    expect(card.root.querySelector(".tool-took").textContent).toMatch(/\d+(ms|s)/);
    expect(card.root.querySelector(".tool-out").textContent).toBe("a\nb");
  });

  it("失敗は × の線画と err クラス、中断も同じ", () => {
    const card = toolSegment({ name: "bash" });
    card.settle(false, { error: "boom" });
    expect(card.root.querySelector(".tool-state svg").dataset.icon).toBe("x");
    expect(card.root.classList.contains("err")).toBe(true);
    const abandoned = toolSegment({ name: "bash" });
    abandoned.abandon();
    expect(abandoned.root.querySelector(".tool-took").textContent).toBe("中断");
  });

  it("結果が画像ならインラインで並べ、本文には出さない", () => {
    const card = toolSegment({ name: "image_generate" });
    card.settle(true, { images: [{ base64: "AAA" }] });
    const imgs = card.root.querySelectorAll("img.tool-img");
    expect(imgs).toHaveLength(1);
    expect(imgs[0].getAttribute("src")).toBe("data:image/png;base64,AAA");
  });
});

describe("messageNode", () => {
  it("segments があれば順序どおりに組み立てる（thinking → tool_call → text）", () => {
    const n = messageNode(
      {
        role: "assistant",
        content: "本文",
        segments: [
          { type: "thinking", content: "考え" },
          { type: "tool_call", name: "bash", input: { cmd: "ls" }, id: "t1" },
          { type: "text", content: "**本文**" },
        ],
      },
      { persona: "herta" },
    );
    expect(n.querySelector(".seg-think")).not.toBeNull();
    expect(n.querySelector(".seg-tool .tool-name").textContent).toBe("bash");
    expect(n.querySelector(".seg-text strong").textContent).toBe("本文");
  });

  it("道具だけの segments でも content の本文を落とさない（Pi 履歴）", () => {
    const n = messageNode(
      {
        role: "assistant",
        content: "最終回答",
        segments: [
          { type: "tool_call", name: "bash", input: { cmd: "ls" }, id: "t1" },
          { type: "tool_result", name: "bash", result: { output: "ok" }, id: "t1" },
        ],
      },
      { persona: "herta" },
    );
    expect(n.querySelector(".seg-text").textContent).toBe("最終回答");
    expect(n.querySelector(".seg-tool .tool-name").textContent).toBe("bash");
  });

  it("segments が無い履歴は content を本文にする", () => {
    const n = messageNode({ role: "assistant", content: "素の本文" }, { persona: "herta" });
    expect(n.querySelector(".seg-text").textContent).toBe("素の本文");
    expect(n.querySelector(".chip-name").textContent).toBe("ヘルタ");
  });

  it("単独の tool_result セグメントも内容を捨てない", () => {
    const n = messageNode(
      {
        role: "assistant",
        segments: [{ type: "tool_result", name: "bash", result: { output: "hi" }, id: "t1" }],
      },
      { persona: "herta" },
    );
    expect(n.querySelector(".tool-out").textContent).toBe("hi");
  });

  it("usage はチップに出すが、履歴に無ければ空", () => {
    const withUsage = messageNode({
      role: "assistant",
      content: "x",
      usage: { prompt_tokens: 10, completion_tokens: 2 },
    });
    expect(withUsage.querySelector(".msg-foot .chip-usage").textContent).toBe("↑10 ↓2");
    const none = messageNode({ role: "assistant", content: "x" });
    expect(none.querySelector(".chip-usage").textContent).toBe("");
  });
});

describe("timeLabel", () => {
  const at = (base, h, m) => {
    const d = new Date(base);
    d.setHours(h, m, 0, 0);
    return d.toISOString();
  };
  const pad = (n) => String(n).padStart(2, "0");

  it("当日は HH:MM", () => {
    expect(timeLabel(at(new Date(), 9, 7))).toBe("09:07");
  });

  it("別日は MM/DD HH:MM", () => {
    const y = new Date(Date.now() - 24 * 3600 * 1000);
    expect(timeLabel(at(y, 9, 7))).toBe(`${pad(y.getMonth() + 1)}/${pad(y.getDate())} 09:07`);
  });

  it("ts が壊れていればサーバーの time（HH:MM）に落とす", () => {
    expect(timeLabel("なにか", "12:34")).toBe("12:34");
    expect(timeLabel(null, "12:34")).toBe("12:34");
  });

  it("どちらも読めなければ空（時刻要素を出さない）", () => {
    expect(timeLabel("", "")).toBe("");
    expect(timeLabel("なにか", "")).toBe("");
    expect(timeLabel(undefined, "なにか")).toBe("");
    expect(timeLabel("なにか", "9:7")).toBe("");
  });
});

describe("systemNode", () => {
  it("テキストをそのまま出し、kind をクラスに足す", () => {
    const n = systemNode("切替", "me");
    expect(n.className).toBe("msg sys sysmsg me");
    expect(n.classList.contains("msg")).toBe(true); // 旧セレクタ .msg.sys
    expect(n.classList.contains("sysmsg")).toBe(true);
    expect(n.textContent).toBe("切替");
  });
});

/* #305: 利用者側のアバターが「あ」一文字で弱い。人型の線画に置き換える。 */
describe("利用者アバター（#305）", () => {
  it("「あ」の一文字ではなく人型の線画を置く", () => {
    const card = node({ role: "user" });
    const face = card.root.querySelector(".chip-me");
    expect(face.textContent.trim()).toBe("");
    const svg = face.querySelector("svg");
    expect(svg).not.toBeNull();
    expect(svg.dataset.icon).toBe("user");
  });

  it("ペルソナ側の顔は画像のまま（触らない）", () => {
    const card = node({ persona: "herta" });
    expect(card.root.querySelector("img.chip-face")).not.toBeNull();
    expect(card.root.querySelector(".chip-me")).toBeNull();
  });
});
