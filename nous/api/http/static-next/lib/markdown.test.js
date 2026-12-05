/* Markdown レンダラの固定。**ここが XSS の閉じ込め先**なので、
 * 「ノードとして正しい」だけでなく「危険な属性が付かない」ことも固定する。
 */
import { highlight, renderMarkdown, renderInline, safeHref } from "./markdown.js";

// 断片を div に詰めて querySelector できるようにする。
function mount(src) {
  const host = document.createElement("div");
  host.append(renderMarkdown(src));
  return host;
}

describe("safeHref", () => {
  it("http/https/mailto と相対を通す", () => {
    expect(safeHref("https://example.com/a")).toBe("https://example.com/a");
    expect(safeHref("/next/tabs")).toBe("/next/tabs");
    expect(safeHref("#anchor")).toBe("#anchor");
    expect(safeHref("mailto:a@b.c")).toBe("mailto:a@b.c");
  });

  it("javascript: を制御文字混じりでも弾く", () => {
    expect(safeHref("javascript:alert(1)")).toBeNull();
    expect(safeHref("java\tscript:alert(1)")).toBeNull();
    expect(safeHref("  JaVaScRiPt:alert(1)")).toBeNull();
    expect(safeHref("data:text/html,<script>")).toBeNull();
    expect(safeHref("vbscript:msgbox")).toBeNull();
  });

  it("スキーム無しの相対は通さない（基準 URL 次第で化ける）", () => {
    expect(safeHref("foo/bar")).toBeNull();
  });
});

describe("renderInline", () => {
  it("コード・強調・打消・リンクをノードにする", () => {
    const span = renderInline("`a` **b** *c* ~~d~~ [e](https://x.y/)");
    expect(span.querySelector("code.md-code").textContent).toBe("a");
    expect(span.querySelector("strong").textContent).toBe("b");
    expect(span.querySelector("em").textContent).toBe("c");
    expect(span.querySelector("del").textContent).toBe("d");
    const a = span.querySelector("a");
    expect(a.getAttribute("href")).toBe("https://x.y/");
    expect(a.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it("リンクは md-a（next.css の .md-a が色を持つ）", () => {
    const span = renderInline("[e](https://x.y/)");
    expect(span.querySelector("a.md-a")).not.toBeNull();
  });

  it("javascript: リンクはリンクにせず文字だけ残す", () => {
    const span = renderInline("[押す](javascript:alert(1))");
    expect(span.querySelector("a")).toBeNull();
    expect(span.textContent).toContain("押す");
  });

  it("HTML タグはテキストとして出る（要素にならない）", () => {
    const span = renderInline('<img src=x onerror="alert(1)">');
    expect(span.querySelector("img")).toBeNull();
    expect(span.textContent).toBe('<img src=x onerror="alert(1)">');
  });
});

describe("renderMarkdown", () => {
  it("見出し・段落・リスト・引用・水平線", () => {
    const host = mount("# 題\n\n本文\n\n- 一\n- 二\n\n> 引用\n\n---");
    expect(host.querySelector("h1").textContent).toBe("題");
    expect(host.querySelector("p.md-p").textContent).toBe("本文");
    expect([...host.querySelectorAll("li")].map((n) => n.textContent)).toEqual(["一", "二"]);
    expect(host.querySelector("blockquote").textContent).toBe("引用");
    expect(host.querySelector("hr")).not.toBeNull();
  });

  it("番号付きリストと入れ子", () => {
    const host = mount("1. 一\n2. 二\n   - 子");
    expect(host.querySelector("ol")).not.toBeNull();
    expect(host.querySelector("ol > li > ul > li").textContent).toBe("子");
  });

  it("表を th/td にする（区切り行の位置揃えも読む）", () => {
    const host = mount("| a | b |\n| :-: | --: |\n| 1 | 2 |");
    const th = host.querySelectorAll("th");
    expect([...th].map((n) => n.textContent)).toEqual(["a", "b"]);
    expect(th[0].style.textAlign).toBe("center");
    expect(th[1].style.textAlign).toBe("right");
    expect([...host.querySelectorAll("td")].map((n) => n.textContent)).toEqual(["1", "2"]);
  });

  it("| を含むだけの段落を表にしてしまわない", () => {
    const host = mount("a | b は表ではない");
    expect(host.querySelector("table")).toBeNull();
    expect(host.querySelector("p.md-p").textContent).toBe("a | b は表ではない");
  });

  it("フェンスコードは pre>code で、閉じ忘れでも中身を失わない", () => {
    const host = mount("```py\ndef f():\n    return 1\n```");
    expect(host.querySelector("pre.md-pre").className).toContain("lang-py");
    expect(host.querySelector("pre code").textContent).toBe("def f():\n    return 1");
    const open = mount("```js\nconst a = 1;");
    expect(open.querySelector("pre code").textContent).toBe("const a = 1;");
  });

  it("フェンス内の # を見出しとして拾わない", () => {
    const host = mount("```\n# not a heading\n```");
    expect(host.querySelector("h1")).toBeNull();
  });

  it("HTML ブロックを生で通さない", () => {
    const host = mount('<div onclick="alert(1)">x</div>');
    expect(host.querySelector("div[onclick]")).toBeNull();
    expect(host.querySelector("p.md-p").textContent).toContain("<div");
  });
});

describe("highlight", () => {
  it("キーワード・文字列・数値・行頭コメントに印を付ける", () => {
    const nodes = highlight('# 注\ndef f(x):\n    return "s" + 1', "py");
    const host = document.createElement("div");
    for (const n of nodes) host.append(n);
    expect(host.querySelector(".hl-comment").textContent.trimEnd()).toBe("# 注");
    expect(host.querySelectorAll(".hl-kw").length).toBeGreaterThan(0);
    expect(host.querySelector(".hl-str").textContent).toBe('"s"');
    expect(host.querySelector(".hl-num").textContent).toBe("1");
  });

  it("未知の言語は素のテキスト1つ", () => {
    const nodes = highlight("anything", "cobol");
    expect(nodes).toHaveLength(1);
    expect(nodes[0].nodeType).toBe(3);
  });

  it("文字列中の # をコメント扱いしない", () => {
    const nodes = highlight('x = "a#b"', "py");
    const host = document.createElement("div");
    for (const n of nodes) host.append(n);
    expect(host.querySelector(".hl-comment")).toBeNull();
    expect(host.textContent).toContain("a#b");
  });
});
