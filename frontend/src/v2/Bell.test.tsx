// @vitest-environment jsdom
/** The bell and the notification panel (08 §11): the badge counts the
 *  unseen, opening clears it, items stay unread until handled, links open
 *  with the right workspace, the filter, mark all, delete, paging, and what
 *  arrives while the panel is open. Also what a notification does when it
 *  arrives (toasts, refreshes). */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, useLocation } from "react-router-dom";
import { api } from "@/lib/api";
import { BellButton } from "./Bell";
import { onArrival, type ToastApi } from "./live";
import { useNotify, type Listing, type Notification } from "./notify";
import { usePrefs, UI_DEFAULTS } from "./prefs";

vi.mock("@/lib/api", async () => {
  const real = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ApiError: real.ApiError, BASE_URL: "/api/v1", authHeaders: () => ({}), toApiError: real.toApiError,
    api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  };
});
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), warning: vi.fn() }) }));
const get = api.get as unknown as ReturnType<typeof vi.fn>;
const post = api.post as unknown as ReturnType<typeof vi.fn>;
const del = api.delete as unknown as ReturnType<typeof vi.fn>;

const now = Date.now();
const iso = (minsAgo: number) => new Date(now - minsAgo * 60_000).toISOString();
const N = (id: number, over: Partial<Notification> = {}): Notification => ({
  id, kind: "ingest.done", level: "success", title: `Note ${id}`, body: null, link: `/w/2/documents?src=d:${id}&tab=source`,
  workspace_id: 2, data: {}, count: 1, created_at: iso(id), read: false, ...over,
});

let items: Notification[] = [];
function serve(more = false) {
  get.mockImplementation(async (path: string) => {
    if (path.startsWith("/notifications/counts")) return { unread: items.filter((n) => !n.read).length, unseen: 0 };
    if (path.startsWith("/notifications")) {
      const u = new URL(path, "http://x");
      let list = [...items];
      if (u.searchParams.get("unread") === "true") list = list.filter((n) => !n.read);
      const before = Number(u.searchParams.get("before") || 0);
      if (before) list = list.filter((n) => n.id < before);
      list.sort((a, b) => b.id - a.id);
      const page = more && !before ? list.slice(0, 2) : list;
      return { items: page, more: more && !before, unread: items.filter((n) => !n.read).length, unseen: 0 } satisfies Listing;
    }
    throw new Error(`unexpected ${path}`);
  });
  post.mockImplementation(async (path: string, body?: { ids: number[] | null; read: boolean }) => {
    if (path === "/notifications/seen") return { unread: items.filter((n) => !n.read).length, unseen: 0 };
    if (path === "/notifications/read") {
      items = items.map((n) => (body!.ids === null || body!.ids.includes(n.id) ? { ...n, read: body!.read } : n));
      return { changed: 1, unread: items.filter((n) => !n.read).length, unseen: 0 };
    }
    throw new Error(`unexpected ${path}`);
  });
  del.mockImplementation(async (path: string) => {
    items = items.filter((n) => `/notifications/${n.id}` !== path);
  });
}

function Where() {
  const l = useLocation();
  return <div data-testid="where">{l.pathname + l.search}</div>;
}

function wrap(ws: number | null = 2, fallbackWs: number | null = 9) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/w/2"]}>
        <div className="v2"><BellButton ws={ws} fallbackWs={fallbackWs} /></div>
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  useNotify.setState({ unread: 0, unseen: 0, connected: true, live: true, version: 0 });
  items = [];
  serve();
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("badge", () => {
  it("shows nothing at 0, the number up to 9, then 9+", () => {
    wrap();
    const bell = screen.getByRole("button", { name: "Notifications" });
    expect(bell.querySelector(".bdg")).toBeNull();
    act(() => useNotify.setState({ unseen: 3 }));
    expect(screen.getByRole("button", { name: "Notifications, 3 new" }).querySelector(".bdg")!.textContent).toBe("3");
    act(() => useNotify.setState({ unseen: 12 }));
    expect(screen.getByRole("button", { name: "Notifications, 12 new" }).querySelector(".bdg")!.textContent).toBe("9+");
  });

  it("counts the unseen, not the unread", () => {
    wrap();
    act(() => useNotify.setState({ unread: 7, unseen: 0 }));
    expect(screen.getByRole("button", { name: "Notifications" }).querySelector(".bdg")).toBeNull();
  });

  it("opening the bell tells the server and clears the badge; items stay unread", async () => {
    items = [N(1), N(2)];
    useNotify.setState({ unread: 2, unseen: 2 });
    wrap();
    await userEvent.click(screen.getByRole("button", { name: "Notifications, 2 new" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/notifications/seen"));
    await waitFor(() => expect(screen.getByRole("button", { name: "Notifications" }).querySelector(".bdg")).toBeNull());
    const panel = await screen.findByRole("dialog", { name: "Notifications" });
    await within(panel).findByText("Note 1");
    expect(panel.querySelectorAll(".nitem.unread")).toHaveLength(2);
    expect(useNotify.getState().unread).toBe(2);
  });
});

describe("panel", () => {
  it("groups by day with the newest first", async () => {
    items = [N(1), N(2, { created_at: new Date(now - 26 * 3600_000 - 86_400_000).toISOString() }), N(3)];
    wrap();
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    const panel = await screen.findByRole("dialog", { name: "Notifications" });
    await within(panel).findByText("Note 1");
    const groups = Array.from(panel.querySelectorAll(".grp")).map((g) => g.textContent);
    expect(groups[0]).toBe("Today");
    expect(groups[groups.length - 1]).toBe("Older");
    const titles = Array.from(panel.querySelectorAll(".nt")).map((t) => t.textContent);
    expect(titles.indexOf("Note 1")).toBeLessThan(titles.indexOf("Note 3"));
  });

  it("shows an empty state", async () => {
    wrap();
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("No notifications yet.")).toBeTruthy();
  });

  it("clicking an item marks it read and opens its link", async () => {
    items = [N(4, { title: "Report.pdf is ready", body: "You can ask about it now." })];
    useNotify.setState({ unread: 1 });
    wrap();
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await userEvent.click(await screen.findByText("Report.pdf is ready"));
    expect(post).toHaveBeenCalledWith("/notifications/read", { ids: [4], read: true });
    expect(screen.getByTestId("where").textContent).toBe("/w/2/documents?src=d:4&tab=source");
    expect(screen.queryByRole("dialog", { name: "Notifications" })).toBeNull();
    await waitFor(() => expect(useNotify.getState().unread).toBe(0));
  });

  it("a read item is not marked again", async () => {
    items = [N(4, { read: true })];
    wrap();
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await userEvent.click(await screen.findByText("Note 4"));
    expect(post).not.toHaveBeenCalledWith("/notifications/read", expect.anything());
    expect(screen.getByTestId("where").textContent).toBe("/w/2/documents?src=d:4&tab=source");
  });

  it("puts the open workspace into /w/~ links", async () => {
    items = [N(5, { kind: "catalog.review", link: "/w/~/marketplace?tab=review", workspace_id: null, title: "Review me" })];
    wrap(7);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await userEvent.click(await screen.findByText("Review me"));
    expect(screen.getByTestId("where").textContent).toBe("/w/7/marketplace?tab=review");
  });

  it("uses another workspace for /w/~ links on the home page", async () => {
    items = [N(5, { link: "/w/~/settings?s=usage", workspace_id: null, title: "Budget" })];
    wrap(null, 9);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await userEvent.click(await screen.findByText("Budget"));
    expect(screen.getByTestId("where").textContent).toBe("/w/9/settings?s=usage");
  });

  it("an outside link is never followed", async () => {
    items = [N(6, { link: "https://evil.example/", title: "Bad link" })];
    wrap();
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await userEvent.click(await screen.findByText("Bad link"));
    expect(screen.getByTestId("where").textContent).toBe("/w/2");
    expect(post).toHaveBeenCalledWith("/notifications/read", { ids: [6], read: true });
  });

  it("filters to unread", async () => {
    items = [N(1, { title: "Old news", read: true }), N(2, { title: "Fresh" })];
    useNotify.setState({ unread: 1 });
    wrap();
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await screen.findByText("Old news");
    await userEvent.click(screen.getByRole("tab", { name: /Unread/ }));
    await waitFor(() => expect(screen.queryByText("Old news")).toBeNull());
    expect(screen.getByText("Fresh")).toBeTruthy();
    expect(get).toHaveBeenCalledWith(expect.stringContaining("unread=true"));
  });

  it("marks all as read; the button is off when nothing is unread", async () => {
    items = [N(1), N(2)];
    useNotify.setState({ unread: 2 });
    wrap();
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await screen.findByText("Note 1");
    await userEvent.click(screen.getByRole("button", { name: "Mark all as read" }));
    expect(post).toHaveBeenCalledWith("/notifications/read", { ids: null, read: true });
    await waitFor(() => expect(document.querySelectorAll(".nitem.unread")).toHaveLength(0));
    expect((screen.getByRole("button", { name: "Mark all as read" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("marks one as unread again and deletes one", async () => {
    items = [N(1, { read: true, title: "Keep" }), N(2, { title: "Drop" })];
    wrap();
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await screen.findByText("Keep");
    await userEvent.click(screen.getByRole("button", { name: "Mark “Keep” as unread" }));
    expect(post).toHaveBeenCalledWith("/notifications/read", { ids: [1], read: false });
    await userEvent.click(screen.getByRole("button", { name: "Delete “Drop”" }));
    expect(del).toHaveBeenCalledWith("/notifications/2");
    await waitFor(() => expect(screen.queryByText("Drop")).toBeNull());
    expect(get).toHaveBeenCalledWith("/notifications/counts");
  });

  it("loads older notifications", async () => {
    items = [N(1), N(2), N(3), N(4)];
    serve(true);
    wrap();
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await screen.findByText("Note 4");
    expect(screen.queryByText("Note 1")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Older notifications" }));
    await screen.findByText("Note 1");
    expect(get).toHaveBeenCalledWith(expect.stringContaining("before=3"));
  });

  it("refreshes when a notification arrives while open", async () => {
    items = [N(1)];
    wrap();
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await screen.findByText("Note 1");
    items = [N(1), N(9, { title: "Just in" })];
    act(() => useNotify.setState({ version: 1 }));
    expect(await screen.findByText("Just in")).toBeTruthy();
  });

  it("closes with Escape and goes to notification settings", async () => {
    wrap(3);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await screen.findByRole("dialog", { name: "Notifications" });
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Notifications" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await userEvent.click(await screen.findByRole("button", { name: "Notification settings" }));
    expect(screen.getByTestId("where").textContent).toBe("/w/3/settings?s=notifications");
  });

  it("says so when the list cannot load", async () => {
    get.mockRejectedValue(new Error("boom"));
    wrap();
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("Could not load notifications.")).toBeTruthy();
  });
});

describe("on arrival", () => {
  const make = () => {
    const t = Object.assign(vi.fn(), { success: vi.fn(), warning: vi.fn(), error: vi.fn() }) as unknown as ToastApi & Record<string, ReturnType<typeof vi.fn>>;
    const qc = new QueryClient();
    const inv = vi.spyOn(qc, "invalidateQueries");
    const go = vi.fn();
    return { t, qc, inv, go };
  };
  beforeEach(() => usePrefs.setState({ ui: { ...UI_DEFAULTS } }));

  it.each([
    ["success", "success"], ["warning", "warning"], ["error", "error"],
  ] as const)("a %s notification pops a %s toast with an Open action", (level, fn) => {
    const { t, qc, go } = make();
    onArrival(N(3, { level, title: "T", body: "B", link: "/w/~/marketplace" }), { qc, toast: t, go, ws: 4, fallbackWs: null });
    const call = (t[fn] as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(call[0]).toBe("T");
    expect(call[1]).toMatchObject({ description: "B", id: "notification-3" });
    call[1].action.onClick();
    expect(go).toHaveBeenCalledWith("/w/4/marketplace");
  });

  it("an info notification uses the plain toast; no link, no action", () => {
    const { t, qc, go } = make();
    onArrival(N(3, { level: "info", link: null }), { qc, toast: t, go, ws: 4, fallbackWs: null });
    const call = (t as unknown as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(call[1].action).toBeUndefined();
  });

  it("no toast when the person turned toasts off, but lists still refresh", () => {
    usePrefs.setState({ ui: { ...UI_DEFAULTS, toasts: false } });
    const { t, qc, inv, go } = make();
    onArrival(N(3, { level: "error" }), { qc, toast: t, go, ws: 4, fallbackWs: null });
    expect(t.error).not.toHaveBeenCalled();
    expect(inv).toHaveBeenCalledWith({ queryKey: ["v2", "notifications"] });
  });

  it("a finished document refreshes that workspace's documents", () => {
    const { t, qc, inv, go } = make();
    onArrival(N(3, { kind: "ingest.failed", workspace_id: 5, level: "error" }), { qc, toast: t, go, ws: 4, fallbackWs: null });
    expect(inv).toHaveBeenCalledWith({ queryKey: ["v2", "documents", 5] });
  });

  it("a tool change refreshes the tools; a budget refreshes the budget banner", () => {
    const { t, qc, inv, go } = make();
    onArrival(N(3, { kind: "mcp.changed", workspace_id: 5, level: "warning" }), { qc, toast: t, go, ws: 4, fallbackWs: null });
    expect(inv).toHaveBeenCalledWith({ queryKey: ["v2", "mcp", 5] });
    onArrival(N(4, { kind: "budget", workspace_id: null, level: "warning" }), { qc, toast: t, go, ws: 4, fallbackWs: null });
    expect(inv).toHaveBeenCalledWith({ queryKey: ["v2", "budget"] });
    expect(inv).not.toHaveBeenCalledWith({ queryKey: ["v2", "documents", 5] });
  });
});
