// @vitest-environment jsdom
/** Cost on the chat screen (08 §10): the usage line adapts to paid, local,
 *  unpriced and mixed answers; the budget banner shows the right state and is
 *  hidden for local models; a used-up budget pauses the composer. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { BudgetBanner, useBudgetBanner } from "./Budget";
import { UsageLine } from "./Answer";
import { budgetBanner, fmtTokens, fmtUsd, shortModel, usageLine } from "./usage";
import type { Budget, BudgetLimit, Usage, V2Message } from "./types";

vi.mock("@/lib/api", async () => {
  const real = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ApiError: real.ApiError, api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } };
});
const get = api.get as unknown as ReturnType<typeof vi.fn>;

const usage = (over: Partial<Usage> = {}): Usage => ({
  model: "claude-sonnet-5-5", provider: "anthropic", billing: "paid", input_tokens: 12_000, output_tokens: 820,
  cache_read_tokens: 400, cache_write_tokens: 0, latency_ms: 9_000, estimated_cost_usd: 0.0432, ...over,
});

const limit = (over: Partial<BudgetLimit> = {}): BudgetLimit => ({
  scope: "user", spent_usd: 42.5, limit_usd: 50, ratio: 0.85, level: "warn", action: "block",
  forecast_at: "2026-12-24T06:00:00Z", ...over,
});

const budget = (over: Partial<Budget> = {}): Budget => ({
  model: { provider: "anthropic", model: "claude-sonnet-5-5", billing: "paid", price: null },
  limits: [limit()], blocked: false, resets_at: "2027-01-01T00:00:00Z", unpriced_requests: 0,
  thresholds: { notice: 0.5, warn: 0.8 }, ...over,
});

afterEach(cleanup);
beforeEach(() => {
  get.mockReset();
  localStorage.clear();
});

describe("formatting", () => {
  it.each([
    ["claude-sonnet-5-5", "Sonnet 5.5"], ["claude-sonnet-5-6", "Sonnet 5.6"], ["claude-opus-5-6", "Opus 5.6"], ["claude-opus-4-8", "Opus 4.8"], ["claude-fable-5", "Fable 5"],
    ["claude-haiku-5-5-20261101", "Haiku 5.5"], ["gemini-2.5-flash", "gemini-2.5-flash"], ["gemma3:12b", "gemma3:12b"],
    [null, "Model"],
  ])("shortModel(%s) = %s", (m, out) => expect(shortModel(m)).toBe(out));

  it.each([[0, "0"], [820, "820"], [1000, "1k"], [12_400, "12.4k"], [12_449, "12.4k"], [149_999, "150k"],
    [1_250_000, "1.25M"]])("fmtTokens(%d) = %s", (n, out) => expect(fmtTokens(n)).toBe(out));

  it.each([[0, "$0"], [12.3, "$12.30"], [1, "$1.00"], [0.0432, "$0.043"], [0.01, "$0.010"], [0.0043, "$0.0043"],
    [0.000012, "$0.000012"]])("fmtUsd(%d) = %s", (x, out) => expect(fmtUsd(x)).toBe(out));
});

describe("usage line", () => {
  it("paid: model, tokens in (with cache) and out, cost", () => {
    const l = usageLine(usage())!;
    expect(l.kind).toBe("paid");
    expect(l.text).toBe("Sonnet 5.5 · 12.4k in · 820 out · $0.043");
    expect(l.title).toContain("12,000 input tokens");
    expect(l.title).toContain("400 read from cache");
  });

  it("local: tokens and speed, no money", () => {
    const l = usageLine(usage({ provider: "ollama", model: "gemma3:12b", billing: "local", input_tokens: 1_100,
      output_tokens: 140, cache_read_tokens: 0, latency_ms: 10_000, estimated_cost_usd: 0 }))!;
    expect(l.text).toBe("gemma3:12b · 1.2k tokens · ≈14 tok/s · local, no charge");
    expect(l.text).not.toContain("$");
  });

  it("local: speed of writing alone when the model reports it", () => {
    const l = usageLine(usage({ provider: "ollama", model: "qwen2.5:1.5b", billing: "local", input_tokens: 3_275,
      output_tokens: 21, cache_read_tokens: 0, latency_ms: 36_000, estimated_cost_usd: 0,
      generation: { tokens: 21, ms: 4_200 } }))!;
    expect(l.text).toBe("qwen2.5:1.5b · 3.3k tokens · 5 tok/s · local, no charge");
    expect(l.title).toContain("Writing the answer: 4.2 s of 36.0 s (the rest is reading the prompt)");
  });

  it("local: a slow speed keeps one decimal", () => {
    const l = usageLine(usage({ billing: "local", model: "m", output_tokens: 21, latency_ms: 36_000,
      estimated_cost_usd: 0 }))!;
    expect(l.text).toContain("≈0.6 tok/s");
  });

  it("local: fast speeds round, measured speeds drop the ≈", () => {
    const l = usageLine(usage({ billing: "local", model: "m", output_tokens: 500, latency_ms: 20_000,
      estimated_cost_usd: 0, generation: { tokens: 500, ms: 10_000 } }))!;
    expect(l.text).toContain(" · 50 tok/s");
    expect(l.text).not.toContain("≈");
  });

  it("local: an empty generation record falls back to the whole time", () => {
    const l = usageLine(usage({ billing: "local", model: "m", output_tokens: 140, latency_ms: 10_000,
      estimated_cost_usd: 0, generation: { tokens: 0, ms: 0 } }))!;
    expect(l.text).toContain("≈14 tok/s");
    expect(l.title).not.toContain("Writing the answer");
  });

  it("local without timing leaves the speed out", () => {
    const l = usageLine(usage({ billing: "local", model: "gemma3", latency_ms: 0, estimated_cost_usd: 0 }))!;
    expect(l.text).not.toContain("tok/s");
  });

  it("unpriced: never $0", () => {
    const l = usageLine(usage({ provider: "gemini", model: "gemini-3.8-flash", billing: "unpriced",
      estimated_cost_usd: null, unpriced_requests: 1 }))!;
    expect(l.text).toBe("gemini-3.8-flash · 13.2k tokens · no price set");
    expect(l.text).not.toMatch(/\$/);
    expect(l.title).toContain("NEXUSRAG_MODEL_PRICES");
  });

  it("mixed: the priced part plus a note", () => {
    const l = usageLine(usage({ billing: "mixed", estimated_cost_usd: 0.02, unpriced_requests: 2 }))!;
    expect(l.text).toMatch(/\$0\.020 \+ unpriced part$/);
    expect(l.title).toContain("2 request(s) not counted");
  });

  it("nothing to show for old answers or empty usage", () => {
    expect(usageLine(null)).toBeNull();
    expect(usageLine(undefined)).toBeNull();
    expect(usageLine(usage({ input_tokens: 0, output_tokens: 0 }))).toBeNull();
  });

  it("renders under the answer with the details as a tooltip", () => {
    const msg = { key: "m", role: "assistant", content: "x", sources: [], images: [], provenance: null, steps: [],
      usage: usage() } as V2Message;
    render(<UsageLine msg={msg} />);
    const el = screen.getByText("Sonnet 5.5 · 12.4k in · 820 out · $0.043");
    expect(el.getAttribute("data-billing")).toBe("paid");
    expect(el.getAttribute("title")).toContain("820 output tokens");
  });
});

describe("budget banner state", () => {
  it("nothing without budgets, below the notice share, or for a local model", () => {
    expect(budgetBanner(undefined)).toBeNull();
    expect(budgetBanner(budget({ limits: [] }))).toBeNull();
    expect(budgetBanner(budget({ limits: [limit({ ratio: 0.3, level: null })] }))).toBeNull();
    const local = budget({ model: { provider: "ollama", model: "gemma3", billing: "local", price: null },
      limits: [limit({ ratio: 1.2, level: "exceeded" })] });
    expect(budgetBanner(local)).toBeNull();
  });

  it("notice: share and reset date", () => {
    const b = budgetBanner(budget({ limits: [limit({ ratio: 0.62, level: "notice", spent_usd: 31, forecast_at: null })] }))!;
    expect(b.level).toBe("notice");
    expect(b.text).toBe("You've used 62% of the monthly budget ($31.00 of $50.00). Resets Jan 1.");
    expect(b.dismissible).toBe(true);
  });

  it("warn: with the forecast", () => {
    const b = budgetBanner(budget())!;
    expect(b.level).toBe("warn");
    expect(b.text).toBe("You've used 85% of the monthly budget ($42.50 of $50.00). At this rate it runs out on Dec 24.");
  });

  it("a member sees the workspace share without amounts", () => {
    const b = budgetBanner(budget({ limits: [limit({ scope: "workspace", spent_usd: null, limit_usd: null })] }))!;
    expect(b.text).toBe("This workspace has used 85% of the monthly budget. At this rate it runs out on Dec 24.");
  });

  it("used up and blocking: paused, not dismissible, wins over others", () => {
    const b = budgetBanner(budget({ blocked: true, limits: [
      limit({ scope: "workspace", ratio: 0.9, level: "warn" }),
      limit({ ratio: 1.02, level: "exceeded", spent_usd: 51, forecast_at: null }),
    ] }), "user:exceeded:2027-01-01T00:00:00Z")!;
    expect(b.blocked).toBe(true);
    expect(b.dismissible).toBe(false);
    expect(b.text).toBe("Your monthly budget is used up ($51.00 of $50.00). New questions are paused until Jan 1. Ask an administrator to raise it.");
  });

  it("a blocking budget leads even when a warn-only one is more used", () => {
    const b = budgetBanner(budget({ blocked: true, limits: [
      limit({ scope: "workspace", ratio: 1.5, level: "exceeded", action: "warn", spent_usd: 15, limit_usd: 10 }),
      limit({ ratio: 1.0, level: "exceeded", spent_usd: 50, forecast_at: null }),
    ] }))!;
    expect(b.blocked).toBe(true);
    expect(b.text).toMatch(/^Your monthly budget is used up/);
  });

  it("used up but warn-only: answers continue", () => {
    const b = budgetBanner(budget({ limits: [limit({ scope: "workspace", ratio: 1.3, level: "exceeded", action: "warn",
      spent_usd: 13, limit_usd: 10 })] }))!;
    expect(b.blocked).toBe(false);
    expect(b.text).toBe("This workspace has used 130% of the monthly budget ($13.00 of $10.00). Answers continue because this budget only warns.");
  });

  it("the most used budget leads when none blocks", () => {
    const b = budgetBanner(budget({ limits: [limit({ ratio: 0.6, level: "notice" }),
      limit({ scope: "workspace", ratio: 0.95, level: "warn", spent_usd: 9.5, limit_usd: 10 })] }))!;
    expect(b.text).toContain("This workspace has used 95%");
  });

  it("notes requests with no price", () => {
    expect(budgetBanner(budget({ unpriced_requests: 3 }))!.note).toBe(
      "3 requests this month used a model with no price and are not counted.");
    expect(budgetBanner(budget({ unpriced_requests: 1 }))!.note).toContain("1 request this month used a model with no price and is");
  });

  it("dismissed stays hidden at that level and comes back at the next one", () => {
    const warn = budgetBanner(budget())!;
    expect(budgetBanner(budget(), warn.dismissKey)).toBeNull();
    expect(budgetBanner(budget({ limits: [limit({ ratio: 1.1, level: "exceeded", action: "warn" })] }), warn.dismissKey)).not.toBeNull();
    expect(budgetBanner(budget({ resets_at: "2027-02-01T00:00:00Z" }), warn.dismissKey)).not.toBeNull();
  });
});

function Harness({ ws }: { ws: number }) {
  const [banner, dismiss] = useBudgetBanner(ws);
  return (
    <>
      <BudgetBanner banner={banner} onDismiss={dismiss} />
      <span data-testid="paused">{String(!!banner?.blocked)}</span>
    </>
  );
}

function mount(ws = 3) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><Harness ws={ws} /></QueryClientProvider>);
}

describe("budget banner on screen", () => {
  it("asks the workspace budget and can be hidden until it changes", async () => {
    get.mockResolvedValue(budget());
    mount();
    expect((await screen.findByRole("status")).textContent).toContain("You've used 85%");
    expect(get).toHaveBeenCalledWith("/workspaces/3/budget");
    await userEvent.click(screen.getByRole("button", { name: "Hide budget notice" }));
    expect(screen.queryByRole("status")).toBeNull();
    cleanup();
    mount();  // stays hidden after a reload
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("status")).toBeNull();
    cleanup();
    mount(4);  // another workspace is not affected
    expect(await screen.findByRole("status")).toBeTruthy();
  });

  it("a used-up budget pauses the composer with an alert that cannot be hidden", async () => {
    get.mockResolvedValue(budget({ blocked: true, limits: [limit({ ratio: 1, level: "exceeded" })] }));
    mount();
    expect((await screen.findByRole("alert")).textContent).toContain("New questions are paused until Jan 1");
    expect(screen.getByTestId("paused").textContent).toBe("true");
    expect(screen.queryByRole("button", { name: "Hide budget notice" })).toBeNull();
  });

  it("shows nothing for a local model, even past the budget", async () => {
    get.mockResolvedValue(budget({ model: { provider: "ollama", model: "gemma3", billing: "local", price: null },
      blocked: false, limits: [limit({ ratio: 2, level: "exceeded" })] }));
    mount();
    await waitFor(() => expect(get).toHaveBeenCalled());
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByTestId("paused").textContent).toBe("false");
  });

  it("a failed budget request shows nothing (never blocks the chat)", async () => {
    get.mockRejectedValue(new Error("down"));
    mount();
    await waitFor(() => expect(get).toHaveBeenCalled());
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.getByTestId("paused").textContent).toBe("false");
  });
});
