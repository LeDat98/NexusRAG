/**
 * Notifications (08 §11): the bell's counts, the live stream and the pure
 * helpers the panel uses. The server sends a notification over SSE as soon as
 * it is written (Postgres NOTIFY); the stream is read with fetch because
 * EventSource cannot send the Authorization header.
 *
 * Counts: "unseen" is what the bell shows (new since the bell was last
 * opened); "unread" is what is still waiting to be handled.
 */
import { create } from "zustand";
import { BASE_URL, authHeaders } from "@/lib/api";

export type Level = "info" | "success" | "warning" | "error";

export interface Notification {
  id: number;
  kind: string;
  level: Level;
  title: string;
  body: string | null;
  link: string | null;
  workspace_id: number | null;
  data: Record<string, unknown>;
  count: number;
  created_at: string;
  read: boolean;
}

export interface Counts {
  unread: number;
  unseen: number;
}

export interface Listing extends Counts {
  items: Notification[];
  more: boolean;
}

// ---------------------------------------------------------------------------
// Pure helpers
// ---------------------------------------------------------------------------

/** The badge: nothing for 0, "9+" above nine. */
export function badgeText(unseen: number): string | null {
  if (!unseen || unseen < 0) return null;
  return unseen > 9 ? "9+" : String(unseen);
}

/**
 * A link from the server, made openable here: "/w/~/..." means "the open
 * workspace" (Marketplace pages, a personal budget). With no workspace open,
 * such a link goes to the first workspace, or nowhere.
 */
export function resolveLink(link: string | null | undefined, ws: number | null, fallbackWs?: number | null): string | null {
  if (!link || !link.startsWith("/") || link.startsWith("//")) return null;
  if (!link.startsWith("/w/~")) return link;
  const target = ws ?? fallbackWs ?? null;
  return target ? `/w/${target}${link.slice(4)}` : null;
}

const DAY = 86_400_000;

/** "Today", "Yesterday" or "Older", by the reader's calendar. */
export function dayGroup(iso: string, now: Date = new Date()): "Today" | "Yesterday" | "Older" {
  const t = new Date(iso);
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  if (t.getTime() >= start) return "Today";
  if (t.getTime() >= start - DAY) return "Yesterday";
  return "Older";
}

/** Items in the panel's groups, newest first inside each, empty groups left out. */
export function groupByDay(items: readonly Notification[], now: Date = new Date()): [string, Notification[]][] {
  const out: Record<string, Notification[]> = { Today: [], Yesterday: [], Older: [] };
  for (const n of [...items].sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id - a.id)) {
    out[dayGroup(n.created_at, now)].push(n);
  }
  return (["Today", "Yesterday", "Older"] as const).filter((g) => out[g].length).map((g) => [g, out[g]]);
}

/** "now", "5m", "3h", "2d", or a date. */
export function ago(iso: string, now: Date = new Date()): string {
  const s = Math.max(0, (now.getTime() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "now";
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  if (s < 7 * 86400) return `${Math.floor(s / 86400)}d`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** Insert or replace (a regrouped notification keeps its id) and keep newest first. */
export function upsert(items: readonly Notification[], n: Notification): Notification[] {
  return [n, ...items.filter((x) => x.id !== n.id)].sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id - a.id);
}

export interface SseEvent {
  event: string;
  data: string;
}

/** Splits a text/event-stream buffer into complete events and what is left over. */
export function parseSse(buffer: string): { events: SseEvent[]; rest: string } {
  const events: SseEvent[] = [];
  const text = buffer.replace(/\r\n/g, "\n");
  const blocks = text.split("\n\n");
  const rest = blocks.pop() ?? "";
  for (const block of blocks) {
    let event = "message";
    const data: string[] = [];
    for (const line of block.split("\n")) {
      if (!line || line.startsWith(":")) continue;
      const i = line.indexOf(":");
      const field = i < 0 ? line : line.slice(0, i);
      const value = i < 0 ? "" : line.slice(i + 1).replace(/^ /, "");
      if (field === "event") event = value;
      else if (field === "data") data.push(value);
    }
    if (data.length) events.push({ event, data: data.join("\n") });
  }
  return { events, rest };
}

/** Wait before the next reconnect: 1s, 2s, 4s … up to 30s. */
export const backoff = (attempt: number) => Math.min(30_000, 1000 * 2 ** Math.max(0, attempt));

// ---------------------------------------------------------------------------
// Live state
// ---------------------------------------------------------------------------

interface NotifyState extends Counts {
  /** the stream is open */
  connected: boolean;
  /** the server's listener is up (false: counts still refresh every 20s) */
  live: boolean;
  /** bumps on each notification, so open lists refetch */
  version: number;
  setCounts: (c: Partial<Counts>) => void;
  set: (p: Partial<Omit<NotifyState, "set" | "setCounts">>) => void;
}

export const useNotify = create<NotifyState>((set) => ({
  unread: 0,
  unseen: 0,
  connected: false,
  live: false,
  version: 0,
  setCounts: (c) =>
    set((s) => ({ unread: typeof c.unread === "number" ? c.unread : s.unread, unseen: typeof c.unseen === "number" ? c.unseen : s.unseen })),
  set: (p) => set(p),
}));

export interface StreamHandlers {
  onNotification: (n: Notification) => void;
  /** called on 401/403: stop trying */
  onDenied?: () => void;
}

/** Fallback while the stream is down: counts every minute. */
export const POLL_MS = 60_000;

/**
 * Keeps the stream open: reconnects with backoff, polls counts while it is
 * down. Returns a function that stops everything.
 */
export function startNotifications(h: StreamHandlers, opts: { fetch?: typeof fetch; base?: string } = {}): () => void {
  const f = opts.fetch ?? fetch.bind(window);
  const base = opts.base ?? BASE_URL;
  const st = useNotify.getState();
  let stopped = false;
  let attempt = 0;
  let ctrl: AbortController | null = null;
  let retry: ReturnType<typeof setTimeout> | null = null;
  let poll: ReturnType<typeof setInterval> | null = null;

  const pollCounts = async () => {
    try {
      const r = await f(`${base}/notifications/counts`, { headers: authHeaders() });
      const c = r.ok ? await r.json() : null;
      // the stream's counts are newer than an answer that was on its way
      if (c && !useNotify.getState().connected) st.setCounts(c);
    } catch {
      /* offline: try again later */
    }
  };
  const startPolling = () => {
    if (poll || stopped) return;
    poll = setInterval(pollCounts, POLL_MS);
  };
  const stopPolling = () => {
    if (poll) clearInterval(poll);
    poll = null;
  };

  const handle = (e: SseEvent) => {
    let data: Record<string, unknown>;
    try {
      data = JSON.parse(e.data);
    } catch {
      return;
    }
    if (e.event === "hello" || e.event === "counts") {
      useNotify.getState().setCounts(data as Partial<Counts>);
      useNotify.getState().set({ live: !!data.live });
    } else if (e.event === "notification") {
      useNotify.getState().set({ version: useNotify.getState().version + 1 });
      h.onNotification(data as unknown as Notification);
    }
  };

  const connect = async () => {
    if (stopped) return;
    ctrl = new AbortController();
    try {
      const r = await f(`${base}/notifications/stream`, { headers: { Accept: "text/event-stream", ...authHeaders() }, signal: ctrl.signal });
      if (r.status === 401 || r.status === 403) {
        useNotify.getState().set({ connected: false });
        stopPolling();
        h.onDenied?.();
        return;
      }
      if (!r.ok || !r.body) throw new Error(`stream ${r.status}`);
      attempt = 0;
      useNotify.getState().set({ connected: true });
      stopPolling();
      const reader = r.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const { events, rest } = parseSse(buf);
        buf = rest;
        events.forEach(handle);
      }
      throw new Error("stream closed");
    } catch {
      if (stopped) return;
      useNotify.getState().set({ connected: false });
      startPolling();
      retry = setTimeout(connect, backoff(attempt++));
    }
  };

  void pollCounts();
  void connect();
  return () => {
    stopped = true;
    ctrl?.abort();
    if (retry) clearTimeout(retry);
    stopPolling();
    useNotify.getState().set({ connected: false });
  };
}
