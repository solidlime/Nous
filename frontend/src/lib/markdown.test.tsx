import { describe, it, expect, vi } from "vitest";
import { render } from "preact";
import { safeHref, renderMarkdown, renderInline, extractToc } from "./markdown";

function mount(vnode: unknown): HTMLDivElement {
  const host = document.createElement("div");
  render(vnode as never, host);
  return host;
}

describe("safeHref", () => {
  it("allows https, mailto, and root-relative", () => {
    expect(safeHref("https://example.com/a")).toBe("https://example.com/a");
    expect(safeHref("/next/tabs")).toBe("/next/tabs");
    expect(safeHref("#anchor")).toBe("#anchor");
    expect(safeHref("mailto:a@b.c")).toBe("mailto:a@b.c");
  });

  it("rejects dangerous schemes including with control chars", () => {
    expect(safeHref("javascript:alert(1)")).toBeNull();
    expect(safeHref("java\tscript:alert(1)")).toBeNull();
    expect(safeHref("  JaVaScRiPt:alert(1)")).toBeNull();
    expect(safeHref("data:text/html,<script>")).toBeNull();
    expect(safeHref("vbscript:msgbox")).toBeNull();
    expect(safeHref("file:///etc/passwd")).toBeNull();
  });

  it("rejects protocol-relative // and scheme-less relative", () => {
    expect(safeHref("//evil.example/x")).toBeNull();
    expect(safeHref("  //evil.example/x")).toBeNull();
    expect(safeHref("foo/bar")).toBeNull();
  });
});

describe("renderMarkdown", () => {
  it("renders raw HTML as text (no elements, XSS safe)", () => {
    const host = mount(renderMarkdown('<img src=x onerror="alert(1)"><script>alert(1)</script>'));
    expect(host.querySelector("img")).toBeNull();
    expect(host.querySelector("script")).toBeNull();
    expect(host.textContent).toContain('<img src=x onerror="alert(1)">');
  });

  it("drops javascript: links but keeps the label", () => {
    const host = mount(renderInline("[押す](javascript:alert(1))"));
    expect(host.querySelector("a")).toBeNull();
    expect(host.textContent).toContain("押す");
  });

  it("rejects double-slash link hrefs", () => {
    const host = mount(renderInline("[x](//evil.example/a)"));
    expect(host.querySelector("a")).toBeNull();
  });

  it("adds rel=noopener on external links", () => {
    const host = mount(renderInline("[e](https://x.y/)"));
    const a = host.querySelector("a.md-a")!;
    expect(a.getAttribute("href")).toBe("https://x.y/");
    expect(a.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it("splits a paragraph at a horizontal rule", () => {
    const host = mount(renderMarkdown("above\n---\nbelow"));
    const p = [...host.querySelectorAll("p.md-p")].map((n) => n.textContent);
    expect(p).toEqual(["above", "below"]);
    expect(host.querySelector("hr.md-hr")).not.toBeNull();
  });

  it("renders tables with alignment", () => {
    const host = mount(renderMarkdown("| a | b |\n| --- | ---: |\n| 1 | 2 |"));
    expect(host.querySelector("table.md-table")).not.toBeNull();
    expect(host.querySelector("th")!.textContent).toBe("a");
    const tds = host.querySelectorAll("tbody td");
    expect(tds.length).toBe(2);
    expect((tds[1] as HTMLElement).style.textAlign).toBe("right");
  });

  it("renders nested lists", () => {
    const host = mount(renderMarkdown("- a\n  - b\n- c"));
    const outer = host.querySelector("ul.md-list")!;
    expect(outer.children.length).toBe(2);
    expect(outer.querySelector("li ul li")!.textContent).toBe("b");
  });

  it("highlights fenced code and keeps the language label", () => {
    const host = mount(renderMarkdown("```py\ndef f():\n    return 1\n```"));
    expect(host.querySelector("pre.md-pre.lang-py")).not.toBeNull();
    expect(host.querySelector(".hl-kw")!.textContent).toBe("def");
    expect(host.querySelector(".md-lang")!.textContent).toBe("py");
  });

  it("renders inline code, bold, italic and strikethrough", () => {
    const host = mount(renderInline("`a` **b** *c* ~~d~~"));
    expect(host.querySelector("code.md-code")!.textContent).toBe("a");
    expect(host.querySelector("strong")!.textContent).toBe("b");
    expect(host.querySelector("em")!.textContent).toBe("c");
    expect(host.querySelector("del")!.textContent).toBe("d");
  });

  it("renders wikilinks as buttons with alias and title lookup", () => {
    const onWikiLink = vi.fn();
    const host = mount(
      renderMarkdown("see [[slug|Alias]] and [[other]]", {
        onWikiLink,
        titleFor: (s) => (s === "other" ? "Other Title" : ""),
      }),
    );
    const links = host.querySelectorAll("button.wiki-link");
    expect(links.length).toBe(2);
    expect(links[0].textContent).toBe("Alias");
    expect(links[0].getAttribute("data-slug")).toBe("slug");
    expect(links[1].textContent).toBe("Other Title");
    (links[0] as HTMLButtonElement).click();
    expect(onWikiLink).toHaveBeenCalledWith("slug");
  });

  it("extractToc matches rendered heading ids", () => {
    const src = "# One\n\ntext\n\n## Two\n";
    const toc = extractToc(src);
    expect(toc).toEqual([
      { id: "md-sec-1", level: 1, text: "One" },
      { id: "md-sec-2", level: 2, text: "Two" },
    ]);
    const host = mount(renderMarkdown(src));
    expect(host.querySelector("h1")!.id).toBe("md-sec-1");
    expect(host.querySelector("h2")!.id).toBe("md-sec-2");
  });
});
