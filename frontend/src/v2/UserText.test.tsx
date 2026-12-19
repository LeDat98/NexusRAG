// @vitest-environment jsdom
/** What a person wrote, shown as Markdown (08 §14): layout, line breaks, and safety. */
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render } from "@testing-library/react";
import { remarkAsTyped, safeHref, UserText } from "./UserText";

afterEach(cleanup);

const show = (text: string) => render(<UserText text={text} />).container.querySelector(".utext") as HTMLElement;

describe("plain questions", () => {
  it("keeps every line the person typed", () => {
    const el = show("What was revenue?\nAnd margin?\n\nThanks");
    const ps = el.querySelectorAll("p");
    expect(ps).toHaveLength(2);
    expect(ps[0].querySelectorAll("br")).toHaveLength(1);
    expect(ps[0].textContent).toBe("What was revenue?\nAnd margin?");
    expect(ps[1].textContent).toBe("Thanks");
  });

  it("shows the text unchanged, Vietnamese included", () => {
    expect(show("Lợi nhuận sau thuế năm 2024 là bao nhiêu?").textContent).toBe("Lợi nhuận sau thuế năm 2024 là bao nhiêu?");
  });

  it("reads single dollars as money, not math", () => {
    const el = show("Revenue between $5M and $10M?");
    expect(el.textContent).toBe("Revenue between $5M and $10M?");
    expect(el.querySelector(".katex")).toBeNull();
  });

  it("keeps a /skill prefix as typed", () => {
    expect(show("/board-brief the lidar decision").textContent).toBe("/board-brief the lidar decision");
  });
});

describe("Markdown", () => {
  it("renders emphasis, strikethrough and inline code", () => {
    const el = show("**Q3** vs _Q4_, ~~old~~ and `gross_margin`");
    expect(el.querySelector("strong")?.textContent).toBe("Q3");
    expect(el.querySelector("em")?.textContent).toBe("Q4");
    expect(el.querySelector("del")?.textContent).toBe("old");
    expect(el.querySelector("code")?.textContent).toBe("gross_margin");
  });

  it("renders lists, numbered lists and task lists", () => {
    const el = show("- revenue\n- margin\n\n1. first\n2. second\n\n- [x] done\n- [ ] open");
    const lists = el.querySelectorAll("ul, ol");
    expect([...lists].map((l) => l.tagName)).toEqual(["UL", "OL", "UL"]);
    expect([...lists[0].querySelectorAll("li")].map((li) => li.textContent)).toEqual(["revenue", "margin"]);
    const boxes = [...el.querySelectorAll<HTMLInputElement>("input[type=checkbox]")];
    expect(boxes.map((b) => b.checked)).toEqual([true, false]);
    expect(boxes.every((b) => b.disabled)).toBe(true);
  });

  it("renders a code block on its own lines, with its language", () => {
    const el = show("Explain:\n```python\nfor r in rows:\n    print(r)\n```");
    const code = el.querySelector("pre code") as HTMLElement;
    expect(code.textContent).toBe("for r in rows:\n    print(r)\n");
    expect(code.className).toContain("language-python");
    expect(code.querySelector("br")).toBeNull(); // code keeps its newlines, no breaks added
  });

  it("renders a table in a scroll box", () => {
    const el = show("| Region | 2024 |\n|---|---:|\n| EU | 75.3 |");
    expect(el.querySelector(".tscroll table")).not.toBeNull();
    expect([...el.querySelectorAll("th")].map((t) => t.textContent)).toEqual(["Region", "2024"]);
    expect(el.querySelector("td:last-child")?.getAttribute("style")).toContain("right");
  });

  it("renders quotes and headings, headings no bigger than bold text", () => {
    const el = show("# Brief\n\n> from the memo");
    expect(el.querySelector("h1")).toBeNull();
    expect(el.querySelector("p.uh")?.textContent).toBe("Brief");
    expect(el.querySelector("blockquote")?.textContent?.trim()).toBe("from the memo");
  });

  it("renders $$ math with KaTeX", () => {
    const el = show("$$\nx^2 + 1\n$$");
    expect(el.querySelector(".katex")).not.toBeNull();
  });
});

describe("safety", () => {
  it("shows HTML as text and runs none of it", () => {
    const el = show('What does <img src=x onerror="alert(1)"> do? And <b>this</b>?');
    expect(el.querySelector("img, b, script")).toBeNull();
    expect(el.textContent).toBe('What does <img src=x onerror="alert(1)"> do? And <b>this</b>?');
  });

  it("shows a block of HTML as text", () => {
    const el = show("<div>\n<script>alert(1)</script>\n</div>");
    expect(el.querySelector("div div, script")).toBeNull();
    expect(el.textContent).toContain("<script>alert(1)</script>");
  });

  it("links http(s) and mailto in a new tab without the opener", () => {
    const el = show("[memo](https://x.test/m) and [mail](mailto:a@x.test) and https://auto.test/link");
    const links = [...el.querySelectorAll("a")];
    expect(links.map((a) => a.getAttribute("href"))).toEqual(["https://x.test/m", "mailto:a@x.test", "https://auto.test/link"]);
    for (const a of links) {
      expect(a.getAttribute("target")).toBe("_blank");
      expect(a.getAttribute("rel")).toBe("noopener noreferrer");
    }
  });

  it.each(["javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,x", "vbscript:x", "/relative", "#top", "file:///etc/passwd"])(
    "keeps a %s link as text", (href) => {
      const el = show(`[click](${href})`);
      expect(el.querySelector("a")).toBeNull();
      expect(el.textContent).toBe("click");
    },
  );

  it("never loads an image: it becomes a link with its alt text", () => {
    const el = show("![Q3 chart](https://tracker.test/p.png)");
    expect(el.querySelector("img")).toBeNull();
    const a = el.querySelector("a")!;
    expect(a.textContent).toBe("Image: Q3 chart");
    expect(a.getAttribute("href")).toBe("https://tracker.test/p.png");
    expect(a.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it("an image with an unsafe or no source is just its label", () => {
    expect(show("![x](javascript:alert(1))").querySelector("a, img")).toBeNull();
    expect(show("![](javascript:alert(1))").textContent).toBe("Image: untitled");
  });

  it.each(["/p.png", "irc://x.test/p", "xmpp:a@x.test"])(
    "an image from %s (allowed by react-markdown, not by us) is just its label", (src) => {
      const el = show(`![chart](${src})`);
      expect(el.querySelector("a, img")).toBeNull();
      expect(el.textContent).toBe("Image: chart");
    },
  );

  it("remarkAsTyped turns HTML nodes into text, even where the renderer would not", () => {
    const tree = {
      type: "root",
      children: [
        { type: "html", value: "<script>x</script>" },
        { type: "paragraph", children: [{ type: "text", value: "a\nb" }, { type: "html", value: "<b>" }] },
      ],
    };
    remarkAsTyped()(tree as never);
    expect(tree).toEqual({
      type: "root",
      children: [
        { type: "text", value: "<script>x</script>" },
        { type: "paragraph", children: [{ type: "text", value: "a" }, { type: "break" }, { type: "text", value: "b" }, { type: "text", value: "<b>" }] },
      ],
    });
  });

  it("safeHref allows only http, https and mailto", () => {
    expect(safeHref(" https://a.test ")).toBe("https://a.test");
    expect(safeHref("HTTP://a.test")).toBe("HTTP://a.test");
    expect(safeHref("mailto:x@a.test")).toBe("mailto:x@a.test");
    expect(safeHref("https:a.test")).toBeNull();
    expect(safeHref("javascript:x")).toBeNull();
    expect(safeHref(undefined)).toBeNull();
    expect(safeHref("")).toBeNull();
  });
});
