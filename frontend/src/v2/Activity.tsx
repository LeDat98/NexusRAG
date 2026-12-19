/**
 * What the agent is doing (08 §13).
 *
 * C2: the details of one tool call (parameters, summary, result as plain
 * text, sources, time, approval), folded behind a "Details" button.
 * C1: the activity tree of a Deep Research answer: the coordinator's plan,
 * then one row per worker with its status, current step, model, time,
 * tokens, cost and sources; opening a worker lists its tool calls.
 * C3: Stop and Retry on workers, "Run in background", and the question the
 * run asks when some sub-questions found nothing.
 */
import { useEffect, useId, useState } from "react";
import {
  BarChart3,
  Check,
  ChevronDown,
  ChevronRight,
  Circle,
  CircleSlash,
  FileText,
  Globe,
  Loader2,
  RotateCcw,
  Square,
  Workflow,
  XCircle,
} from "lucide-react";
import type { ResearchTask, ToolCall } from "@/types";
import { runControl, useStream } from "./stream";
import { Ic } from "./ui";
import { fmtTokens, fmtUsd, shortModel } from "./usage";
import type { V2Message } from "./types";

function fmtDur(ms: number): string {
  if (ms < 1000) return "<1s";
  const s = Math.round(ms / 1000);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

const APPROVAL: Record<NonNullable<ToolCall["approval"]>, string> = {
  auto: "Ran without asking (allowed by policy)",
  approved: "Approved by you",
  declined: "Declined by you",
  expired: "Not run: no answer in time",
  blocked: "Blocked by policy",
};

/** A parameter value as text: strings as they are, anything else as JSON. */
export function argText(v: unknown): string {
  if (typeof v === "string") return v;
  try {
    return JSON.stringify(v) ?? String(v);
  } catch {
    return String(v);
  }
}

/** Names of the built-in tools in the user's words; other tools keep their label. */
const TOOL_WORDS: Record<string, string> = {
  search_documents: "Searched the documents",
  list_documents: "Listed the documents",
  read_document: "Read a document",
  calculate: "Calculated",
  use_skill: "Used a skill",
  grep: "Searched the files",
  glob: "Found files",
  read_file: "Read a file",
  web_search: "Searched the web",
  web_fetch: "Read a web page",
  code_execution: "Ran code",
};

/** What a call is called on its row: a label the server gave, else the tool in words. */
export function callLabel(c: ToolCall): string {
  if (c.label && c.label !== c.name) return c.label;
  return TOOL_WORDS[c.name] ?? (c.label || c.name || "Tool");
}

/** "3 of 4 questions done · 1 stopped": a worker that ended without findings is not done. */
export function researchProgress(tasks: ResearchTask[]): string {
  const n = tasks.length;
  const count = (s: ResearchTask["status"]) => tasks.filter((t) => t.status === s).length;
  const parts = [`${count("done")} of ${n} question${n === 1 ? "" : "s"} done`];
  if (count("failed")) parts.push(`${count("failed")} failed`);
  if (count("stopped")) parts.push(`${count("stopped")} stopped`);
  return parts.join(" · ");
}

/** Why a worker ended without findings, unless its status already says it. */
export function endReason(t: ResearchTask): string {
  if (!ended(t) || !t.error) return "";
  if (t.status === "stopped" && /^stopped by you\.?$/i.test(t.error.trim())) return "";
  return t.error;
}

/** The summary line of a call, in the user's words. */
export function callSummary(c: ToolCall): string {
  const s = (c.summary || "").trim();
  if (c.ok) return s || "Done";
  return s ? `Failed: ${s}` : "Failed";
}

/** One tool call: its summary, and its details behind a button (08 §13 C2). */
export function CallDetails({ call }: { call: ToolCall }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const args = Object.entries(call.args ?? {});
  const facts: string[] = [call.label || call.name];
  if (call.ms > 0) facts.push(fmtDur(call.ms));
  if (call.approval) facts.push(APPROVAL[call.approval] ?? call.approval);
  return (
    <div className="tcall">
      <div className="tsum">
        <span className={call.ok ? "" : "bad"}>{callSummary(call)}</span>
        <button
          type="button"
          className="tdet"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen(!open)}
        >
          Details
          <Ic icon={open ? ChevronDown : ChevronRight} />
        </button>
      </div>
      {open && (
        <div id={id} className="tbody" role="region" aria-label={`Details of ${call.label || call.name}`}>
          {args.length ? (
            <dl className="targs">
              {args.map(([k, v]) => (
                <div key={k}>
                  <dt>{k}</dt>
                  <dd className="mono">{argText(v)}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className="t3">No parameters</p>
          )}
          {/* plain text only: results come from documents and outside tools */}
          {call.result ? <pre className="tres mono">{call.result}</pre> : <p className="t3">No result text</p>}
          {call.sources?.length > 0 && (
            <p className="tsrc">
              Sources: <span className="mono">{call.sources.join(", ")}</span>
            </p>
          )}
          <p className="tfacts t3">{facts.join(" · ")}</p>
        </div>
      )}
    </div>
  );
}

const KIND = {
  documents: { icon: FileText, word: "Documents" },
  web: { icon: Globe, word: "Web" },
  data: { icon: BarChart3, word: "Data" },
} as const;

const STATUS: Record<ResearchTask["status"], string> = {
  pending: "Waiting",
  running: "Working",
  done: "Done",
  failed: "Failed",
  stopped: "Stopped",
};

const busy = (t: ResearchTask) => t.status === "running" || t.status === "pending";
const ended = (t: ResearchTask) => t.status === "failed" || t.status === "stopped";
/** the server allows two more runs of a sub-question (backend MAX_RETRIES) */
export const MAX_ATTEMPTS = 3;

/**
 * Whether a worker can run again now: it failed or was stopped, has runs
 * left, and the report is not being written yet (another worker still runs,
 * or the run is asking what to do).
 */
export function canRetry(t: ResearchTask, all: ResearchTask[], reviewing: boolean): boolean {
  if (!ended(t) || (t.attempts ?? 1) >= MAX_ATTEMPTS) return false;
  return reviewing || all.some(busy); // t itself has ended, so it is never one of them
}

/** The facts of a worker after its status, in reading order. */
export function workerFacts(t: ResearchTask, now: number): string[] {
  const out: string[] = [];
  const word = KIND[t.kind]?.word ?? t.kind;
  if (word) out.push(word);
  if (t.model) out.push(shortModel(t.model));
  const time = t.status === "running" && typeof t.started_at === "number" ? Math.max(0, now - t.started_at) : t.ms;
  if (time > 0) out.push(fmtDur(time));
  const tin = t.input_tokens ?? 0;
  const tout = t.output_tokens ?? 0;
  if (tin + tout > 0) out.push(`${fmtTokens(tin)} in · ${fmtTokens(tout)} out`);
  if (typeof t.cost_usd === "number") out.push(fmtUsd(t.cost_usd));
  if (t.source_count) out.push(`${t.source_count} source${t.source_count === 1 ? "" : "s"}`);
  if ((t.attempts ?? 1) > 1) out.push(`run ${t.attempts}`);
  return out;
}

/** The key of the live turn showing this answer, if it is live. */
function useLiveKey(msg: V2Message): string | null {
  return useStream((s) => {
    for (const [key, l] of Object.entries(s.live)) if (l.answer.key === msg.key) return key;
    return null;
  });
}

/** The run can be steered: the answer is live and its research run still going. */
function steerable(msg: V2Message): boolean {
  return !!msg.streaming && !!msg.run && !msg.run.finished;
}

function StatusIcon({ t }: { t: ResearchTask }) {
  switch (t.status) {
    case "running":
      return <Ic icon={Loader2} className="spin t3" />;
    case "pending":
      return <Ic icon={Circle} className="t3" />;
    case "failed":
      return <Ic icon={XCircle} className="bad" />;
    case "stopped":
      return <Ic icon={CircleSlash} className="t3" />;
    default:
      return <Ic icon={Check} className="t3" />;
  }
}

function Worker({
  t,
  all,
  now,
  liveKey,
  reviewing,
}: {
  t: ResearchTask;
  all: ResearchTask[];
  now: number;
  liveKey: string | null;
  reviewing: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [sending, setSending] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const id = useId();
  const steps = t.steps ?? [];
  const K = KIND[t.kind]?.icon ?? FileText;
  const act = async (f: () => Promise<string | null>) => {
    setSending(true);
    setErr(null);
    const why = await f();
    setSending(false);
    setErr(why);
  };
  // Stop/Retry fade out by themselves when the worker's state moves on
  useEffect(() => setErr(null), [t.status]);
  const status = STATUS[t.status] ?? t.status;
  const doing = t.status === "running" && t.detail ? t.detail.replace(/\.\.\.$|…$/, "") : "";
  const why = endReason(t);
  return (
    <li className={"worker " + t.status}>
      <div className="whead">
        <button
          type="button"
          className="wtoggle"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen(!open)}
        >
          <StatusIcon t={t} />
          <Ic icon={K} className="t3 wkind" />
          <span className="wq">{t.question}</span>
          <Ic icon={open ? ChevronDown : ChevronRight} className="t3" />
        </button>
        {liveKey && busy(t) && (
          <button
            type="button"
            className="btn cp ghost"
            disabled={sending}
            aria-label={`Stop: ${t.question}`}
            onClick={() => act(() => runControl.stopTask(liveKey, t.id))}
          >
            <Ic icon={Square} />
            Stop
          </button>
        )}
        {liveKey && canRetry(t, all, reviewing) && (
          <button
            type="button"
            className="btn cp ghost"
            disabled={sending}
            aria-label={`Retry: ${t.question}`}
            onClick={() => act(() => runControl.retryTask(liveKey, t.id))}
          >
            <Ic icon={RotateCcw} />
            Retry
          </button>
        )}
      </div>
      <p className="wmeta">
        <span className={"wstatus " + t.status}>{status}</span>
        {doing && <span> · {doing}</span>}
        {why && <span> · {why}</span>}
        {workerFacts(t, now).map((f, i) => (
          <span key={i} className="t3">
            {" "}
            · {f}
          </span>
        ))}
      </p>
      {err && (
        <p className="werr" role="alert">
          {err}
        </p>
      )}
      {open && (
        <div id={id} className="wbody">
          {t.rationale && <p className="t3 wwhy">{t.rationale}</p>}
          {steps.length ? (
            <ol className="wsteps" aria-label={`Steps of: ${t.question}`}>
              {steps.map((c) => (
                <li key={c.id}>
                  <span className="wslabel">{callLabel(c)}</span>
                  <CallDetails call={c} />
                </li>
              ))}
            </ol>
          ) : (
            <p className="t3">{busy(t) ? "No tool calls yet" : "No tool calls"}</p>
          )}
        </div>
      )}
    </li>
  );
}

/** The research part of the timeline: plan, then one row per worker (08 §13 C1). */
export function Activity({ msg, now }: { msg: V2Message; now: number }) {
  const liveKey = useLiveKey(msg);
  const r = msg.research;
  if (!r?.tasks?.length) return null;
  const key = steerable(msg) ? liveKey : null;
  const facts: string[] = [];
  if (r.orchestrator_model) facts.push(shortModel(r.orchestrator_model));
  if (typeof r.plan_ms === "number" && r.plan_ms > 0) facts.push(fmtDur(r.plan_ms));
  // answers saved before plan_cost_usd existed keep it in the cost breakdown
  const planCost = typeof r.plan_cost_usd === "number" ? r.plan_cost_usd : r.cost_breakdown?.plan?.estimated_cost_usd;
  if (typeof planCost === "number") facts.push(fmtUsd(planCost));
  const n = r.tasks.length;
  return (
    <li className="tstep activity">
      <div className="thead">
        <Ic icon={Workflow} className="t3" />
        <span className="tlabel">
          Planned {n} question{n === 1 ? "" : "s"}
          {facts.length > 0 && <span className="t3"> · {facts.join(" · ")}</span>}
        </span>
      </div>
      <ul className="workers" aria-label="Research questions">
        {r.tasks.map((t) => (
          <Worker key={t.id} t={t} all={r.tasks} now={now} liveKey={key} reviewing={!!msg.review} />
        ))}
      </ul>
    </li>
  );
}

/** "Run in background" next to the status of a live research run (08 §13 C3). */
export function BackgroundToggle({ msg }: { msg: V2Message }) {
  const liveKey = useLiveKey(msg);
  const [sending, setSending] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  if (!liveKey || !steerable(msg) || msg.review) return null;
  const on = !!msg.run?.background;
  return (
    <>
      <button
        type="button"
        className={"btn cp ghost bgtoggle" + (on ? " on" : "")}
        aria-pressed={on}
        disabled={sending}
        title={on ? "The research goes on if you close this page; you get a notification when it ends" : undefined}
        onClick={async () => {
          setSending(true);
          setErr(await runControl.background(liveKey, !on));
          setSending(false);
        }}
      >
        {on && <Ic icon={Check} />}
        Run in background
      </button>
      {on && <span className="t3 bgnote">You'll get a notification when it's done</span>}
      {err && (
        <span className="werr" role="alert">
          {err}
        </span>
      )}
    </>
  );
}

/** Re-renders every second while `on`. */
function useTick(on: boolean) {
  const [, set] = useState(0);
  useEffect(() => {
    if (!on) return;
    const t = setInterval(() => set((x) => x + 1), 1000);
    return () => clearInterval(t);
  }, [on]);
}

/** Seconds left of a review that arrived at `askedAt` and waits `wait` seconds. */
export function secondsLeft(askedAt: number, wait: number, at = Date.now()): number {
  return Math.max(0, Math.ceil(wait - (at - askedAt) / 1000));
}

/**
 * Some sub-questions found nothing: retry them, or write the report without
 * them. The run writes the report by itself when the time runs out.
 */
export function ReviewPrompt({ msg }: { msg: V2Message }) {
  const liveKey = useLiveKey(msg);
  const [sending, setSending] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const review = msg.review;
  useTick(!!review);
  if (!review || !liveKey || !steerable(msg)) return null;
  const tasks = msg.research?.tasks ?? [];
  const failed = tasks.filter((t) => review.tasks.includes(t.id));
  const retryable = failed.filter((t) => canRetry(t, tasks, true));
  const n = failed.length || review.tasks.length;
  const left = secondsLeft(review.asked_at, review.wait_seconds);
  const go = async (f: () => Promise<string | null>) => {
    setSending(true);
    setErr(null);
    const why = await f();
    setSending(false);
    setErr(why);
  };
  const retryAll = async () => {
    for (const t of retryable) {
      const why = await runControl.retryTask(liveKey, t.id);
      if (why) return why;
    }
    return null;
  };
  return (
    <div className="rreview" role="group" aria-labelledby={`${msg.key}-rv`}>
      <p id={`${msg.key}-rv`}>
        {n === 1 ? "1 question found nothing." : `${n} questions found nothing.`}{" "}
        {retryable.length ? "Retry, or write the report without " + (n === 1 ? "it." : "them.") : "The report can be written without " + (n === 1 ? "it." : "them.")}
      </p>
      {failed.length > 0 && (
        <ul className="t3">
          {failed.map((t) => (
            <li key={t.id}>
              {t.question}
              {endReason(t) ? ` (${endReason(t)})` : ""}
            </li>
          ))}
        </ul>
      )}
      <div className="ract">
        {retryable.length > 0 && (
          <button type="button" className="btn cp pri" disabled={sending} onClick={() => go(retryAll)}>
            <Ic icon={RotateCcw} />
            {retryable.length === 1 ? "Retry" : `Retry ${retryable.length}`}
          </button>
        )}
        <button type="button" className="btn cp sec" disabled={sending} onClick={() => go(() => runControl.proceed(liveKey))}>
          Write the report now
        </button>
        <span className="t3" aria-live="off">
          Writes it in {left}s
        </span>
      </div>
      {err && (
        <p className="werr" role="alert">
          {err}
        </p>
      )}
    </div>
  );
}
