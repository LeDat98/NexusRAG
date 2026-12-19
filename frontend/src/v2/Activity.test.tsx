// @vitest-environment jsdom
/** Agent activity (08 §13): tool call details (C2), the research activity
 *  tree (C1), its controls (C3), and the stream events behind them (C5). */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { ResearchInfo, ResearchRun, ResearchTask, ToolCall } from "@/types";
import {
  Activity,
  argText,
  BackgroundToggle,
  CallDetails,
  callLabel,
  callSummary,
  endReason,
  canRetry,
  MAX_ATTEMPTS,
  researchProgress,
  ReviewPrompt,
  secondsLeft,
  workerFacts,
} from "./Activity";
import { StatusLine } from "./Reasoning";
import { qk, toV2Message } from "./data";
import { usePrefs, UI_DEFAULTS } from "./prefs";
import { addCall, attachRun, followRun, modeFlags, runControl, sendTurn, stopTurn, updateTask, useStream } from "./stream";
import type { V2Message } from "./types";

vi.mock("@/lib/api", async () => {
  const real = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ApiError: real.ApiError, BASE_URL: "/api/v1", authHeaders: () => ({}), toApiError: real.toApiError,
    api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn(), delete: vi.fn(), getText: vi.fn() },
  };
});
const post = api.post as unknown as ReturnType<typeof vi.fn>;
const get = api.get as unknown as ReturnType<typeof vi.fn>;

const T0 = 1_000_000;

function call(over: Partial<ToolCall> = {}): ToolCall {
  return {
    id: "c1", name: "search_documents", kind: "search", label: "search_documents",
    args: { query: "Q3 revenue", top_k: 8 }, ok: true, ms: 420,
    summary: "8 passages from 3 documents", result: "[a1b2] Q3 revenue was 79.6", sources: ["a1b2", "c3d4"],
    ...over,
  };
}

function task(over: Partial<ResearchTask> = {}): ResearchTask {
  return {
    id: "t1", question: "Revenue by region", kind: "documents", document_ids: [], rationale: "", status: "done",
    detail: "", source_count: 0, error: null, ms: 0, ...over,
  };
}

function research(tasks: ResearchTask[], over: Partial<ResearchInfo> = {}): ResearchInfo {
  return { objective: "", outline: [], tasks, orchestrator_model: "claude-opus-5-5", worker_model: "claude-sonnet-5-5", ...over };
}

const RUN: ResearchRun = {
  id: "R1", workspace_id: 3, chat_id: 9, question: "Q", status: "running", phase: "investigate",
  background: false, started_at: T0, finished: false,
};

function msg(over: Partial<V2Message> = {}): V2Message {
  return { key: "a1", role: "assistant", content: "", sources: [], images: [], provenance: null, steps: [], ...over };
}

/** A live research answer in the store (key "9"), so its controls show. */
function live(over: Partial<V2Message> = {}): V2Message {
  const m = msg({ streaming: true, startedAt: T0, run: RUN, ...over });
  useStream.getState().put("9", {
    abort: new AbortController(),
    user: msg({ key: "u1", role: "user", content: "Q" }),
    answer: m,
  });
  return m;
}

/** Renders a live answer from the store, so store changes show. */
function LiveLine() {
  const m = useStream((s) => s.live["9"]?.answer);
  return m ? <StatusLine msg={m} /> : null;
}

beforeEach(() => {
  usePrefs.setState({ loaded: true, ui: { ...UI_DEFAULTS } });
  useStream.setState({ live: {}, moved: {}, renamed: {}, elapsed: {} });
  vi.spyOn(Date, "now").mockReturnValue(T0 + 7000);
  post.mockReset();
  get.mockReset();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// ---------------------------------------------------------------------------
describe("pure helpers", () => {
  it("argText keeps strings and writes anything else as JSON", () => {
    expect(argText("Q3 revenue")).toBe("Q3 revenue");
    expect(argText("")).toBe("");
    expect(argText(8)).toBe("8");
    expect(argText(false)).toBe("false");
    expect(argText(null)).toBe("null");
    expect(argText(["a", 1])).toBe('["a",1]');
    expect(argText({ a: { b: 1 } })).toBe('{"a":{"b":1}}');
    const loop: Record<string, unknown> = {};
    loop.self = loop;
    expect(argText(loop)).toBe("[object Object]");
  });

  it("callSummary says when a call failed and never leaves the line empty", () => {
    expect(callSummary(call())).toBe("8 passages from 3 documents");
    expect(callSummary(call({ summary: "  " }))).toBe("Done");
    expect(callSummary(call({ ok: false, summary: "Document not found" }))).toBe("Failed: Document not found");
    expect(callSummary(call({ ok: false, summary: "" }))).toBe("Failed");
  });

  it("callLabel names built-in tools in words and keeps the server's labels", () => {
    expect(callLabel(call({ label: "search_documents" }))).toBe("Searched the documents");
    expect(callLabel(call({ name: "code_execution", label: "code_execution" }))).toBe("Ran code");
    expect(callLabel(call({ name: "web_search", label: undefined }))).toBe("Searched the web");
    expect(callLabel(call({ name: "read_file", label: "" }))).toBe("Read a file");
    expect(callLabel(call({ name: "lookup", label: "crm · lookup" }))).toBe("crm · lookup");
    expect(callLabel(call({ name: "calculate", label: "Calculating: 2+2" }))).toBe("Calculating: 2+2");
    expect(callLabel(call({ name: "mystery", label: "mystery" }))).toBe("mystery");
    expect(callLabel(call({ name: "", label: undefined }))).toBe("Tool");
  });

  it("researchProgress counts only workers with findings as done", () => {
    const st = (...s: ResearchTask["status"][]) => s.map((status, i) => task({ id: `t${i}`, status }));
    expect(researchProgress(st("done", "running", "pending"))).toBe("1 of 3 questions done");
    expect(researchProgress(st("done", "done", "done", "stopped"))).toBe("3 of 4 questions done · 1 stopped");
    expect(researchProgress(st("failed", "stopped", "failed"))).toBe("0 of 3 questions done · 2 failed · 1 stopped");
    expect(researchProgress(st("done"))).toBe("1 of 1 question done");
  });

  it("endReason says why a worker ended, but not what its status says already", () => {
    expect(endReason(task({ status: "failed", error: "Timed out" }))).toBe("Timed out");
    expect(endReason(task({ status: "stopped", error: "stopped by you" }))).toBe("");
    expect(endReason(task({ status: "stopped", error: " Stopped by you. " }))).toBe("");
    expect(endReason(task({ status: "stopped", error: "Stopped: the run ended" }))).toBe("Stopped: the run ended");
    expect(endReason(task({ status: "failed", error: "stopped by you" }))).toBe("stopped by you");
    expect(endReason(task({ status: "done", error: "old error" }))).toBe("");
    expect(endReason(task({ status: "failed", error: null }))).toBe("");
  });

  it("secondsLeft counts down and stops at zero", () => {
    expect(secondsLeft(T0, 45, T0)).toBe(45);
    expect(secondsLeft(T0, 45, T0 + 10_000)).toBe(35);
    expect(secondsLeft(T0, 45, T0 + 10_400)).toBe(35); // rounds up: never shows 0 while time is left
    expect(secondsLeft(T0, 45, T0 + 44_100)).toBe(1);
    expect(secondsLeft(T0, 45, T0 + 45_000)).toBe(0);
    expect(secondsLeft(T0, 45, T0 + 90_000)).toBe(0);
  });

  describe("canRetry", () => {
    const other = (status: ResearchTask["status"]) => task({ id: "t2", status });
    it("a failed or stopped worker can run again while another works", () => {
      for (const s of ["failed", "stopped"] as const) {
        const t = task({ status: s, attempts: 1 });
        expect(canRetry(t, [t, other("running")], false)).toBe(true);
        expect(canRetry(t, [t, other("pending")], false)).toBe(true);
      }
    });
    it("not once every worker has ended, unless the run asks", () => {
      const t = task({ status: "failed", attempts: 1 });
      expect(canRetry(t, [t, other("done")], false)).toBe(false);
      expect(canRetry(t, [t, other("failed")], false)).toBe(false);
      expect(canRetry(t, [t], false)).toBe(false);
      expect(canRetry(t, [t, other("done")], true)).toBe(true);
    });
    it("only failed or stopped workers", () => {
      for (const s of ["done", "running", "pending"] as const) {
        const t = task({ status: s });
        expect(canRetry(t, [t, other("running")], true)).toBe(false);
      }
    });
    it("at most two more runs (the server's limit)", () => {
      expect(MAX_ATTEMPTS).toBe(3);
      const at = (n: number | undefined) => task({ status: "failed", attempts: n });
      expect(canRetry(at(undefined), [at(undefined), other("running")], false)).toBe(true);
      expect(canRetry(at(2), [at(2), other("running")], false)).toBe(true);
      expect(canRetry(at(3), [at(3), other("running")], true)).toBe(false);
      expect(canRetry(at(4), [at(4)], true)).toBe(false);
    });
    it("the worker itself does not count as another one working", () => {
      const t = task({ id: "t1", status: "failed" });
      expect(canRetry(t, [t, { ...t }], false)).toBe(false);
    });
  });

  describe("workerFacts", () => {
    it("a running worker: kind, model, time since it started, tokens, cost, sources", () => {
      const t = task({
        status: "running", model: "claude-sonnet-5-5", started_at: 2000, input_tokens: 12_400, output_tokens: 820,
        cost_usd: 0.043, source_count: 5,
      });
      expect(workerFacts(t, 7000)).toEqual(["Documents", "Sonnet 5.5", "5s", "12.4k in · 820 out", "$0.043", "5 sources"]);
    });
    it("a finished worker shows its own time, not the clock", () => {
      const t = task({ status: "done", started_at: 0, ms: 61_000, kind: "web" });
      expect(workerFacts(t, 999_000)).toEqual(["Web", "1m 01s"]);
    });
    it("leaves out what it does not know, keeps $0 and says 1 source", () => {
      expect(workerFacts(task({ kind: "data", cost_usd: 0, source_count: 1 }), 0)).toEqual(["Data", "$0", "1 source"]);
      expect(workerFacts(task({ cost_usd: null }), 0)).toEqual(["Documents"]);
      expect(workerFacts(task({ kind: undefined as never }), 0)).toEqual([]);
    });
    it("a running worker without a start time shows no clock", () => {
      expect(workerFacts(task({ status: "running", started_at: null, ms: 0 }), 5000)).toEqual(["Documents"]);
    });
    it("names the run when a worker ran more than once", () => {
      expect(workerFacts(task({ attempts: 2 }), 0)).toEqual(["Documents", "run 2"]);
      expect(workerFacts(task({ attempts: 1 }), 0)).toEqual(["Documents"]);
    });
    it("counts tokens when only one side is known", () => {
      expect(workerFacts(task({ input_tokens: 900 }), 0)).toEqual(["Documents", "900 in · 0 out"]);
    });
  });
});

// ---------------------------------------------------------------------------
describe("addCall: where a tool call goes (as the server saves it)", () => {
  const steps = (...s: [string, string][]) => s.map(([step, detail], i) => ({ step, detail, at: i * 1000 }));

  it("on the step that announced it", () => {
    const m = msg({ steps: steps(["analyzing", "Thinking"], ["retrieving", "Searching: Q3"]) });
    const out = addCall(m, call(), 5000);
    expect(out.steps).toHaveLength(2);
    expect(out.steps[1].call?.id).toBe("c1");
    expect(m.steps[1].call).toBeUndefined(); // the old message is not changed
  });

  it("each tool or skill step takes one call", () => {
    for (const step of ["retrieving", "tool", "skill"]) {
      const out = addCall(msg({ steps: steps([step, "x"]) }), call(), 1);
      expect(out.steps).toHaveLength(1);
      expect(out.steps[0].call).toBeDefined();
    }
  });

  it("a second call gets a step of its own, named by its label", () => {
    let m = msg({ steps: steps(["retrieving", "Searching"]) });
    m = addCall(m, call(), 1000);
    m = addCall(m, call({ id: "c2", label: "files · grep", name: "grep" }), 3000);
    expect(m.steps.map((s) => [s.step, s.detail, s.call?.id])).toEqual([
      ["retrieving", "Searching", "c1"],
      ["tool", "files · grep", "c2"],
    ]);
    expect(m.steps[1].at).toBe(3000);
  });

  it("a call after a step that is not a tool step gets its own", () => {
    for (const step of ["analyzing", "generating"]) {
      const out = addCall(msg({ steps: steps([step, "x"]) }), call({ label: "" , name: "calculate" }), 7);
      expect(out.steps.map((s) => [s.step, s.detail])).toEqual([[step, "x"], ["tool", "calculate"]]);
    }
  });

  it("the first call of an answer with no steps yet", () => {
    const out = addCall(msg(), call({ label: undefined, name: "" }), 0);
    expect(out.steps).toEqual([{ step: "tool", detail: "Tool", at: 0, call: call({ label: undefined, name: "" }) }]);
  });

  it("a worker's call goes to its task, not to the timeline", () => {
    const m = msg({ steps: steps(["retrieving", "x"]), research: research([task({ id: "t1" }), task({ id: "t2" })]) });
    const out = addCall(m, call({ id: "t2.1", task: "t2" }), 0);
    expect(out.steps[0].call).toBeUndefined();
    expect(out.research?.tasks[0].steps).toBeUndefined();
    expect(out.research?.tasks[1].steps?.map((c) => c.id)).toEqual(["t2.1"]);
    const again = addCall(addCall(out, call({ id: "t2.2", task: "t2" }), 0), call({ id: "t2.1", task: "t2", summary: "new" }), 0);
    // the same call twice (a replayed event) is kept once, as it was last sent
    expect(again.research?.tasks[1].steps?.map((c) => [c.id, c.summary])).toEqual([
      ["t2.2", "8 passages from 3 documents"],
      ["t2.1", "new"],
    ]);
  });

  it("a worker's call before the plan, or of an unknown worker, is dropped", () => {
    const m = msg();
    expect(addCall(m, call({ task: "t1" }), 0)).toBe(m);
    const r = msg({ research: research([task()]) });
    expect(addCall(r, call({ task: "t9" }), 0).research?.tasks[0].steps).toBeUndefined();
  });
});

describe("updateTask", () => {
  it("takes the new state and keeps the calls seen so far", () => {
    const m = msg({ research: research([task({ id: "t1", steps: [call()] }), task({ id: "t2" })]) });
    const out = updateTask(m, task({ id: "t1", status: "running", detail: "Searching", input_tokens: 10 }));
    expect(out.research?.tasks[0]).toMatchObject({ status: "running", detail: "Searching", input_tokens: 10 });
    expect(out.research?.tasks[0].steps).toHaveLength(1);
    expect(out.research?.tasks[1]).toBe(m.research?.tasks[1]);
  });
  it("calls sent with the task replace the ones kept", () => {
    const m = msg({ research: research([task({ steps: [call()] })]) });
    expect(updateTask(m, task({ steps: [] })).research?.tasks[0].steps).toEqual([]);
  });
  it("does nothing before the plan", () => {
    const m = msg();
    expect(updateTask(m, task())).toBe(m);
  });
});

describe("modeFlags", () => {
  it("Research says this page can answer the run's question", () => {
    expect(modeFlags("Research")).toEqual({ mode: "research", research_depth: "standard", include_web: false, can_review: true });
  });
  it("other modes do not", () => {
    expect(modeFlags("Thorough")).toEqual({ enable_thinking: true, force_search: false });
    expect(modeFlags("Quick")).toEqual({ enable_thinking: false, force_search: false });
  });
});

// ---------------------------------------------------------------------------
describe("CallDetails (C2)", () => {
  it("is folded: the summary shows, the details do not", () => {
    render(<CallDetails call={call()} />);
    expect(screen.getByText("8 passages from 3 documents")).toBeTruthy();
    const btn = screen.getByRole("button", { name: /Details/ });
    expect(btn.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("opens to parameters, result, sources, time", async () => {
    render(<CallDetails call={call()} />);
    const btn = screen.getByRole("button", { name: /Details/ });
    await userEvent.click(btn);
    expect(btn.getAttribute("aria-expanded")).toBe("true");
    const region = screen.getByRole("region", { name: "Details of search_documents" });
    expect(btn.getAttribute("aria-controls")).toBe(region.id);
    const terms = [...region.querySelectorAll("dt")].map((d) => d.textContent);
    const values = [...region.querySelectorAll("dd")].map((d) => d.textContent);
    expect(terms).toEqual(["query", "top_k"]);
    expect(values).toEqual(["Q3 revenue", "8"]);
    expect(region.querySelector("pre")?.textContent).toBe("[a1b2] Q3 revenue was 79.6");
    expect(region.textContent).toContain("Sources: a1b2, c3d4");
    expect(region.querySelector(".tfacts")?.textContent).toBe("search_documents · <1s");
    await userEvent.click(btn);
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("opens and closes from the keyboard", async () => {
    render(<CallDetails call={call()} />);
    await userEvent.tab();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /Details/ }));
    await userEvent.keyboard("{Enter}");
    expect(screen.getByRole("region")).toBeTruthy();
    await userEvent.keyboard(" ");
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("shows a result as text: markup in it is never run", async () => {
    const hostile = '<img src=x onerror="alert(1)"><script>alert(2)</script><b>bold</b>';
    const { container } = render(<CallDetails call={call({ result: hostile, args: { q: "<i>x</i>" } })} />);
    await userEvent.click(screen.getByRole("button", { name: /Details/ }));
    expect(container.querySelector("img, script, b, i")).toBeNull();
    expect(container.querySelector("pre")?.textContent).toBe(hostile);
    expect(container.querySelector("dd")?.textContent).toBe("<i>x</i>");
  });

  it("says when there is nothing to show", async () => {
    render(<CallDetails call={call({ args: {}, result: "", sources: [], ms: 0 })} />);
    await userEvent.click(screen.getByRole("button", { name: /Details/ }));
    const region = screen.getByRole("region");
    expect(region.textContent).toContain("No parameters");
    expect(region.textContent).toContain("No result text");
    expect(region.textContent).not.toContain("Sources");
    expect(region.querySelector(".tfacts")?.textContent).toBe("search_documents");
  });

  it("a failed call says so in words", () => {
    const { container } = render(<CallDetails call={call({ ok: false, summary: "Document not found" })} />);
    const line = screen.getByText("Failed: Document not found");
    expect(line.className).toBe("bad");
    expect(container.querySelectorAll(".bad")).toHaveLength(1);
  });

  it.each([
    ["auto", "Ran without asking (allowed by policy)"],
    ["approved", "Approved by you"],
    ["declined", "Declined by you"],
    ["expired", "Not run: no answer in time"],
    ["blocked", "Blocked by policy"],
  ] as const)("an outside tool says how it was allowed: %s", async (approval, words) => {
    render(<CallDetails call={call({ kind: "outside", label: "crm · lookup", approval, ms: 2500 })} />);
    await userEvent.click(screen.getByRole("button", { name: /Details/ }));
    expect(screen.getByRole("region", { name: "Details of crm · lookup" }).querySelector(".tfacts")?.textContent).toBe(
      `crm · lookup · 3s · ${words}`,
    );
  });

  it("falls back to the tool name when there is no label", async () => {
    render(<CallDetails call={call({ label: undefined, name: "read_document" })} />);
    await userEvent.click(screen.getByRole("button", { name: /Details/ }));
    expect(screen.getByRole("region", { name: "Details of read_document" })).toBeTruthy();
  });
});

describe("tool calls in the chat timeline", () => {
  it("each step with a call shows its summary and details, saved or live", async () => {
    const m = msg({
      content: "Done.", elapsedMs: 9000,
      steps: [
        { step: "analyzing", detail: "Thinking", at: 0 },
        { step: "retrieving", detail: "Searching: Q3", at: 1000, call: call() },
        { step: "tool", detail: "crm · lookup", at: 3000, call: call({ id: "c2", label: "crm · lookup", summary: "Returned 40 characters", approval: "approved" }) },
      ],
    });
    render(<div className="v2"><StatusLine msg={m} /></div>);
    await userEvent.click(screen.getByRole("button", { expanded: false }));
    const items = within(screen.getByRole("list", { name: "Steps" })).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(items[0].querySelector(".tcall")).toBeNull();
    expect(within(items[1]).getByText("8 passages from 3 documents")).toBeTruthy();
    expect(within(items[2]).getByText("Returned 40 characters")).toBeTruthy();
    await userEvent.click(within(items[2]).getByRole("button", { name: /Details/ }));
    expect(within(items[2]).getByRole("region").textContent).toContain("Approved by you");
  });

  it("a tool step named only by its tool reads in words; a server label stays", () => {
    const m = msg({
      content: "x", elapsedMs: 1000,
      steps: [
        { step: "tool", detail: "calculate", at: 0, call: call({ name: "calculate", label: "calculate" }) },
        { step: "tool", detail: "", at: 0, call: call({ id: "c2", name: "grep", label: "" }) },
        { step: "tool", detail: "crm · lookup", at: 0, call: call({ id: "c3", name: "lookup", label: "crm · lookup" }) },
        { step: "tool", detail: "Checking the totals", at: 0 },
      ],
    });
    render(<div className="v2"><StatusLine msg={m} /></div>);
    const labels = within(screen.getByRole("list", { name: "Steps", hidden: true })).getAllByRole("listitem", { hidden: true })
      .map((li) => li.querySelector(".tlabel")?.textContent);
    expect(labels).toEqual(["Calculated", "Searched the files", "crm · lookup", "Checking the totals"]);
  });

  it("history keeps the call of each step", () => {
    const m = toV2Message({
      id: 1, message_id: "m1", role: "assistant", content: "x", sources: [], image_refs: [], provenance: null,
      created_at: "",
      agent_steps: [
        { step: "retrieving", detail: "Searching", call: call() },
        { step: "sources_found", detail: "Found 8" },
        { step: "tool", detail: "grep", call: call({ id: "c2", name: "grep" }) },
        { step: "generating", detail: "Writing", call: "junk" as never },
      ],
    } as never);
    expect(m.steps.map((s) => [s.step, s.call?.id ?? null])).toEqual([
      ["retrieving", "c1"], ["tool", "c2"], ["generating", null],
    ]);
  });
});

// ---------------------------------------------------------------------------
describe("Activity (C1)", () => {
  const tasks = () => [
    task({ id: "t1", question: "Revenue by region", status: "done", ms: 12_000, model: "claude-sonnet-5-5", cost_usd: 0.02, source_count: 6, steps: [call({ id: "t1.1", task: "t1" })] }),
    task({ id: "t2", question: "Margin by region", status: "running", detail: "Searching: margin...", started_at: 1000, kind: "web", input_tokens: 2000, output_tokens: 100 }),
    task({ id: "t3", question: "Risks", status: "failed", error: "No passages matched", kind: "data", attempts: 1 }),
    task({ id: "t4", question: "Outlook", status: "stopped", error: "Stopped by you", attempts: 2 }),
    task({ id: "t5", question: "Peers", status: "pending" }),
  ];

  it("shows the plan, then one row per worker with its state in words", () => {
    render(<ul><Activity msg={msg({ research: research(tasks(), { plan_ms: 4200, plan_cost_usd: 0.012 }) })} now={7000} /></ul>);
    expect(screen.getByText(/^Planned 5 questions/).textContent).toBe("Planned 5 questions · Opus 5.5 · 4s · $0.012");
    const rows = within(screen.getByRole("list", { name: "Research questions" })).getAllByRole("listitem");
    expect(rows.map((r) => r.querySelector(".wmeta")?.textContent)).toEqual([
      "Done · Documents · Sonnet 5.5 · 12s · $0.020 · 6 sources",
      "Working · Searching: margin · Web · 6s · 2k in · 100 out",
      "Failed · No passages matched · Data",
      "Stopped · Documents · run 2", // "stopped by you" is not said twice
      "Waiting · Documents",
    ]);
    expect(rows[1].querySelector(".spin")).not.toBeNull();
    expect(rows.filter((r) => r.querySelector(".spin"))).toHaveLength(1);
  });

  it("an answer saved before the plan cost was kept reads it from the cost breakdown", () => {
    const r = research([task()], { plan_ms: 0, cost_breakdown: { plan: { estimated_cost_usd: 0.0097 } } });
    render(<ul><Activity msg={msg({ research: r })} now={0} /></ul>);
    expect(screen.getByText(/^Planned/).textContent).toBe("Planned 1 question · Opus 5.5 · $0.0097");
  });

  it("the plan's own cost wins over the breakdown", () => {
    const r = research([task()], { plan_cost_usd: 0.02, cost_breakdown: { plan: { estimated_cost_usd: 0.5 } } });
    render(<ul><Activity msg={msg({ research: r })} now={0} /></ul>);
    expect(screen.getByText(/^Planned/).textContent).toBe("Planned 1 question · Opus 5.5 · $0.020");
  });

  it("a worker's steps are named in words", async () => {
    const ts = [task({ kind: "data", steps: [call({ id: "t1.1", name: "code_execution", label: "code_execution", task: "t1" })] })];
    render(<ul><Activity msg={msg({ research: research(ts) })} now={0} /></ul>);
    await userEvent.click(screen.getByRole("button", { name: /Revenue by region/ }));
    expect(screen.getByRole("list", { name: /^Steps of/ }).querySelector(".wslabel")?.textContent).toBe("Ran code");
  });

  it("a single question, and no plan facts when they are unknown", () => {
    render(<ul><Activity msg={msg({ research: research([task()], { orchestrator_model: "" }) })} now={0} /></ul>);
    expect(screen.getByText(/^Planned/).textContent).toBe("Planned 1 question");
  });

  it("shows nothing without a plan", () => {
    const { container } = render(<ul><Activity msg={msg()} now={0} /><Activity msg={msg({ research: research([]) })} now={0} /></ul>);
    expect(container.textContent).toBe("");
  });

  it("opening a worker lists its tool calls, each with its details", async () => {
    render(<ul><Activity msg={msg({ research: research(tasks()) })} now={0} /></ul>);
    const toggle = screen.getByRole("button", { name: /Revenue by region/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    const list = screen.getByRole("list", { name: "Steps of: Revenue by region" });
    expect(toggle.getAttribute("aria-controls")).toBe(list.parentElement?.id);
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);
    await userEvent.click(within(list).getByRole("button", { name: /Details/ }));
    expect(within(list).getByRole("region").querySelector("pre")?.textContent).toBe("[a1b2] Q3 revenue was 79.6");
  });

  it("an open worker without calls says so, and shows why it was asked", async () => {
    const ts = [task({ id: "t1", status: "running", rationale: "Needed for the totals" }), task({ id: "t2", status: "failed" })];
    render(<ul><Activity msg={msg({ research: research(ts) })} now={0} /></ul>);
    const [a, b] = screen.getAllByRole("button", { expanded: false });
    await userEvent.click(a);
    await userEvent.click(b);
    expect(screen.getByText("No tool calls yet")).toBeTruthy();
    expect(screen.getByText("No tool calls")).toBeTruthy();
    expect(screen.getByText("Needed for the totals")).toBeTruthy();
  });

  it("a saved answer has no controls", () => {
    render(<ul><Activity msg={msg({ research: research(tasks()) })} now={0} /></ul>);
    expect(screen.queryByRole("button", { name: /^(Stop|Retry):/ })).toBeNull();
  });

  it("a live run: Stop on working workers, Retry on ended ones that have runs left", () => {
    const m = live({ research: research(tasks()) });
    render(<ul><Activity msg={m} now={0} /></ul>);
    expect(screen.getAllByRole("button", { name: /^Stop:/ }).map((b) => b.getAttribute("aria-label"))).toEqual([
      "Stop: Margin by region", "Stop: Peers",
    ]);
    expect(screen.getAllByRole("button", { name: /^Retry:/ }).map((b) => b.getAttribute("aria-label"))).toEqual([
      "Retry: Risks", "Retry: Outlook",
    ]);
  });

  it("no controls once the run has ended, or when the answer is not the live one", () => {
    const m = live({ research: research(tasks()), run: { ...RUN, finished: true } });
    const { unmount } = render(<ul><Activity msg={m} now={0} /></ul>);
    expect(screen.queryByRole("button", { name: /^(Stop|Retry):/ })).toBeNull();
    unmount();
    render(<ul><Activity msg={{ ...live({ research: research(tasks()) }), key: "other" }} now={0} /></ul>);
    expect(screen.queryByRole("button", { name: /^(Stop|Retry):/ })).toBeNull();
  });

  it("no controls for a live answer without a run (not Deep Research)", () => {
    const m = live({ research: research(tasks()), run: undefined });
    render(<ul><Activity msg={m} now={0} /></ul>);
    expect(screen.queryByRole("button", { name: /^(Stop|Retry):/ })).toBeNull();
  });

  it("Stop asks the server to stop that worker", async () => {
    post.mockResolvedValue({ ...RUN });
    const m = live({ research: research(tasks()) });
    render(<ul><Activity msg={m} now={0} /></ul>);
    await userEvent.click(screen.getByRole("button", { name: "Stop: Margin by region" }));
    expect(post).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledWith("/rag/research/runs/R1/tasks/t2/stop");
  });

  it("Retry asks the server to run it again", async () => {
    post.mockResolvedValue({ ...RUN });
    const m = live({ research: research(tasks()) });
    render(<ul><Activity msg={m} now={0} /></ul>);
    await userEvent.click(screen.getByRole("button", { name: "Retry: Risks" }));
    expect(post).toHaveBeenCalledWith("/rag/research/runs/R1/tasks/t3/retry");
  });

  it("says why the server refused, and the button can be used again", async () => {
    post.mockRejectedValueOnce(new Error("This sub-question already ran 3 times"));
    const m = live({ research: research(tasks()) });
    render(<ul><Activity msg={m} now={0} /></ul>);
    const btn = screen.getByRole("button", { name: "Retry: Risks" });
    await userEvent.click(btn);
    expect(screen.getByRole("alert").textContent).toBe("This sub-question already ran 3 times");
    expect((btn as HTMLButtonElement).disabled).toBe(false);
  });

  it("the refusal goes once the worker's state moves on", async () => {
    post.mockRejectedValueOnce(new Error("Nope"));
    live({ research: research(tasks()) });
    render(<ul><LiveActivity /></ul>);
    await userEvent.click(screen.getByRole("button", { name: "Stop: Margin by region" }));
    expect(screen.getByRole("alert")).toBeTruthy();
    act(() => useStream.getState().patch("9", (m) => updateTask(m, task({ id: "t2", question: "Margin by region", status: "done" }))));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("the button waits while the request is out", async () => {
    let done!: (v: unknown) => void;
    post.mockReturnValue(new Promise((r) => (done = r)));
    const m = live({ research: research(tasks()) });
    render(<ul><Activity msg={m} now={0} /></ul>);
    const btn = screen.getByRole("button", { name: "Stop: Margin by region" }) as HTMLButtonElement;
    await userEvent.click(btn);
    expect(btn.disabled).toBe(true);
    await act(async () => done({ ...RUN }));
    expect(btn.disabled).toBe(false);
  });
});

function LiveActivity() {
  const m = useStream((s) => s.live["9"]?.answer);
  return m ? <Activity msg={m} now={0} /> : null;
}

// ---------------------------------------------------------------------------
describe("Run in background (C3)", () => {
  it("is a toggle next to the status of a live run", async () => {
    post.mockResolvedValue({ ...RUN, background: true });
    live({ research: research([task({ status: "running" })]) });
    render(<div className="v2"><LiveLine /></div>);
    const btn = screen.getByRole("button", { name: "Run in background" });
    expect(btn.getAttribute("aria-pressed")).toBe("false");
    expect(screen.queryByText(/notification/)).toBeNull();
    await userEvent.click(btn);
    expect(post).toHaveBeenCalledWith("/rag/research/runs/R1/background?on=true");
    expect(screen.getByRole("button", { name: "Run in background" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByText("You'll get a notification when it's done")).toBeTruthy();
    expect(useStream.getState().live["9"].answer.run?.background).toBe(true);
  });

  it("turns off again", async () => {
    post.mockResolvedValue({ ...RUN, background: false });
    live({ research: research([task({ status: "running" })]), run: { ...RUN, background: true } });
    render(<div className="v2"><LiveLine /></div>);
    await userEvent.click(screen.getByRole("button", { name: "Run in background" }));
    expect(post).toHaveBeenCalledWith("/rag/research/runs/R1/background?on=false");
    expect(screen.getByRole("button", { name: "Run in background" }).getAttribute("aria-pressed")).toBe("false");
  });

  it("says why when the server refuses", async () => {
    post.mockRejectedValue(new Error("The research has already ended"));
    live({ research: research([task({ status: "running" })]) });
    render(<div className="v2"><LiveLine /></div>);
    await userEvent.click(screen.getByRole("button", { name: "Run in background" }));
    expect(screen.getByRole("alert").textContent).toBe("The research has already ended");
    expect(screen.getByRole("button", { name: "Run in background" }).getAttribute("aria-pressed")).toBe("false");
  });

  it("not for a chat answer, a saved answer, an ended run, or while the run asks", () => {
    const cases: Partial<V2Message>[] = [
      { run: undefined },
      { streaming: false },
      { run: { ...RUN, finished: true } },
      { review: { tasks: ["t1"], wait_seconds: 45, asked_at: T0 } },
    ];
    for (const over of cases) {
      const m = live({ research: research([task({ status: "failed" })]), ...over });
      const { unmount } = render(<BackgroundToggle msg={m} />);
      expect(screen.queryByRole("button", { name: "Run in background" })).toBeNull();
      unmount();
    }
  });
});

// ---------------------------------------------------------------------------
describe("the run's question when some sub-questions found nothing (C3)", () => {
  const failedTasks = () => [
    task({ id: "t1", question: "Revenue", status: "done" }),
    task({ id: "t2", question: "Margin", status: "failed", error: "Timed out", attempts: 1 }),
    task({ id: "t3", question: "Risks", status: "stopped", attempts: 1 }),
  ];
  const asking = (over: Partial<V2Message> = {}) =>
    live({ research: research(failedTasks()), review: { tasks: ["t2", "t3"], wait_seconds: 45, asked_at: T0 + 7000 }, ...over });

  it("does not repeat that the user stopped a question", () => {
    live({
      research: research([task({ id: "t2", question: "Margin", status: "stopped", error: "stopped by you" }), task({ id: "t1", status: "running" })]),
      review: { tasks: ["t2"], wait_seconds: 45, asked_at: T0 },
    });
    render(<div className="v2"><LiveLine /></div>);
    expect(within(screen.getByRole("group")).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Margin"]);
  });

  it("names the questions and counts down", () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      asking();
      render(<div className="v2"><LiveLine /></div>);
      const box = screen.getByRole("group", { name: /2 questions found nothing/ });
      expect(box.querySelector("p")?.textContent).toBe("2 questions found nothing. Retry, or write the report without them.");
      expect(within(box).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Margin (Timed out)", "Risks"]);
      expect(within(box).getByText("Writes it in 45s")).toBeTruthy();
      (Date.now as unknown as ReturnType<typeof vi.fn>).mockReturnValue(T0 + 17_000);
      act(() => vi.advanceTimersByTime(1000));
      expect(within(box).getByText("Writes it in 35s")).toBeTruthy();
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows outside the folded timeline, so it is seen", async () => {
    asking();
    const { container } = render(<div className="v2"><LiveLine /></div>);
    await userEvent.click(screen.getByRole("button", { name: "Hide steps and reasoning" }));
    const box = screen.getByRole("group", { name: /found nothing/ });
    expect(container.querySelector(".fold")?.contains(box)).toBe(false);
  });

  it("Retry runs each of them again, one after another", async () => {
    post.mockResolvedValue({ ...RUN, phase: "review" });
    asking();
    render(<div className="v2"><LiveLine /></div>);
    await userEvent.click(within(screen.getByRole("group")).getByRole("button", { name: /^Retry 2$/ }));
    expect(post.mock.calls.map((c) => c[0])).toEqual([
      "/rag/research/runs/R1/tasks/t2/retry",
      "/rag/research/runs/R1/tasks/t3/retry",
    ]);
  });

  it("stops at the first refusal and says why", async () => {
    post.mockRejectedValueOnce(new Error("Every sub-question has ended; the report is being written"));
    asking();
    render(<div className="v2"><LiveLine /></div>);
    await userEvent.click(within(screen.getByRole("group")).getByRole("button", { name: /^Retry/ }));
    expect(post).toHaveBeenCalledTimes(1);
    expect(within(screen.getByRole("group")).getByRole("alert").textContent).toBe(
      "Every sub-question has ended; the report is being written",
    );
  });

  it("only offers Retry for the ones with runs left", async () => {
    post.mockResolvedValue({ ...RUN });
    const ts = failedTasks();
    ts[2].attempts = 3;
    live({ research: research(ts), review: { tasks: ["t2", "t3"], wait_seconds: 45, asked_at: T0 } });
    render(<div className="v2"><LiveLine /></div>);
    const btn = within(screen.getByRole("group")).getByRole("button", { name: /^Retry$/ });
    await userEvent.click(btn);
    expect(post.mock.calls.map((c) => c[0])).toEqual(["/rag/research/runs/R1/tasks/t2/retry"]);
  });

  it("without runs left, it only offers to write the report", async () => {
    post.mockResolvedValue({ ...RUN, phase: "report" });
    const ts = failedTasks().map((t) => ({ ...t, attempts: 3 }));
    live({ research: research(ts), review: { tasks: ["t2"], wait_seconds: 45, asked_at: T0 } });
    render(<div className="v2"><LiveLine /></div>);
    const box = screen.getByRole("group");
    expect(box.querySelector("p")?.textContent).toBe("1 question found nothing. The report can be written without it.");
    expect(within(box).queryByRole("button", { name: /Retry/ })).toBeNull();
    await userEvent.click(within(box).getByRole("button", { name: "Write the report now" }));
    expect(post).toHaveBeenCalledWith("/rag/research/runs/R1/proceed");
  });

  it("goes away when the run moves on", () => {
    asking();
    render(<div className="v2"><LiveLine /></div>);
    expect(screen.getByRole("group")).toBeTruthy();
    act(() => useStream.getState().patch("9", (m) => ({ ...m, review: null })));
    expect(screen.queryByRole("group")).toBeNull();
  });

  it("not for an answer that is not live", () => {
    const m = asking();
    render(<ReviewPrompt msg={{ ...m, streaming: false }} />);
    expect(screen.queryByRole("group")).toBeNull();
  });
});

// ---------------------------------------------------------------------------
function sse(events: [string, unknown][]): Response {
  const body = events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join("");
  return new Response(new ReadableStream({
    start(c) {
      c.enqueue(new TextEncoder().encode(body));
      c.close();
    },
  }), { status: 200 });
}

describe("the stream (C5 events)", () => {
  const plan = research([task({ id: "t1", status: "pending" }), task({ id: "t2", status: "pending", question: "Margin" })], { plan_ms: 900 });

  it("builds the activity tree from the events", async () => {
    const fetchMock = vi.fn(async () => sse([
      ["research_run", RUN],
      ["research_plan", plan],
      ["research_task", task({ id: "t1", status: "running", started_at: 950, model: "claude-sonnet-5-5" })],
      ["tool_call", call({ id: "t1.1", task: "t1" })],
      ["research_task", task({ id: "t1", status: "running", input_tokens: 300, source_count: 8 })],
      ["research_task", task({ id: "t2", status: "failed", question: "Margin", error: "Timed out" })],
      ["research_review", { tasks: ["t2"], wait_seconds: 45 }],
    ]));
    vi.stubGlobal("fetch", fetchMock);
    await act(() => sendTurn({ ws: 3, chatId: null, message: "Q?", mode: "Research", history: [], qc: new QueryClient() }));
    const body = JSON.parse((fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].body as string);
    expect(body).toMatchObject({ mode: "research", can_review: true, can_approve: true, new_chat: true });
    const ans = useStream.getState().live["new:3"].answer;
    expect(ans.run?.id).toBe("R1");
    expect(ans.research?.plan_ms).toBe(900);
    expect(ans.research?.tasks[0]).toMatchObject({ status: "running", input_tokens: 300, source_count: 8 });
    expect(ans.research?.tasks[0].steps?.map((c) => c.id)).toEqual(["t1.1"]);
    expect(ans.research?.tasks[1]).toMatchObject({ status: "failed", error: "Timed out" });
    expect(ans.steps).toEqual([]); // worker calls stay out of the timeline
    expect(ans.review).toBeNull(); // the stream ended: nothing is waiting any more
    expect(ans.streaming).toBe(false);
  });

  it("keeps the question while the run waits, and drops it when the run moves on", async () => {
    let push!: (s: string) => void;
    let close!: () => void;
    vi.stubGlobal("fetch", vi.fn(async () => new Response(new ReadableStream({
      start(c) {
        push = (s) => c.enqueue(new TextEncoder().encode(s));
        close = () => c.close();
      },
    }), { status: 200 })));
    const ev = (e: string, d: unknown) => push(`event: ${e}\ndata: ${JSON.stringify(d)}\n\n`);
    const turn = sendTurn({ ws: 3, chatId: null, message: "Q?", mode: "Research", history: [], qc: new QueryClient() });
    await vi.waitFor(() => expect(push).toBeDefined());
    ev("research_run", RUN);
    ev("research_plan", plan);
    ev("research_review", { tasks: ["t2"], wait_seconds: 30 });
    await vi.waitFor(() => expect(useStream.getState().live["new:3"].answer.review).toEqual({ tasks: ["t2"], wait_seconds: 30, asked_at: T0 + 7000 }));
    ev("research_review_done", { decision: "retry" });
    await vi.waitFor(() => expect(useStream.getState().live["new:3"].answer.review).toBeNull());
    close();
    await act(() => turn);
  });

  it("puts each chat tool call on its step, and the reasoning before it on the step before", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => sse([
      ["status", { step: "analyzing", detail: "Analyzing your question..." }],
      ["thinking", { text: "Look it up." }],
      ["status", { step: "retrieving", detail: "Searching: Q3" }],
      ["tool_call", call()],
      ["tool_call", call({ id: "c2", label: "crm · lookup", approval: "auto" })],
      ["status", { step: "generating", detail: "Generating answer..." }],
    ])));
    await act(() => sendTurn({ ws: 3, chatId: null, message: "Q3?", mode: "Thorough", history: [], qc: new QueryClient() }));
    const ans = useStream.getState().live["new:3"].answer;
    expect(ans.steps.map((s) => [s.step, s.detail, s.call?.id ?? null, s.thinking ?? null])).toEqual([
      ["analyzing", "Analyzing your question...", null, "Look it up."],
      ["retrieving", "Searching: Q3", "c1", null],
      ["tool", "crm · lookup", "c2", null],
      ["generating", "Generating answer...", null, null],
    ]);
  });

  it("reasoning written before a call that opens its own step stays on the step before", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => sse([
      ["status", { step: "analyzing", detail: "Analyzing your question..." }],
      ["thinking", { text: "Work out the margin." }],
      ["tool_call", call({ id: "c1", name: "calculate", label: "calculate", kind: "calculate" })],
      ["status", { step: "generating", detail: "Generating answer..." }],
      ["thinking", { text: "Now write." }],
    ])));
    await act(() => sendTurn({ ws: 3, chatId: null, message: "Margin?", mode: "Thorough", history: [], qc: new QueryClient() }));
    const ans = useStream.getState().live["new:3"].answer;
    expect(ans.steps.map((s) => [s.step, s.thinking ?? null])).toEqual([
      ["analyzing", "Work out the margin."],
      ["tool", null],
      ["generating", "Now write."],
    ]);
  });

  it("the final report carries each worker's calls", async () => {
    const final = research([task({ id: "t1", steps: [call({ id: "t1.1", task: "t1" }), call({ id: "t1.2", task: "t1" })] })]);
    vi.stubGlobal("fetch", vi.fn(async () => sse([
      ["research_run", RUN],
      ["research_plan", research([task({ id: "t1", status: "pending" })])],
      ["complete", { answer: "Report", sources: [], research: final }],
    ])));
    await act(() => sendTurn({ ws: 3, chatId: null, message: "Q?", mode: "Research", history: [], qc: new QueryClient() }));
    const ans = useStream.getState().live["new:3"].answer;
    expect(ans.research?.tasks[0].steps?.map((c) => c.id)).toEqual(["t1.1", "t1.2"]);
    expect(ans.run).toMatchObject({ finished: true, status: "done" });
  });

  it("an error ends the run on the page", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => sse([
      ["research_run", RUN],
      ["research_review", { tasks: ["t2"], wait_seconds: 45 }],
      ["error", { message: "Budget used up" }],
    ])));
    await act(() => sendTurn({ ws: 3, chatId: null, message: "Q?", mode: "Research", history: [], qc: new QueryClient() }));
    const ans = useStream.getState().live["new:3"].answer;
    expect(ans).toMatchObject({ streaming: false, error: "Budget used up", review: null });
    expect(ans.run).toMatchObject({ finished: true, status: "failed" });
  });
});

describe("following a run opened later (C3)", () => {
  it("plays the run's events into the chat, from its start", async () => {
    const fetchMock = vi.fn(async () => sse([
      ["chat", { id: 9, workspace_id: 3, title: "t", created: false }],
      ["research_run", RUN],
      ["research_plan", research([task({ id: "t1", status: "running" })])],
    ]));
    vi.stubGlobal("fetch", fetchMock);
    const qc = new QueryClient();
    let seen: V2Message | undefined;
    const stop = useStream.subscribe((s) => {
      if (s.live["9"]) seen = s.live["9"].answer;
    });
    await act(() => attachRun({ ws: 3, chatId: 9, run: { ...RUN, started_at: T0 - 60_000 }, question: "The full question?", qc }));
    stop();
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/rag/research/runs/R1/events");
    expect(init.method ?? "GET").toBe("GET");
    expect(seen?.research?.tasks[0].status).toBe("running");
    expect(seen?.startedAt).toBe(T0 - 60_000); // timers count from the run's start
    expect(useStream.getState().moved).toEqual({}); // the chat is not renamed
  });

  it("keeps the run's state as it is now, not as the replayed log began", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => sse([["research_run", { ...RUN, background: false, phase: "plan" }]])));
    let seen: V2Message | undefined;
    const stop = useStream.subscribe((s) => {
      if (s.live["9"]) seen = s.live["9"].answer;
    });
    await act(() => attachRun({ ws: 3, chatId: 9, run: { ...RUN, background: true, phase: "investigate" }, question: "Q", qc: new QueryClient() }));
    stop();
    expect(seen?.run).toMatchObject({ id: "R1", background: true, phase: "investigate" });
  });

  it("a run with another id replaces the one followed", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => sse([["research_run", { ...RUN, id: "R2", background: false }]])));
    let seen: V2Message | undefined;
    const stop = useStream.subscribe((s) => {
      if (s.live["9"]) seen = s.live["9"].answer;
    });
    await act(() => attachRun({ ws: 3, chatId: 9, run: { ...RUN, background: true }, question: "Q", qc: new QueryClient() }));
    stop();
    expect(seen?.run).toMatchObject({ id: "R2", background: false });
  });

  it("a new turn takes the run the server sends", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => sse([["research_run", { ...RUN, id: "R2" }]])));
    await act(() => sendTurn({ ws: 3, chatId: null, message: "Q?", mode: "Research", history: [], qc: new QueryClient() }));
    expect(useStream.getState().live["new:3"].answer.run?.id).toBe("R2");
  });

  it("does not open a second copy of a turn already shown", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    live();
    await attachRun({ ws: 3, chatId: 9, run: RUN, question: "Q", qc: new QueryClient() });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("the run id is sent safely in the address", async () => {
    const fetchMock = vi.fn(async () => sse([]));
    vi.stubGlobal("fetch", fetchMock);
    await act(() => attachRun({ ws: 3, chatId: 9, run: { ...RUN, id: "a/../b" }, question: "Q", qc: new QueryClient() }));
    expect((fetchMock.mock.calls[0] as unknown as [string])[0]).toBe("/api/v1/rag/research/runs/a%2F..%2Fb/events");
  });
});

describe("opening a chat whose research is still going (C3)", () => {
  const user = (content: string) => msg({ key: content, role: "user", content });

  it("follows the run, showing the question as the chat saved it", async () => {
    const fetchMock = vi.fn(async () => sse([["research_plan", research([task({ status: "running" })])]]));
    vi.stubGlobal("fetch", fetchMock);
    get.mockResolvedValue([{ ...RUN, id: "old", finished: true }, RUN]);
    const qc = new QueryClient();
    qc.setQueryData(qk.history(3, 9), { messages: [user("First?"), msg({ key: "x" }), user("The whole long question?")] });
    let shown: string | undefined;
    const stop = useStream.subscribe((s) => (shown = s.live["9"]?.user.content ?? shown));
    const run = await act(() => followRun(3, 9, qc));
    stop();
    expect(get).toHaveBeenCalledWith("/rag/research/3/runs?chat_id=9");
    expect(run?.id).toBe("R1");
    expect((fetchMock.mock.calls[0] as unknown as [string])[0]).toBe("/api/v1/rag/research/runs/R1/events");
    expect(shown).toBe("The whole long question?");
  });

  it("uses the run's copy of the question when the history has none", async () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => undefined)));
    get.mockResolvedValue([{ ...RUN, question: "Clipped q" }]);
    await followRun(3, 9, new QueryClient());
    expect(useStream.getState().live["9"].user.content).toBe("Clipped q");
    expect(useStream.getState().live["9"].answer).toMatchObject({ streaming: true, run: { id: "R1" } });
  });

  it("does nothing when no run is going, or the server cannot say", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    get.mockResolvedValueOnce([]);
    expect(await followRun(3, 9, new QueryClient())).toBeNull();
    get.mockResolvedValueOnce([{ ...RUN, finished: true }]);
    expect(await followRun(3, 9, new QueryClient())).toBeNull();
    get.mockRejectedValueOnce(new Error("offline"));
    expect(await followRun(3, 9, new QueryClient())).toBeNull();
    get.mockResolvedValueOnce({ detail: "odd answer" });
    expect(await followRun(3, 9, new QueryClient())).toBeNull();
    get.mockResolvedValueOnce(null);
    expect(await followRun(3, 9, new QueryClient())).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(useStream.getState().live).toEqual({});
  });

  it("does not ask when the chat already shows a live turn", async () => {
    live();
    expect(await followRun(3, 9, new QueryClient())).toBeNull();
    expect(get).not.toHaveBeenCalled();
  });

  it("does not open a second copy when a turn started while it asked", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    get.mockImplementation(async () => {
      live(); // the user sent a question meanwhile
      return [RUN];
    });
    expect(await followRun(3, 9, new QueryClient())).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("stopping (C3)", () => {
  it("stopping a research turn stops its run on the server too", () => {
    post.mockResolvedValue({ stopped: true });
    const m = live();
    const abort = useStream.getState().live["9"].abort;
    stopTurn("9");
    expect(post).toHaveBeenCalledWith("/rag/research/runs/R1/stop");
    expect(abort.signal.aborted).toBe(true);
    expect(m.run?.id).toBe("R1");
  });

  it("a chat turn, or an ended run, only closes the stream", () => {
    live({ run: undefined });
    stopTurn("9");
    live({ run: { ...RUN, finished: true } });
    stopTurn("9");
    expect(post).not.toHaveBeenCalled();
  });

  it("a refused stop is quiet (the stream is closed anyway)", async () => {
    post.mockRejectedValue(new Error("ended"));
    live();
    expect(() => stopTurn("9")).not.toThrow();
    await Promise.resolve();
  });

  it("controls of a turn that is not live say so without asking the server", async () => {
    expect(await runControl.proceed("nope")).toBe("The research has already ended");
    live({ run: { ...RUN, finished: true } });
    expect(await runControl.stopTask("9", "t1")).toBe("The research has already ended");
    expect(post).not.toHaveBeenCalled();
  });

  it("task ids are sent safely in the address", async () => {
    post.mockResolvedValue({ ...RUN });
    live();
    await runControl.retryTask("9", "t 1/x");
    expect(post).toHaveBeenCalledWith("/rag/research/runs/R1/tasks/t%201%2Fx/retry");
  });

  it("a control's answer updates the run, a stop's does not", async () => {
    live();
    post.mockResolvedValueOnce({ ...RUN, phase: "review" });
    await runControl.proceed("9");
    expect(useStream.getState().live["9"].answer.run?.phase).toBe("review");
    post.mockResolvedValueOnce({ stopped: true });
    await runControl.stopTask("9", "t1");
    expect(useStream.getState().live["9"].answer.run).toEqual({ ...RUN, phase: "review" });
  });

  it("a failed request without a message still says something", async () => {
    live();
    post.mockRejectedValueOnce(new Error(""));
    expect(await runControl.proceed("9")).toBe("That did not work");
  });
});
