// @vitest-environment jsdom
/** Writing Markdown in the composer (08 §14): shortcuts, paste, lists, code blocks, Preview. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Composer } from "./Composer";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } }));

function setup(props: Partial<React.ComponentProps<typeof Composer>> = {}) {
  const onSend = vi.fn();
  const onParentKey = vi.fn();
  const qc = new QueryClient();
  render(
    <QueryClientProvider client={qc}>
      <div onKeyDown={onParentKey}>
        <Composer ws={1} placeholder="Ask" running={false} onSend={onSend} onStop={vi.fn()} {...props} />
      </div>
    </QueryClientProvider>,
  );
  const box = screen.getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement;
  return { box, onSend, onParentKey };
}

/** Put text in the box and select [s, e] (default: the end). */
function fill(box: HTMLTextAreaElement, text: string, s = text.length, e = s) {
  fireEvent.change(box, { target: { value: text } });
  box.setSelectionRange(s, e);
  fireEvent.select(box);
}

const key = (box: HTMLElement, k: string, opts: Record<string, unknown> = {}) => fireEvent.keyDown(box, { key: k, ...opts });
const sel = (box: HTMLTextAreaElement) => box.value.slice(box.selectionStart, box.selectionEnd);
const note = () => document.querySelector(".cnote")?.textContent ?? "";

beforeEach(() => localStorage.clear());
afterEach(cleanup);

describe("formatting shortcuts", () => {
  it("Ctrl+B bolds the selection, keeps it selected, and a second Ctrl+B takes it off", () => {
    const { box } = setup();
    fill(box, "Q3 revenue by region", 3, 10);
    expect(key(box, "b", { ctrlKey: true })).toBe(false); // handled: the browser's own Ctrl+B does not run
    expect(box.value).toBe("Q3 **revenue** by region");
    expect(sel(box)).toBe("revenue");
    key(box, "b", { ctrlKey: true });
    expect(box.value).toBe("Q3 revenue by region");
    expect(sel(box)).toBe("revenue");
  });

  it("⌘ works as well as Ctrl, and the key's case does not matter", () => {
    const { box } = setup();
    fill(box, "margin", 0, 6);
    key(box, "I", { metaKey: true });
    expect(box.value).toBe("_margin_");
  });

  it("Ctrl+E makes inline code, or a code block over lines", () => {
    const { box } = setup();
    fill(box, "run npm test", 4, 12);
    key(box, "e", { ctrlKey: true });
    expect(box.value).toBe("run `npm test`");
    fill(box, "a = 1\nb = 2", 0, 11);
    key(box, "e", { ctrlKey: true });
    expect(box.value).toBe("```\na = 1\nb = 2\n```");
    expect(sel(box)).toBe("a = 1\nb = 2");
  });

  it("Ctrl+B with nothing selected puts the caret between the marks, ready to type", async () => {
    const { box } = setup();
    fill(box, "Q3 ");
    key(box, "b", { ctrlKey: true });
    expect(box.value).toBe("Q3 ****");
    expect(box.selectionStart).toBe(5);
    expect(box.selectionEnd).toBe(5);
  });

  it("Ctrl+K links selected text and selects url to type over, without opening search", () => {
    const { box, onParentKey } = setup();
    fill(box, "see the memo", 4, 12);
    key(box, "k", { ctrlKey: true });
    expect(box.value).toBe("see [the memo](url)");
    expect(sel(box)).toBe("url");
    expect(onParentKey).not.toHaveBeenCalled(); // the app's ⌘K search did not see it
  });

  it("Ctrl+K with nothing selected is left to the app's search", () => {
    const { box, onParentKey } = setup();
    fill(box, "see the memo");
    key(box, "k", { ctrlKey: true });
    expect(box.value).toBe("see the memo");
    expect(onParentKey).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["Shift", { ctrlKey: true, shiftKey: true }],
    ["Alt", { ctrlKey: true, altKey: true }],
    ["no modifier", {}],
  ])("leaves B alone with %s", (_n, mods) => {
    const { box } = setup();
    fill(box, "abc", 0, 3);
    key(box, "b", mods);
    expect(box.value).toBe("abc");
  });

  it("does not format while an IME is composing", () => {
    const { box } = setup();
    fill(box, "abc", 0, 3);
    key(box, "b", { ctrlKey: true, isComposing: true });
    expect(box.value).toBe("abc");
  });

  it("sends the Markdown as written", () => {
    const { box, onSend } = setup();
    fill(box, "  ## Brief\n- **Q3** revenue\n- `margin`  ");
    key(box, "Enter");
    expect(onSend).toHaveBeenCalledWith("## Brief\n- **Q3** revenue\n- `margin`", "Thorough");
  });
});

describe("pasting a URL", () => {
  const paste = (box: HTMLElement, text: string) =>
    fireEvent.paste(box, { clipboardData: { getData: (t: string) => (t === "text/plain" ? text : "") } });

  it("over selected text links it", () => {
    const { box } = setup();
    fill(box, "read the memo first", 5, 13);
    expect(paste(box, "https://x.test/memo")).toBe(false);
    expect(box.value).toBe("read [the memo](https://x.test/memo) first");
    expect(box.selectionStart).toBe("read [the memo](https://x.test/memo)".length);
  });

  it("pastes normally with nothing selected, or when the clipboard is not a URL", () => {
    const { box } = setup();
    fill(box, "read ");
    expect(paste(box, "https://x.test")).toBe(true);
    fill(box, "read the memo", 5, 13);
    expect(paste(box, "some words")).toBe(true);
    expect(box.value).toBe("read the memo");
  });
});

describe("Shift+Enter in lists", () => {
  it("continues a list with the next number, and ends it on an empty item", () => {
    const { box, onSend } = setup();
    fill(box, "1. revenue");
    expect(key(box, "Enter", { shiftKey: true })).toBe(false);
    expect(box.value).toBe("1. revenue\n2. ");
    expect(box.selectionStart).toBe(box.value.length);
    key(box, "Enter", { shiftKey: true });
    expect(box.value).toBe("1. revenue\n");
    expect(onSend).not.toHaveBeenCalled();
  });

  it("is a plain new line outside a list", () => {
    const { box } = setup();
    fill(box, "revenue");
    expect(key(box, "Enter", { shiftKey: true })).toBe(true); // the browser adds the line
    expect(box.value).toBe("revenue");
  });

  it("does nothing special while an IME is composing", () => {
    const { box } = setup();
    fill(box, "- a");
    expect(key(box, "Enter", { shiftKey: true, isComposing: true })).toBe(true);
    expect(box.value).toBe("- a");
  });
});

describe("code blocks", () => {
  it("Enter adds a line inside an open block, says so, and Ctrl+Enter sends", () => {
    const { box, onSend } = setup();
    fill(box, "Explain:\n```sql\nselect 1");
    expect(note()).toBe("In a code block · Enter adds a line · Ctrl+Enter sends");
    expect(key(box, "Enter")).toBe(true); // not prevented: the browser adds the line
    expect(onSend).not.toHaveBeenCalled();
    key(box, "Enter", { ctrlKey: true });
    expect(onSend).toHaveBeenCalledWith("Explain:\n```sql\nselect 1", "Thorough");
  });

  it("Enter at the end of an opening line starts the block instead of sending", () => {
    const { box, onSend } = setup();
    fill(box, "```py");
    key(box, "Enter");
    expect(onSend).not.toHaveBeenCalled();
  });

  it("Enter sends again once the block is closed, and the note goes", () => {
    const { box, onSend } = setup();
    fill(box, "```\nselect 1\n```");
    expect(note()).toBe("");
    key(box, "Enter");
    expect(onSend).toHaveBeenCalledWith("```\nselect 1\n```", "Thorough");
  });

  it("the note follows the caret, not the end of the text", () => {
    const { box } = setup();
    fill(box, "```\na\n```\nafter", 5); // caret in "a", inside the block
    expect(note()).toContain("In a code block");
    box.setSelectionRange(14, 14);
    fireEvent.select(box);
    expect(note()).toBe("");
  });

  it("the note sits in a status region so screen readers hear it", () => {
    setup();
    expect(document.querySelector(".cnote")?.getAttribute("role")).toBe("status");
  });

  it("⌘ is named on a Mac", () => {
    const spy = vi.spyOn(navigator, "platform", "get").mockReturnValue("MacIntel");
    const { box } = setup();
    fill(box, "```\nx");
    expect(note()).toBe("In a code block · Enter adds a line · ⌘+Enter sends");
    spy.mockRestore();
  });
});

describe("Preview", () => {
  const button = () => screen.getByRole("button", { name: "Preview" });

  it("is off and disabled while the box is empty", () => {
    setup();
    expect((button() as HTMLButtonElement).disabled).toBe(true);
    expect(button().getAttribute("aria-pressed")).toBe("false");
    expect(button().getAttribute("title")).toContain("Ctrl+B bold");
  });

  it("shows the question as it will appear, and Esc goes back to writing", async () => {
    const { box } = setup({ completions: ["What was Q3 revenue?"] });
    fill(box, "**Q3** vs <b>Q4</b>\n- a");
    await userEvent.click(button());
    expect(button().getAttribute("aria-pressed")).toBe("true");
    const region = screen.getByRole("region", { name: "Preview of your message" });
    expect(region.querySelector("strong")?.textContent).toBe("Q3");
    expect(region.querySelector("b")).toBeNull(); // HTML stays text here too
    expect(region.querySelector("li")?.textContent).toBe("a");
    expect(box.hidden).toBe(true);
    expect(document.querySelector(".cghost")).toBeNull(); // no completion over the preview
    region.focus();
    await act(async () => {
      key(region, "Escape");
      await new Promise((r) => requestAnimationFrame(() => r(null)));
    });
    expect(screen.queryByRole("region", { name: "Preview of your message" })).toBeNull();
    expect(box.hidden).toBe(false);
    expect(document.activeElement).toBe(box);
    expect(box.selectionStart).toBe(box.value.length);
    expect(button().getAttribute("aria-pressed")).toBe("false");
  });

  it("the button toggles it off too, and sending closes it", async () => {
    const { box, onSend } = setup();
    fill(box, "**x**");
    await userEvent.click(button());
    await userEvent.click(button());
    expect(screen.queryByRole("region", { name: "Preview of your message" })).toBeNull();
    await userEvent.click(button());
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onSend).toHaveBeenCalledWith("**x**", "Thorough");
    expect(screen.queryByRole("region", { name: "Preview of your message" })).toBeNull();
    expect((button() as HTMLButtonElement).disabled).toBe(true);
  });
});
