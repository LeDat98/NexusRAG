// @vitest-environment jsdom
/** Follow-up and starter lists (08 §F1): when they ask the server, what each state shows. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { Followups, Starters } from "./Suggest";
import type { Suggestion, V2Message } from "./types";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } }));
const get = api.get as unknown as ReturnType<typeof vi.fn>;

const S = (text: string, page: number | null = 3): Suggestion => ({
  text, rank: 1, relevance: 0.9,
  basis: { document_id: 7, doc_name: "Helios annual report", page_no: page, heading: "", chunk_index: 4 },
});
const A = S("Why is Asia-Pacific gross margin the lowest?");
const B = S("Which supplier was qualified for Atlas-8?", null);

const msg = (over: Partial<V2Message> = {}): V2Message => ({
  key: "msg_abc/1", role: "assistant", content: "Asia-Pacific rose 65%.", sources: [], images: [],
  provenance: null, steps: [], ...over,
});

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { gcTime: 0, retryDelay: 0 } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  get.mockReset();
});
afterEach(cleanup);

describe("Followups", () => {
  it("shows suggestions saved with the answer without asking the server", async () => {
    const pick = vi.fn();
    wrap(<Followups ws={2} msg={msg({ suggestions: [A, B] })} onPick={pick} />);
    expect(screen.getByRole("group", { name: "Suggested follow-up questions" })).toBeTruthy();
    expect(screen.getByText("Follow-up questions your documents can answer")).toBeTruthy();
    expect(screen.getByText("Helios annual report · p.3")).toBeTruthy();
    expect(screen.getByText("Helios annual report")).toBeTruthy();         // no page: name only
    expect(screen.getByRole("button", { name: /Atlas-8/ }).title).toBe("Answerable from Helios annual report");
    await userEvent.click(screen.getByRole("button", { name: /Asia-Pacific/ }));
    expect(pick).toHaveBeenCalledWith(A.text);
    expect(get).not.toHaveBeenCalled();
  });

  it("asks once for an answer that has none yet, with a status line while it waits", async () => {
    let resolve!: (v: unknown) => void;
    get.mockReturnValue(new Promise((r) => (resolve = r)));
    wrap(<Followups ws={2} msg={msg({ suggestions: null })} onPick={vi.fn()} />);
    expect((await screen.findByRole("status")).textContent).toContain("Finding follow-up questions");
    expect(get).toHaveBeenCalledWith("/rag/chat/2/messages/msg_abc%2F1/suggestions");   // id is encoded
    resolve({ suggestions: [A] });
    expect(await screen.findByRole("button", { name: /Asia-Pacific/ })).toBeTruthy();
    expect(screen.queryByRole("status")).toBeNull();
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("shows nothing when no question passed the check", async () => {
    get.mockResolvedValue({ suggestions: [] });
    const { container } = wrap(<Followups ws={2} msg={msg()} onPick={vi.fn()} />);
    await vi.waitFor(() => expect(get).toHaveBeenCalled());
    await vi.waitFor(() => expect(screen.queryByRole("status")).toBeNull());
    expect(container.textContent).toBe("");
  });

  it("shows nothing on an error (budget, network) and does not retry", async () => {
    get.mockImplementation(() => Promise.reject(Object.assign(new Error("Monthly budget reached"), { status: 402 })));
    const { container } = wrap(<Followups ws={2} msg={msg()} onPick={vi.fn()} />);
    await vi.waitFor(() => expect(get).toHaveBeenCalled());
    await vi.waitFor(() => expect(screen.queryByRole("status")).toBeNull());
    expect(container.textContent).toBe("");
    await new Promise((r) => setTimeout(r, 50));
    expect(get).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["while it is streaming", { streaming: true }],
    ["after an error", { error: "Provider failed" }],
    ["before it is saved", { key: "live-123" }],
    ["for an empty answer", { content: "" }],
  ])("does not ask %s", async (_, over) => {
    const { container } = wrap(<Followups ws={2} msg={msg({ suggestions: null, ...over })} onPick={vi.fn()} />);
    await new Promise((r) => setTimeout(r, 20));
    expect(get).not.toHaveBeenCalled();
    expect(container.textContent).toBe("");
  });

  it("disables the questions while another answer is running", async () => {
    const pick = vi.fn();
    wrap(<Followups ws={2} msg={msg({ suggestions: [A] })} onPick={pick} disabled />);
    const b = screen.getByRole("button", { name: /Asia-Pacific/ }) as HTMLButtonElement;
    expect(b.disabled).toBe(true);
    await userEvent.click(b);
    expect(pick).not.toHaveBeenCalled();
  });
});

describe("Starters", () => {
  it("does not ask while disabled (a chat is open or there are no documents)", async () => {
    const { container } = wrap(<Starters ws={2} enabled={false} docsVersion="v1" onPick={vi.fn()} />);
    await new Promise((r) => setTimeout(r, 20));
    expect(get).not.toHaveBeenCalled();
    expect(container.textContent).toBe("");
  });

  it("shows placeholders while loading, then the questions", async () => {
    let resolve!: (v: unknown) => void;
    get.mockReturnValue(new Promise((r) => (resolve = r)));
    const pick = vi.fn();
    const { container } = wrap(<Starters ws={2} enabled docsVersion="v1" onPick={pick} />);
    expect(container.querySelector("[aria-busy]")).not.toBeNull();
    expect(container.querySelectorAll(".sk")).toHaveLength(3);
    expect(get).toHaveBeenCalledWith("/rag/chat/2/suggestions/starters");
    resolve({ suggestions: [A, B] });
    await userEvent.click(await screen.findByRole("button", { name: /Atlas-8/ }));
    expect(pick).toHaveBeenCalledWith(B.text);
    expect(screen.getByRole("group", { name: "Suggested questions" })).toBeTruthy();
    expect(container.querySelector("[aria-busy]")).toBeNull();
  });

  it("asks again when the documents change", async () => {
    get.mockResolvedValue({ suggestions: [A] });
    const qc = new QueryClient();
    const ui = (v: string) => (
      <QueryClientProvider client={qc}><Starters ws={2} enabled docsVersion={v} onPick={vi.fn()} /></QueryClientProvider>
    );
    const r = render(ui("v1"));
    await screen.findByRole("button", { name: /Asia-Pacific/ });
    r.rerender(ui("v1"));
    expect(get).toHaveBeenCalledTimes(1);
    r.rerender(ui("v2"));
    await vi.waitFor(() => expect(get).toHaveBeenCalledTimes(2));
  });

  it("shows nothing when the documents offer no checked question", async () => {
    get.mockResolvedValue({ suggestions: [] });
    const { container } = wrap(<Starters ws={2} enabled docsVersion="v1" onPick={vi.fn()} />);
    await vi.waitFor(() => expect(container.querySelector("[aria-busy]")).toBeNull());
    expect(container.textContent).toBe("");
  });
});
