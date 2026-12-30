import { state } from "../lib/core.js";
import { describe, expect, it } from "vitest";

import { settingLabel } from "../lib/settings-ja.js";

import { coerce, loadConfig } from "./config.js";

// #295: エージェント一覧の行は名前が主、ロールとモデルは従。
const json = (body) => ({ ok: true, status: 200, text: async () => JSON.stringify(body) });
const ticks = async () => {
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
};

// `coerce` はフォームの生値をサーバーが期待する型へ寄せる唯一の場所。
// ここが間違うと「保存したのに値が変わらない」が起きる（boolean を文字列で送る等）。
const ctl = (type, extra = {}) => ({ type, dataset: {}, ...extra });

describe("エージェント一覧の表示（#295）", () => {
  it("名前を主に、ロールとモデルを従に出す（生IDを繰り返さない）", async () => {
    state.personas = [];
    state.persona = null;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u.includes("/api/personas") && !u.includes("/config"))
          return json({
            personas: ["doll-011"],
            names: { "doll-011": "ヘルタ人形#011" },
            roles: { "doll-011": "ヘルタ人形#011 - 実装・修正" },
            models: { "doll-011": "fixer" },
          });
        return json({ settings: {} });
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === "エージェント").click();
    await ticks();

    const row = root.querySelector(".setbody .role-row");
    expect(row.querySelector("b").textContent).toBe("ヘルタ人形#011");
    expect(row.querySelector(".muted").textContent).toBe("実装・修正 / fixer");
  });
});

describe("coerce", () => {
  it("text はそのまま", () => {
    expect(coerce(ctl("text"), "hello")).toBe("hello");
  });

  it("number は数値にする", () => {
    expect(coerce(ctl("number"), "0.25")).toBe(0.25);
  });

  it("number で数値にならない値は原文のまま返す（勝手に 0 にしない）", () => {
    expect(coerce(ctl("number"), "abc")).toBe("abc");
  });

  it("checkbox は checked を見る（value ではない）", () => {
    expect(coerce({ type: "checkbox", checked: true, dataset: {}, value: "false" })).toBe(true);
    expect(coerce({ type: "checkbox", checked: false, dataset: {}, value: "true" })).toBe(false);
  });

  it("data-json 付きは JSON として読む", () => {
    expect(coerce(ctl("textarea", { dataset: { json: "1" } }), '["a","b"]')).toEqual(["a", "b"]);
    expect(coerce(ctl("textarea", { dataset: { json: "1" } }), '{"k":1}')).toEqual({ k: 1 });
  });

  // 実サーバーはリスト設定に文字列が来るとカンマ区切りとして受理する。
  // 原文を送ると壊れた値が通るので、ここで止める。
  it("壊れた JSON は throw する（原文を送らない）", () => {
    expect(() => coerce(ctl("textarea", { dataset: { json: "1" } }), "[oops")).toThrow();
  });

  it("number の 0 を落とさない", () => {
    expect(coerce(ctl("number"), "0")).toBe(0);
    expect(coerce(ctl("number"), 0)).toBe(0);
  });
});

describe("loadConfig の構造", () => {
  function stubFetch() {
    return vi.fn(async (url) => {
      const u = String(url);
      const body = u.includes("/api/skills")
        ? [{ name: "webapp-testing", description: "ブラウザで確かめる" }]
        : u.includes("/api/settings")
          ? { settings: { general: { api_key: { value: "***", source: "masked" }, lang: { value: "ja" } } } }
          : {};
      return { ok: true, status: 200, text: async () => JSON.stringify(body) };
    });
  }

  it("縦タブは .setnav、行は .frow(label + .ctl)", async () => {
    state.personas = [];
    vi.stubGlobal("fetch", stubFetch());
    const root = document.createElement("div");
    await loadConfig(root);

    expect(root.querySelectorAll(".setnav button").length).toBeGreaterThan(4);
    const row = root.querySelector(".frow");
    expect(row).not.toBeNull();
    expect(row.querySelector("label")).not.toBeNull();
    expect(row.querySelector(".ctl")).not.toBeNull();
  });

  it("スキルは .skillrow の行で出す（カードの格子にしない）", async () => {
    state.personas = [];
    vi.stubGlobal("fetch", stubFetch());
    const root = document.createElement("div");
    await loadConfig(root);
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === "スキル").click();
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
    expect(root.querySelector(".setbody .skillrow")).not.toBeNull();
  });

  it("素の button / 裸の input を残さない（.btn か .ctl の中に入れる）", async () => {
    state.personas = [];
    vi.stubGlobal("fetch", stubFetch());
    const root = document.createElement("div");
    await loadConfig(root);

    for (const b of root.querySelectorAll("button")) {
      expect(b.classList.contains("btn") || b.closest(".setnav")).toBeTruthy();
    }
  });

  // role="tab" なのに aria-selected が無いと、読み上げが「選択済み」を出せない。
  it("サブタブは aria-selected を active と同期する", async () => {
    state.personas = [];
    vi.stubGlobal("fetch", stubFetch());
    const root = document.createElement("div");
    await loadConfig(root);

    const btns = [...root.querySelectorAll('.setnav button[role="tab"]')];
    const selected = () => btns.filter((b) => b.getAttribute("aria-selected") === "true");
    expect(selected()).toHaveLength(1);
    expect(selected()[0]).toBe(btns[0]);

    btns[1].click();
    await new Promise((r) => setTimeout(r, 0));
    expect(btns[1].getAttribute("aria-selected")).toBe("true");
    expect(btns[0].getAttribute("aria-selected")).toBe("false");
  });
});

// #234: ナビ再編・日本語ラベル・チャットのペルソナ切替・オブジェクト値の表示。
describe("設定タブの表示", () => {
  // 呼ばれた URL を記録する stub。実サーバーは使わない。
  function stubApi() {
    const calls = [];
    const stub = vi.fn(async (url, opts) => {
      const u = String(url);
      calls.push(`${opts?.method || "GET"} ${u}`);
      const body = u.includes("/api/personas") && !u.includes("/config")
        ? { personas: ["alpha", "beta"] }
        : u.includes("/api/personas/alpha/config")
          ? { temperature: 0.7, custom_headers: [], is_configured: true }
          : u.includes("/api/personas/beta/config")
            ? { provider: "anthropic" }
            : u.includes("/api/skills")
              ? []
              : u.includes("/api/settings")
                ? { settings: { general: { api_key: { value: "***", source: "masked" } }, wiki: { journal_max_sources: { value: 30, source: "file" } } } }
                : {};
      return { ok: true, status: 200, text: async () => JSON.stringify(body) };
    });
    return { stub, calls };
  }

  const ticks = async () => {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
  };

  async function open(tabName) {
    state.personas = [];
    state.persona = null;
    const { stub, calls } = stubApi();
    vi.stubGlobal("fetch", stub);
    const root = document.createElement("div");
    await loadConfig(root);
    if (tabName) {
      [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === tabName).click();
      await ticks();
    }
    return { root, calls };
  }

  it("ナビに Wiki があり、外観は無い", async () => {
    const { root } = await open();
    const labels = [...root.querySelectorAll(".setnav button")].map((b) => b.textContent);
    expect(labels).toContain("Wiki");
    expect(labels).not.toContain("外観");
  });

  it("設定行のラベルは settings-ja の表示名、生キーは小さく添える", async () => {
    const { root } = await open("Wiki");
    const row = root.querySelector(".setbody .frow");
    const label = row.querySelector("label");
    expect(label.firstChild.textContent).toBe(settingLabel("wiki", "journal_max_sources"));
    expect(label.querySelector(".muted").textContent).toBe("wiki.journal_max_sources");
    expect(row.querySelector(".ctl").textContent).toContain("設定ファイル");
  });

  it("チャットはペルソナを選べて、切り替えると設定を取り直す", async () => {
    const { root, calls } = await open("チャット");
    expect(calls.some((u) => u.includes("/api/personas/alpha/config"))).toBe(true);
    const sel = root.querySelector(".setbody select");
    expect(sel).not.toBeNull();
    sel.value = "beta";
    sel.dispatchEvent(new Event("change"));
    await ticks();
    expect(calls.some((u) => u.includes("/api/personas/beta/config"))).toBe(true);
  });

  it("保存先も選んだペルソナ（現在のペルソナに書き込まない）", async () => {
    const { root, calls } = await open("チャット");
    const sel = root.querySelector(".setbody select");
    sel.value = "beta";
    sel.dispatchEvent(new Event("change"));
    await ticks();
    const row = [...root.querySelectorAll(".setbody .frow")].find(
      (r) => r.querySelector('[data-key="chat.provider"]') !== null,
    );
    expect(row).not.toBeNull();
    row.querySelector("button").click();
    await ticks();
    expect(calls.some((c) => c.startsWith("POST") && c.includes("/api/personas/beta/config"))).toBe(true);
    expect(calls.some((c) => c.startsWith("POST") && c.includes("/api/personas/alpha/config"))).toBe(false);
  });

  it("オブジェクト値も消さず JSON textarea で出し、派生値は出さない", async () => {
    const { root } = await open("チャット");
    const ta = root.querySelector('.setbody textarea[data-json="1"]');
    expect(ta).not.toBeNull();
    expect(ta.getAttribute("data-key")).toBe("chat.custom_headers");
    expect(JSON.parse(ta.value)).toEqual([]);
    expect(root.querySelector('[data-key="chat.is_configured"]')).toBeNull();
  });

  it("チャットは接頭辞でグルーピングする（149 項目を平らに並べない）", async () => {
    const { root } = await open("チャット");
    const heads = [...root.querySelectorAll(".setbody h3")].map((h) => h.textContent);
        expect(heads).toContain("基本");
  });

  it("秘匿の表示は1行1回だけ（src とバッジで重複させない）", async () => {
    const { root } = await open();
    const row = [...root.querySelectorAll(".frow")].find(
      (r) => r.querySelector('[data-key="general.api_key"]') !== null,
    );
    const ctl = row.querySelector(".ctl");
    // #303: source: "masked" の行は .src も「秘匿」を出すので、バッジと合わせて2個並んでいた。
    expect((ctl.textContent.match(/秘匿/g) || [])).toHaveLength(1);
    // 説明文は入力欄の行から切り離す（同じ flex 行に置くと input が押し潰される）。
    expect(ctl.querySelector(":scope > .desc")).not.toBeNull();
  });

  it("秘匿項目は触らずに保存しても送らない（マスクを本物の鍵として書き込まない）", async () => {
    const { root, calls } = await open();
    const row = [...root.querySelectorAll(".frow")].find(
      (r) => r.querySelector('[data-key="general.api_key"]') !== null,
    );
    expect(row).not.toBeNull();
    expect(row.querySelector(".badge").textContent).toBe("秘匿");
    row.querySelector("button").click();
    await ticks();
    expect(calls.some((c) => c.startsWith("PUT") && c.includes("/api/settings"))).toBe(false);
    expect(row.querySelector(".ctl").textContent).toContain("変更なし");
  });
});

// #235 レビュー指摘（A-1 応答順の逆転 / A-2 マスクの持ち込み / A-3 壊れた JSON /
// A-4 秘匿判定 / A-5 共有 state と pane の取り違え）。
describe("設定の保存を壊さない（#235）", () => {
  const json = (body) => ({ ok: true, status: 200, text: async () => JSON.stringify(body) });
  const ticks = async () => {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
  };
  const rows = (root) => [...root.querySelectorAll(".setbody .frow")];
  const rowOf = (root, key) => rows(root).find((r) => r.querySelector(`[data-key="${key}"]`) !== null);
  const openTab = async (root, name) => {
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === name).click();
    await ticks();
    await ticks();
  };

  it("遅れて届いた alpha の応答が beta の画面と保存先を汚さない", async () => {
    state.personas = [];
    state.persona = null;
    const calls = [];
    let releaseAlpha;
    const alphaGate = new Promise((r) => (releaseAlpha = r));
    const stub = vi.fn(async (url, opts) => {
      const u = String(url);
      const method = opts?.method || "GET";
      calls.push({ method, url: u, body: opts?.body ? JSON.parse(opts.body) : null });
      if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha", "beta"] });
      if (u.includes("/api/personas/alpha/config")) return alphaGate;
      if (u.includes("/api/personas/beta/config")) return json({ provider: "anthropic" });
      if (u.includes("/api/settings")) return json({ settings: {} });
      return json({});
    });
    vi.stubGlobal("fetch", stub);
    const root = document.createElement("div");
    await loadConfig(root);
    await openTab(root, "チャット");
    expect(calls.some((c) => c.url.includes("/api/personas/alpha/config"))).toBe(true);

    const sel = root.querySelector(".setbody select");
    sel.value = "beta";
    sel.dispatchEvent(new Event("change"));
    await ticks();
    expect(rowOf(root, "chat.provider")).not.toBeNull();

    // beta を描いた後に alpha が届く。ここで描き直したら事故。
    releaseAlpha(json({ temperature: 9.9 }));
    await ticks();
    await ticks();
    expect(rowOf(root, "chat.provider")).not.toBeNull();
    expect(rowOf(root, "chat.temperature")).toBeUndefined();

    rowOf(root, "chat.provider").querySelector("button").click();
    await ticks();
    const posts = calls.filter((c) => c.method !== "GET");
    expect(posts.length).toBe(1);
    expect(posts[0].url).toContain("/api/personas/beta/config");
    expect(posts[0].body).toEqual({ provider: "anthropic" });
  });

  it("壊れた JSON は送らず、行にエラーを出す", async () => {
    state.personas = [];
    state.persona = null;
    const calls = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        calls.push(`${opts?.method || "GET"} ${u}`);
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha"] });
        if (u.includes("/api/personas/alpha/config")) return json({ custom_headers: [] });
        if (u.includes("/api/settings")) return json({ settings: {} });
        return json({});
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);
    await openTab(root, "チャット");
    const row = rowOf(root, "chat.custom_headers");
    const ta = row.querySelector('textarea[data-json="1"]');
    ta.value = "[oops";
    row.querySelector("button").click();
    await ticks();
    expect(calls.filter((c) => c.startsWith("POST") || c.startsWith("PUT")).length).toBe(0);
    expect(row.querySelector(".err").textContent).toContain("JSON として読めない");
  });

  it("触っていないオブジェクトは送らない", async () => {
    state.personas = [];
    state.persona = null;
    const calls = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        calls.push(`${opts?.method || "GET"} ${u}`);
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha"] });
        if (u.includes("/api/personas/alpha/config")) return json({ custom_headers: [{ name: "hub" }] });
        if (u.includes("/api/settings")) return json({ settings: {} });
        return json({});
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);
    await openTab(root, "チャット");
    const row = rowOf(root, "chat.custom_headers");
    row.querySelector("button").click();
    await ticks();
    expect(calls.filter((c) => c.startsWith("POST") || c.startsWith("PUT")).length).toBe(0);
    expect(row.querySelector(".ctl").textContent).toContain("変更なし");
  });

  it("マスク済みの値を含む JSON は送らない", async () => {
    state.personas = ["alpha"];
    state.persona = "alpha";
    const calls = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        calls.push(`${opts?.method || "GET"} ${u}`);
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha"] });
        if (u.includes("/api/personas/alpha/config"))
          return json({ custom_headers: [{ name: "hub", headers: { Authorization: "Bearer ****" } }] });
        if (u.includes("/api/settings")) return json({ settings: {} });
        return json({});
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);
    await openTab(root, "チャット");
    const row = rowOf(root, "chat.custom_headers");
    row.querySelector("button").click();
    await ticks();
    expect(calls.filter((c) => c.startsWith("POST") || c.startsWith("PUT")).length).toBe(0);
    expect(row.querySelector(".ctl").textContent).toContain("マスク済みの値を含む項目はこの画面から保存できない");
  });

  it("masked: true の秘匿スカラーは星の数を変えても送らない", async () => {
    state.personas = [];
    state.persona = null;
    const calls = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        calls.push(`${opts?.method || "GET"} ${u}`);
        if (u.includes("/api/settings"))
          return json({
            settings: {
              general: {
                api_key: { value: "***", masked: true, source: "file" },
                empty_secret: { value: "", masked: true, source: "file" },
              },
            },
          });
        return json({});
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);
    const row = rowOf(root, "general.api_key");
    expect(row.querySelector(".badge").textContent).toBe("秘匿");
    // 空文字でも masked: true なら秘匿として扱う。
    expect(rowOf(root, "general.empty_secret").querySelector(".badge").textContent).toBe("秘匿");

    row.querySelector('[data-key="general.api_key"]').value = "****";
    row.querySelector("button").click();
    await ticks();
    expect(calls.filter((c) => c.startsWith("PUT") || c.startsWith("POST")).length).toBe(0);
    expect(row.querySelector(".ctl").textContent).toContain("変更なし");
  });
});

// #237 再審査の指摘: 実 API のマスク形式（"***" と "<頭4文字>****"）、表示用マスクを
// 入力値に混ぜないこと、JSON 欄の型、保存後の比較基準。
describe("マスク形式と保存の型（#237）", () => {
  const json = (body) => ({ ok: true, status: 200, text: async () => JSON.stringify(body) });
  const ticks = async () => {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
  };
  const rows = (root) => [...root.querySelectorAll(".setbody .frow")];
  const rowOf = (root, key) => rows(root).find((r) => r.querySelector(`[data-key="${key}"]`) !== null);
  const writes = (calls) => calls.filter((c) => c.method !== "GET");

  function boot({ settings = {}, chat = {}, personas = ["alpha"] } = {}) {
    state.personas = personas;
    state.persona = personas[0] || null;
    const calls = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        calls.push({ method: opts?.method || "GET", url: u, body: opts?.body ? JSON.parse(opts.body) : null });
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas });
        if (u.includes("/config")) return json(chat);
        if (u.includes("/api/settings")) return json({ settings });
        return json({});
      }),
    );
    return { root: document.createElement("div"), calls };
  }

  const openTab = async (root, name) => {
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === name).click();
    await ticks();
    await ticks();
  };

  // 実サーバーは 頭4文字 + "****" でマスクする（chat_config.py の _mask_secret_str）。
  it("ルート設定の <頭4文字>**** を見落とさず、別の属性を編集しても送らない", async () => {
    const { root, calls } = boot({
      settings: {
        general: {
          custom_headers: {
            value: { hub: { url: "http://x", headers: { Authorization: "Bear****" } } },
            source: "file",
          },
        },
      },
    });
    await loadConfig(root);
    await openTab(root, "一般");
    const row = rowOf(root, "general.custom_headers");
    expect(row).not.toBeNull();
    const ta = row.querySelector('textarea[data-json="1"]');
    ta.value = JSON.stringify({ hub: { url: "http://y", headers: { Authorization: "Bear****" } } });
    row.querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(0);
    expect(row.querySelector(".ctl").textContent).toContain("マスク済みの値を含む項目はこの画面から保存できない");
  });

  it("空白入りの Bearer **** も従来どおり送らない", async () => {
    const { root, calls } = boot({
      settings: {
        general: { custom_headers: { value: { hub: { headers: { Authorization: "Bearer ****" } } }, source: "file" } },
      },
    });
    await loadConfig(root);
    await openTab(root, "一般");
    const row = rowOf(root, "general.custom_headers");
    row.querySelector('[data-key="general.custom_headers"]').value = JSON.stringify({
      hub: { url: "http://y", headers: { Authorization: "Bearer ****" } },
    });
    row.querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(0);
  });

  it("cors.allowed_origins の [\"*\"] は正当値なので保存できる", async () => {
    const { root, calls } = boot({ settings: { cors: { allowed_origins: { value: [], source: "file" } } } });
    await loadConfig(root);
    const row = rowOf(root, "cors.allowed_origins");
    row.querySelector('textarea[data-json="1"]').value = '["*"]';
    row.querySelector("button").click();
    await ticks();
    const put = writes(calls);
    expect(put.length).toBe(1);
    expect(put[0].body).toEqual({ category: "cors", key: "allowed_origins", value: ["*"] });
  });

  it("配列欄に引用符付き文字列を入れたら送らず、形が違うと出す", async () => {
    const { root, calls } = boot({ settings: { cors: { allowed_origins: { value: [], source: "file" } } } });
    await loadConfig(root);
    const row = rowOf(root, "cors.allowed_origins");
    // サーバーは list 注釈のフィールドに文字列が来るとカンマ区切りで受理する。送ると ["[]"] が残る。
    row.querySelector('textarea[data-json="1"]').value = '"[]"';
    row.querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(0);
    expect(row.querySelector(".err").textContent).toContain("配列/オブジェクトの形が違う");
  });

  it("秘匿スカラーは password の空欄で出し、空のまま保存したら送らない", async () => {
    const { root, calls } = boot({
      settings: { general: { api_key: { value: "***", masked: true, source: "file" } } },
    });
    await loadConfig(root);
    const row = rowOf(root, "general.api_key");
    const input = row.querySelector('[data-key="general.api_key"]');
    expect(input.getAttribute("type")).toBe("password");
    expect(input.value).toBe("");
    expect(input.getAttribute("placeholder")).toContain("空のままなら据え置き");
    input.value = "sk-real";
    row.querySelector("button").click();
    await ticks();
    const put = writes(calls);
    expect(put.length).toBe(1);
    expect(put[0].body).toEqual({ category: "general", key: "api_key", value: "sk-real" });
  });

  it("チャットの api_key は秘匿行（空欄）で、空なら送らず、実値なら送る", async () => {
    const { root, calls } = boot({ chat: { api_key: "sk-a****", temperature: 0.7 } });
    await loadConfig(root);
    await openTab(root, "チャット");
    const row = rowOf(root, "chat.api_key");
    expect(row.querySelector(".badge").textContent).toBe("秘匿");
    const input = row.querySelector('[data-key="chat.api_key"]');
    expect(input.getAttribute("type")).toBe("password");
    expect(input.value).toBe("");
    row.querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(0);

    input.value = "sk-real";
    row.querySelector("button").click();
    await ticks();
    const post = writes(calls);
    expect(post.length).toBe(1);
    expect(post[0].url).toContain("/api/personas/alpha/config");
    expect(post[0].body).toEqual({ api_key: "sk-real" });
  });

  it("保存後に元へ戻すと、初回取得値ではなく最後に保存した値と比べる", async () => {
    const { root, calls } = boot({ settings: { cors: { allowed_origins: { value: [], source: "file" } } } });
    await loadConfig(root);
    const row = rowOf(root, "cors.allowed_origins");
    const ta = row.querySelector('textarea[data-json="1"]');
    ta.value = '["a"]';
    row.querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);
    // 初回値 [] に戻す。初回値と比べているとここで「変更なし」になり戻せない。
    ta.value = "[]";
    row.querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(2);
    expect(writes(calls)[1].body).toEqual({ category: "cors", key: "allowed_origins", value: [] });
  });
});

// #238 追加審査: マスク葉が「消える/変質する」編集は isMaskValue を素通りする。
// サーバーは **** 終わりしか復元しない（chat_management.py:364）ので鍵が壊れる。
describe("マスク葉の消失を止める（#238）", () => {
  const json = (body) => ({ ok: true, status: 200, text: async () => JSON.stringify(body) });
  const ticks = async () => {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
  };
  const writes = (calls) => calls.filter((c) => c.method !== "GET");

  // 実 API のチャット形状（mcp_servers は配列、headers にマスク済みの鍵が残る）。
  const SERVERS = [{ name: "hub", url: "http://x", headers: { Authorization: "Bear****" } }];

  function boot(chat) {
    state.personas = ["alpha"];
    state.persona = "alpha";
    const calls = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        calls.push({ method: opts?.method || "GET", url: u, body: opts?.body ? JSON.parse(opts.body) : null });
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha"] });
        if (u.includes("/config")) return json(chat);
        if (u.includes("/api/settings")) return json({ settings: {} });
        return json({});
      }),
    );
    return { root: document.createElement("div"), calls };
  }

  const openChat = async (root) => {
    await loadConfig(root);
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === "チャット").click();
    await ticks();
    await ticks();
    return [...root.querySelectorAll(".setbody .frow")].find(
      (r) => r.querySelector('[data-key="chat.custom_headers"]') !== null,
    );
  };

  const save = async (row, val) => {
    row.querySelector('textarea[data-json="1"]').value = JSON.stringify(val);
    row.querySelector("button").click();
    await ticks();
  };

  it("マスク済みのヘッダーを削除して保存させない", async () => {
    const { root, calls } = boot({ custom_headers: SERVERS });
    const row = await openChat(root);
    await save(row, [{ name: "hub", url: "http://x" }]);
    expect(writes(calls).length).toBe(0);
    expect(row.querySelector(".err").textContent).toContain("マスク済みの値は削除・変更できない");
  });

  it("星を1つ削った Bear*** を鍵として保存させない", async () => {
    const { root, calls } = boot({ custom_headers: SERVERS });
    const row = await openChat(root);
    await save(row, [{ name: "hub", url: "http://x", headers: { Authorization: "Bear***" } }]);
    expect(writes(calls).length).toBe(0);
    expect(row.querySelector(".err").textContent).toContain("マスク済みの値は削除・変更できない");
  });

  it("マスクを残したまま name を変えても送らない（既存ガード）", async () => {
    const { root, calls } = boot({ custom_headers: SERVERS });
    const row = await openChat(root);
    await save(row, [{ name: "hub2", url: "http://x", headers: { Authorization: "Bear****" } }]);
    expect(writes(calls).length).toBe(0);
    expect(row.querySelector(".ctl").textContent).toContain("マスク済みの値を含む項目はこの画面から保存できない");
  });

  it("マスクを含まない JSON は普通に保存できる", async () => {
    const { root, calls } = boot({ custom_headers: [{ name: "hub", url: "http://x" }] });
    const row = await openChat(root);
    await save(row, [
      { name: "hub", url: "http://x" },
      { name: "sub", url: "http://y" },
    ]);
    const post = writes(calls);
    expect(post.length).toBe(1);
    expect(post[0].body).toEqual({
      custom_headers: [
        { name: "hub", url: "http://x" },
        { name: "sub", url: "http://y" },
      ],
    });
  });
});

// #238 4巡目: 保存後に GET 時の一覧（all）を採り直さないと、再 paint で鍵の無い古い配列が
// 出て、次の保存で鍵が消える。マスクの無い配列は要素を消せる（失うものが無い）。
describe("保存後の権威値とマスク無し配列の削除（#238 4巡目）", () => {
  const json = (body) => ({ ok: true, status: 200, text: async () => JSON.stringify(body) });
  const ticks = async () => {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
  };
  const writes = (calls) => calls.filter((c) => c.method !== "GET");

  // 実サーバーは保存後にマスク済みの安全な dict を返す（chat_management.py）。
  function boot(getValue, postValue) {
    state.personas = ["alpha"];
    state.persona = "alpha";
    const calls = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        const method = opts?.method || "GET";
        calls.push({ method, url: u, body: opts?.body ? JSON.parse(opts.body) : null });
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha"] });
        if (u.includes("/config")) return json({ custom_headers: method === "GET" ? getValue : postValue });
        if (u.includes("/api/settings")) return json({ settings: {} });
        return json({});
      }),
    );
    return { root: document.createElement("div"), calls };
  }

  const rowOf = (root) =>
    [...root.querySelectorAll(".setbody .frow")].find(
      (r) => r.querySelector('[data-key="chat.custom_headers"]') !== null,
    );

  async function openChat(root) {
    await loadConfig(root);
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === "チャット").click();
    await ticks();
    await ticks();
  }

  it("鍵を追加して保存した後、絞り込みで再 paint しても鍵が消えない", async () => {
    const added = [{ name: "hub", url: "http://x", headers: { Authorization: "sk-real" } }];
    const masked = [{ name: "hub", url: "http://x", headers: { Authorization: "Bear****" } }];
    const { root, calls } = boot([], masked);
    await openChat(root);

    rowOf(root).querySelector('textarea[data-json="1"]').value = JSON.stringify(added);
    rowOf(root).querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);
    expect(writes(calls)[0].body).toEqual({ custom_headers: added });

    // 再 paint。GET 時の [] のままだと鍵の無い配列が行に戻り、次の保存で鍵が落ちる。
    const q = root.querySelector('.setbody input[aria-label="項目名で絞る"]');
    q.value = "custom";
    q.dispatchEvent(new Event("input"));
    await ticks();
    const ta = rowOf(root).querySelector('textarea[data-json="1"]');
    expect(ta.value).toContain("Bear****");

    // 名前を変えて保存。マスク入りは既存ガードが止めるが、送るとしても鍵の無い配列には
    // ならない（2件目の POST 本文に鍵が残っている）。
    const next = JSON.parse(ta.value);
    next[0].name = "hub2";
    ta.value = JSON.stringify(next);
    rowOf(root).querySelector("button").click();
    await ticks();
    for (const w of writes(calls).slice(1)) expect(JSON.stringify(w.body)).toContain("Bear****");
  });

  it("マスクを含まない配列は [] にできる（失うものが無い）", async () => {
    const { root, calls } = boot([{ name: "hub" }], []);
    await openChat(root);
    const row = rowOf(root);
    row.querySelector('textarea[data-json="1"]').value = "[]";
    row.querySelector("button").click();
    await ticks();
    const post = writes(calls);
    expect(post.length).toBe(1);
    expect(post[0].body).toEqual({ custom_headers: [] });
  });
});

// #239 5巡目: 比較元が「描画時のスナップショット」だと、保存で権威値（マスク済み）が
// 返っても行の再生成で古い値に戻り、次の保存で鍵の無い配列が送られる。
// 正本（Map）から読む形にして、3経路を塞ぐ。
describe("保存後の比較元は生きた正本（#239 5巡目）", () => {
  const json = (body) => ({ ok: true, status: 200, text: async () => JSON.stringify(body) });
  const ticks = async () => {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
  };
  const writes = (calls) => calls.filter((c) => c.method !== "GET");
  const rowOf = (root, key) =>
    [...root.querySelectorAll(".setbody .frow")].find((r) => r.querySelector(`[data-key="${key}"]`) !== null);
  const openTab = async (root, name) => {
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === name).click();
    await ticks();
    await ticks();
  };

  // 実サーバーは保存後にマスク済みの安全な dict を返す（chat_management.py）。
  const MASKED = [{ name: "hub", url: "http://x", headers: { Authorization: "Bear****" } }];

  function boot(handler) {
    state.personas = ["alpha"];
    state.persona = "alpha";
    const calls = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        const method = opts?.method || "GET";
        calls.push({ method, url: u, body: opts?.body ? JSON.parse(opts.body) : null });
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha"] });
        if (u.includes("/api/settings")) return json({ settings: {} });
        return handler(u, method);
      }),
    );
    return { root: document.createElement("div"), calls };
  }

  const openChat = async (root) => {
    await loadConfig(root);
    await openTab(root, "チャット");
  };

  it("鍵を追加して保存した同じ行で、ヘッダーを削除して再保存させない", async () => {
    const added = [{ name: "hub", url: "http://x", headers: { Authorization: "sk-real" } }];
    const { root, calls } = boot((u, method) =>
      u.includes("/config") ? json({ custom_headers: method === "GET" ? [] : MASKED }) : json({}),
    );
    await openChat(root);
    const row = rowOf(root, "chat.custom_headers");
    const ta = row.querySelector('textarea[data-json="1"]');

    ta.value = JSON.stringify(added);
    row.querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);

    // 同じ行（closure）から鍵だけ消す。初回値 [] を見ているとガードが素通りする。
    ta.value = JSON.stringify([{ name: "hub", url: "http://x" }]);
    row.querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);
    expect(row.querySelector(".ctl").textContent).toContain("マスク済みの値は削除・変更できない");
  });

  it("POST の応答前に再 paint されても、応答後の保存で鍵を消さない", async () => {
    let release;
    const gate = new Promise((r) => (release = r));
    const added = [{ name: "hub", url: "http://x", headers: { Authorization: "sk-real" } }];
    const { root, calls } = boot((u, method) =>
      u.includes("/config") ? (method === "GET" ? json({ custom_headers: [] }) : gate) : json({}),
    );
    await openChat(root);

    rowOf(root, "chat.custom_headers").querySelector('textarea[data-json="1"]').value = JSON.stringify(added);
    rowOf(root, "chat.custom_headers").querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);

    // 応答を待たずに絞り込みで行を作り直す。
    const q = root.querySelector('.setbody input[aria-label="項目名で絞る"]');
    q.value = "custom";
    q.dispatchEvent(new Event("input"));
    await ticks();
    expect(rowOf(root, "chat.custom_headers")).not.toBeNull();

    release(json({ custom_headers: MASKED }));
    await ticks();

    // 再 paint で作り直された行から、鍵の無い配列を送ろうとする。
    const row = rowOf(root, "chat.custom_headers");
    row.querySelector('textarea[data-json="1"]').value = JSON.stringify([{ name: "hub", url: "http://x" }]);
    row.querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);
    expect(row.querySelector(".ctl").textContent).toContain("マスク済みの値は削除・変更できない");
  });

  it("ルート設定の配列は、サブタブを往復しても削除した要素が戻らない", async () => {
    state.personas = ["alpha"];
    state.persona = "alpha";
    const calls = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        calls.push({ method: opts?.method || "GET", url: u, body: opts?.body ? JSON.parse(opts.body) : null });
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha"] });
        if (u.includes("/api/settings"))
          return json({ settings: { cors: { allowed_origins: { value: ["http://a", "http://b"], source: "file" } } } });
        return json({});
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);

    const ta = rowOf(root, "cors.allowed_origins").querySelector('textarea[data-json="1"]');
    ta.value = '["http://a"]';
    rowOf(root, "cors.allowed_origins").querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);

    // 往復。作り直された行が初回 GET の値から作られると、消した要素が戻る。
    await openTab(root, "モデル");
    await openTab(root, "一般");
    const again = rowOf(root, "cors.allowed_origins").querySelector('textarea[data-json="1"]');
    expect(JSON.parse(again.value)).toEqual(["http://a"]);
  });
});

// #239 6巡目: 進行中の保存をまたいで画面を往復すると、POST 完了前の GET で
// 鍵の無い配列から行が作り直される。台帳で保存を待たせ、保存後は権威値を入力欄にも写す。
describe("進行中の保存をまたぐ再読込（#239 6巡目）", () => {
  const json = (body) => ({ ok: true, status: 200, text: async () => JSON.stringify(body) });
  const ticks = async () => {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
  };
  const writes = (calls) => calls.filter((c) => c.method !== "GET");
  const rowOf = (root, key) =>
    [...root.querySelectorAll(".setbody .frow")].find((r) => r.querySelector(`[data-key="${key}"]`) !== null);
  const openTab = async (root, name) => {
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === name).click();
    await ticks();
    await ticks();
  };

  it("保存の応答をまたいでペルソナを往復しても、鍵の無い配列を送らない", async () => {
    state.personas = ["alpha", "beta"];
    state.persona = "alpha";
    const calls = [];
    let release;
    const gate = new Promise((r) => (release = r));
    let saved = [];
    const masked = [{ name: "hub", url: "http://x", headers: { Authorization: "Bear****" } }];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        const method = opts?.method || "GET";
        calls.push({ method, url: u, body: opts?.body ? JSON.parse(opts.body) : null });
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha", "beta"] });
        if (u.includes("/api/personas/alpha/config")) return method === "GET" ? json({ custom_headers: saved }) : gate;
        if (u.includes("/api/personas/beta/config")) return json({ provider: "anthropic" });
        if (u.includes("/api/settings")) return json({ settings: {} });
        return json({});
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);
    await openTab(root, "チャット");
    const gets = () => calls.filter((c) => c.method === "GET" && c.url.includes("/api/personas/alpha/config")).length;
    expect(gets()).toBe(1);

    const added = [{ name: "hub", url: "http://x", headers: { Authorization: "sk-real" } }];
    rowOf(root, "chat.custom_headers").querySelector('textarea[data-json="1"]').value = JSON.stringify(added);
    rowOf(root, "chat.custom_headers").querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);

    // 応答の前に alpha → beta → alpha。読む前に保存を待たないと、保存前の [] を読む。
    const sel = root.querySelector(".setbody select");
    sel.value = "beta";
    sel.dispatchEvent(new Event("change"));
    await ticks();
    sel.value = "alpha";
    sel.dispatchEvent(new Event("change"));
    await ticks();
    expect(gets()).toBe(1);

    saved = masked;
    release(json({ custom_headers: masked }));
    await ticks();
    await ticks();
    expect(gets()).toBe(2);
    const ta = rowOf(root, "chat.custom_headers").querySelector('textarea[data-json="1"]');
    expect(ta.value).toContain("Bear****");

    // 再入場後の行から鍵を消して保存。マスク入りの正本を見ているのでガードが止める。
    ta.value = JSON.stringify([{ name: "hub", url: "http://x" }]);
    rowOf(root, "chat.custom_headers").querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);
    expect(rowOf(root, "chat.custom_headers").querySelector(".ctl").textContent).toContain(
      "マスク済みの値は削除・変更できない",
    );
  });

  it("保存成功後、実鍵を入力欄に残さない（権威値で置き換える）", async () => {
    state.personas = ["alpha"];
    state.persona = "alpha";
    const masked = [{ name: "hub", url: "http://x", headers: { Authorization: "Bear****" } }];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        const method = opts?.method || "GET";
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha"] });
        if (u.includes("/config")) return json({ custom_headers: method === "GET" ? [] : masked });
        if (u.includes("/api/settings")) return json({ settings: {} });
        return json({});
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);
    await openTab(root, "チャット");
    const row = rowOf(root, "chat.custom_headers");
    const ta = row.querySelector('textarea[data-json="1"]');
    ta.value = JSON.stringify([{ name: "hub", url: "http://x", headers: { Authorization: "sk-real" } }]);
    row.querySelector("button").click();
    await ticks();
    expect(ta.value).toContain("Bear****");
    expect(ta.value).not.toContain("sk-real");
  });

  it("権威値が返らず、送った値にマスクが入っている時は正本にしない", async () => {
    state.personas = [];
    state.persona = null;
    const calls = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        calls.push({ method: opts?.method || "GET", url: u, body: opts?.body ? JSON.parse(opts.body) : null });
        if (u.includes("/api/settings"))
          return json({ settings: { general: { lang: { value: "ja", source: "file" } } } });
        return json({});
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);
    const row = rowOf(root, "general.lang");
    row.querySelector('[data-key="general.lang"]').value = "Bear****";
    row.querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);
    expect(row.querySelector(".ctl").textContent).toContain("再読込");
    // 往復しても、マスクが正本（行の初期値）になっていない。
    await openTab(root, "モデル");
    await openTab(root, "一般");
    expect(rowOf(root, "general.lang").querySelector('[data-key="general.lang"]').value).toBe("ja");
  });
});

// #239 7巡目: 保存中に作り直された行の保存ボタンが有効なままだと、まだ正本に入っていない
// 旧配列を再送してしまう。台帳をキー付き（Map）にし、行の生成時に進行中なら止める。
describe("保存中に作り直された行（#239 7巡目）", () => {
  const json = (body) => ({ ok: true, status: 200, text: async () => JSON.stringify(body) });
  const ticks = async () => {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
  };
  const writes = (calls) => calls.filter((c) => c.method !== "GET");
  const rowOf = (root, key) =>
    [...root.querySelectorAll(".setbody .frow")].find((r) => r.querySelector(`[data-key="${key}"]`) !== null);
  const openTab = async (root, name) => {
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === name).click();
    await ticks();
    await ticks();
  };

  it("保存中に絞り込んで作り直された行は、応答が返るまで保存できない", async () => {
    state.personas = ["alpha"];
    state.persona = "alpha";
    const calls = [];
    let release;
    const gate = new Promise((r) => (release = r));
    const MASKED = [{ name: "hub", url: "http://x", headers: { Authorization: "Bear****" } }];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        const method = opts?.method || "GET";
        calls.push({ method, url: u, body: opts?.body ? JSON.parse(opts.body) : null });
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha"] });
        if (u.includes("/config")) return method === "GET" ? json({ custom_headers: [] }) : gate;
        if (u.includes("/api/settings")) return json({ settings: {} });
        return json({});
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);
    await openTab(root, "チャット");

    const added = [{ name: "hub", url: "http://x", headers: { Authorization: "sk-real" } }];
    rowOf(root, "chat.custom_headers").querySelector('textarea[data-json="1"]').value = JSON.stringify(added);
    rowOf(root, "chat.custom_headers").querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);

    // 応答の前に絞り込む。行は作り直されるが、保存はまだ終わっていない。
    const q = root.querySelector('.setbody input[aria-label="項目名で絞る"]');
    q.value = "custom";
    q.dispatchEvent(new Event("input"));
    await ticks();
    const rebuilt = rowOf(root, "chat.custom_headers");
    expect(rebuilt.querySelector("button").disabled).toBe(true);

    // 鍵の無い配列を送ろうとしても、ボタンが無効なので送信されない。
    rebuilt.querySelector('textarea[data-json="1"]').value = JSON.stringify([{ name: "hub", url: "http://x" }]);
    rebuilt.querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);

    release(json({ custom_headers: MASKED }));
    await ticks();
    await ticks();
    expect(rowOf(root, "chat.custom_headers").querySelector("button").disabled).toBe(false);
  });

  it("保存中に設定タブへ入り直しても、2回目の GET は保存完了後", async () => {
    state.personas = [];
    state.persona = null;
    const calls = [];
    let release;
    let savedLang = "ja";
    const gate = new Promise((r) => (release = r));
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        const method = opts?.method || "GET";
        calls.push({ method, url: u });
        if (u.includes("/api/settings")) {
          if (method === "PUT") return gate;
          return json({ settings: { general: { lang: { value: savedLang, source: "file" } } } });
        }
        return json({});
      }),
    );
    const gets = () => calls.filter((c) => c.method === "GET" && c.url.includes("/api/settings")).length;

    const first = document.createElement("div");
    await loadConfig(first);
    expect(gets()).toBe(1);
    rowOf(first, "general.lang").querySelector('[data-key="general.lang"]').value = "en";
    rowOf(first, "general.lang").querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);

    // PUT の応答前に設定タブへ入り直す。待たずに GET すると旧値（ja）を正本にしてしまう。
    const second = document.createElement("div");
    const reopening = loadConfig(second);
    await ticks();
    await ticks();
    expect(gets()).toBe(1);

    savedLang = "en";
    release(json({ value: "en" }));
    await reopening;
    await ticks();
    expect(gets()).toBe(2);
    expect(rowOf(second, "general.lang").querySelector('[data-key="general.lang"]').value).toBe("en");
  });
});

// #239 8巡目: 保存中に作り直された行は、応答後に権威値へ同期してから保存を解禁する。
// 同期しないままだと、押した瞬間に保存前の配列（追加分の無い）を送ってしまう。
// また、入り直す前に投げた GET が後から届くと旧値で画面を上書きする。
describe("再生成行の権威値同期と古い GET の破棄（#239 8巡目）", () => {
  const json = (body) => ({ ok: true, status: 200, text: async () => JSON.stringify(body) });
  const ticks = async () => {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
  };
  const writes = (calls) => calls.filter((c) => c.method !== "GET");
  const rowOf = (root, key) =>
    [...root.querySelectorAll(".setbody .frow")].find((r) => r.querySelector(`[data-key="${key}"]`) !== null);
  const openTab = async (root, name) => {
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === name).click();
    await ticks();
    await ticks();
  };

  it("保存中に作り直された行は、応答後に権威値へ同期してから保存できる", async () => {
    state.personas = ["alpha"];
    state.persona = "alpha";
    const calls = [];
    let release;
    const gate = new Promise((r) => (release = r));
    const added = [{ name: "hub", url: "http://x" }];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        const method = opts?.method || "GET";
        calls.push({ method, url: u, body: opts?.body ? JSON.parse(opts.body) : null });
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha"] });
        if (u.includes("/config")) return method === "GET" ? json({ custom_headers: [] }) : gate;
        if (u.includes("/api/settings")) return json({ settings: {} });
        return json({});
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);
    await openTab(root, "チャット");

    rowOf(root, "chat.custom_headers").querySelector('textarea[data-json="1"]').value = JSON.stringify(added);
    rowOf(root, "chat.custom_headers").querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);

    // 応答の前に絞り込む。行は保存前の [] から作り直される。
    const q = root.querySelector('.setbody input[aria-label="項目名で絞る"]');
    q.value = "custom";
    q.dispatchEvent(new Event("input"));
    await ticks();

    release(json({ custom_headers: added }));
    await ticks();
    await ticks();

    // 権威値（サーバーが返した配列）へ同期していること。[] のままだと次の保存で追加分が消える。
    const ta = rowOf(root, "chat.custom_headers").querySelector('textarea[data-json="1"]');
    expect(JSON.parse(ta.value)).toEqual(added);
    // 未編集のまま押しても送らない（送れば追加分が消える）。
    rowOf(root, "chat.custom_headers").querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);
    expect(rowOf(root, "chat.custom_headers").querySelector(".ctl").textContent).toContain("変更なし");
  });

  it("入り直す前に投げた GET の応答が後から届いても旧値に戻さない", async () => {
    state.personas = [];
    state.persona = null;
    const calls = [];
    let releaseStale;
    const stale = new Promise((r) => (releaseStale = r));
    let server = "ja";
    let gets = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        const method = opts?.method || "GET";
        calls.push({ method, url: u, body: opts?.body ? JSON.parse(opts.body) : null });
        if (u.includes("/api/settings")) {
          if (method === "PUT") {
            server = JSON.parse(opts.body).value;
            return json({ value: server });
          }
          gets += 1;
          // 2本目は宙吊りにする。古い値を持ったまま後から届かせる。
          if (gets === 2) return stale;
          return json({ settings: { general: { lang: { value: server, source: "file" } } } });
        }
        return json({});
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);
    const staleRow = rowOf(root, "general.lang");

    // 入り直す（この GET が宙吊りになる）。
    const pendingLoad = loadConfig(root);
    await ticks();

    // 古い行から保存。成功で世代が進む。
    staleRow.querySelector('[data-key="general.lang"]').value = "en";
    staleRow.querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);

    // 保存後の入り直しは新しい値を描く。
    await loadConfig(root);
    expect(rowOf(root, "general.lang").querySelector('[data-key="general.lang"]').value).toBe("en");

    // 宙吊りだった GET が旧値（ja）で届く。描き直したら次の保存で変更が消える。
    releaseStale(json({ settings: { general: { lang: { value: "ja", source: "file" } } } }));
    await pendingLoad;
    await ticks();
    const row = rowOf(root, "general.lang");
    expect(row.querySelector('[data-key="general.lang"]').value).toBe("en");
  });
});

// #239 9巡目: checkbox の同期と、保存開始時の世代繰り上げ。
// チェックを外した行が保存中に作り直されると checked が旧値のまま戻る。
// また、PUT 完了前の古い GET を捨てるには、世代を保存「成功時」ではなく
// 「開始時」に進める必要がある（成功まで待つと、その間の GET が新しい世代を取る）。
describe("checkbox の権威値同期と保存開始時の世代（#239 9巡目）", () => {
  const json = (body) => ({ ok: true, status: 200, text: async () => JSON.stringify(body) });
  const ticks = async () => {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
  };
  const writes = (calls) => calls.filter((c) => c.method !== "GET");
  const rowOf = (root, key) =>
    [...root.querySelectorAll(".setbody .frow")].find((r) => r.querySelector(`[data-key="${key}"]`) !== null);
  const openTab = async (root, name) => {
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === name).click();
    await ticks();
    await ticks();
  };
  const filter = async (root, needle) => {
    const q = root.querySelector('.setbody input[aria-label="項目名で絞る"]');
    q.value = needle;
    q.dispatchEvent(new Event("input"));
    await ticks();
  };

  it("チェックを外して保存中に作り直された行は、応答後に権威値（false）でチェックされる", async () => {
    state.personas = ["alpha"];
    state.persona = "alpha";
    const calls = [];
    let release;
    const gate = new Promise((r) => (release = r));
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        const method = opts?.method || "GET";
        calls.push({ method, url: u });
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha"] });
        if (u.includes("/config")) {
          return method === "GET" ? json({ context_use_llm_summary: true }) : gate;
        }
        return json({});
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);
    await openTab(root, "チャット");
    const box = () => rowOf(root, "chat.context_use_llm_summary").querySelector('[data-key="chat.context_use_llm_summary"]');
    expect(box().checked).toBe(true);

    box().checked = false;
    rowOf(root, "chat.context_use_llm_summary").querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);

    // 応答の前に絞り込む。行は保存前の true から作り直される。
    await filter(root, "llm");
    const rebuilt = () => rowOf(root, "chat.context_use_llm_summary");
    expect(rebuilt().querySelector('[data-key="chat.context_use_llm_summary"]').checked).toBe(true);
    expect(rebuilt().querySelector("button").disabled).toBe(true);

    release(json({ context_use_llm_summary: false }));
    await ticks();
    await ticks();

    // 権威値 false を反映しないと、未編集で保存した時に true が戻る。
    expect(rebuilt().querySelector('[data-key="chat.context_use_llm_summary"]').checked).toBe(false);
    expect(rebuilt().querySelector("button").disabled).toBe(false);
  });

  it("表示中の行から保存中、先に投げた GET が後から届いても旧値に戻さない", async () => {
    state.personas = [];
    state.persona = null;
    const calls = [];
    let releaseStale;
    let releasePut;
    const stale = new Promise((r) => (releaseStale = r));
    const putGate = new Promise((r) => (releasePut = r));
    const server = "ja";
    let gets = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        const method = opts?.method || "GET";
        calls.push({ method, url: u });
        if (u.includes("/api/settings")) {
          if (method === "PUT") return putGate;
          gets += 1;
          // 1本目は宙吊り。保存より前の値を抱えたまま後から届かせる。
          if (gets === 1) return stale;
          return json({ settings: { general: { lang: { value: server, source: "file" } } } });
        }
        return json({});
      }),
    );
    const root = document.createElement("div");
    const pendingStale = loadConfig(root);
    await ticks();
    // 表示中の画面は2本目の GET から作る（保存はこの行で始める）。
    await loadConfig(root);
    const input = () => rowOf(root, "general.lang").querySelector('[data-key="general.lang"]');
    expect(input().value).toBe("ja");

    input().value = "en";
    rowOf(root, "general.lang").querySelector("button").click();
    await ticks();
    expect(writes(calls).length).toBe(1);

    // PUT の応答前に、旧値（ja）を持った GET が届く。
    releaseStale(json({ settings: { general: { lang: { value: "ja", source: "file" } } } }));
    await ticks();
    releasePut(json({ value: "en" }));
    await pendingStale;
    await ticks();
    await ticks();
    // 古い GET が描き直すと、画面が保存前の ja に戻る。
    expect(input().value).toBe("en");
  });
});


// voice_engine は選択式（<select>）で描く。自由入力にすると誤値が保存される。
describe("SETTING_CHOICES の select", () => {
  const json = (body) => ({ ok: true, status: 200, text: async () => JSON.stringify(body) });
  const ticks = async () => {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
  };

  it("chat.voice_engine を select で描き、選択値を保存する", async () => {
    state.personas = ["alpha"];
    state.persona = "alpha";
    const calls = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, opts) => {
        const u = String(url);
        calls.push({ method: opts?.method || "GET", url: u, body: opts?.body ? JSON.parse(opts.body) : null });
        if (u.includes("/api/personas") && !u.includes("/config")) return json({ personas: ["alpha"] });
        if (u.includes("/config")) return json({ voice_engine: "chibi" });
        if (u.includes("/api/settings")) return json({ settings: {} });
        return json({});
      }),
    );
    const root = document.createElement("div");
    await loadConfig(root);
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === "チャット").click();
    await ticks();
    await ticks();
    const row = [...root.querySelectorAll(".setbody .frow")].find(
      (r) => r.querySelector('[data-key="chat.voice_engine"]') !== null,
    );
    expect(row).not.toBeUndefined();
    const sel = row.querySelector("select");
    expect(sel).not.toBeNull();
    expect([...sel.options].map((o) => o.value)).toEqual(["chibi", "irodori"]);
    expect(sel.value).toBe("chibi");
    sel.value = "irodori";
    row.querySelector("button").click();
    await ticks();
    const posts = calls.filter((c) => c.method !== "GET");
    expect(posts.length).toBe(1);
    expect(posts[0].body).toEqual({ voice_engine: "irodori" });
  });
});

describe("承認セクション", () => {
  const ticks = async () => {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
  };

  function stubApproval(initial) {
    const calls = [];
    let policy = initial;
    const stub = vi.fn(async (url, opts) => {
      const u = String(url);
      const method = opts?.method || "GET";
      calls.push({ method, url: u, body: opts?.body ? JSON.parse(opts.body) : null });
      if (u.includes("/api/approval/policy")) {
        if (method === "PUT") policy = JSON.parse(opts.body);
        return { ok: true, status: 200, text: async () => JSON.stringify(policy) };
      }
      if (u.includes("/api/settings")) return { ok: true, status: 200, text: async () => JSON.stringify({ settings: {} }) };
      return { ok: true, status: 200, text: async () => JSON.stringify({}) };
    });
    return { stub, calls };
  }

  async function openApproval() {
    state.personas = [];
    state.persona = null;
    const { stub, calls } = stubApproval({ allowAll: false, allowDirs: ["/root/workspace/Nous"] });
    vi.stubGlobal("fetch", stub);
    const root = document.createElement("div");
    await loadConfig(root);
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === "承認").click();
    await ticks();
    return { root, calls };
  }

  it("allowAll チェックと登録ディレクトリを出し、変更を PUT する", async () => {
    const { root, calls } = await openApproval();
    expect(root.textContent).toContain("/root/workspace/Nous");
    const cb = root.querySelector('.setbody input[type="checkbox"]');
    expect(cb.checked).toBe(false);
    cb.checked = true;
    cb.dispatchEvent(new Event("change"));
    await ticks();
    const put = calls.find((c) => c.method === "PUT");
    expect(put.body).toEqual({ allowAll: true, allowDirs: ["/root/workspace/Nous"] });
  });

  it("絶対パスでないディレクトリはエラーを出して送らない", async () => {
    const { root, calls } = await openApproval();
    const input = root.querySelector('.setbody input[type="text"]');
    input.value = "relative/path";
    [...root.querySelectorAll(".setbody button")].find((b) => b.textContent === "追加").click();
    await ticks();
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
    expect(root.querySelector(".setbody .err").textContent).toContain("絶対パス");
  });

  it("説明文と placeholder を実態に合わせる", async () => {
    const { root } = await openApproval();
    expect(root.textContent).toContain("bash はコマンド内容を検査しない");
    const input = root.querySelector('.setbody input[type="text"]');
    expect(input.placeholder).toContain("/data/pi");
  });

  it("保存中はチェックボックスと追加/削除ボタンを無効化する", async () => {
    state.personas = [];
    state.persona = null;
    let resolvePut;
    const pending = new Promise((r) => {
      resolvePut = r;
    });
    const stub = vi.fn(async (url, opts) => {
      const u = String(url);
      const method = opts?.method || "GET";
      if (u.includes("/api/approval/policy")) {
        if (method === "PUT") return pending;
        return json({ allowAll: false, allowDirs: ["/data/pi"] });
      }
      if (u.includes("/api/settings")) return json({ settings: {} });
      return json({});
    });
    vi.stubGlobal("fetch", stub);
    const root = document.createElement("div");
    await loadConfig(root);
    [...root.querySelectorAll(".setnav button")].find((b) => b.textContent === "承認").click();
    await ticks();
    const cb = root.querySelector('.setbody input[type="checkbox"]');
    const buttons = [...root.querySelectorAll(".setbody button")];
    const addBtn = buttons.find((b) => b.textContent === "追加");
    const delBtn = buttons.find((b) => b.textContent === "削除");
    cb.checked = true;
    cb.dispatchEvent(new Event("change"));
    await ticks();
    expect(cb.disabled).toBe(true);
    expect(addBtn.disabled).toBe(true);
    expect(delBtn.disabled).toBe(true);
    resolvePut(json({ allowAll: true, allowDirs: ["/data/pi"] }));
    await ticks();
    expect(cb.disabled).toBe(false);
    expect(addBtn.disabled).toBe(false);
    expect(delBtn.disabled).toBe(false);
  });
});
