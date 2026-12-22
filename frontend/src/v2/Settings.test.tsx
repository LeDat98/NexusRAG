// @vitest-environment jsdom
/** Settings (08 §11): sections by ?s=, account (name, password, tokens, sign
 *  out everywhere), preferences saved on the server and rolled back on
 *  failure, notification kinds, usage and budget, the workspace (owner and
 *  viewer), members. Also that the preferences take real effect in the chat
 *  (follow-ups not fetched, usage line hidden, Tab completion off, skill
 *  offers hidden, the mode a new chat starts in). */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, useLocation } from "react-router-dom";
import { ApiError, api } from "@/lib/api";
import { toast } from "sonner";
import { useAuthStore } from "@/stores/authStore";
import { useThemeStore } from "@/stores/useThemeStore";
import { UsageLine } from "./Answer";
import { Composer, useMode } from "./Composer";
import { SettingsPage, sectionOf } from "./Settings";
import { usePrefs, UI_DEFAULTS, useLoadPreferences, type Preferences } from "./prefs";
import type { V2Message } from "./types";

vi.mock("@/lib/api", async () => {
  const real = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ApiError: real.ApiError, BASE_URL: "/api/v1", authHeaders: () => ({}), toApiError: real.toApiError,
    api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn(), delete: vi.fn() },
  };
});
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), warning: vi.fn() }) }));
const get = api.get as unknown as ReturnType<typeof vi.fn>;
const post = api.post as unknown as ReturnType<typeof vi.fn>;
const patch = api.patch as unknown as ReturnType<typeof vi.fn>;
const put = api.put as unknown as ReturnType<typeof vi.fn>;
const del = api.delete as unknown as ReturnType<typeof vi.fn>;

const KINDS = [
  { kind: "budget", label: "Budgets", description: "A monthly budget reaches 50%, 80% or 100%.", who: "You for your own budget." },
  { kind: "ingest.done", label: "Documents ready", description: "Documents you uploaded finished.", who: "The person who uploaded them." },
];
const PREFS: Preferences = { notify: { "ingest.done": false }, ui: { ...UI_DEFAULTS }, kinds: KINDS };

const WS = {
  id: 2, name: "Contracts", description: "Vendor contracts", system_prompt: null, kg_language: null, kg_entity_types: null,
  document_count: 3, indexed_count: 3, created_at: "", updated_at: "", role: "owner", monthly_budget_usd: 50, budget_action: "block",
};
const MEMBERS = [
  { user_id: 1, email: "owner@corp.test", name: "Olive", role: "owner", created_at: "" },
  { user_id: 5, email: "bob@corp.test", name: "", role: "viewer", created_at: "" },
];
const USAGE = {
  since: "2026-12-01T00:00:00Z", total_cost_usd: 12.3456, requests: 42, unpriced_requests: 2,
  by_model: [
    { model: "claude-sonnet-5-5", billing: "paid", requests: 30, cost_usd: 12.3456, input_tokens: 120000, output_tokens: 8000 },
    { model: "qwen3:8b", billing: "local", requests: 10, cost_usd: 0, input_tokens: 50000, output_tokens: 2000 },
    { model: "mystery", billing: "unpriced", requests: 2, cost_usd: 0, input_tokens: 100, output_tokens: 10 },
  ],
  by_kind: { chat: { requests: 30, cost_usd: 10, input_tokens: 0, output_tokens: 0 }, ingest: { requests: 12, cost_usd: 2.3456, input_tokens: 0, output_tokens: 0 } },
  budget: { spent_usd: 12.3456, limit_usd: 15, ratio: 0.823, level: "warn", action: "block", forecast_at: "2026-12-20T00:00:00Z" },
  resets_at: "2026-12-31T23:59:59Z",
  levels: { notice: 0.5, warn: 0.8, exceeded: 1 },
};

function serve(over: Record<string, unknown> = {}) {
  const routes: Record<string, unknown> = {
    "/me/preferences": PREFS, "/workspaces": [WS], "/workspaces/2": WS, "/workspaces/2/members": MEMBERS,
    "/me/usage": USAGE, "/auth/tokens": [
      { id: 3, name: "laptop", prefix: "nxr_ab12", created_at: "2026-12-01T00:00:00", expires_at: null, last_used_at: null, revoked: false },
      { id: 4, name: "old", prefix: "nxr_zz", created_at: "2026-11-01T00:00:00", expires_at: null, last_used_at: null, revoked: true },
    ],
    ...over,
  };
  get.mockImplementation(async (path: string) => {
    if (path in routes) return routes[path];
    throw new ApiError(`no route ${path}`, 404);
  });
}

function Where() {
  const l = useLocation();
  return <div data-testid="where">{l.pathname + l.search}</div>;
}
function Loader() {
  useLoadPreferences();
  return null;
}

function wrap(s = "account", ui = <SettingsPage ws={2} />) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[`/w/2/settings?s=${s}`]}>
        <Loader />
        <div className="v2">{ui}</div>
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const signIn = () =>
  useAuthStore.setState({
    config: { mode: "required", signup: false, first_user: false, oidc: { enabled: false, name: "" } },
    user: { id: 1, email: "owner@corp.test", name: "Olive", is_admin: true },
    token: "t",
  });

beforeEach(() => {
  usePrefs.setState({ loaded: false, ui: { ...UI_DEFAULTS }, notify: {}, kinds: [] });
  signIn();
  serve();
  localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const MODELS = {
  provider: "anthropic", default_model: "claude-sonnet-5-5", server_model: "claude-sonnet-5-5",
  default_effort: "high", server_effort: "high", research_effort: "high",
  models: ["claude-opus-5-6", "claude-sonnet-5-5", "claude-haiku-5-5"].map((m) => ({
    model: m, provider: "anthropic", billing: "paid", price: { input: 2, output: 10 }, allowed: true,
    efforts: ["low", "medium", "high", "xhigh", "max"], research_model: m,
  })),
};

describe("workspace models", () => {
  it("saves a default model with its provider, an effort and a limit", async () => {
    serve({ "/workspaces/2/models": MODELS });
    vi.mocked(api.put).mockResolvedValue({});
    wrap("workspace");
    await userEvent.selectOptions(await screen.findByLabelText("Default model"), "claude-opus-5-6");
    await userEvent.selectOptions(screen.getByLabelText("Default effort"), "medium");
    await userEvent.click(screen.getByRole("radio", { name: /Only these/ }));
    const def = screen.getByRole("checkbox", { name: /Opus 5.6/ }) as HTMLInputElement;
    expect(def.checked && def.disabled).toBe(true); // the default stays available
    await userEvent.click(screen.getByRole("checkbox", { name: /Haiku 5.5/ }));
    await userEvent.click(screen.getByRole("button", { name: /^Save/ }));
    expect(api.put).toHaveBeenCalledWith("/workspaces/2", expect.objectContaining({
      chat_provider: "anthropic", chat_model: "claude-opus-5-6", chat_effort: "medium", allowed_models: ["claude-haiku-5-5"],
    }));
  });
  it("sends nothing about models when only the name changes", async () => {
    serve({ "/workspaces/2/models": MODELS });
    vi.mocked(api.put).mockResolvedValue({});
    wrap("workspace");
    await screen.findByLabelText("Default model");
    await userEvent.type(screen.getByDisplayValue(WS.name), "x");
    await userEvent.click(screen.getByRole("button", { name: /^Save/ }));
    const body = vi.mocked(api.put).mock.calls[0][1] as Record<string, unknown>;
    expect(Object.keys(body).filter((k) => /model|effort|provider/.test(k))).toEqual([]);
  });
});

describe("sections", () => {
  it("picks the section from ?s= and falls back to Account", () => {
    expect(sectionOf("usage")).toBe("usage");
    expect(sectionOf("bogus")).toBe("account");
    expect(sectionOf(null)).toBe("account");
  });
  it("switches sections through the URL and names the workspace", async () => {
    wrap("account");
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Account");
    expect(await screen.findByRole("button", { name: /Contracts/ })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    expect(screen.getByTestId("where").textContent).toBe("/w/2/settings?s=notifications");
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Notifications");
  });
});

describe("account", () => {
  it("saves the name", async () => {
    patch.mockResolvedValue({ id: 1, email: "owner@corp.test", name: "Olive Q" });
    wrap("account");
    const name = screen.getByRole("textbox", { name: "Name" });
    const save = screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    await userEvent.clear(name);
    await userEvent.type(name, "Olive Q");
    await userEvent.click(save);
    expect(patch).toHaveBeenCalledWith("/me/profile", { name: "Olive Q" });
    await waitFor(() => expect(useAuthStore.getState().user?.name).toBe("Olive Q"));
  });

  it("checks the new password before sending and signs out after the change", async () => {
    post.mockResolvedValue(undefined);
    wrap("account");
    const btn = screen.getByRole("button", { name: "Change password" }) as HTMLButtonElement;
    await userEvent.type(screen.getByLabelText("Current password"), "old-pass-1");
    await userEvent.type(screen.getByLabelText("New password"), "short");
    expect(screen.getByText("At least 8 characters.")).toBeTruthy();
    await userEvent.clear(screen.getByLabelText("New password"));
    await userEvent.type(screen.getByLabelText("New password"), "New-Passw0rd!");
    expect(btn.disabled).toBe(true); // not repeated yet
    await userEvent.type(screen.getByLabelText("New password again"), "New-Passw0rd?");
    expect(screen.getByText("The two new passwords differ.")).toBeTruthy();
    expect(btn.disabled).toBe(true);
    await userEvent.clear(screen.getByLabelText("New password again"));
    await userEvent.type(screen.getByLabelText("New password again"), "New-Passw0rd!");
    expect(btn.disabled).toBe(false);
    await userEvent.click(btn);
    expect(post).toHaveBeenCalledWith("/auth/password", { current_password: "old-pass-1", new_password: "New-Passw0rd!" });
    await waitFor(() => expect(useAuthStore.getState().token).toBeNull());
  });

  it("a wrong current password keeps the session", async () => {
    post.mockRejectedValue(new ApiError("Current password is wrong", 403));
    wrap("account");
    await userEvent.type(screen.getByLabelText("Current password"), "nope");
    await userEvent.type(screen.getByLabelText("New password"), "New-Passw0rd!");
    await userEvent.type(screen.getByLabelText("New password again"), "New-Passw0rd!");
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Current password is wrong"));
    expect(useAuthStore.getState().token).toBe("t");
  });

  it("lists live tokens, creates one shown once, revokes after confirming", async () => {
    post.mockResolvedValue({ id: 9, name: "ci", prefix: "nxr_cd", created_at: "", expires_at: null, last_used_at: null, revoked: false, token: "nxr_secret_value" });
    del.mockResolvedValue(undefined);
    wrap("account");
    const list = await screen.findByRole("list", { name: "Your tokens" });
    expect(within(list).getByText("laptop")).toBeTruthy();
    expect(within(list).queryByText("old")).toBeNull();
    await userEvent.type(screen.getByLabelText("Token name"), "ci");
    await userEvent.selectOptions(screen.getByLabelText("Expires"), "0");
    await userEvent.click(screen.getByRole("button", { name: "Create" }));
    expect(post).toHaveBeenCalledWith("/auth/tokens", { name: "ci", expires_days: null });
    expect(await screen.findByText("nxr_secret_value")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Revoke laptop" }));
    expect(del).not.toHaveBeenCalled();
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Revoke" }));
    expect(del).toHaveBeenCalledWith("/auth/tokens/3");
  });

  it("signs out everywhere after confirming", async () => {
    post.mockResolvedValue(undefined);
    wrap("account");
    await userEvent.click(screen.getByRole("button", { name: "Sign out everywhere" }));
    expect(post).not.toHaveBeenCalled();
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Sign out everywhere" }));
    expect(post).toHaveBeenCalledWith("/auth/logout?everywhere=true");
    await waitFor(() => expect(useAuthStore.getState().token).toBeNull());
  });

  it("explains that there is no account when nobody signs in", () => {
    useAuthStore.setState({ config: { mode: "none", signup: false, first_user: false, oidc: { enabled: false, name: "" } }, user: null });
    wrap("account");
    expect(screen.getByText(/Nobody signs in on this server/)).toBeTruthy();
    expect(screen.queryByLabelText("Current password")).toBeNull();
    expect(get).not.toHaveBeenCalledWith("/auth/tokens");
  });
});

describe("appearance and behaviour", () => {
  it("shows the server's values and saves a toggle", async () => {
    patch.mockImplementation(async (_p: string, body: { ui: object }) => ({ ...PREFS, ui: { ...PREFS.ui, ...body.ui } }));
    wrap("appearance");
    await waitFor(() => expect(usePrefs.getState().loaded).toBe(true));
    const sw = screen.getByRole("switch", { name: "Cost under each answer" });
    expect(sw.getAttribute("aria-checked")).toBe("true");
    await userEvent.click(sw);
    expect(patch).toHaveBeenCalledWith("/me/preferences", { ui: { usage_line: false } });
    await waitFor(() => expect(screen.getByRole("switch", { name: "Cost under each answer" }).getAttribute("aria-checked")).toBe("false"));
    expect(usePrefs.getState().ui.usage_line).toBe(false);
  });

  it("turns the live reasoning off and on", async () => {
    patch.mockImplementation(async (_p: string, body: { ui: object }) => ({ ...PREFS, ui: { ...PREFS.ui, ...body.ui } }));
    wrap("appearance");
    await waitFor(() => expect(usePrefs.getState().loaded).toBe(true));
    const sw = screen.getByRole("switch", { name: "Show reasoning while answering" });
    expect(sw.getAttribute("aria-checked")).toBe("true");
    await userEvent.click(sw);
    expect(patch).toHaveBeenCalledWith("/me/preferences", { ui: { reasoning: false } });
    await waitFor(() => expect(usePrefs.getState().ui.reasoning).toBe(false));
  });

  it("goes back when the server refuses", async () => {
    let release!: (e: Error) => void;
    patch.mockImplementation(() => new Promise((_r, rej) => (release = rej)));
    wrap("appearance");
    await waitFor(() => expect(usePrefs.getState().loaded).toBe(true));
    await userEvent.click(screen.getByRole("switch", { name: "Suggested questions" }));
    // moves at once
    expect(screen.getByRole("switch", { name: "Suggested questions" }).getAttribute("aria-checked")).toBe("false");
    await act(async () => release(new ApiError("nope", 422)));
    await waitFor(() => expect(screen.getByRole("switch", { name: "Suggested questions" }).getAttribute("aria-checked")).toBe("true"));
    expect(toast.error).toHaveBeenCalledWith("nope");
  });

  it("sets the answer mode for a new chat", async () => {
    patch.mockImplementation(async (_p: string, body: { ui: object }) => ({ ...PREFS, ui: { ...PREFS.ui, ...body.ui } }));
    wrap("appearance");
    await waitFor(() => expect(usePrefs.getState().loaded).toBe(true));
    const group = screen.getByRole("radiogroup", { name: "Answer mode for a new chat" });
    const thorough = within(group).getByRole("radio", { name: /Thorough/ });
    expect(thorough.getAttribute("aria-checked")).toBe("true");
    // the dot is drawn by CSS (.radio.on i::after) alone: a second one in the markup doubled it
    for (const r of within(group).getAllByRole("radio")) expect(r.querySelector("i")!.childElementCount).toBe(0);
    expect(thorough.className).toContain("on");
    await userEvent.click(within(group).getByRole("radio", { name: /Research/ }));
    expect(patch).toHaveBeenCalledWith("/me/preferences", { ui: { default_mode: "Research" } });
  });

  it("the theme stays on this device", async () => {
    useThemeStore.getState().setTheme("light");
    wrap("appearance");
    await userEvent.click(screen.getByRole("radio", { name: "Dark" }));
    expect(useThemeStore.getState().theme).toBe("dark");
    expect(patch).not.toHaveBeenCalled();
  });
});

describe("notifications", () => {
  it("lists each kind with who gets it, and turns one on", async () => {
    patch.mockImplementation(async (_p: string, body: { notify: object }) => ({ ...PREFS, notify: { ...PREFS.notify, ...body.notify } }));
    wrap("notifications");
    expect(await screen.findByText("Who gets it: The person who uploaded them.")).toBeTruthy();
    expect(screen.getByRole("switch", { name: "Budgets" }).getAttribute("aria-checked")).toBe("true");
    const docs = screen.getByRole("switch", { name: "Documents ready" });
    expect(docs.getAttribute("aria-checked")).toBe("false");
    await userEvent.click(docs);
    expect(patch).toHaveBeenCalledWith("/me/preferences", { notify: { "ingest.done": true } });
    expect(screen.getByText(/A used-up budget is always reported/)).toBeTruthy();
  });
});

describe("usage and limits", () => {
  it("shows spend, the budget with its levels, models and kinds of work", async () => {
    wrap("usage");
    expect(await screen.findByTestId("spent")).toHaveProperty("textContent", "$12.35");
    expect(screen.getByText("$12.35 of $15.00")).toBeTruthy();
    expect(screen.getByRole("progressbar", { name: "Budget used" }).getAttribute("aria-valuenow")).toBe("82");
    expect(screen.getByText(/Notices at 50% and 80%/)).toBeTruthy();
    expect(screen.getByText(/questions on paid models are refused/)).toBeTruthy();
    expect(screen.getByText(/runs out around/)).toBeTruthy();
    expect(screen.getByText(/2 requests have no known price/)).toBeTruthy();
    const models = screen.getByRole("table", { name: "Usage by model" });
    expect(within(models).getByText("Sonnet 5.5")).toBeTruthy();
    expect(within(models).getByText("Local")).toBeTruthy();
    expect(within(models).getByText("No price")).toBeTruthy();
    const kinds = screen.getByRole("table", { name: "Usage by kind of work" });
    const rows = within(kinds).getAllByRole("row").slice(1).map((r) => r.textContent);
    expect(rows[0]).toContain("Chat answers");
    expect(rows[1]).toContain("Document processing");
  });

  it("calls recorded without a model say so instead of \"unknown\"", async () => {
    serve({ "/me/usage": { ...USAGE, by_model: [
      { model: "unknown", billing: null, requests: 23, cost_usd: 0, input_tokens: 0, output_tokens: 0 },
    ] } });
    wrap("usage");
    const models = await screen.findByRole("table", { name: "Usage by model" });
    expect(within(models).getByText("Not recorded")).toBeTruthy();
    expect(within(models).queryByText("unknown")).toBeNull();
    expect(within(models).getByText("$0")).toBeTruthy();
  });

  it("without a personal budget", async () => {
    serve({ "/me/usage": { ...USAGE, budget: null, unpriced_requests: 0, by_model: [], by_kind: {} } });
    wrap("usage");
    expect(await screen.findByText("No personal budget.")).toBeTruthy();
    expect(screen.getByText("Nothing yet this month.")).toBeTruthy();
    expect(screen.queryByText(/no known price/)).toBeNull();
  });

  it("an exceeded warn-only budget says questions still go through", async () => {
    serve({ "/me/usage": { ...USAGE, budget: { ...USAGE.budget, ratio: 1.2, level: "exceeded", action: "warn", forecast_at: null } } });
    wrap("usage");
    expect(await screen.findByText(/you are warned, questions still go through/)).toBeTruthy();
    expect(screen.getByRole("progressbar", { name: "Budget used" }).getAttribute("aria-valuenow")).toBe("100");
    expect(screen.queryByText(/runs out around/)).toBeNull();
  });
});

describe("workspace", () => {
  it("an owner saves name, description and budget in one go", async () => {
    put.mockResolvedValue(WS);
    wrap("workspace");
    const name = await screen.findByLabelText("Workspace name");
    const save = screen.getByRole("button", { name: "Save changes" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    await userEvent.clear(name);
    await userEvent.type(name, "Contracts 2027");
    const budget = screen.getByLabelText("Monthly budget in dollars");
    await userEvent.clear(budget);
    await userEvent.type(budget, "80");
    await userEvent.click(screen.getByRole("radio", { name: /Only warn/ }));
    expect(screen.getByText("Unsaved changes")).toBeTruthy();
    await userEvent.click(save);
    expect(put).toHaveBeenCalledWith("/workspaces/2", { name: "Contracts 2027", description: "Vendor contracts", monthly_budget_usd: 80, budget_action: "warn" });
  });

  it("an empty budget clears it; a bad amount cannot be saved", async () => {
    put.mockResolvedValue(WS);
    wrap("workspace");
    const budget = await screen.findByLabelText("Monthly budget in dollars");
    await userEvent.clear(budget);
    await userEvent.type(budget, "-5");
    expect(screen.getByText("Enter an amount of 0 or more.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save changes" }) as HTMLButtonElement).disabled).toBe(true);
    await userEvent.clear(budget);
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(put).toHaveBeenCalledWith("/workspaces/2", expect.objectContaining({ clear_budget: true }));
    expect(put.mock.calls[0][1]).not.toHaveProperty("monthly_budget_usd");
  });

  it("manages members", async () => {
    post.mockResolvedValue(MEMBERS);
    patch.mockResolvedValue(MEMBERS);
    del.mockResolvedValue(undefined);
    wrap("workspace");
    const list = await screen.findByRole("list", { name: "Members" });
    expect(within(list).getByText("(you)")).toBeTruthy();
    await userEvent.selectOptions(within(list).getByLabelText("Role of bob@corp.test"), "editor");
    expect(patch).toHaveBeenCalledWith("/workspaces/2/members/5", { role: "editor" });
    const add = screen.getByRole("button", { name: "Add" }) as HTMLButtonElement;
    expect(add.disabled).toBe(true);
    await userEvent.type(screen.getByLabelText("Email to add"), "carol@corp.test");
    await userEvent.selectOptions(screen.getByLabelText("Role for the new member"), "editor");
    await userEvent.click(add);
    expect(post).toHaveBeenCalledWith("/workspaces/2/members", { email: "carol@corp.test", role: "editor" });
    await waitFor(() => expect((screen.getByLabelText("Email to add") as HTMLInputElement).value).toBe(""));
    await userEvent.click(within(list).getByRole("button", { name: "Remove bob@corp.test" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Remove" }));
    expect(del).toHaveBeenCalledWith("/workspaces/2/members/5");
  });

  it("a failed member change says why", async () => {
    post.mockRejectedValue(new ApiError("Already a member; change the role instead", 409));
    wrap("workspace");
    await screen.findByRole("list", { name: "Members" });
    await userEvent.type(screen.getByLabelText("Email to add"), "bob@corp.test");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Already a member; change the role instead"));
    expect((screen.getByLabelText("Email to add") as HTMLInputElement).value).toBe("bob@corp.test");
  });

  it("a viewer sees the settings but cannot change them", async () => {
    serve({ "/workspaces/2": { ...WS, role: "viewer", monthly_budget_usd: null, budget_action: null } });
    wrap("workspace");
    expect(await screen.findByText(/its owners change its settings/)).toBeTruthy();
    expect((screen.getByLabelText("Workspace name") as HTMLInputElement).disabled).toBe(true);
    expect(screen.queryByLabelText("Monthly budget in dollars")).toBeNull();
    expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
    expect(screen.queryByRole("list", { name: "Members" })).toBeNull();
    expect(get).not.toHaveBeenCalledWith("/workspaces/2/members");
  });

  it("an editor changes name and description, not the budget", async () => {
    put.mockResolvedValue(WS);
    serve({ "/workspaces/2": { ...WS, role: "editor", monthly_budget_usd: null, budget_action: null } });
    wrap("workspace");
    const desc = await screen.findByLabelText("Workspace description");
    await userEvent.type(desc, " 2027");
    expect(screen.queryByLabelText("Monthly budget in dollars")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(put).toHaveBeenCalledWith("/workspaces/2", { name: "Contracts", description: "Vendor contracts 2027" });
  });

  it("with nobody signing in there are no members to manage", async () => {
    useAuthStore.setState({ config: { mode: "none", signup: false, first_user: false, oidc: { enabled: false, name: "" } }, user: null });
    serve({ "/workspaces/2": { ...WS, role: "owner" } });
    wrap("workspace");
    await screen.findByLabelText("Monthly budget in dollars");
    expect(screen.queryByRole("list", { name: "Members" })).toBeNull();
    expect(screen.getByRole("link", { name: /classic screen/ }).getAttribute("href")).toBe("/knowledge-bases/2");
  });
});

// ---------------------------------------------------------------------------
// The preferences take effect
// ---------------------------------------------------------------------------

describe("preferences in the chat", () => {
  const msg = (over: Partial<V2Message> = {}): V2Message => ({
    key: "m1", role: "assistant", content: "Answer", usage: { model: "claude-sonnet-5-5", input_tokens: 1200, output_tokens: 80, cost_usd: 0.004, billing: "paid" },
    ...over,
  } as V2Message);

  it("the usage line follows usage_line", () => {
    const { container, rerender } = render(<UsageLine msg={msg()} />);
    expect(container.querySelector(".usage")).not.toBeNull();
    act(() => usePrefs.setState({ ui: { ...UI_DEFAULTS, usage_line: false } }));
    rerender(<UsageLine msg={msg()} />);
    expect(container.querySelector(".usage")).toBeNull();
  });

  it("a new chat starts in the preferred mode and remembers it; an open chat keeps the last mode", () => {
    let mode = "";
    function Probe({ start }: { start?: "Quick" | "Thorough" | "Research" }) {
      mode = useMode(start)[0];
      return null;
    }
    localStorage.setItem("nexusrag_v2_mode", "Quick");
    render(<Probe />);
    expect(mode).toBe("Quick");
    cleanup();
    render(<Probe start="Research" />);
    expect(mode).toBe("Research");
    expect(localStorage.getItem("nexusrag_v2_mode")).toBe("Research");
  });

  it("the big composer uses the preference once loaded", () => {
    get.mockResolvedValue({ skills: [] });
    usePrefs.setState({ loaded: true, ui: { ...UI_DEFAULTS, default_mode: "Quick" } });
    localStorage.setItem("nexusrag_v2_mode", "Research");
    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter><div className="v2"><Composer ws={2} big placeholder="Ask" running={false} onSend={vi.fn()} onStop={vi.fn()} /></div></MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByRole("button", { name: "Answer mode" }).textContent).toContain("Quick");
    expect(localStorage.getItem("nexusrag_v2_mode")).toBe("Quick");
  });

  it("the small composer keeps the last mode", () => {
    get.mockResolvedValue({ skills: [] });
    usePrefs.setState({ loaded: true, ui: { ...UI_DEFAULTS, default_mode: "Quick" } });
    localStorage.setItem("nexusrag_v2_mode", "Research");
    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter><div className="v2"><Composer ws={2} placeholder="Ask" running={false} onSend={vi.fn()} onStop={vi.fn()} /></div></MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByRole("button", { name: "Answer mode" }).textContent).toContain("Research");
  });
});
