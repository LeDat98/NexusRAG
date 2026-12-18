/**
 * Markdown editing rules of the composer (08 §14). Cases are written with the
 * selection in the text: «selected» or ‸ for a caret, before and after.
 */
import { describe, expect, it } from "vitest";
import {
  applyEdit, asUrl, continueList, type Edit, inOpenFence, makeLink, pasteLink, toggleCode, toggleWrap,
} from "./mdedit";

/** "a «b» c" → value "a b c", selection [2, 3]; "a‸b" → caret at 1. */
function parse(marked: string): [string, number, number] {
  const caret = marked.indexOf("‸");
  if (caret >= 0) return [marked.replace("‸", ""), caret, caret];
  const s = marked.indexOf("«");
  const e = marked.indexOf("»") - 1;
  return [marked.replace("«", "").replace("»", ""), s, e];
}

function show(value: string, ed: Edit | null): string | null {
  if (!ed) return null;
  const v = applyEdit(value, ed);
  if (ed.selStart === ed.selEnd) return v.slice(0, ed.selStart) + "‸" + v.slice(ed.selStart);
  return v.slice(0, ed.selStart) + "«" + v.slice(ed.selStart, ed.selEnd) + "»" + v.slice(ed.selEnd);
}

const run = (f: (v: string, s: number, e: number) => Edit | null, marked: string) => {
  const [v, s, e] = parse(marked);
  return show(v, f(v, s, e));
};

describe("bold and italic", () => {
  const bold = (v: string, s: number, e: number) => toggleWrap(v, s, e, "**");
  const italic = (v: string, s: number, e: number) => toggleWrap(v, s, e, "_");

  it.each([
    ["wraps the selection and keeps it selected", "Q3 «revenue» by region", "Q3 **«revenue»** by region"],
    ["inserts a pair with the caret inside", "Q3 ‸", "Q3 **‸**"],
    ["removes an empty pair", "Q3 **‸**", "Q3 ‸"],
    ["unwraps marks inside the selection", "Q3 «**revenue**» x", "Q3 «revenue» x"],
    ["unwraps marks just outside the selection", "Q3 **«revenue»** x", "Q3 «revenue» x"],
    ["keeps edge spaces outside the marks", "Q3« revenue »x", "Q3 **«revenue»** x"],
    ["wraps several words and lines", "«a b\nc»", "**«a b\nc»**"],
    ["a selection of only spaces gets a pair after it", "a« »b", "a **‸**b"],
    ["works at the start of the text", "«Q3» rev", "**«Q3»** rev"],
    ["works at the end of the text", "rev «Q3»", "rev **«Q3»**"],
    ["keeps Vietnamese text whole", "Lợi «nhuận» năm", "Lợi **«nhuận»** năm"],
  ])("bold %s", (_n, input, out) => {
    expect(run(bold, input)).toBe(out);
  });

  it("italic uses underscores and toggles off the same way", () => {
    expect(run(italic, "a «b» c")).toBe("a _«b»_ c");
    expect(run(italic, "a _«b»_ c")).toBe("a «b» c");
    expect(run(italic, "a «_b_» c")).toBe("a «b» c");
  });

  it("bold does not take italic marks off, nor the other way round", () => {
    expect(run(bold, "a _«b»_ c")).toBe("a _**«b»**_ c");
    expect(run(italic, "a **«b»** c")).toBe("a **_«b»_** c");
  });

  it("a lone mark is not mistaken for a pair", () => {
    expect(run(bold, "«**»")).toBe("**«**»**");
    expect(run(bold, "x **‸ y")).toBe("x ****‸** y");
  });
});

describe("code", () => {
  it.each([
    ["inline code for a selection on one line", "run «npm test» now", "run `«npm test»` now"],
    ["a pair of backticks with nothing selected", "run ‸", "run `‸`"],
    ["unwraps inline code", "run `«npm test»` now", "run «npm test» now"],
    ["a block for a selection over lines, on lines of its own", "See:«a = 1\nb = 2»", "See:\n```\n«a = 1\nb = 2»\n```"],
    ["no extra blank lines when already on its own lines", "See:\n«a\nb»\nok", "See:\n```\n«a\nb»\n```\nok"],
    ["a trailing newline of the selection is not kept inside", "«a\nb\n»", "```\n«a\nb»\n```"],
    ["unfences a fenced selection", "«```\na\nb\n```»", "«a\nb»"],
    ["unfences a block with a language", "«```py\nx\n```»", "«x»"],
  ])("%s", (_n, input, out) => {
    expect(run(toggleCode, input)).toBe(out);
  });
});

describe("links", () => {
  it.each([
    ["links the selection and selects url to type over", "see «the memo» now", "see [the memo](«url») now"],
    ["a selected URL becomes the target, caret in the text", "see «https://x.test/a» now", "see [‸](https://x.test/a) now"],
    ["nothing selected: empty text, caret in the brackets", "see ‸", "see [‸](url)"],
    ["a selection over lines keeps its text selected", "«a\nb»", "[«a\nb»](url)"],
  ])("%s", (_n, input, out) => {
    expect(run(makeLink, input)).toBe(out);
  });

  it("asUrl takes one http(s) URL only", () => {
    expect(asUrl(" https://x.test/a?b=1#c ")).toBe("https://x.test/a?b=1#c");
    expect(asUrl("http://x.test")).toBe("http://x.test");
    expect(asUrl("javascript:alert(1)")).toBeNull();
    expect(asUrl("ftp://x.test")).toBeNull();
    expect(asUrl("see https://x.test")).toBeNull();
    expect(asUrl("https://x.test and more")).toBeNull();
    expect(asUrl("")).toBeNull();
  });
});

describe("pasting a URL over a selection", () => {
  const paste = (clip: string) => (v: string, s: number, e: number) => pasteLink(v, s, e, clip);

  it("links the selected text and puts the caret after the link", () => {
    expect(run(paste("https://x.test/m"), "read «the memo» first")).toBe("read [the memo](https://x.test/m)‸ first");
  });

  it.each([
    ["nothing selected", "read ‸ first", "https://x.test/m"],
    ["the clipboard is not a URL", "read «the memo» first", "the memo"],
    ["the clipboard is a javascript: link", "read «the memo» first", "javascript:alert(1)"],
    ["the selection is itself a URL", "«https://old.test»", "https://x.test"],
    ["the selection spans lines", "«a\nb»", "https://x.test"],
    ["the selection is inline code", "«`x`»", "https://x.test"],
    ["the selection is inside a code block", "```\n«a»\n```", "https://x.test"],
  ])("pastes normally when %s", (_n, input, clip) => {
    expect(run(paste(clip), input)).toBeNull();
  });
});

describe("continuing lists and quotes on Shift+Enter", () => {
  it.each([
    ["a dash item", "- revenue‸", "- revenue\n- ‸"],
    ["a star item", "* a‸", "* a\n* ‸"],
    ["a plus item", "+ a‸", "+ a\n+ ‸"],
    ["a numbered item counts up", "1. a‸", "1. a\n2. ‸"],
    ["a numbered item with a parenthesis", "9) a‸", "9) a\n10) ‸"],
    ["an indented item keeps its indent", "- a\n  - b‸", "- a\n  - b\n  - ‸"],
    ["a checked task starts the next one unchecked", "- [x] done‸", "- [x] done\n- [ ] ‸"],
    ["an open task", "- [ ] open‸", "- [ ] open\n- [ ] ‸"],
    ["a quote", "> a‸", "> a\n> ‸"],
    ["a nested quote", "> > a‸", "> > a\n> > ‸"],
    ["a quote without a space", ">a‸", ">a\n> ‸"],
    ["the caret in the middle of an item splits it", "- rev‸enue", "- rev\n- ‸enue"],
    ["the item is not the last line", "- a‸\nnext", "- a\n- ‸\nnext"],
  ])("continues %s", (_n, input, out) => {
    expect(run(continueList, input)).toBe(out);
  });

  it.each([
    ["an empty dash item", "- a\n- ‸", "- a\n‸"],
    ["an empty numbered item", "1. a\n2. ‸", "1. a\n‸"],
    ["an empty task", "- [ ] ‸", "‸"],
    ["an empty quote line", "> a\n> ‸", "> a\n‸"],
  ])("ends the list on %s", (_n, input, out) => {
    expect(run(continueList, input)).toBe(out);
  });

  it.each([
    ["a plain line", "revenue‸"],
    ["a selection", "- «a»"],
    ["the caret inside the marker", "-‸ a"],
    ["a dash without a space (not a list)", "-a‸"],
    ["a list item inside a code block", "```\n- a‸"],
    ["a number that is not a list", "2024 revenue‸"],
  ])("leaves Shift+Enter alone on %s", (_n, input) => {
    expect(run(continueList, input)).toBeNull();
  });
});

describe("open code blocks", () => {
  const at = (marked: string) => {
    const [v, s] = parse(marked);
    return inOpenFence(v, s);
  };

  it.each([
    ["inside a block", "```\nselect 1‸", true],
    ["at the end of an opening line", "```sql‸", true],
    ["at the end of an opening line with tildes", "~~~‸", true],
    ["on the closing line", "```\nselect 1\n```‸", false],
    ["after a closed block", "```\na\n```\nnow‸", false],
    ["in plain text", "revenue‸", false],
    ["in a second open block", "```\na\n```\n```\nb‸", true],
    ["inline backticks are not a block", "use ```x``` here‸", false],
    ["a longer fence needs a long enough close", "````\na\n```\nb‸", true],
    ["tildes do not close backticks", "```\na\n~~~\nb‸", true],
    ["a fence with text after it does not close", "```\na\n``` not a close\nb‸", true],
    ["a close may have trailing spaces", "```\na\n```  \nb‸", false],
    ["an opening line with text after the caret", "```‸sql", false],
    ["indented by up to three spaces", "   ```\na‸", true],
    ["indented by four is code, not a fence", "    ```\na‸", false],
  ])("%s → %s", (_n, input, want) => {
    expect(at(input)).toBe(want);
  });
});
