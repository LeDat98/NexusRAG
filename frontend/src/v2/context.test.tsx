// @vitest-environment jsdom
/** Context window meter (08 §10.7): share used, split by part, the notes that
 *  say what is exact and what is estimated, and the popover by the composer. */
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ContextMeterButton } from "./ContextMeter";
import { contextView, latestContext } from "./context";
import type { ContextMeter, V2Message } from "./types";

afterEach(cleanup);

const meter = (over: Partial<ContextMeter> = {}): ContextMeter => ({
  provider: "anthropic",
  model: "claude-sonnet-5-5",
  window: 400_000,
  window_source: "provider",
  used: 241_200,
  exact: true,
  percent: 60.3,
  truncated: false,
  parts: [
    { key: "messages", label: "Messages", tokens: 148_300 },
    { key: "results", label: "Documents & tool results", tokens: 48_800 },
    { key: "tools", label: "Built-in tools", tokens: 20_100 },
    { key: "skills", label: "Skills", tokens: 10_000 },
    { key: "system", label: "System prompt", tokens: 14_000 },
    { key: "free", label: "Free space", tokens: 158_800 },
  ],
  tools: [
    { name: "search_documents", tokens: 900, kind: "tools" },
    { name: "crm__find_customer", tokens: 700, kind: "mcp" },
  ],
  tool_count: 2,
  history_sent: 4,
  history_dropped: 0,
  requests: 1,
  ...over,
});

const texts = (v: ReturnType<typeof contextView>) => v.notes.map((n) => n.text).join("\n");

describe("contextView", () => {
  it("shows the share, the amount and every part", () => {
    const v = contextView(meter());
    expect(v.headline).toBe("60% used");
    expect(v.short).toBe("60%");
    expect(v.amount).toBe("241k / 400k tokens");
    expect(v.model).toBe("Sonnet 5.5");
    expect(v.level).toBe("ok");
    expect(v.rows.map((r) => r.pct)).toEqual(["37.1%", "12.2%", "5.0%", "2.5%", "3.5%", "39.7%"]);
    expect(v.rows.map((r) => r.key)).toEqual(["messages", "results", "tools", "skills", "system", "free"]);
    expect(v.aria).toBe("Context window: 60% used, 241k of 400k tokens");
  });

  it("puts every part but free space on the bar, as shares of the window", () => {
    const v = contextView(meter());
    expect(v.segments.map((s) => s.key)).toEqual(["messages", "results", "tools", "skills", "system"]);
    expect(v.segments[0].share).toBeCloseTo(148_300 / 400_000);
    expect(v.segments.reduce((a, s) => a + s.share, 0)).toBeCloseTo(241_200 / 400_000);
  });

  it("leaves empty parts off the bar", () => {
    const parts = [...meter().parts, { key: "mcp" as const, label: "Connected tools", tokens: 0 }];
    expect(contextView(meter({ parts })).segments.map((s) => s.key)).not.toContain("mcp");
  });

  it("marks an estimated total with ≈ and says why", () => {
    const v = contextView(meter({ exact: false, provider: "ollama", model: "qwen2.5:1.5b" }));
    expect(v.headline).toBe("≈60% used");
    expect(v.short).toBe("≈60%");
    expect(v.amount).toBe("≈241k / 400k tokens");
    expect(v.model).toBe("qwen2.5:1.5b");
    expect(texts(v)).toContain("Estimated: Ollama reused part of the previous prompt and reported only the new tokens.");
    expect(texts(v)).not.toContain("Total reported by");
  });

  it("says an exact total comes from the provider and the split is estimated", () => {
    expect(texts(contextView(meter()))).toContain("Total reported by Claude; the split by part is estimated.");
    expect(texts(contextView(meter({ provider: "gemini" })))).toContain("Total reported by Gemini;");
    expect(texts(contextView(meter({ provider: "acme" })))).toContain("Total reported by acme;");
    expect(texts(contextView(meter({ provider: null })))).toContain("Total reported by the provider;");
  });

  it("shows tokens only when the window is unknown", () => {
    const parts = [
      { key: "messages" as const, label: "Messages", tokens: 9_000 },
      { key: "system" as const, label: "System prompt", tokens: 3_400 },
    ];
    const v = contextView(meter({ window: null, window_source: null, percent: undefined, used: 12_400, parts }));
    expect(v.percent).toBeNull();
    expect(v.headline).toBe("12.4k tokens");
    expect(v.short).toBe("12.4k");
    expect(v.amount).toBe("12.4k tokens · context size unknown");
    expect(v.rows.map((r) => r.pct)).toEqual(["72.6%", "27.4%"]);
    expect(v.level).toBe("ok");
    expect(texts(v)).toContain("context size is unknown");
    expect(v.aria).toBe("Context: 12.4k tokens, context size unknown");
  });

  it.each([
    [79.9, "ok"],
    [80, "high"],
    [94.9, "high"],
    [95, "full"],
    [100, "full"],
  ])("at %s%% the level is %s", (percent, level) => {
    const v = contextView(meter({ percent }));
    expect(v.level).toBe(level);
    expect(v.notes.some((n) => n.tone === "warn" && n.text.startsWith("Close to the model's limit"))).toBe(level !== "ok");
  });

  it("a truncated local prompt is full whatever the share, with its own warning", () => {
    const v = contextView(meter({ truncated: true, percent: 40, window: 8_192, provider: "ollama" }));
    expect(v.level).toBe("full");
    const warn = v.notes.filter((n) => n.tone === "warn");
    expect(warn).toHaveLength(1);
    expect(warn[0].text).toContain("larger than the model's context (8.2k tokens)");
    expect(v.notes[0]).toBe(warn[0]);
  });

  it.each([
    [0, null],
    [1, "1 earlier message was not sent: each question carries the last 10."],
    [6, "6 earlier messages were not sent: each question carries the last 10."],
  ])("%s messages left out", (dropped, text) => {
    const v = contextView(meter({ history_dropped: dropped, history_sent: 10 }));
    const found = v.notes.find((n) => n.text.includes("earlier message"));
    expect(found?.text ?? null).toBe(text);
  });

  it.each([
    ["provider", null],
    ["table", "Context size from NexusRAG's model list."],
    ["setting", "Context size set by an administrator."],
    ["default", "Context size assumed: Ollama's default of 4.1k tokens. The model may be set to more (num_ctx)."],
  ] as const)("window from %s", (source, text) => {
    const v = contextView(meter({ window_source: source, window: source === "default" ? 4_096 : 400_000 }));
    const found = v.notes.find((n) => n.text.startsWith("Context size"));
    expect(found?.text ?? null).toBe(text);
  });

  it("names the largest of several requests", () => {
    expect(texts(contextView(meter({ requests: 3 })))).toContain("The largest of 3 model requests in this answer.");
    expect(texts(contextView(meter({ requests: 1 })))).not.toContain("model requests");
  });

  it("formats tiny shares", () => {
    const parts = [
      { key: "messages" as const, label: "Messages", tokens: 30 },
      { key: "system" as const, label: "System prompt", tokens: 0 },
      { key: "free" as const, label: "Free space", tokens: 999_970 },
    ];
    const v = contextView(meter({ window: 1_000_000, used: 30, percent: 0.003, parts }));
    expect(v.rows.map((r) => r.pct)).toEqual(["<0.1%", "0%", "100.0%"]);
    expect(v.headline).toBe("<1% used");
    expect(contextView(meter({ percent: 0 })).headline).toBe("0% used");
  });
});

describe("latestContext", () => {
  const msg = (role: "user" | "assistant", ctx?: ContextMeter): V2Message =>
    ({ id: Math.random().toString(), role, content: "x", usage: ctx ? { context: ctx } : undefined }) as unknown as V2Message;

  it("takes the newest answer that has a meter", () => {
    const a = meter({ used: 1 });
    const b = meter({ used: 2 });
    expect(latestContext([msg("user"), msg("assistant", a), msg("user"), msg("assistant", b)])).toBe(b);
    expect(latestContext([msg("assistant", a), msg("user"), msg("assistant")])).toBe(a);
    expect(latestContext([msg("user", b)])).toBeUndefined();
    expect(latestContext([])).toBeUndefined();
  });
});

describe("ContextMeterButton", () => {
  it("renders nothing before the first measured answer", () => {
    const { container } = render(<ContextMeterButton ctx={undefined} />);
    expect(container.innerHTML).toBe("");
  });

  it("opens the split on click and closes on Escape", async () => {
    const user = userEvent.setup();
    render(<ContextMeterButton ctx={meter()} />);
    const btn = screen.getByRole("button", { name: "Context window: 60% used, 241k of 400k tokens" });
    expect(btn.textContent).toBe("60%");
    expect(btn.getAttribute("aria-expanded")).toBe("false");
    await user.click(btn);
    const dlg = screen.getByRole("dialog", { name: "Context window" });
    expect(btn.getAttribute("aria-expanded")).toBe("true");
    expect(dlg.textContent).toContain("60% used");
    expect(dlg.textContent).toContain("241k / 400k tokens · Sonnet 5.5");
    const rows = Array.from(dlg.querySelectorAll("tbody tr")).map((r) => r.textContent);
    expect(rows[0]).toBe("Messages148k37.1%");
    expect(rows).toHaveLength(6);
    expect(dlg.querySelectorAll(".ctxbar .seg")).toHaveLength(6); // five parts + free space
    expect(document.activeElement).toBe(dlg);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes on a click outside and on the button again", async () => {
    const user = userEvent.setup();
    render(<><ContextMeterButton ctx={meter()} /><p>outside</p></>);
    const btn = screen.getByRole("button");
    await user.click(btn);
    fireEvent.mouseDown(screen.getByText("outside"));
    expect(screen.queryByRole("dialog")).toBeNull();
    await user.click(btn);
    expect(screen.getByRole("dialog")).toBeTruthy();
    await user.click(btn);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("lists the tools sent on demand", async () => {
    const user = userEvent.setup();
    render(<ContextMeterButton ctx={meter({ tool_count: 45 })} />);
    await user.click(screen.getByRole("button"));
    const toggle = screen.getByRole("button", { name: /Tools sent/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText("crm__find_customer")).toBeNull();
    await user.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("crm__find_customer")).toBeTruthy();
    expect(screen.getByText("and 43 smaller tools")).toBeTruthy();
    expect(screen.getByRole("dialog")).toBeTruthy(); // clicks inside keep it open
  });

  it("has no tool list when no tools were sent", async () => {
    const user = userEvent.setup();
    render(<ContextMeterButton ctx={meter({ tools: [], tool_count: 0 })} />);
    await user.click(screen.getByRole("button"));
    expect(screen.queryByRole("button", { name: /Tools sent/ })).toBeNull();
  });

  it("warns on the button near the limit", () => {
    render(<ContextMeterButton ctx={meter({ percent: 88 })} />);
    expect(screen.getByRole("button").className).toContain("high");
    cleanup();
    render(<ContextMeterButton ctx={meter({ percent: 30, truncated: true })} />);
    expect(screen.getByRole("button").className).toContain("full");
  });

  it("draws no ring fill and no free space when the window is unknown", async () => {
    const user = userEvent.setup();
    const parts = [{ key: "messages" as const, label: "Messages", tokens: 900 }];
    const { container } = render(
      <ContextMeterButton ctx={meter({ window: null, window_source: null, percent: undefined, used: 900, parts })} />,
    );
    expect(container.querySelector(".ring .fill")).toBeNull();
    await user.click(screen.getByRole("button"));
    expect(document.querySelectorAll(".ctxbar .seg")).toHaveLength(1);
    expect(document.querySelector(".ctxbar .k-free")).toBeNull();
  });

  it("fills the ring to the share used", () => {
    const { container } = render(<ContextMeterButton ctx={meter({ percent: 50 })} />);
    const dash = container.querySelector(".ring .fill")?.getAttribute("stroke-dasharray") ?? "";
    const [on, all] = dash.split(" ").map(Number);
    expect(on / all).toBeCloseTo(0.5);
  });
});
