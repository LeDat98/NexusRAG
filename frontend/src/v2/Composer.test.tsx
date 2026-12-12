// @vitest-environment jsdom
/** Composer Tab completion (08 §F1): what the ghost offers and when Tab, Esc and Enter act. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Composer } from "./Composer";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } }));

const SUGG = ["What was the operating margin in 2024?", "Why did Europe grow more slowly in 2024?"];

function setup(props: Partial<React.ComponentProps<typeof Composer>> = {}, onParentKey = vi.fn()) {
  const onSend = vi.fn();
  const all = { ws: 1, placeholder: "Ask about your documents", running: false, onSend, onStop: vi.fn(),
    completions: SUGG, ...props };
  const qc = new QueryClient();
  const ui = (p: typeof all) => (
    <QueryClientProvider client={qc}>
      <div onKeyDown={onParentKey}><Composer {...p} /></div>
    </QueryClientProvider>
  );
  const r = render(ui(all));
  const box = screen.getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement;
  return { box, onSend, onParentKey, rerender: (p: Partial<typeof all>) => r.rerender(ui({ ...all, ...p })) };
}

const ghost = () => document.querySelector(".cghost");
const ghostText = () => ghost()?.textContent?.replace(/Tab$/, "") ?? null;

beforeEach(() => localStorage.clear());
afterEach(cleanup);

describe("Composer ghost completion", () => {
  it("offers the first suggestion on an empty composer instead of the placeholder", () => {
    const { box } = setup();
    expect(ghostText()).toBe(SUGG[0]);
    expect(ghost()?.getAttribute("aria-hidden")).not.toBeNull();
    expect(box.placeholder).toBe("");
    const desc = document.getElementById(box.getAttribute("aria-describedby")!);
    expect(desc?.textContent).toBe(`Suggested question: “${SUGG[0]}” Press Tab to use it.`);
  });

  it("Tab on an empty composer takes the suggestion, without sending it", async () => {
    const { box, onSend } = setup();
    await userEvent.click(box);
    await userEvent.keyboard("{Tab}");
    expect(box.value).toBe(SUGG[0]);
    expect(document.activeElement).toBe(box);       // Tab did not move focus away
    expect(ghost()).toBeNull();                      // nothing left to complete
    expect(onSend).not.toHaveBeenCalled();
  });

  it("completes a typed prefix in any case and keeps what was typed", async () => {
    const { box } = setup();
    await userEvent.type(box, "WHY d");
    expect(ghostText()).toBe("WHY did Europe grow more slowly in 2024?");
    await userEvent.keyboard("{Tab}");
    expect(box.value).toBe("WHY did Europe grow more slowly in 2024?");
  });

  it("keeps Vietnamese text and diacritics when completing", async () => {
    const vi_ = ["Lợi nhuận sau thuế năm 2024 là bao nhiêu?", "Quy định nghỉ phép năm ra sao?"];
    const { box } = setup({ completions: vi_ });
    await userEvent.type(box, "quy đ");
    await userEvent.keyboard("{Tab}");
    expect(box.value).toBe("quy định nghỉ phép năm ra sao?");
  });

  it("does not complete when the caret is not at the end", async () => {
    const { box } = setup();
    await userEvent.type(box, "Why d");
    box.setSelectionRange(1, 1);
    fireEvent.keyDown(box, { key: "Tab" });
    expect(box.value).toBe("Why d");
  });

  it("leaves Shift+Tab to the browser", () => {
    const { box } = setup();
    const ev = fireEvent.keyDown(box, { key: "Tab", shiftKey: true });
    expect(ev).toBe(true);                           // not prevented
    expect(box.value).toBe("");
  });

  it("shows nothing for text no suggestion starts with, and Tab then does nothing", async () => {
    const { box } = setup();
    await userEvent.type(box, "How many");
    expect(ghost()).toBeNull();
    expect(fireEvent.keyDown(box, { key: "Tab" })).toBe(true);
    expect(box.value).toBe("How many");
  });

  it("Esc hides the ghost and stops there; typing brings it back", async () => {
    const parent = vi.fn();
    const { box } = setup({}, parent);
    await userEvent.type(box, "Why");
    await userEvent.keyboard("{Escape}");
    expect(ghost()).toBeNull();
    expect(box.placeholder).toBe("Ask about your documents");
    expect(parent.mock.calls.some(([e]) => e.key === "Escape")).toBe(false);   // a dialog would not close
    expect(fireEvent.keyDown(box, { key: "Tab" })).toBe(true);
    await userEvent.type(box, " d");
    expect(ghostText()).toBe("Why did Europe grow more slowly in 2024?");
  });

  it("lets Esc through when no ghost is shown", async () => {
    const parent = vi.fn();
    const { box } = setup({ completions: [] }, parent);
    await userEvent.click(box);
    await userEvent.keyboard("{Escape}");
    expect(parent.mock.calls.some(([e]) => e.key === "Escape")).toBe(true);
  });

  it("hides suggestions while an answer is running or the composer is disabled", () => {
    const { box, rerender } = setup({ running: true });
    expect(ghost()).toBeNull();
    expect(box.placeholder).toBe("Ask about your documents");
    expect(box.getAttribute("aria-describedby")).toBeNull();
    rerender({ running: false, disabled: true });
    expect(ghost()).toBeNull();
    rerender({ running: false, disabled: false });
    expect(ghostText()).toBe(SUGG[0]);
  });

  it("follows new completions as they arrive", () => {
    const { rerender } = setup({ completions: [] });
    expect(ghost()).toBeNull();
    rerender({ completions: [SUGG[1]] });
    expect(ghostText()).toBe(SUGG[1]);
  });
});

describe("Composer sending", () => {
  it("Enter sends the typed text, never the ghost", async () => {
    const { box, onSend } = setup();
    await userEvent.click(box);
    await userEvent.keyboard("{Enter}");
    expect(onSend).not.toHaveBeenCalled();           // empty: the suggestion is only an offer
    await userEvent.type(box, "  Why d  {Enter}");
    expect(onSend).toHaveBeenCalledWith("Why d", "Thorough");
    expect(box.value).toBe("");
  });

  it("Tab then Enter sends the completed question in the chosen mode", async () => {
    localStorage.setItem("nexusrag_v2_mode", "Quick");
    const { box, onSend } = setup();
    await userEvent.click(box);
    await userEvent.keyboard("{Tab}{Enter}");
    expect(onSend).toHaveBeenCalledWith(SUGG[0], "Quick");
  });

  it("Shift+Enter adds a line and Enter while composing (IME) does not send", async () => {
    const { box, onSend } = setup({ completions: [] });
    await userEvent.type(box, "Lợi nhuận{Shift>}{Enter}{/Shift}");
    expect(box.value).toBe("Lợi nhuận\n");
    act(() => { fireEvent.keyDown(box, { key: "Enter", isComposing: true }); });
    expect(onSend).not.toHaveBeenCalled();
  });

  it("does not send while running", async () => {
    const { box, onSend } = setup({ running: true });
    await userEvent.type(box, "Why{Enter}");
    expect(onSend).not.toHaveBeenCalled();
  });
});
