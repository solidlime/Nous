/* Wiki の検索。題の部分一致 (大小無視) で一覧だけ畳む。選択中の本文は壊さない。
 * fetch は agents.test.js と同じく text() 返しで stub する。 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { loadWiki } from "./wiki.js";

/** /api/personas と /api/wiki/{persona}[/{slug}] だけ返す最小の fetch。
 *  `api()` は `res.text()` を読むので、`json()` ではなく `text()` を返す。 */
function stubFetch() {
  return vi.fn(async (url) => {
    const u = String(url);
    const body = u.includes("/api/personas")
      ? { personas: ["herta"] }
      : u.includes("/api/wiki/herta/")
        ? { content: "運用の本文" }
        : {
            pages: [
              { slug: "ops", title: "運用規約" },
              { slug: "memo", title: "雑記帳" },
            ],
          };
    return { ok: true, status: 200, text: async () => JSON.stringify(body) };
  });
}

function typeSearch(root, q) {
  const search = root.querySelector(".wiki-search");
  search.value = q;
  search.dispatchEvent(new Event("input", { bubbles: true }));
  return [...root.querySelectorAll(".wiki-item")].filter((b) => b.style.display !== "none");
}

/** 本文の Markdown を見るため、1ページだけ返す stub。 */
function stubOnePage(content) {
  return vi.fn(async (url) => {
    const u = String(url);
    const body = u.includes("/api/personas")
      ? { personas: ["herta"] }
      : u.includes("/api/wiki/herta/ops")
        ? { content }
        : { pages: [{ slug: "ops", title: "運用規約" }] };
    return { ok: true, status: 200, text: async () => JSON.stringify(body) };
  });
}

/** カテゴリ付きの一覧を返す stub。順序はわざと journal 先頭にしていない。 */
function stubGrouped() {
  return vi.fn(async (url) => {
    const u = String(url);
    if (u.includes("/api/personas")) {
      return { ok: true, status: 200, text: async () => JSON.stringify({ personas: ["herta"] }) };
    }
    if (u.includes("/api/wiki/herta/")) {
      return { ok: true, status: 200, text: async () => JSON.stringify({ content: "本文" }) };
    }
    return {
      ok: true,
      status: 200,
      text: async () =>
        JSON.stringify({
          pages: [
            { slug: "p1", title: "計画A", category: "project" },
            { slug: "j1", title: "日記1", category: "journal" },
            { slug: "j2", title: "日記2", category: "journal" },
            { slug: "m1", title: "雑多" },
          ],
        }),
    };
  });
}

function groupTitles(root) {
  return [...root.querySelectorAll(".wiki-group")].map((g) => g.querySelector(".wiki-group-title").textContent);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("loadWiki の検索", () => {
  it("題の部分一致で一覧を畳む (大小無視)", async () => {
    vi.stubGlobal("fetch", stubFetch());
    const root = document.createElement("div");
    await loadWiki(root);
    expect(root.querySelector(".wiki-search")).not.toBeNull();
    expect(root.querySelectorAll(".wiki-item")).toHaveLength(2);
    expect(typeSearch(root, "運用").map((b) => b.dataset.slug)).toEqual(["ops"]);
  });

  it("空に戻すと全件出る", async () => {
    vi.stubGlobal("fetch", stubFetch());
    const root = document.createElement("div");
    await loadWiki(root);
    typeSearch(root, "運用");
    expect(typeSearch(root, "").map((b) => b.dataset.slug)).toEqual(["ops", "memo"]);
  });

  it("畳んでも選択中の本文は残る", async () => {
    vi.stubGlobal("fetch", stubFetch());
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(root.querySelector(".wiki-body").textContent).toContain("運用の本文");
    typeSearch(root, "雑記");
    expect(root.querySelector('[data-slug="ops"]').style.display).toBe("none");
    expect(root.querySelector('[data-slug="ops"]').classList.contains("sel")).toBe(true);
    expect(root.querySelector(".wiki-body").textContent).toContain("運用の本文");
  });
});

describe("loadWiki の表示", () => {
  it("本文は Markdown として組む（生テキストを流し込まない）", async () => {
    vi.stubGlobal("fetch", stubOnePage("## 見出し\n\n本文です"));
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(root.querySelector(".wiki-body .md-h").textContent).toBe("見出し");
  });

  it("モックの2カラム: 一覧は左カード、本文は右カード", async () => {
    vi.stubGlobal("fetch", stubOnePage("本文"));
    const root = document.createElement("div");
    await loadWiki(root);
    const [left, right] = root.querySelectorAll(".wiki-layout > .card");
    expect(left.querySelector("#wiki-list .wiki-item")).not.toBeNull();
    expect(right.querySelector("h3")).not.toBeNull();
    expect(right.querySelector(".wiki-body")).not.toBeNull();
  });
});

describe("loadWiki のカテゴリグルーピング", () => {
  it("見出し順は 日記 / プロジェクト / その他。空の人柄は出さない", async () => {
    vi.stubGlobal("fetch", stubGrouped());
    const root = document.createElement("div");
    await loadWiki(root);
    expect(groupTitles(root)).toEqual(["日記", "プロジェクト", "その他"]);
  });

  it("カテゴリ内はサーバーの並びを維持し、category なしはその他に入る", async () => {
    vi.stubGlobal("fetch", stubGrouped());
    const root = document.createElement("div");
    await loadWiki(root);
    const journal = root.querySelector('.wiki-group[data-category="journal"]');
    expect([...journal.querySelectorAll(".wiki-item")].map((b) => b.dataset.slug)).toEqual(["j1", "j2"]);
    const other = root.querySelector('.wiki-group[data-category="other"]');
    expect([...other.querySelectorAll(".wiki-item")].map((b) => b.dataset.slug)).toEqual(["m1"]);
  });

  it("見出しに一致したらそのグループ全体を出す", async () => {
    vi.stubGlobal("fetch", stubGrouped());
    const root = document.createElement("div");
    await loadWiki(root);
    expect(typeSearch(root, "日記").map((b) => b.dataset.slug)).toEqual(["j1", "j2"]);
  });

  it("category なしの旧データはその他1グループにまとまる", async () => {
    vi.stubGlobal("fetch", stubFetch());
    const root = document.createElement("div");
    await loadWiki(root);
    expect(groupTitles(root)).toEqual(["その他"]);
  });
});

describe("loadWiki の日記スイッチ", () => {
  function stubSettings(calls) {
    return vi.fn(async (url, init) => {
      const u = String(url);
      calls.push({ url: u, init });
      const body = u.includes("/api/personas")
        ? { personas: ["herta"] }
        : u.includes("/api/settings")
          ? { settings: { wiki: { journal_enabled: { value: true } } } }
          : { pages: [{ slug: "j1", title: "日記1", category: "journal" }] };
      return { ok: true, status: 200, text: async () => JSON.stringify(body) };
    });
  }

  it("現在の設定を表示し、切替で PUT する", async () => {
    const calls = [];
    vi.stubGlobal("fetch", stubSettings(calls));
    const root = document.createElement("div");
    await loadWiki(root);
    await new Promise((r) => setTimeout(r, 0));
    const toggle = root.querySelector(".journal-toggle");
    expect(toggle).not.toBeNull();
    expect(toggle.checked).toBe(true);
    toggle.checked = false;
    toggle.dispatchEvent(new Event("change", { bubbles: true }));
    await new Promise((r) => setTimeout(r, 0));
    const putCall = calls.find((c) => c.init?.method === "PUT");
    expect(putCall).not.toBeNull();
    expect(JSON.parse(putCall.init.body)).toEqual({
      category: "wiki",
      key: "journal_enabled",
      value: false,
    });
  });
});

/* #306: 未選択の本文カード。grid の stretch で左の一覧の高さまで伸びると空箱になる。 */
describe("loadWiki の未選択状態", () => {
  it("未選択の本文はガイドだけの軽い箱（選択で解除）", async () => {
    vi.stubGlobal("fetch", stubOnePage("本文"));
    const root = document.createElement("div");
    await loadWiki(root);

    const right = root.querySelectorAll(".wiki-layout > .card")[1];
    expect(right.classList.contains("idle")).toBe(true);
    // ガイドは見出しだけ。本文に1行足すと狭幅で箱が伸びるので中身は空のまま。
    expect(right.querySelector("h3").textContent).toBe("ページを選ぶ");
    expect(right.querySelector(".wiki-body").textContent).toBe("");

    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(right.classList.contains("idle")).toBe(false);
  });
});


/* 人間向けの Wiki 表示: ページヘッダ・目次・wikilink・関連ページ。 */
function stubWiki(pages, pageData = {}) {
  return vi.fn(async (url) => {
    const u = String(url);
    const body = u.includes("/api/personas")
      ? { personas: ["herta"] }
      : u.includes("/api/wiki/herta/")
        ? pageData
        : { pages };
    return { ok: true, status: 200, text: async () => JSON.stringify(body) };
  });
}

describe("loadWiki のページヘッダ", () => {
  it("選択時に slug ではなくページタイトルを見出しに出す", async () => {
    vi.stubGlobal(
      "fetch",
      stubWiki([{ slug: "ops", title: "運用規約" }], {
        content: "本文",
        title: "運用規約",
        updated: "2026-12-31T14:06:00Z",
      }),
    );
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(root.querySelector(".wiki-title").textContent).toBe("運用規約");
    expect(root.querySelector(".wiki-meta").textContent).toContain("2026-12-31 23:06");
  });

  it("stub の形（pages 一覧 + {content} のみ）でも一覧タイトルへフォールバックする", async () => {
    vi.stubGlobal("fetch", stubOnePage("本文だけ"));
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(root.querySelector(".wiki-title").textContent).toBe("運用規約");
    expect(root.querySelector(".wiki-body").textContent).toContain("本文だけ");
    expect(root.querySelector(".wiki-related")).toBeNull();
  });
});

describe("loadWiki の目次", () => {
  it("## 見出しが2つ以上なら目次を出し、見出し id と対応する", async () => {
    vi.stubGlobal(
      "fetch",
      stubWiki([{ slug: "ops", title: "運用規約" }], {
        content: "## はじめに\n\n本文\n\n## 詳細\n\n続き",
      }),
    );
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    const toc = root.querySelector(".wiki-toc");
    expect(toc).not.toBeNull();
    const items = [...toc.querySelectorAll("button")];
    const heads = [...root.querySelectorAll(".wiki-body h2")];
    expect(items).toHaveLength(2);
    expect(heads.map((h) => h.id)).toEqual([items[0].dataset.target, items[1].dataset.target]);
    expect(new Set(heads.map((h) => h.id)).size).toBe(2);
  });

  it("見出しが1つだけなら目次を出さない", async () => {
    vi.stubGlobal("fetch", stubOnePage("## 見出し\n\n本文です"));
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(root.querySelector(".wiki-toc")).toBeNull();
  });
});

describe("loadWiki の wikilink", () => {
  it("[[other-slug]] が .wiki-link になりクリックで開く。コード内は変換しない", async () => {
    const calls = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        calls.push(u);
        const body = u.includes("/api/personas")
          ? { personas: ["herta"] }
          : u.includes("/api/wiki/herta/other-slug")
            ? { content: "リンク先の本文" }
            : u.includes("/api/wiki/herta/")
              ? { content: "参照 [[other-slug]]\n\n`[[other-slug]]`\n\n```\n[[other-slug]]\n```" }
              : {
                  pages: [
                    { slug: "ops", title: "運用規約" },
                    { slug: "other-slug", title: "別ページ" },
                  ],
                };
        return { ok: true, status: 200, text: async () => JSON.stringify(body) };
      }),
    );
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    const links = root.querySelectorAll(".wiki-body .wiki-link");
    expect(links).toHaveLength(1);
    expect(links[0].textContent).toBe("別ページ");
    links[0].click();
    await new Promise((r) => setTimeout(r, 0));
    expect(calls.some((u) => u.includes("/api/wiki/herta/other-slug"))).toBe(true);
    expect(root.querySelector(".wiki-body").textContent).toContain("リンク先の本文");
  });
});

describe("loadWiki の関連ページ", () => {
  it("links / backlinks がボタンとして出てクリックで開ける", async () => {
    const calls = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        calls.push(u);
        const body = u.includes("/api/personas")
          ? { personas: ["herta"] }
          : u.includes("/api/wiki/herta/other")
            ? { content: "関連先の本文" }
            : u.includes("/api/wiki/herta/")
              ? { content: "本文", links: ["other"], backlinks: ["src"] }
              : {
                  pages: [
                    { slug: "ops", title: "運用規約" },
                    { slug: "other", title: "関連先" },
                    { slug: "src", title: "参照元" },
                  ],
                };
        return { ok: true, status: 200, text: async () => JSON.stringify(body) };
      }),
    );
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    const related = root.querySelector(".wiki-related");
    expect(related).not.toBeNull();
    const chips = [...related.querySelectorAll("button")];
    expect(chips.map((b) => b.textContent)).toEqual(["関連先", "参照元"]);
    chips[0].click();
    await new Promise((r) => setTimeout(r, 0));
    expect(calls.some((u) => u.includes("/api/wiki/herta/other"))).toBe(true);
    expect(root.querySelector(".wiki-body").textContent).toContain("関連先の本文");
  });

  it("links / backlinks が空なら出さない", async () => {
    vi.stubGlobal("fetch", stubOnePage("本文"));
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(root.querySelector(".wiki-related")).toBeNull();
  });
});

describe("loadWiki の先頭 H1 重複", () => {
  it("先頭 H1 がページタイトルと同じなら本文から消す", async () => {
    vi.stubGlobal(
      "fetch",
      stubWiki([{ slug: "ops", title: "運用規約" }], {
        content: "# 運用規約\n\n本文です",
        title: "運用規約",
      }),
    );
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(root.querySelector(".wiki-body h1")).toBeNull();
    expect(root.querySelector(".wiki-body").textContent).toContain("本文です");
  });

  it("タイトルと違う H1 は残す", async () => {
    vi.stubGlobal(
      "fetch",
      stubWiki([{ slug: "ops", title: "運用規約" }], {
        content: "# 別の見出し\n\n本文です",
        title: "運用規約",
      }),
    );
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(root.querySelector(".wiki-body h1").textContent).toBe("別の見出し");
  });
});


describe("loadWiki の wikilink 安全策", () => {
  it("Markdown リンク内の [[...]] は変換せず、HTML 断片も要素にしない", async () => {
    vi.stubGlobal(
      "fetch",
      stubWiki(
        [{ slug: "ops", title: "運用規約" }, { slug: "other-slug", title: "別ページ" }],
        { content: "[x](https://example/[[other-slug]])\n\n[[<img src=x onerror=1>]] と [[other-slug|<b>x</b>]]" },
      ),
    );
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="ops"]').click();
    await new Promise((r) => setTimeout(r, 0));
    const body = root.querySelector(".wiki-body");
    expect(body.querySelector("img")).toBeNull();
    expect(body.querySelector("b")).toBeNull();
    const links = [...body.querySelectorAll(".wiki-link")];
    expect(links).toHaveLength(2);
    expect(links[0].textContent).toBe("<img src=x onerror=1>");
    expect(links[1].textContent).toBe("<b>x</b>");
    // リンク内の [[other-slug]] はリンクの href のまま残り、wiki-link にはならない。
    expect(body.querySelector("a.md-a").getAttribute("href")).toBe("https://example/[[other-slug]]");
  });

  it("素早く複数ページを開いても遅い応答が後勝ちしない", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        let body;
        if (u.includes("/api/personas")) body = { personas: ["herta"] };
        else if (u.includes("/api/wiki/herta/slow")) {
          await new Promise((r) => setTimeout(r, 30));
          body = { content: "遅い本文" };
        } else if (u.includes("/api/wiki/herta/fast")) body = { content: "速い本文" };
        else
          body = {
            pages: [
              { slug: "slow", title: "遅いページ" },
              { slug: "fast", title: "速いページ" },
            ],
          };
        return { ok: true, status: 200, text: async () => JSON.stringify(body) };
      }),
    );
    const root = document.createElement("div");
    await loadWiki(root);
    root.querySelector('[data-slug="slow"]').click();
    root.querySelector('[data-slug="fast"]').click();
    await new Promise((r) => setTimeout(r, 60));
    expect(root.querySelector(".wiki-body").textContent).toContain("速い本文");
    expect(root.querySelector(".wiki-body").textContent).not.toContain("遅い本文");
    expect(root.querySelector(".wiki-title").textContent).toBe("速いページ");
  });
});

