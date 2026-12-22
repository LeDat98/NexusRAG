// @vitest-environment jsdom
/** The chat screen honours the person's preferences (08 §11, criterion 8):
 *  with suggested questions off, no suggestion API is called and none show;
 *  with skill offers off, no offer is fetched; with Tab completion off, Tab
 *  does nothing. With everything on, the same screen does fetch them. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { api } from "@/lib/api";
import { ChatPage } from "./pages";
import { usePrefs, UI_DEFAULTS, type UiPrefs } from "./prefs";

vi.mock("@/lib/api", async () => {
  const real = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ApiError: real.ApiError, BASE_URL: "/api/v1", authHeaders: () => ({}), toApiError: real.toApiError,
    api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn(), delete: vi.fn(), getText: vi.fn() },
  };
});
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), warning: vi.fn() }) }));
const get = api.get as unknown as ReturnType<typeof vi.fn>;

const SUGGESTION = { text: "What is the notice period?", basis: { document_id: 1, doc_name: "MSA", page_no: 2, heading: "", chunk_index: 0 }, rank: 1, relevance: 0.9 };

function serve() {
  get.mockImplementation(async (path: string) => {
    if (path.startsWith("/rag/chat/2/history"))
      return {
        chat: { id: 5, title: "Contracts", created_at: "", updated_at: "" },
        messages: [
          { message_id: "u-1", role: "user", content: "How long is the term?" },
          { message_id: "m-1", role: "assistant", content: "Three years.", sources: [], suggestions: null,
            usage: { model: "claude-sonnet-5-5", input_tokens: 1000, output_tokens: 50, cost_usd: 0.004, billing: "paid" } },
        ],
      };
    if (path === "/documents/workspace/2") return [{ id: 1, status: "indexed", display_name: "MSA", original_filename: "msa.pdf", updated_at: "" }];
    if (path === "/workspaces/2/models") return null; // no model button
    if (path === "/workspaces") return [{ id: 2, name: "Contracts", document_count: 1 }];
    if (path.includes("/messages/m-1/suggestions")) return { suggestions: [SUGGESTION] };
    if (path.includes("/suggestions/starters")) return { suggestions: [SUGGESTION] };
    if (path.includes("/skills/suggestion")) return { suggestion: { id: 3, why: "repeated", chats: 3, name: "term-check", description: "d", instructions: "i" } };
    if (path === "/workspaces/2/skills") return { skills: [] };
    if (path === "/rag/chat/2/prompts") return { saved: [{ id: 1, text: "Three years term summary please", title: null, all_workspaces: false }], frequent: [] };
    if (path === "/workspaces/2/budget") return { model: { provider: "anthropic", model: "claude-sonnet-5-5", billing: "paid", price: null }, limits: [], blocked: false, resets_at: "", unpriced_requests: 0, thresholds: { notice: 0.5, warn: 0.8 } };
    if (path.startsWith("/rag/chat/2/chats")) return { chats: [] };
    return {};
  });
}

function wrap(ui: Partial<UiPrefs>, chatId: number | null = 5) {
  usePrefs.setState({ loaded: true, ui: { ...UI_DEFAULTS, ...ui } });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <div className="v2"><ChatPage ws={2} chatId={chatId} /></div>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const called = (part: string) => get.mock.calls.some(([p]) => (p as string).includes(part));

beforeEach(() => {
  serve();
  localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("preferences in the chat screen", () => {
  it("with everything on, follow-ups and the skill offer are fetched and shown", async () => {
    wrap({});
    expect((await screen.findAllByText("What is the notice period?")).length).toBeGreaterThan(0);
    await waitFor(() => expect(called("/skills/suggestion")).toBe(true));
    expect(called("/messages/m-1/suggestions")).toBe(true);
    expect(document.querySelector(".usage")).not.toBeNull();
  });

  it("suggested questions off: no follow-up request, nothing shown", async () => {
    wrap({ followups: false });
    await screen.findByText("Three years.");
    await waitFor(() => expect(called("/skills/suggestion")).toBe(true));
    expect(called("/suggestions")).toBe(false);
    expect(screen.queryByText("What is the notice period?")).toBeNull();
  });

  it("suggested questions off on a new chat: no starters request", async () => {
    wrap({ followups: false }, null);
    await waitFor(() => expect(called("/documents/workspace/2")).toBe(true));
    await new Promise((r) => setTimeout(r, 30));
    expect(called("/suggestions/starters")).toBe(false);
  });

  it("starters are fetched on a new chat when on", async () => {
    wrap({}, null);
    await waitFor(() => expect(called("/suggestions/starters")).toBe(true));
  });

  it("skill offers off: no offer request", async () => {
    wrap({ skill_offers: false });
    expect((await screen.findAllByText("What is the notice period?")).length).toBeGreaterThan(0);
    expect(called("/skills/suggestion")).toBe(false);
  });

  it("cost line off: the answer shows no usage line", async () => {
    wrap({ usage_line: false });
    await screen.findByText("Three years.");
    expect(document.querySelector(".usage")).toBeNull();
  });

  it("Tab completion on: Tab takes the suggestion; off: Tab leaves the text alone", async () => {
    wrap({});
    await screen.findAllByText("What is the notice period?");
    const box = screen.getByRole("textbox");
    await userEvent.type(box, "What");
    await waitFor(() => expect(document.querySelector(".cghost")).not.toBeNull());
    await userEvent.keyboard("{Tab}");
    expect((box as HTMLTextAreaElement).value).toBe("What is the notice period?");
    cleanup();
    serve();
    wrap({ tab_complete: false });
    await screen.findAllByText("What is the notice period?");
    const box2 = screen.getByRole("textbox");
    await userEvent.type(box2, "What");
    expect(document.querySelector(".cghost")).toBeNull();
    await userEvent.keyboard("{Tab}");
    expect((box2 as HTMLTextAreaElement).value).toBe("What");
  });
});
