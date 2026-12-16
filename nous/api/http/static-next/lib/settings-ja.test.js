import {
  SECTION_LABELS,
  SETTING_JA,
  CHAT_JA,
  SOURCE_LABELS,
  settingLabel,
  settingDesc,
  chatLabel,
  chatDesc,
  sectionLabel,
} from "./settings-ja.js";

// 英字だけのラベルは訳し漏れ。日本語（非 ASCII）が1文字も無いものを検出する。
const hasJapanese = (s) => /[^\x00-\x7F]/.test(s);

describe("settings-ja の件数", () => {
  it("ルート設定は 97 項目（サーバー側 92 + stub のみ 5）", () => {
    expect(Object.keys(SETTING_JA).length).toBe(97);
  });

  it("チャット設定は 149 項目", () => {
    expect(Object.keys(CHAT_JA).length).toBe(149);
  });

  it("カテゴリ見出しは 17 件", () => {
    expect(Object.keys(SECTION_LABELS).length).toBe(17);
  });
});

describe("全エントリの訳", () => {
  it.each(Object.entries(SETTING_JA))("ルート設定 %s", (_key, pair) => {
    const [label, desc] = pair;
    expect(label.trim()).not.toBe("");
    expect(desc.trim()).not.toBe("");
    expect(hasJapanese(label)).toBe(true);
    expect(label.length).toBeLessThanOrEqual(20);
  });

  it.each(Object.entries(CHAT_JA))("チャット設定 %s", (_key, pair) => {
    const [label, desc] = pair;
    expect(label.trim()).not.toBe("");
    expect(desc.trim()).not.toBe("");
    expect(hasJapanese(label)).toBe(true);
    expect(label.length).toBeLessThanOrEqual(20);
  });

  it.each(Object.entries(SECTION_LABELS))("カテゴリ %s", (_key, value) => {
    expect(value.trim()).not.toBe("");
    expect(hasJapanese(value)).toBe(true);
  });
});

describe("参照関数", () => {
  it("登録済みキーはラベルと説明を返す", () => {
    expect(settingLabel("wiki", "journal_max_sources")).toBe("ジャーナルの素材数上限");
    expect(settingDesc("wiki", "journal_max_sources")).not.toBe("");
    expect(chatLabel("temperature")).toBe("温度");
    expect(chatDesc("temperature")).not.toBe("");
  });

  it("未登録キーは原キーを返す（画面から消えない）", () => {
    expect(settingLabel("nope", "nope")).toBe("nope");
    expect(settingDesc("nope", "nope")).toBe("");
    expect(chatLabel("nope")).toBe("nope");
    expect(chatDesc("nope")).toBe("");
    expect(sectionLabel("nope")).toBe("nope");
  });
});

describe("SOURCE_LABELS", () => {
  it("保存元を日本語で持つ（スタブの masked を含む）", () => {
    expect(Object.keys(SOURCE_LABELS).sort()).toEqual([
      "default",
      "env",
      "file",
      "masked",
      "override",
    ]);
    for (const value of Object.values(SOURCE_LABELS)) {
      expect(hasJapanese(value)).toBe(true);
    }
  });
});
