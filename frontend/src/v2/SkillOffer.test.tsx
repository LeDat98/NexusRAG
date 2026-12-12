// @vitest-environment jsdom
/** The skill offer under an answer (08 F3.5): when it asks the server, what it
 *  says, "Make a skill" opens an unsaved draft, "Not now" is final. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { ApiError, api } from "@/lib/api";
import { toast } from "sonner";
import { SkillOffer } from "./Suggest";
import { useSkillDraft } from "./Skills";
import type { SkillSuggestion } from "./data";
import type { V2Message } from "./types";

vi.mock("@/lib/api", async () => {
  const real = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ApiError: real.ApiError, api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } };
});
vi.mock("sonner", () => ({
  toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), loading: vi.fn(() => "t"), dismiss: vi.fn() }),
}));
const get = api.get as unknown as ReturnType<typeof vi.fn>;
const post = api.post as unknown as ReturnType<typeof vi.fn>;

const LASTING: SkillSuggestion = { id: 41, wish: "Table with columns Metric, 2023, 2024, Change", why: "lasting", chats: 1 };
const REPEATED: SkillSuggestion = { id: 42, wish: "Start each point with the article number", why: "repeated", chats: 3 };
const DRAFT = { name: "yoy-table", description: "Compares years. Use when years are compared.", body: "1. Table.",
  source: "ai_chat" };

const msg = (over: Partial<V2Message> = {}): V2Message => ({
  key: "msg_abc/1", role: "assistant", content: "Revenue rose.", sources: [], images: [], provenance: null, steps: [],
  ...over,
});

let where = "";
function Where() {
  const l = useLocation();
  where = l.pathname + l.search;
  return null;
}

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retryDelay: 0 } } });
  const out = render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/w/2/chat/5"]}>
        <Routes><Route path="*" element={<>{ui}<Where /></>} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...out, qc };
}

beforeEach(() => {
  get.mockReset();
  post.mockReset();
  vi.mocked(toast).mockClear();
  vi.mocked(toast.error).mockClear();
  useSkillDraft.getState().clear();
  where = "";
});
afterEach(cleanup);

describe("SkillOffer", () => {
  it("asks about a saved answer once, with its id encoded, and says why", async () => {
    get.mockResolvedValue({ message_id: "msg_abc/1", suggestion: LASTING });
    wrap(<SkillOffer ws={2} msg={msg()} />);
    const card = await screen.findByRole("region", { name: "Skill suggestion" });
    expect(card.textContent).toContain(`Make “${LASTING.wish}” a skill?`);
    expect(card.textContent).toContain("You asked for this from now on.");
    expect(get).toHaveBeenCalledWith("/workspaces/2/skills/suggestion?message_id=msg_abc%2F1");
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("names how many chats a repeated wish came from", async () => {
    get.mockResolvedValue({ suggestion: REPEATED });
    wrap(<SkillOffer ws={2} msg={msg()} />);
    expect((await screen.findByRole("region")).textContent).toContain("You have asked for this in 3 chats.");
  });

  it.each([
    ["a streaming answer", { streaming: true }],
    ["a live answer not saved yet", { key: "live-7" }],
    ["a failed answer", { error: "boom" }],
    ["an empty answer", { content: "" }],
    ["a question", { role: "user" as const }],
  ])("does not ask about %s", async (_, over) => {
    const { container } = wrap(<SkillOffer ws={2} msg={msg(over)} />);
    await new Promise((r) => setTimeout(r, 20));
    expect(get).not.toHaveBeenCalled();
    expect(container.textContent).toBe("");
  });

  it("shows nothing when there is nothing to offer, or on an error, and does not retry", async () => {
    get.mockResolvedValue({ suggestion: null });
    const { container } = wrap(<SkillOffer ws={2} msg={msg()} />);
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1));
    expect(container.textContent).toBe("");
    cleanup();
    get.mockReset();
    get.mockRejectedValue(new ApiError("Monthly budget reached", 402));
    const second = wrap(<SkillOffer ws={2} msg={msg({ key: "msg_abc/2" })} />);
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 30));
    expect(second.container.textContent).toBe("");
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("Make a skill drafts from the suggestion and opens the editor, unsaved", async () => {
    get.mockResolvedValue({ suggestion: LASTING });
    let resolve!: (v: unknown) => void;
    post.mockReturnValue(new Promise((r) => (resolve = r)));
    wrap(<SkillOffer ws={2} msg={msg()} />);
    await userEvent.click(await screen.findByRole("button", { name: "Make a skill" }));
    expect(post).toHaveBeenCalledWith("/workspaces/2/skills/draft", { suggestion_id: 41 });
    expect(toast.loading).toHaveBeenCalledWith("Writing the skill…");
    // no double drafts while the model writes
    expect((screen.getByRole("button", { name: "Make a skill" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Not now" }) as HTMLButtonElement).disabled).toBe(true);
    resolve({ draft: DRAFT, reason: "", errors: [], warnings: [] });
    await waitFor(() => expect(where).toBe("/w/2/skills?edit=new"));
    expect(useSkillDraft.getState().draft).toEqual(DRAFT);
    expect(post).toHaveBeenCalledTimes(1);
    expect(post.mock.calls.some(([u]) => String(u).endsWith("/workspaces/2/skills"))).toBe(false);   // never saved
  });

  it("hides the card when the model finds nothing reusable, and says why", async () => {
    get.mockResolvedValue({ suggestion: LASTING });
    post.mockResolvedValue({ draft: null, reason: "A one-off request.", errors: [], warnings: [] });
    wrap(<SkillOffer ws={2} msg={msg()} />);
    await userEvent.click(await screen.findByRole("button", { name: "Make a skill" }));
    await waitFor(() => expect(screen.queryByRole("region")).toBeNull());
    expect(toast).toHaveBeenCalledWith("A one-off request.", { id: "t" });
    expect(where).toBe("/w/2/chat/5");
  });

  it("keeps the card when the draft fails, so it can be tried again", async () => {
    get.mockResolvedValue({ suggestion: LASTING });
    post.mockRejectedValue(new ApiError("The model could not write a draft; try again", 502));
    wrap(<SkillOffer ws={2} msg={msg()} />);
    await userEvent.click(await screen.findByRole("button", { name: "Make a skill" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    const again = screen.getByRole("button", { name: "Make a skill" }) as HTMLButtonElement;
    expect(again.disabled).toBe(false);
    expect(where).toBe("/w/2/chat/5");
  });

  it("Not now hides the card at once and tells the server", async () => {
    get.mockResolvedValue({ suggestion: LASTING });
    post.mockResolvedValue({ dismissed: 41 });
    const { qc } = wrap(<SkillOffer ws={2} msg={msg()} />);
    await userEvent.click(await screen.findByRole("button", { name: "Not now" }));
    expect(screen.queryByRole("region")).toBeNull();
    expect(post).toHaveBeenCalledWith("/workspaces/2/skills/suggestions/41/dismiss", {});
    // the answer is not asked about again in this session
    expect(qc.getQueryData(["v2", "skill-suggestion", 2, "msg_abc/1"])).toBeNull();
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("brings the card back when Not now could not be saved", async () => {
    get.mockResolvedValue({ suggestion: LASTING });
    post.mockRejectedValue(new ApiError("Server error", 500));
    wrap(<SkillOffer ws={2} msg={msg()} />);
    await userEvent.click(await screen.findByRole("button", { name: "Not now" }));
    expect(await screen.findByRole("region")).toBeTruthy();
    expect(toast.error).toHaveBeenCalledWith("Server error");
  });

  it("does not draft while an answer is being written", async () => {
    get.mockResolvedValue({ suggestion: LASTING });
    wrap(<SkillOffer ws={2} msg={msg()} disabled />);
    const make = (await screen.findByRole("button", { name: "Make a skill" })) as HTMLButtonElement;
    expect(make.disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Not now" }) as HTMLButtonElement).disabled).toBe(false);
  });
});
