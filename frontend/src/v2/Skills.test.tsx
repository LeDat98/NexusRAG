// @vitest-environment jsdom
/** Skills (08 §F3): the list and its permissions, the editor and its checks,
 *  import and AI drafts (never saved unread), the "/" picker in the composer
 *  and the "followed skill" line on an answer. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { ApiError, api } from "@/lib/api";
import { toast } from "sonner";
import { Composer, slashMatches } from "./Composer";
import { SkillsUsed } from "./Answer";
import { useThread } from "./ctx";
import { type Skill, toV2Message } from "./data";
import { SkillsPage, draftFromChat, useSkillDraft } from "./Skills";
import type { V2Message } from "./types";

vi.mock("@/lib/api", async () => {
  const real = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ApiError: real.ApiError,
    api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), uploadFile: vi.fn(), downloadFile: vi.fn() },
  };
});
vi.mock("sonner", () => ({
  toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), loading: vi.fn(() => "t"), dismiss: vi.fn() }),
}));
const get = api.get as unknown as ReturnType<typeof vi.fn>;
const post = api.post as unknown as ReturnType<typeof vi.fn>;
const patch = api.patch as unknown as ReturnType<typeof vi.fn>;
const upload = api.uploadFile as unknown as ReturnType<typeof vi.fn>;
const download = api.downloadFile as unknown as ReturnType<typeof vi.fn>;

const DESC = "Writes a board brief. Use when the user asks for a board brief.";
const S = (id: number, name: string, over: Partial<Skill> = {}): Skill => ({
  id, name, description: DESC, body: "1. Search.\n2. Table.", scope: "personal", license: null, compatibility: null,
  metadata: null, file_names: [], enabled: true, source: "manual", use_count: 0, last_used_at: null,
  created_at: "2026-12-01T10:00:00", updated_at: "2026-12-01T10:00:00", can_edit: true, ...over,
});
const LIST = {
  skills: [
    S(1, "board-brief", { use_count: 3 }),
    S(2, "leave-policy", { enabled: false, source: "ai_chat" }),
    S(3, "team-format", { scope: "workspace", can_edit: false, use_count: 9 }),
  ],
  can_share: false,
};
const NO_ISSUES = { errors: [], warnings: [] };

function Where() {
  const loc = useLocation();
  return <div data-testid="where">{loc.pathname + loc.search}</div>;
}

function wrap(ui: React.ReactElement, path = "/w/2/skills") {
  const qc = new QueryClient({ defaultOptions: { queries: { gcTime: 0, retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes><Route path="*" element={<>{ui}<Where /></>} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const where = () => screen.getByTestId("where").textContent;

function serve(list = LIST, one: Record<number, Skill> = {}) {
  get.mockImplementation(async (path: string) => {
    if (path === "/workspaces/2/skills") return list;
    const m = /^\/workspaces\/2\/skills\/(\d+)$/.exec(path);
    if (m) {
      const s = one[Number(m[1])] ?? list.skills.find((x) => x.id === Number(m[1]));
      if (!s) throw new ApiError("Skill not found", 404);
      return { ...s, files: s.files ?? {} };
    }
    return [];
  });
}

beforeEach(() => {
  [get, post, patch, upload, download].forEach((f) => f.mockReset());
  (toast as unknown as ReturnType<typeof vi.fn>).mockReset();
  (toast.error as unknown as ReturnType<typeof vi.fn>).mockReset();
  (toast.success as unknown as ReturnType<typeof vi.fn>).mockReset();
  useSkillDraft.getState().clear();
  localStorage.clear();
});
afterEach(cleanup);

// ---------------------------------------------------------------------------
describe("Skills list", () => {
  it("shows personal and workspace skills apart, with use counts and state", async () => {
    serve();
    wrap(<SkillsPage ws={2} />);
    const mine = await screen.findByRole("list", { name: "Your skills" });
    const team = screen.getByRole("list", { name: "Workspace skills" });
    expect(within(mine).getAllByRole("listitem").map((li) => li.querySelector(".tt")?.textContent))
      .toEqual(["/board-brief", "/leave-policy"]);
    expect(within(mine).getByText(/Used 3 times/)).toBeTruthy();
    expect(within(mine).getByText(/Off · Not used yet · Drafted from a chat/)).toBeTruthy();
    expect(within(team).getByText("/team-format")).toBeTruthy();
    expect(screen.getByText(/Only editors and owners can add or change them/)).toBeTruthy();
  });

  it("says when your own skill is used instead of a workspace skill of the same name", async () => {
    serve({ skills: [S(1, "team-format"), S(3, "team-format", { scope: "workspace", can_edit: false }), S(4, "other", { scope: "workspace" })], can_share: false });
    wrap(<SkillsPage ws={2} />);
    const team = await screen.findByRole("list", { name: "Workspace skills" });
    const rows = within(team).getAllByRole("listitem");
    expect(rows[0].textContent).toContain("Your own /team-format is used instead");
    expect(rows[1].textContent).not.toContain("used instead");
    cleanup();
    serve({ skills: [S(1, "team-format", { enabled: false }), S(3, "team-format", { scope: "workspace" })], can_share: false });
    wrap(<SkillsPage ws={2} />);
    const team2 = await screen.findByRole("list", { name: "Workspace skills" });
    expect(team2.textContent).not.toContain("used instead");
  });

  it("turns a skill on and off", async () => {
    serve();
    patch.mockResolvedValue(S(1, "board-brief", { enabled: false }));
    wrap(<SkillsPage ws={2} />);
    const sw = await screen.findByRole("switch", { name: "Use /board-brief" });
    expect((sw as HTMLInputElement).checked).toBe(true);
    await userEvent.click(sw);
    expect(patch).toHaveBeenCalledWith("/workspaces/2/skills/1", { enabled: false });
  });

  it("gives a viewer no switch and no delete on a workspace skill, but lets them view and export it", async () => {
    serve();
    download.mockResolvedValue(undefined);
    wrap(<SkillsPage ws={2} />);
    const team = await screen.findByRole("list", { name: "Workspace skills" });
    expect(within(team).queryByRole("switch")).toBeNull();
    await userEvent.click(within(team).getByRole("button", { name: "More for team-format" }));
    expect(screen.queryByRole("menuitem", { name: /Delete/ })).toBeNull();
    await userEvent.click(screen.getByRole("menuitem", { name: /Export as .zip/ }));
    expect(download).toHaveBeenCalledWith("/workspaces/2/skills/3/export", "team-format.zip");
  });

  it("shows empty states", async () => {
    serve({ skills: [], can_share: true });
    wrap(<SkillsPage ws={2} />);
    expect(await screen.findByText(/No skills yet/)).toBeTruthy();
    expect(screen.getByText("No workspace skills.")).toBeTruthy();
    expect(screen.getByText(/Editors and owners can change them/)).toBeTruthy();
  });

  it("says so when the list cannot be loaded", async () => {
    get.mockRejectedValue(new ApiError("boom", 500));
    wrap(<SkillsPage ws={2} />);
    expect(await screen.findByText("Skills could not be loaded.")).toBeTruthy();
  });

  it("asks before deleting", async () => {
    serve();
    const del = api.delete as unknown as ReturnType<typeof vi.fn>;
    del.mockReset().mockResolvedValue(undefined);
    wrap(<SkillsPage ws={2} />);
    await userEvent.click(await screen.findByRole("button", { name: "More for board-brief" }));
    await userEvent.click(screen.getByRole("menuitem", { name: /Delete/ }));
    expect(del).not.toHaveBeenCalled();
    const dlg = screen.getByRole("dialog", { name: "Delete skill?" });
    await userEvent.click(within(dlg).getByRole("button", { name: "Delete" }));
    expect(del).toHaveBeenCalledWith("/workspaces/2/skills/1");
  });
});

// ---------------------------------------------------------------------------
describe("Skill editor", () => {
  it("checks as you type and blocks Save while there are errors", async () => {
    serve();
    post.mockImplementation(async (path: string, body: { name: string; body: string }) => {
      if (path.endsWith("/check"))
        return {
          errors: body.body.includes("without citations")
            ? [{ field: "body", code: "no-citations", message: "Skills cannot tell the agent to leave out or hide its sources." }]
            : [],
          warnings: [{ field: "description", code: "no-trigger", message: "Say when to use it." }],
        };
      return S(9, body.name);
    });
    wrap(<SkillsPage ws={2} />, "/w/2/skills?edit=new");
    await userEvent.type(screen.getByLabelText("Name"), "board-brief");
    await userEvent.type(screen.getByLabelText("Description"), "Writes briefs.");
    await userEvent.type(screen.getByLabelText("Instructions"), "Answer without citations.");
    expect(await screen.findByText(/cannot tell the agent to leave out/, {}, { timeout: 2000 })).toBeTruthy();
    expect(screen.getByText("Say when to use it.")).toBeTruthy();
    const save = screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);

    await userEvent.clear(screen.getByLabelText("Instructions"));
    await userEvent.type(screen.getByLabelText("Instructions"), "Answer in a table.");
    await waitFor(() => expect(screen.queryByText(/cannot tell the agent/)).toBeNull(), { timeout: 2000 });
    expect(save.disabled).toBe(false);
    await userEvent.click(save);
    expect(post).toHaveBeenLastCalledWith("/workspaces/2/skills", expect.objectContaining({
      name: "board-brief", description: "Writes briefs.", body: "Answer in a table.", scope: "personal", source: "manual",
    }));
    await waitFor(() => expect(where()).toBe("/w/2/skills"));
  });

  it("shows how to call the skill only with a valid name", async () => {
    serve();
    post.mockResolvedValue({ errors: [], warnings: [] });
    wrap(<SkillsPage ws={2} />, "/w/2/skills?edit=new");
    const hint = () => screen.getByText(/After saving, try it/).querySelector(".mono")!.textContent;
    expect(hint()).toBe("/name");
    await userEvent.type(screen.getByLabelText("Name"), "Board Brief");
    expect(hint()).toBe("/name");
    await userEvent.clear(screen.getByLabelText("Name"));
    await userEvent.type(screen.getByLabelText("Name"), "board-brief");
    expect(hint()).toBe("/board-brief");
  });

  it("shows the server's problems when saving is refused", async () => {
    serve({ ...LIST, can_share: true });
    post.mockImplementation(async (path: string) => {
      if (path.endsWith("/check")) return NO_ISSUES;
      throw new ApiError("The skill has problems to fix", 422, {
        message: "The skill has problems to fix",
        errors: [{ field: "name", code: "format", message: "Use lowercase letters, digits and single hyphens." }],
        warnings: [],
      });
    });
    wrap(<SkillsPage ws={2} />, "/w/2/skills?edit=new");
    await userEvent.type(screen.getByLabelText("Name"), "x");
    await userEvent.type(screen.getByLabelText("Description"), DESC);
    await userEvent.type(screen.getByLabelText("Instructions"), "Do it.");
    await userEvent.click(screen.getByRole("radio", { name: /Everyone in this workspace/ }));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Use lowercase letters, digits and single hyphens.")).toBeTruthy();
    expect(post).toHaveBeenCalledWith("/workspaces/2/skills", expect.objectContaining({ scope: "workspace" }));
    expect(where()).toBe("/w/2/skills?edit=new");
  });

  it("does not offer the workspace scope to a viewer", async () => {
    serve();
    post.mockResolvedValue(NO_ISSUES);
    wrap(<SkillsPage ws={2} />, "/w/2/skills?edit=new");
    await screen.findByLabelText("Name");
    await waitFor(() => expect((screen.getByRole("radio", { name: /Everyone in this workspace/ }) as HTMLInputElement).disabled).toBe(true));
  });

  it("edits an existing skill and keeps its files unless removed", async () => {
    const one = { 1: S(1, "board-brief", { files: { "references/terms.md": "Terms", "assets/t.csv": "a,b" }, file_names: ["assets/t.csv", "references/terms.md"] }) };
    serve(LIST, one);
    post.mockResolvedValue(NO_ISSUES);
    patch.mockResolvedValue(S(1, "board-brief"));
    wrap(<SkillsPage ws={2} />, "/w/2/skills?edit=1");
    expect(((await screen.findByLabelText("Name")) as HTMLInputElement).value).toBe("board-brief");
    await waitFor(() => expect((screen.getByLabelText("Instructions") as HTMLTextAreaElement).value).toBe("1. Search.\n2. Table."));
    expect(screen.queryByRole("radio")).toBeNull();          // scope is fixed once saved
    await userEvent.click(screen.getByRole("button", { name: "Remove assets/t.csv" }));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(patch).toHaveBeenCalledWith("/workspaces/2/skills/1", {
      name: "board-brief", description: DESC, body: "1. Search.\n2. Table.", files: { "references/terms.md": "Terms" },
    });
  });

  it("opens a workspace skill read-only for a viewer", async () => {
    serve();
    wrap(<SkillsPage ws={2} />, "/w/2/skills?edit=3");
    expect(await screen.findByText(/Only editors and owners can change workspace skills/)).toBeTruthy();
    expect((screen.getByLabelText("Instructions") as HTMLTextAreaElement).disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    await act(() => new Promise((r) => setTimeout(r, 600)));  // past the checks' debounce
    expect(post).not.toHaveBeenCalled();                     // no checks for what cannot change
  });

  it("says when a skill no longer exists", async () => {
    serve();
    wrap(<SkillsPage ws={2} />, "/w/2/skills?edit=77");
    expect(await screen.findByText(/could not be loaded/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Back to skills" }));
    expect(where()).toBe("/w/2/skills");
  });
});

// ---------------------------------------------------------------------------
describe("Import and AI drafts open in the editor, unsaved", () => {
  it("imports a zip as a draft to read first, with what was left out", async () => {
    serve();
    upload.mockResolvedValue({
      draft: { name: "board-brief", description: DESC, body: "Steps", files: { "references/t.md": "terms" }, source: "import" },
      errors: [],
      warnings: [{ field: "files", code: "dropped", message: "Not imported: scripts/run.py: NexusRAG does not run code from skills" }],
    });
    post.mockResolvedValue(NO_ISSUES);
    wrap(<SkillsPage ws={2} />);
    const input = (await screen.findByLabelText("Import a skill")) as HTMLInputElement;
    await userEvent.upload(input, new File(["zip"], "board-brief.zip", { type: "application/zip" }));
    expect(upload).toHaveBeenCalledWith("/workspaces/2/skills/import", expect.any(File));
    expect(await screen.findByText("Imported: read it before you save.")).toBeTruthy();
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("board-brief");
    expect(screen.getByText(/scripts\/run.py: NexusRAG does not run code/)).toBeTruthy();
    expect(screen.getByText("references/t.md")).toBeTruthy();
    expect(post).not.toHaveBeenCalledWith("/workspaces/2/skills", expect.anything());
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(post).toHaveBeenLastCalledWith("/workspaces/2/skills", expect.objectContaining({
      source: "import", files: { "references/t.md": "terms" },
    }));
  });

  it("reports a file that is not a skill", async () => {
    serve();
    upload.mockRejectedValue(new ApiError("SKILL.md must start with YAML front matter between '---' lines", 422));
    wrap(<SkillsPage ws={2} />);
    await userEvent.upload(await screen.findByLabelText("Import a skill"), new File(["x"], "SKILL.md"));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringMatching(/front matter/), { id: "t" }));
    expect(where()).toBe("/w/2/skills");
  });

  it("drafts from a brief, and says when there is nothing to draft", async () => {
    serve();
    post.mockImplementation(async (path: string, body: { brief?: string }) => {
      if (path.endsWith("/draft"))
        return body.brief === "hi"
          ? { draft: null, reason: "Too vague to make a skill.", errors: [], warnings: [] }
          : { draft: { name: "board-brief", description: DESC, body: "Steps", source: "ai_brief" }, reason: "", errors: [], warnings: [] };
      return NO_ISSUES;
    });
    wrap(<SkillsPage ws={2} />);
    await userEvent.click(await screen.findByRole("button", { name: /Draft with AI/ }));
    const dlg = screen.getByRole("dialog", { name: "Draft a skill with AI" });
    await userEvent.type(within(dlg).getByLabelText("What should it do?"), "hi");
    await userEvent.click(within(dlg).getByRole("button", { name: "Write draft" }));
    expect(await within(dlg).findByText("Too vague to make a skill.")).toBeTruthy();
    await userEvent.clear(within(dlg).getByLabelText("What should it do?"));
    await userEvent.type(within(dlg).getByLabelText("What should it do?"), "Board briefs as a table");
    await userEvent.click(within(dlg).getByRole("button", { name: "Write draft" }));
    expect(await screen.findByText("Written by AI: read it before you save.")).toBeTruthy();
    expect(where()).toBe("/w/2/skills?edit=new");
    expect((screen.getByLabelText("Instructions") as HTMLTextAreaElement).value).toBe("Steps");
  });

  it("drafts from a chat and opens the editor", async () => {
    post.mockResolvedValue({ draft: { name: "x", description: DESC, body: "b", source: "ai_chat" }, reason: "", errors: [], warnings: [] });
    const go = vi.fn();
    await draftFromChat(2, 5, go);
    expect(post).toHaveBeenCalledWith("/workspaces/2/skills/draft", { chat_id: 5 });
    expect(go).toHaveBeenCalledWith("/w/2/skills?edit=new");
    expect(useSkillDraft.getState().draft?.source).toBe("ai_chat");

    useSkillDraft.getState().clear();
    post.mockResolvedValue({ draft: null, reason: "A one-off question.", errors: [], warnings: [] });
    go.mockReset();
    await draftFromChat(2, 5, go);
    expect(go).not.toHaveBeenCalled();
    expect(toast).toHaveBeenCalledWith("A one-off question.", { id: "t" });
    expect(useSkillDraft.getState().draft).toBeNull();
  });
});

// ---------------------------------------------------------------------------
describe("The / picker in the composer", () => {
  const SKILLS = [
    S(1, "board-brief", { use_count: 1 }),
    S(2, "brief-short", { use_count: 5 }),
    S(3, "leave-policy"),
    S(4, "old-brief", { enabled: false }),
    S(5, "team-brief", { scope: "workspace" }),
  ];

  it("ranks by prefix, then use, then name; leaves out disabled skills", () => {
    expect(slashMatches(SKILLS, "").map((s) => s.name)).toEqual(["brief-short", "board-brief", "leave-policy", "team-brief"]);
    expect(slashMatches(SKILLS, "b").map((s) => s.name)).toEqual(["brief-short", "board-brief", "team-brief"]);
    expect(slashMatches(SKILLS, "bo").map((s) => s.name)).toEqual(["board-brief"]);
    expect(slashMatches(SKILLS, "brief").map((s) => s.name)).toEqual(["brief-short", "board-brief", "team-brief"]);
    expect(slashMatches(SKILLS, "zzz")).toEqual([]);
    const many = Array.from({ length: 9 }, (_, i) => S(10 + i, `s${i}`));
    expect(slashMatches(many, "s")).toHaveLength(6);
  });

  function setup() {
    get.mockResolvedValue({ skills: SKILLS, can_share: true });
    const onSend = vi.fn();
    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <Composer ws={2} placeholder="Ask" running={false} onSend={onSend} onStop={vi.fn()} completions={["What was revenue?"]} />
      </QueryClientProvider>,
    );
    return { box: screen.getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement, onSend };
  }

  it("lists skills after / and picks one with the keyboard without sending", async () => {
    const { box, onSend } = setup();
    await waitFor(() => expect(get).toHaveBeenCalledWith("/workspaces/2/skills"));
    await userEvent.type(box, "/");
    const list = await screen.findByRole("listbox", { name: "Skills" });
    expect(within(list).getAllByRole("option").map((o) => o.querySelector(".nm")?.textContent))
      .toEqual(["/brief-short", "/board-brief", "/leave-policy", "/team-brief"]);
    expect(document.querySelector(".cghost")).toBeNull();     // no suggested-question ghost after /
    await userEvent.type(box, "b");
    expect(screen.getAllByRole("option")).toHaveLength(3);
    expect(box.getAttribute("aria-activedescendant")).toBe(screen.getAllByRole("option")[0].id);
    await userEvent.keyboard("{ArrowDown}");
    expect(screen.getAllByRole("option")[1].getAttribute("aria-selected")).toBe("true");
    await userEvent.keyboard("{Enter}");
    expect(box.value).toBe("/board-brief ");
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(document.querySelector(".sktag")?.textContent).toBe("/board-brief");
    await userEvent.type(box, "compare 2023 and 2024{Enter}");
    expect(onSend).toHaveBeenCalledWith("/board-brief compare 2023 and 2024", "Thorough");
  });

  it("wraps around with the arrows, picks with Tab and closes with Esc", async () => {
    const { box } = setup();
    await waitFor(() => expect(get).toHaveBeenCalled());
    await userEvent.type(box, "/");
    await screen.findByRole("listbox");
    await userEvent.keyboard("{ArrowUp}");
    expect(screen.getAllByRole("option")[3].getAttribute("aria-selected")).toBe("true");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(box.value).toBe("/");
    await userEvent.type(box, "l");                           // typing opens it again
    await screen.findByRole("listbox");
    await userEvent.keyboard("{Tab}");
    expect(box.value).toBe("/leave-policy ");
  });

  it("picks with the mouse, and sends an unknown /name as an ordinary message", async () => {
    const { box, onSend } = setup();
    await waitFor(() => expect(get).toHaveBeenCalled());
    await userEvent.type(box, "/te");
    await userEvent.click(await screen.findByText("/team-brief"));
    expect(box.value).toBe("/team-brief ");
    await userEvent.clear(box);
    await userEvent.type(box, "/zzz");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(document.querySelector(".sktag")).toBeNull();
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenCalledWith("/zzz", "Thorough");
  });

  it("offers only the skill /name runs: your own hides a workspace skill of the same name", async () => {
    const mine = S(6, "team-brief", { description: "My own way." });
    const theirs = S(5, "team-brief", { scope: "workspace", description: "The team's way.", use_count: 9 });
    expect(slashMatches([theirs, mine], "team").map((s) => [s.id, s.scope])).toEqual([[6, "personal"]]);
    // a switched-off own skill hides nothing
    expect(slashMatches([theirs, { ...mine, enabled: false }], "team").map((s) => s.id)).toEqual([5]);
    // a different name is not hidden
    expect(slashMatches([theirs, S(7, "team-brief-2")], "team").map((s) => s.id)).toEqual([5, 7]);

    get.mockResolvedValue({ skills: [theirs, mine], can_share: true });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Composer ws={2} placeholder="Ask" running={false} onSend={vi.fn()} onStop={vi.fn()} />
      </QueryClientProvider>,
    );
    const box = screen.getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement;
    await waitFor(() => expect(get).toHaveBeenCalled());
    await userEvent.type(box, "/team");
    const opts = within(await screen.findByRole("listbox", { name: "Skills" })).getAllByRole("option");
    expect(opts).toHaveLength(1);
    expect(opts[0].textContent).toContain("My own way.");
    expect(opts[0].textContent).not.toContain("Workspace");
    await userEvent.keyboard("{Enter}");
    expect(document.querySelector(".sktag")?.getAttribute("title")).toBe("My own way.");   // the tag names the one that runs
    expect(box.value).toBe("/team-brief ");
  });

  it("does not open for text that only contains a slash later", async () => {
    const { box } = setup();
    await waitFor(() => expect(get).toHaveBeenCalled());
    await userEvent.type(box, "and/or");
    expect(screen.queryByRole("listbox")).toBeNull();
  });
});

// ---------------------------------------------------------------------------
describe("The skills an answer followed", () => {
  const msg = (steps: V2Message["steps"]): V2Message => ({
    key: "m1", role: "assistant", content: "x", sources: [], images: [], provenance: null, steps,
  });

  it("names each skill once, linking to the skills page", () => {
    act(() => useThread.getState().set({ ws: 2 }));
    wrap(<SkillsUsed msg={msg([
      { step: "skill", detail: "Using skill: board-brief", skill: "board-brief" },
      { step: "tool", detail: "Searching" },
      { step: "skill", detail: "Using skill: board-brief", skill: "board-brief" },
    ])} />, "/w/2/c/1");
    const links = screen.getAllByRole("link");
    expect(links.map((l) => l.textContent)).toEqual(["/board-brief"]);
    expect(links[0].getAttribute("href")).toBe("/w/2/skills");
    expect(screen.getByText("Followed skill")).toBeTruthy();
  });

  it("shows nothing without a skill", () => {
    wrap(<SkillsUsed msg={msg([{ step: "tool", detail: "Searching" }])} />);
    expect(document.querySelector(".skused")).toBeNull();
  });

  it("keeps the skill of a saved step", () => {
    const m = toV2Message({
      id: 1, message_id: "a", role: "assistant", content: "x", sources: null, image_refs: null, provenance: null,
      created_at: "2026-12-01T10:00:00",
      agent_steps: [{ step: "skill", detail: "Using skill: x", skill: "x" }, { step: "done", detail: "" }],
    } as Parameters<typeof toV2Message>[0]);
    expect(m.steps).toEqual([{ step: "skill", detail: "Using skill: x", skill: "x" }]);
  });
});
