// @vitest-environment jsdom
/** Notifications (08 §11): badge text, link resolution, day groups, the SSE
 *  parser, and the stream client (reconnect with backoff, polling while
 *  down, stop on 401). */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ago, backoff, badgeText, dayGroup, groupByDay, parseSse, POLL_MS, resolveLink, startNotifications, upsert, useNotify,
  type Notification,
} from "./notify";

vi.mock("@/lib/api", () => ({ BASE_URL: "/api/v1", authHeaders: () => ({ Authorization: "Bearer t" }) }));

const N = (id: number, created_at: string, over: Partial<Notification> = {}): Notification => ({
  id, kind: "ingest.done", level: "success", title: `n${id}`, body: null, link: null, workspace_id: 2, data: {},
  count: 1, created_at, read: false, ...over,
});

describe("badgeText", () => {
  it.each([
    [0, null], [-1, null], [1, "1"], [9, "9"], [10, "9+"], [250, "9+"],
  ])("%s -> %s", (n, out) => expect(badgeText(n)).toBe(out));
});

describe("resolveLink", () => {
  it("keeps ordinary links", () => expect(resolveLink("/w/3/tools", 2)).toBe("/w/3/tools"));
  it("puts the open workspace into /w/~", () => {
    expect(resolveLink("/w/~/marketplace?tab=review", 5)).toBe("/w/5/marketplace?tab=review");
    expect(resolveLink("/w/~/settings?s=usage", 7)).toBe("/w/7/settings?s=usage");
  });
  it("falls back to another workspace on the home page, or to nothing", () => {
    expect(resolveLink("/w/~/marketplace", null, 4)).toBe("/w/4/marketplace");
    expect(resolveLink("/w/~/marketplace", null, null)).toBeNull();
  });
  it("refuses anything that is not a path inside the app", () => {
    for (const bad of ["https://evil.example/x", "//evil.example/x", "javascript:alert(1)", "", null, undefined])
      expect(resolveLink(bad as string, 2)).toBeNull();
  });
  it("keeps the classic connector page", () => expect(resolveLink("/knowledge-bases/2", 9)).toBe("/knowledge-bases/2"));
});

describe("days", () => {
  const now = new Date(2026, 11, 12, 10, 0, 0);
  const at = (d: number, h: number, m = 0) => new Date(2026, 11, d, h, m).toISOString();
  it("groups by the reader's calendar, not by 24 hours", () => {
    expect(dayGroup(at(12, 0, 1), now)).toBe("Today");
    expect(dayGroup(at(11, 23, 59), now)).toBe("Yesterday");
    expect(dayGroup(at(11, 0, 0), now)).toBe("Yesterday");
    expect(dayGroup(at(10, 23, 59), now)).toBe("Older");
  });
  it("orders each group newest first and leaves out empty groups", () => {
    const g = groupByDay([N(1, at(1, 9)), N(2, at(12, 8)), N(3, at(12, 9)), N(4, at(5, 9))], now);
    expect(g.map(([k, l]) => [k, l.map((n) => n.id)])).toEqual([["Today", [3, 2]], ["Older", [4, 1]]]);
  });
  it("breaks ties by id", () => {
    const g = groupByDay([N(1, at(12, 8)), N(2, at(12, 8))], now);
    expect(g[0][1].map((n) => n.id)).toEqual([2, 1]);
  });
  it("ago", () => {
    expect(ago(new Date(now.getTime() - 20_000).toISOString(), now)).toBe("now");
    expect(ago(new Date(now.getTime() - 5 * 60_000).toISOString(), now)).toBe("5m");
    expect(ago(new Date(now.getTime() - 3 * 3600_000).toISOString(), now)).toBe("3h");
    expect(ago(new Date(now.getTime() - 2 * 86400_000).toISOString(), now)).toBe("2d");
    expect(ago(new Date(now.getTime() - 30 * 86400_000).toISOString(), now)).not.toMatch(/d$/);
    expect(ago(new Date(now.getTime() + 5000).toISOString(), now)).toBe("now");
  });
});

describe("upsert", () => {
  it("replaces a regrouped notification in place of a duplicate and moves it up", () => {
    const old = [N(2, "2026-12-12T09:00:00Z"), N(1, "2026-12-12T08:00:00Z", { title: "1 ready" })];
    const out = upsert(old, N(1, "2026-12-12T10:00:00Z", { title: "2 ready", count: 2 }));
    expect(out.map((n) => [n.id, n.title])).toEqual([[1, "2 ready"], [2, "n2"]]);
  });
});

describe("parseSse", () => {
  it("splits complete events and keeps the rest", () => {
    const { events, rest } = parseSse('event: hello\ndata: {"unread":1}\n\nevent: counts\ndata: {"un');
    expect(events).toEqual([{ event: "hello", data: '{"unread":1}' }]);
    expect(rest).toBe('event: counts\ndata: {"un');
  });
  it("reads CRLF, comments, several data lines and a missing event name", () => {
    const { events } = parseSse(": keep\r\ndata: a\r\ndata: b\r\n\r\nevent:x\ndata:y\n\n");
    expect(events).toEqual([{ event: "message", data: "a\nb" }, { event: "x", data: "y" }]);
  });
  it("skips blocks without data", () => expect(parseSse("event: ping\n\n").events).toEqual([]));
});

describe("backoff", () => {
  it("doubles from 1s up to 30s", () => {
    expect([0, 1, 2, 3, 4, 5, 6, 20].map(backoff)).toEqual([1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000]);
  });
});

// ---------------------------------------------------------------------------
// The stream client
// ---------------------------------------------------------------------------

const enc = new TextEncoder();

/** A response whose body yields the given chunks, then stays open until closed. */
function streamResponse(chunks: string[], { close = false } = {}) {
  let ctl!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      ctl = c;
      chunks.forEach((x) => c.enqueue(enc.encode(x)));
      if (close) c.close();
    },
  });
  return { res: new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } }), push: (x: string) => ctl.enqueue(enc.encode(x)), end: () => ctl.close() };
}

const json = (x: unknown, status = 200) => new Response(JSON.stringify(x), { status, headers: { "Content-Type": "application/json" } });
const flush = async () => {
  for (let i = 0; i < 10; i++) await Promise.resolve();
  await new Promise((r) => setTimeout(r, 0));
};

describe("startNotifications", () => {
  beforeEach(() => useNotify.setState({ unread: 0, unseen: 0, connected: false, live: false, version: 0 }));
  afterEach(() => vi.useRealTimers());

  it("reads hello, notifications and counts, split across chunks", async () => {
    const s = streamResponse(['event: hello\ndata: {"unread":2,"unseen":1,"live":true}\n\nevent: notifi', 'cation\ndata: {"id":5,"title":"x"}\n\n']);
    const f = vi.fn(async (url: string, _init?: RequestInit) => (url.endsWith("/counts") ? json({ unread: 0, unseen: 0 }) : s.res));
    const got: Notification[] = [];
    const stop = startNotifications({ onNotification: (n) => got.push(n) }, { fetch: f as unknown as typeof fetch, base: "/api/v1" });
    await flush();
    expect(useNotify.getState()).toMatchObject({ unread: 2, unseen: 1, live: true, connected: true, version: 1 });
    expect(got.map((n) => n.id)).toEqual([5]);
    s.push('event: counts\ndata: {"unread":3,"unseen":2,"live":false}\n\n');
    await flush();
    expect(useNotify.getState()).toMatchObject({ unread: 3, unseen: 2, live: false });
    const streamCall = f.mock.calls.find(([u]) => (u as string).endsWith("/stream"))!;
    expect(streamCall[1]!.headers).toMatchObject({ Authorization: "Bearer t", Accept: "text/event-stream" });
    stop();
    expect(useNotify.getState().connected).toBe(false);
  });

  it("ignores events that are not JSON", async () => {
    const s = streamResponse(['event: notification\ndata: not json\n\nevent: counts\ndata: {"unread":1,"unseen":1}\n\n']);
    const f = vi.fn(async (url: string) => (url.endsWith("/counts") ? json({ unread: 0, unseen: 0 }) : s.res));
    const on = vi.fn();
    const stop = startNotifications({ onNotification: on }, { fetch: f as unknown as typeof fetch });
    await flush();
    expect(on).not.toHaveBeenCalled();
    expect(useNotify.getState().unread).toBe(1);
    stop();
  });

  it("reconnects with backoff and polls counts while the stream is down", async () => {
    vi.useFakeTimers();
    let streams = 0;
    const f = vi.fn(async (url: string) => {
      if (url.endsWith("/counts")) return json({ unread: 4, unseen: 4 });
      streams++;
      if (streams <= 2) throw new TypeError("network down");
      return streamResponse(['event: hello\ndata: {"unread":4,"unseen":4,"live":true}\n\n']).res;
    });
    const stop = startNotifications({ onNotification: vi.fn() }, { fetch: f as unknown as typeof fetch });
    await vi.advanceTimersByTimeAsync(0);
    expect(streams).toBe(1);
    expect(useNotify.getState().connected).toBe(false);
    await vi.advanceTimersByTimeAsync(999);
    expect(streams).toBe(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(streams).toBe(2); // after 1s
    await vi.advanceTimersByTimeAsync(1999);
    expect(streams).toBe(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(streams).toBe(3); // after 2s more
    expect(useNotify.getState().connected).toBe(true);
    // polling stopped once the stream came back: no counts call in the next minutes
    const countsBefore = f.mock.calls.filter(([u]) => (u as string).endsWith("/counts")).length;
    await vi.advanceTimersByTimeAsync(3 * POLL_MS);
    expect(f.mock.calls.filter(([u]) => (u as string).endsWith("/counts")).length).toBe(countsBefore);
    stop();
  });

  it("polls counts every minute while it cannot connect", async () => {
    vi.useFakeTimers();
    const f = vi.fn(async (url: string) => {
      if (url.endsWith("/counts")) return json({ unread: 7, unseen: 3 });
      return new Response("", { status: 503 });
    });
    const stop = startNotifications({ onNotification: vi.fn() }, { fetch: f as unknown as typeof fetch });
    await vi.advanceTimersByTimeAsync(0);
    const polls = () => f.mock.calls.filter(([u]) => (u as string).endsWith("/counts")).length;
    expect(polls()).toBe(1); // at start
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(polls()).toBe(2);
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(polls()).toBe(3);
    expect(useNotify.getState()).toMatchObject({ unread: 7, unseen: 3, connected: false });
    stop();
    await vi.advanceTimersByTimeAsync(5 * POLL_MS);
    expect(polls()).toBe(3);
  });

  it("reconnects when the server closes the stream", async () => {
    vi.useFakeTimers();
    let streams = 0;
    const f = vi.fn(async (url: string) => {
      if (url.endsWith("/counts")) return json({ unread: 0, unseen: 0 });
      streams++;
      return streamResponse(['event: hello\ndata: {"unread":0,"unseen":0}\n\n'], { close: streams === 1 }).res;
    });
    const stop = startNotifications({ onNotification: vi.fn() }, { fetch: f as unknown as typeof fetch });
    await vi.advanceTimersByTimeAsync(0);
    expect(streams).toBe(1);
    await vi.advanceTimersByTimeAsync(1000);
    expect(streams).toBe(2);
    expect(useNotify.getState().connected).toBe(true);
    stop();
  });

  it("stops for good on 401", async () => {
    vi.useFakeTimers();
    const denied = vi.fn();
    const f = vi.fn(async (url: string) => (url.endsWith("/counts") ? json({ detail: "x" }, 401) : new Response("", { status: 401 })));
    const stop = startNotifications({ onNotification: vi.fn(), onDenied: denied }, { fetch: f as unknown as typeof fetch });
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(10 * POLL_MS);
    expect(denied).toHaveBeenCalledTimes(1);
    expect(f.mock.calls.filter(([u]) => (u as string).endsWith("/stream"))).toHaveLength(1);
    stop();
  });

  it("stop() during a retry wait cancels the retry", async () => {
    vi.useFakeTimers();
    const f = vi.fn(async (url: string) => {
      if (url.endsWith("/counts")) return json({ unread: 0, unseen: 0 });
      throw new TypeError("down");
    });
    const stop = startNotifications({ onNotification: vi.fn() }, { fetch: f as unknown as typeof fetch });
    await vi.advanceTimersByTimeAsync(0);
    stop();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(f.mock.calls.filter(([u]) => (u as string).endsWith("/stream"))).toHaveLength(1);
  });
});
