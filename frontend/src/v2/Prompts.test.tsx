// @vitest-environment jsdom
/** Prompt library (08 §F2): saving from a question, the new-chat lists, the
 *  library page, the palette and the composer hand-off. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { api } from "@/lib/api";
import { Composer } from "./Composer";
import type { FrequentQuestion, PromptLibrary, SavedPrompt } from "./data";
import { completionList, normKey, useDraft } from "./library";
import { Palette } from "./Palette";
import { LibraryStrip, PromptsPage, SaveToggle } from "./Prompts";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } }));
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), loading: vi.fn() }) }));
const get = api.get as unknown as ReturnType<typeof vi.fn>;
const post = api.post as unknown as ReturnType<typeof vi.fn>;
const del = api.delete as unknown as ReturnType<typeof vi.fn>;

const P = (id: number, text: string, over: Partial<SavedPrompt> = {}): SavedPrompt => ({
  id, text, title: null, all_workspaces: false, use_count: 0, last_used_at: null, created_at: "2026-12-01T10:00:00", ...over,
});
const F = (id: number, text: string, count: number, over: Partial<FrequentQuestion> = {}): FrequentQuestion => ({
  id, text, count, variants: 1, last_asked: "2026-12-10T10:00:00", saved: false, ...over,
});
const LIB: PromptLibrary = {
  saved: [P(1, "Summarize the Helios annual report"), P(2, "List open risks with sources", { title: "Risks", all_workspaces: true, use_count: 3 })],
  frequent: [F(10, "What was Helios revenue in 2024?", 4, { variants: 3 }), F(11, "Who founded Helios?", 2, { saved: true })],
  pending: 0,
};

function Where() {
  const loc = useLocation();
  return <div data-testid="where">{loc.pathname}</div>;
}

function wrap(ui: React.ReactElement, path = "/w/2/prompts") {
  const qc = new QueryClient({ defaultOptions: { queries: { gcTime: 0, retryDelay: 0 } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes><Route path="*" element={<>{ui}<Where /></>} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const library = (lib: PromptLibrary = LIB) =>
  get.mockImplementation(async (path: string) => {
    if (path === "/rag/chat/2/prompts") return lib;
    return [];
  });

beforeEach(() => {
  get.mockReset();
  post.mockReset();
  del.mockReset();
  useDraft.getState().clear();
});
afterEach(cleanup);

describe("normKey and completions", () => {
  it("matches the server's key: case, diacritics, punctuation and spacing ignored", () => {
    expect(normKey("Nghỉ phép năm  được bao nhiêu ngày?")).toBe("nghi phep nam duoc bao nhieu ngay");
    expect(normKey("Đà Nẵng")).toBe("da nang");
    expect(normKey("What was Helios' revenue in 2024?!")).toBe("what was helios revenue in 2024");
    expect(normKey("revenue 2023")).not.toBe(normKey("revenue 2024"));
  });

  it("puts suggestions first, then saved prompts, then frequent questions, each once", () => {
    const lib: PromptLibrary = { ...LIB, frequent: [...LIB.frequent, F(12, "summarize the helios annual report!", 2)] };
    expect(completionList(["Why did Europe grow?"], lib)).toEqual([
      "Why did Europe grow?", "Summarize the Helios annual report", "List open risks with sources",
      "What was Helios revenue in 2024?", "Who founded Helios?",
    ]);
    expect(completionList([], undefined)).toEqual([]);
  });
});

describe("SaveToggle", () => {
  it("saves a question that is not saved yet", async () => {
    library();
    post.mockResolvedValue(P(3, "How many employees does Helios have?"));
    wrap(<SaveToggle ws={2} text="How many employees does Helios have?" />);
    const b = await screen.findByRole("button", { name: "Save as a prompt" });
    expect(b.getAttribute("aria-pressed")).toBe("false");
    await userEvent.click(b);
    expect(post).toHaveBeenCalledWith("/rag/chat/2/prompts", { text: "How many employees does Helios have?" });
  });

  it("shows a saved question as saved (same key) and removes it on click", async () => {
    library();
    del.mockResolvedValue(undefined);
    wrap(<SaveToggle ws={2} text="summarize the Helios annual report." />);
    const b = await screen.findByRole("button", { name: "Remove from saved prompts" });
    expect(b.getAttribute("aria-pressed")).toBe("true");
    await userEvent.click(b);
    expect(del).toHaveBeenCalledWith("/rag/chat/2/prompts/1");
    expect(post).not.toHaveBeenCalled();
  });
});

describe("LibraryStrip on a new chat", () => {
  it("asks a frequent question at once and puts a saved prompt in the composer", async () => {
    library();
    post.mockResolvedValue(P(2, "x"));
    const ask = vi.fn();
    wrap(<LibraryStrip ws={2} onAsk={ask} />, "/w/2");
    const often = await screen.findByRole("group", { name: "Questions you ask often" });
    await userEvent.click(within(often).getByRole("button", { name: /Helios revenue/ }));
    expect(ask).toHaveBeenCalledWith("What was Helios revenue in 2024?");

    const saved = screen.getByRole("group", { name: "Your saved prompts" });
    expect(within(saved).getByText("Risks")).toBeTruthy();          // its name, not the text
    expect(within(saved).getByText("All workspaces")).toBeTruthy();
    await userEvent.click(within(saved).getByRole("button", { name: /Risks/ }));
    expect(useDraft.getState().text).toBe("List open risks with sources");
    expect(post).toHaveBeenCalledWith("/rag/chat/2/prompts/2/use");
    expect(ask).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByRole("button", { name: "All prompts" }));
    expect(screen.getByTestId("where").textContent).toBe("/w/2/prompts");
  });

  it("shows nothing when the library is empty", async () => {
    library({ saved: [], frequent: [], pending: 0 });
    const { container } = wrap(<LibraryStrip ws={2} onAsk={vi.fn()} />, "/w/2");
    await waitFor(() => expect(get).toHaveBeenCalled());
    expect(container.querySelector(".lib")).toBeNull();
  });
});

describe("Markdown in the library (08 §14)", () => {
  const MD: PromptLibrary = {
    saved: [P(5, "## Brief\n- **Q3** revenue by `region`")],
    frequent: [F(12, "Compare _Atlas-7_ and [Atlas-9](https://x.test)", 3)],
    pending: 0,
  };

  it("lists prompts as plain words, and uses the Markdown as written", async () => {
    library(MD);
    post.mockResolvedValue(P(5, "x"));
    const ask = vi.fn();
    wrap(<LibraryStrip ws={2} onAsk={ask} />, "/w/2");
    const saved = await screen.findByRole("group", { name: "Your saved prompts" });
    expect(within(saved).getByText("Brief Q3 revenue by region")).toBeTruthy();
    await userEvent.click(within(saved).getByRole("button", { name: /Brief Q3/ }));
    expect(useDraft.getState().text).toBe("## Brief\n- **Q3** revenue by `region`");
    const often = screen.getByRole("group", { name: "Questions you ask often" });
    await userEvent.click(within(often).getByRole("button", { name: /Compare Atlas-7 and Atlas-9/ }));
    expect(ask).toHaveBeenCalledWith("Compare _Atlas-7_ and [Atlas-9](https://x.test)");
  });

  it("the prompts page names them in plain words too", async () => {
    library(MD);
    wrap(<PromptsPage ws={2} />);
    const saved = await screen.findByRole("list", { name: "Saved prompts" });
    expect(within(saved).getByText("Brief Q3 revenue by region")).toBeTruthy();
    expect(within(saved).getByRole("button", { name: "More for Brief Q3 revenue by region" })).toBeTruthy();
    const freq = screen.getByRole("list", { name: "Questions you ask most often" });
    expect(within(freq).getByRole("button", { name: "Save “Compare Atlas-7 and Atlas-9”" })).toBeTruthy();
  });
});

describe("PromptsPage", () => {
  it("lists saved prompts and frequent questions with counts", async () => {
    library({ ...LIB, pending: 2 });
    wrap(<PromptsPage ws={2} />);
    const saved = await screen.findByRole("list", { name: "Saved prompts" });
    expect(within(saved).getAllByRole("listitem")).toHaveLength(2);
    expect(within(saved).getByText("All workspaces · Used 3 times")).toBeTruthy();
    expect(within(saved).getByText("Not used yet")).toBeTruthy();
    const freq = screen.getByRole("list", { name: "Questions you ask most often" });
    expect(within(freq).getByText(/Asked 4 times in 3 wordings/)).toBeTruthy();
    expect(within(freq).getByText(/Asked twice/)).toBeTruthy();
    // a question already saved offers no save button
    expect(within(freq).queryByRole("button", { name: "Save “Who founded Helios?”" })).toBeNull();
    expect(screen.getByText(/2 recent questions are not counted yet/)).toBeTruthy();
  });

  it("uses a saved prompt in a new chat and counts the use", async () => {
    library();
    post.mockResolvedValue(P(1, "x"));
    wrap(<PromptsPage ws={2} />);
    await userEvent.click(await screen.findByRole("button", { name: /^Summarize the Helios annual report/ }));
    expect(post).toHaveBeenCalledWith("/rag/chat/2/prompts/1/use");
    expect(useDraft.getState().text).toBe("Summarize the Helios annual report");
    expect(screen.getByTestId("where").textContent).toBe("/w/2");
  });

  it("saves and forgets a frequent question", async () => {
    library();
    post.mockResolvedValue({});
    wrap(<PromptsPage ws={2} />);
    await userEvent.click(await screen.findByRole("button", { name: "Save “What was Helios revenue in 2024?”" }));
    expect(post).toHaveBeenCalledWith("/rag/chat/2/prompts", { text: "What was Helios revenue in 2024?" });
    await userEvent.click(screen.getByRole("button", { name: "Remove “What was Helios revenue in 2024?” from this list" }));
    expect(post).toHaveBeenCalledWith("/rag/chat/2/prompts/frequent/10/forget");
  });

  it("adds a prompt from the dialog with a name and scope", async () => {
    library();
    post.mockResolvedValue(P(5, "Compare the margins"));
    wrap(<PromptsPage ws={2} />);
    await userEvent.click(await screen.findByRole("button", { name: /New prompt/ }));
    const dlg = screen.getByRole("dialog", { name: "New prompt" });
    const save = within(dlg).getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    await userEvent.type(within(dlg).getByLabelText("Prompt"), "  Compare the margins  ");
    await userEvent.type(within(dlg).getByLabelText(/Name/), "Margins");
    await userEvent.click(within(dlg).getByRole("checkbox"));
    await userEvent.click(save);
    expect(post).toHaveBeenCalledWith("/rag/chat/2/prompts", { text: "Compare the margins", title: "Margins", all_workspaces: true });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("filters saved prompts by name or text", async () => {
    const many = Array.from({ length: 6 }, (_, i) => P(20 + i, `Prompt number ${i}`));
    library({ saved: [...many, P(30, "Board summary", { title: "Board" })], frequent: [], pending: 0 });
    wrap(<PromptsPage ws={2} />);
    await userEvent.type(await screen.findByRole("textbox", { name: "Search prompts" }), "board");
    expect(within(screen.getByRole("list", { name: "Saved prompts" })).getAllByRole("listitem")).toHaveLength(1);
    await userEvent.clear(screen.getByRole("textbox", { name: "Search prompts" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Search prompts" }), "zzz");
    expect(screen.getByText("No prompt matches “zzz”.")).toBeTruthy();
  });

  it("explains empty lists", async () => {
    library({ saved: [], frequent: [], pending: 0 });
    wrap(<PromptsPage ws={2} />);
    expect(await screen.findByText(/No saved prompts yet/)).toBeTruthy();
    expect(screen.getByText("Questions you ask at least twice show up here.")).toBeTruthy();
  });
});

describe("Palette and composer hand-off", () => {
  it("finds a saved prompt by its text and puts it in a new chat's composer", async () => {
    library();
    post.mockResolvedValue(P(2, "x"));
    const close = vi.fn();
    wrap(<Palette ws={2} onClose={close} onOpenDoc={vi.fn()} />, "/w/2/c/9");
    const box = screen.getByRole("textbox", { name: "Search" });
    await userEvent.type(box, "open risks");                       // matches the text under the name "Risks"
    const opt = await screen.findByRole("option", { name: /Risks/ });
    expect(screen.getByText("Saved prompts")).toBeTruthy();
    await userEvent.click(opt);
    expect(useDraft.getState().text).toBe("List open risks with sources");
    expect(post).toHaveBeenCalledWith("/rag/chat/2/prompts/2/use");
    expect(screen.getByTestId("where").textContent).toBe("/w/2");
    expect(close).toHaveBeenCalled();
  });

  it("lists frequent questions with their count", async () => {
    library();
    wrap(<Palette ws={2} onClose={vi.fn()} onOpenDoc={vi.fn()} />, "/w/2");
    expect(await screen.findByText("Frequent questions")).toBeTruthy();
    expect(screen.getByRole("option", { name: /Helios revenue in 2024\?\s*4×/ })).toBeTruthy();
  });

  it("the composer takes a draft, keeps it editable and does not send it", async () => {
    const onSend = vi.fn();
    wrap(<Composer ws={2} placeholder="Ask" running={false} onSend={onSend} onStop={vi.fn()} />, "/w/2");
    const box = screen.getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement;
    act(() => useDraft.getState().put("Summarize the Helios annual report"));
    await waitFor(() => expect(box.value).toBe("Summarize the Helios annual report"));
    expect(useDraft.getState().text).toBeNull();                 // taken once
    expect(document.activeElement).toBe(box);
    expect(onSend).not.toHaveBeenCalled();
    await userEvent.type(box, " for 2024{Enter}");
    expect(onSend).toHaveBeenCalledWith("Summarize the Helios annual report for 2024", "Thorough");
  });

  it("Tab completes a saved prompt from what the user typed", async () => {
    const onSend = vi.fn();
    const completions = completionList(["Why did Europe grow?"], LIB);
    wrap(<Composer ws={2} placeholder="Ask" running={false} onSend={onSend} onStop={vi.fn()} completions={completions} />, "/w/2");
    const box = screen.getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement;
    await userEvent.type(box, "List o");
    await userEvent.keyboard("{Tab}");
    expect(box.value).toBe("List open risks with sources");
  });
});
