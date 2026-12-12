// @vitest-environment jsdom
/** The reasoning timeline (03 §5.5): open while the assistant works, with
 *  each step, its time and the reasoning as it arrives; folded into one line
 *  once the answer is being written; the same steps and reasoning again when
 *  opened later or loaded from history. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient } from "@tanstack/react-query";
import { fmtMs, StatusLine, stepLabel, Thought } from "./Reasoning";
import { usePrefs, UI_DEFAULTS } from "./prefs";
import { addThinking, sendTurn, useStream } from "./stream";
import { toV2Message } from "./data";
import type { V2Message } from "./types";

vi.mock("@/lib/api", async () => {
  const real = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ApiError: real.ApiError, BASE_URL: "/api/v1", authHeaders: () => ({}), toApiError: real.toApiError,
    api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn(), delete: vi.fn(), getText: vi.fn() },
  };
});

const T0 = 1_000_000;

function msg(over: Partial<V2Message> = {}): V2Message {
  return {
    key: "a1", role: "assistant", content: "", sources: [], images: [], provenance: null, steps: [], ...over,
  };
}

const working = (over: Partial<V2Message> = {}) =>
  msg({
    streaming: true,
    startedAt: T0,
    steps: [
      { step: "analyzing", detail: "Analyzing your question...", at: 0, thinking: "I need **Q3 revenue** first." },
      { step: "retrieving", detail: "Searching: Q3 revenue", at: 2000, thinking: "Two sources agree." },
    ],
    ...over,
  });

const toggle = () => screen.getByRole("button", { name: /steps and reasoning/ });
const fold = (c: HTMLElement) => c.querySelector(".fold") as HTMLElement;

beforeEach(() => {
  usePrefs.setState({ loaded: true, ui: { ...UI_DEFAULTS } });
  vi.spyOn(Date, "now").mockReturnValue(T0 + 7000);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("while the assistant works", () => {
  it("opens the timeline with each step, its time and the reasoning as it arrives", () => {
    const { container } = render(<div className="v2"><StatusLine msg={working()} /></div>);
    expect(toggle().getAttribute("aria-expanded")).toBe("true");
    expect(fold(container).className).toContain("open");
    expect(fold(container).hasAttribute("inert")).toBe(false);
    const steps = within(screen.getByRole("list", { name: "Steps" })).getAllByRole("listitem");
    expect(steps.map((li) => li.querySelector(".tlabel")?.textContent)).toEqual([
      "Reading the question", "Searching: Q3 revenue",
    ]);
    // a finished step shows how long it took; the running one counts up
    expect(steps[0].querySelector(".tdur")?.textContent).toBe("2s");
    expect(steps[1].querySelector(".tdur")?.textContent).toBe("5s");
    expect(steps[1].className).toContain("run");
    expect(steps[1].querySelector(".spin")).not.toBeNull();
    expect(steps[0].querySelector(".spin")).toBeNull();
    // the running step's reasoning is the live one, with a caret; earlier reasoning stays readable
    const live = screen.getByTestId("live-thought");
    expect(steps[1].contains(live)).toBe(true);
    expect(live.textContent).toBe("Two sources agree.");
    expect(live.querySelector(".tcaret")).not.toBeNull();
    expect(steps[0].querySelector(".thought strong")?.textContent).toBe("Q3 revenue");
    // the header says what is happening and for how long, in plain words
    expect(screen.getByRole("status").textContent).toContain("Searching: Q3 revenue");
    expect(screen.getByRole("status").textContent).toContain("7s");
  });

  it("folds into one line as soon as the answer is being written", () => {
    const { container, rerender } = render(<StatusLine msg={working()} />);
    expect(toggle().getAttribute("aria-expanded")).toBe("true");
    rerender(<StatusLine msg={working({ content: "Q3 revenue was" })} />);
    expect(toggle().getAttribute("aria-expanded")).toBe("false");
    expect(fold(container).className).not.toContain("open");
    // folded content is kept for the closing animation but cannot be reached
    expect(fold(container).hasAttribute("inert")).toBe(true);
    expect(fold(container).getAttribute("aria-hidden")).toBe("true");
  });

  it("calls the last model step 'Writing the answer' once text arrives, 'Thinking it through' before", () => {
    const steps = [{ step: "generating", detail: "Generating answer...", at: 0 }];
    const { rerender } = render(<StatusLine msg={msg({ streaming: true, startedAt: T0, steps })} />);
    expect(screen.getByRole("status").textContent).toContain("Thinking it through");
    rerender(<StatusLine msg={msg({ streaming: true, startedAt: T0, steps, content: "Q3" })} />);
    expect(screen.getByRole("status").textContent).toContain("Writing the answer");
  });

  it("keeps the person's choice: closed stays closed while working, open stays open while writing", async () => {
    const { rerender } = render(<StatusLine msg={working()} />);
    await userEvent.click(toggle());
    expect(toggle().getAttribute("aria-expanded")).toBe("false");
    rerender(<StatusLine msg={working({ steps: [...working().steps, { step: "tool", detail: "Calculating", at: 4000 }] })} />);
    expect(toggle().getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(toggle());
    rerender(<StatusLine msg={working({ content: "Q3 revenue was" })} />);
    expect(toggle().getAttribute("aria-expanded")).toBe("true");
  });

  it("starts folded when the person turned the reasoning off, and still opens on request", async () => {
    usePrefs.setState({ ui: { ...UI_DEFAULTS, reasoning: false } });
    render(<StatusLine msg={working()} />);
    expect(toggle().getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(toggle());
    expect(toggle().getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByTestId("live-thought").textContent).toBe("Two sources agree.");
  });

  it("shows only 'Thinking' with no toggle before anything has happened", () => {
    render(<StatusLine msg={msg({ streaming: true, startedAt: T0 + 6900 })} />);
    expect(screen.getByRole("status").textContent).toBe("Thinking");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("lists research questions with their state", () => {
    const research = {
      plan: "", tasks: [
        { id: 1, question: "Revenue by region", status: "done" },
        { id: 2, question: "Margin by region", status: "running" },
        { id: 3, question: "Risks", status: "failed" },
      ],
    } as unknown as V2Message["research"];
    render(<StatusLine msg={msg({ streaming: true, startedAt: T0, research })} />);
    expect(screen.getByRole("status").textContent).toContain("Researching · 1 of 3 questions done · 1 failed");
    const items = within(screen.getByRole("list", { name: "Research questions" })).getAllByRole("listitem");
    expect(items.map((li) => li.querySelector(".wq")?.textContent)).toEqual(["Revenue by region", "Margin by region", "Risks"]);
    // the state is written out, not shown by colour or icon alone
    expect(items.map((li) => li.querySelector(".wstatus")?.textContent)).toEqual(["Done", "Working", "Failed"]);
    expect(items[1].querySelector(".spin")).not.toBeNull();
  });
});

describe("once the answer is done", () => {
  const done = (over: Partial<V2Message> = {}) =>
    working({ streaming: false, content: "Q3 revenue was 79.6.", elapsedMs: 9000, ...over });

  it("is one line that opens the same steps, times and reasoning", async () => {
    const { container } = render(<StatusLine msg={done({ sources: [{ index: "ab", document_id: 4 } as never] })} />);
    const line = screen.getByRole("button", { name: /Searched 1 document · 2 steps · 9s/ });
    expect(line.getAttribute("aria-expanded")).toBe("false");
    expect(fold(container).hasAttribute("inert")).toBe(true);
    await userEvent.click(line);
    expect(line.getAttribute("aria-expanded")).toBe("true");
    const steps = within(screen.getByRole("list", { name: "Steps" })).getAllByRole("listitem");
    expect(steps.map((li) => li.querySelector(".tdur")?.textContent)).toEqual(["2s", "7s"]);
    expect(steps.map((li) => li.querySelector(".thought")?.textContent)).toEqual([
      "I need Q3 revenue first.", "Two sources agree.",
    ]);
    expect(screen.queryByTestId("live-thought")).toBeNull();
    expect(container.querySelector(".spin, .tcaret")).toBeNull();
  });

  it("shows the reasoning of answers saved before steps kept their own", async () => {
    render(<StatusLine msg={done({ steps: [{ step: "retrieving", detail: "Searching" }], thinking: "Old reasoning." })} />);
    await userEvent.click(screen.getByRole("button"));
    const items = within(screen.getByRole("list", { name: "Steps" })).getAllByRole("listitem");
    expect(items[0].textContent).toBe("ReasoningOld reasoning.");
    expect(items[1].querySelector(".tdur")).toBeNull(); // no times saved: none shown
  });

  it("times a step by its own call when calls ran side by side", async () => {
    const call = (id: string, name: string, ms: number) =>
      ({ id, name, kind: "search", args: {}, ok: true, ms, summary: "Done", result: "", sources: [] }) as never;
    render(
      <StatusLine
        msg={done({
          elapsedMs: 65_100,
          steps: [
            { step: "retrieving", detail: "Reading a.md", at: 0, call: call("r", "read_file", 25) },
            { step: "retrieving", detail: "Searching: margin", at: 57_000, call: call("s", "search_documents", 56_500) },
            { step: "generating", detail: "Writing", at: 57_100 },
          ],
        })}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: /steps/ }));
    const steps = within(screen.getByRole("list", { name: "Steps" })).getAllByRole("listitem");
    // Not the 57s gap to the next step: the read itself took 25ms.
    expect(steps.map((li) => li.querySelector(".tdur")?.textContent)).toEqual(["<1s", "57s", "8s"]);
  });

  it("offers the reasoning alone when there were no steps", async () => {
    render(<StatusLine msg={done({ steps: [], thinking: "Just thought." })} />);
    await userEvent.click(screen.getByRole("button", { name: /^Reasoned · 9s$/ }));
    expect(screen.getByText("Just thought.")).toBeTruthy();
  });

  it("shows nothing when there is nothing to say", () => {
    const { container } = render(<StatusLine msg={msg({ content: "Hi." })} />);
    expect(container.innerHTML).toBe("");
  });
});

describe("pieces", () => {
  it("writes reasoning as text: bold kept, paragraphs split, markup never run", () => {
    const { container } = render(<Thought text={"**Plan**\n\nRead the <img src=x onerror=alert(1)> table.\n\n\nThen add."} />);
    expect([...container.querySelectorAll("p")].map((p) => p.textContent)).toEqual([
      "Plan", "Read the <img src=x onerror=alert(1)> table.", "Then add.",
    ]);
    expect(container.querySelector("strong")?.textContent).toBe("Plan");
    expect(container.querySelector("img")).toBeNull();
  });

  it("names steps in plain words", () => {
    expect(stepLabel({ step: "analyzing", detail: "Analyzing your question..." }, false, false)).toBe("Reading the question");
    expect(stepLabel({ step: "analyzing", detail: "Planning the research..." }, false, false)).toBe("Planning the research");
    expect(stepLabel({ step: "generating", detail: "Generating answer..." }, false, true)).toBe("Thinking it through");
    expect(stepLabel({ step: "generating", detail: "Generating answer..." }, true, true)).toBe("Writing the answer");
    expect(stepLabel({ step: "tool", detail: "" }, true, false)).toBe("Working");
  });

  it("formats durations", () => {
    expect([fmtMs(0), fmtMs(999), fmtMs(1400), fmtMs(59_400), fmtMs(61_000), fmtMs(600_000)]).toEqual([
      "<1s", "<1s", "1s", "59s", "1m 01s", "10m 00s",
    ]);
  });

  it("adds reasoning to the running step, or to a first step when none has started", () => {
    const a = addThinking(msg(), "Hmm. ", 100);
    expect(a.steps).toEqual([{ step: "analyzing", detail: "Thinking", at: 100, thinking: "Hmm. " }]);
    const b = addThinking({ ...a, steps: [...a.steps, { step: "retrieving", detail: "S", at: 300 }] }, "Ok.", 400);
    expect(b.steps.map((s) => s.thinking)).toEqual(["Hmm. ", "Ok."]);
    expect(b.thinking).toBe("Hmm. Ok.");
  });
});

describe("history", () => {
  it("keeps each step's time and reasoning, and folds reasoning saved on hidden steps into the one before", () => {
    const m = toV2Message({
      id: 1, message_id: "m-1", role: "assistant", content: "x", sources: [], image_refs: [], provenance: null,
      created_at: "", thinking: "A B C",
      agent_steps: [
        { step: "analyzing", detail: "Analyzing your question...", at: 0, thinking: "A " },
        { step: "retrieving", detail: "Searching", at: 900 },
        { step: "sources_found", detail: "Found 2 sources", at: 1500, thinking: "B " },
        { step: "generating", detail: "Generating answer...", at: 1500, thinking: "C" },
        { step: "done", detail: "Done", at: 3000 },
      ],
    } as never);
    expect(m.thinking).toBe("A B C");
    expect(m.steps).toEqual([
      { step: "analyzing", detail: "Analyzing your question...", at: 0, thinking: "A " },
      { step: "retrieving", detail: "Searching", at: 900, thinking: "B " },
      { step: "generating", detail: "Generating answer...", at: 1500, thinking: "C" },
    ]);
  });

  it("reads old answers without times or reasoning", () => {
    const m = toV2Message({
      id: 1, message_id: "m-1", role: "assistant", content: "x", sources: null, image_refs: null, provenance: null,
      created_at: "", agent_steps: [{ step: "retrieving", detail: "Searching" }],
    } as never);
    expect(m.steps).toEqual([{ step: "retrieving", detail: "Searching" }]);
    expect(m.thinking).toBeNull();
  });
});

function sse(events: [string, unknown][]): Response {
  const body = events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join("");
  return new Response(new ReadableStream({
    start(c) {
      c.enqueue(new TextEncoder().encode(body));
      c.close();
    },
  }), { status: 200 });
}

describe("the stream", () => {
  it("puts each piece of reasoning on the step that was running, in order", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => sse([
      ["status", { step: "analyzing", detail: "Analyzing your question..." }],
      ["thinking", { text: "Need " }],
      ["thinking", { text: "Q3. " }],
      ["status", { step: "retrieving", detail: "Searching: Q3" }],
      ["status", { step: "sources_found", detail: "Found 2" }],
      ["status", { step: "generating", detail: "Generating answer..." }],
      ["thinking", { text: "Both agree." }],
      ["token", { text: "Q3 was 79.6." }],
      ["status", { step: "done", detail: "Done" }],
      ["complete", { answer: "Q3 was 79.6.", sources: [], thinking: "Need Q3. Both agree." }],
    ])));
    await act(() => sendTurn({ ws: 3, chatId: null, message: "Q3?", mode: "Thorough", history: [], qc: new QueryClient() }));
    const ans = useStream.getState().live["new:3"].answer;
    expect(ans.steps.map((s) => [s.step, s.thinking ?? null])).toEqual([
      ["analyzing", "Need Q3. "], ["retrieving", null], ["generating", "Both agree."],
    ]);
    expect(ans.steps.every((s) => typeof s.at === "number" && s.at >= 0)).toBe(true);
    expect(ans.thinking).toBe("Need Q3. Both agree.");
    expect(ans.streaming).toBe(false);
  });
});
