/**
 * The status line and reasoning timeline of an answer (03 §5.5).
 *
 * While the assistant works the timeline is open: each step with its time,
 * the running one with a spinner, and the reasoning the model writes as it
 * arrives. Once the answer starts to be written it folds into one line
 * ("Searched 3 documents · 6 steps · 41s ▸"); opening it shows the same
 * steps with their reasoning, also for answers loaded from history.
 */
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Check, CheckCircle2, ChevronDown, ChevronRight, Loader2 } from "lucide-react";
import { Activity, BackgroundToggle, CallDetails, callLabel, researchProgress, ReviewPrompt } from "./Activity";
import { isOutside } from "./data";
import { useUi } from "./prefs";
import { Ic } from "./ui";
import type { StatusStep, V2Message } from "./types";

export function fmtMs(ms: number): string {
  if (ms < 1000) return "<1s";
  const s = Math.round(ms / 1000);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

/** The words a person reads for a step (03 §5.5: user language, never tool names). */
export function stepLabel(s: StatusStep, last: boolean, writing: boolean): string {
  const detail = s.detail.replace(/\.\.\.$|…$/, "").trim();
  switch (s.step) {
    case "analyzing":
      return detail && !/^analy[sz]ing your question$/i.test(detail) ? detail : "Reading the question";
    case "generating":
      return last && writing ? "Writing the answer" : "Thinking it through";
    case "tool":
      return s.call && (!detail || detail === s.call.name) ? callLabel(s.call) : detail || "Working";
    default:
      return detail || "Working";
  }
}

/** Reasoning as the model wrote it: paragraphs, with **bold** kept as bold. */
export function Thought({ text, live }: { text: string; live?: boolean }) {
  const paras = text.trim().split(/\n{2,}/);
  return (
    <>
      {paras.map((p, i) => (
        <p key={i}>
          {inlineBold(p)}
          {live && i === paras.length - 1 && <span className="tcaret" aria-hidden />}
        </p>
      ))}
    </>
  );
}

function inlineBold(p: string): ReactNode[] {
  return p.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    /^\*\*[^*]+\*\*$/.test(part) ? <strong key={i}>{part.slice(2, -2)}</strong> : part,
  );
}

/** Re-renders every second while `on`, for the running timers. */
function useTick(on: boolean) {
  const [, set] = useState(0);
  useEffect(() => {
    if (!on) return;
    const t = setInterval(() => set((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [on]);
}

/** The reasoning of the running step: its last lines, kept scrolled to the end. */
function LiveThought({ text }: { text: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const [over, setOver] = useState(false);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    setOver(el.scrollHeight > el.clientHeight + 1);
  }, [text]);
  return (
    <div ref={ref} className={"thought live" + (over ? " over" : "")} data-testid="live-thought">
      <Thought text={text} live />
    </div>
  );
}

function Trail({ msg, now }: { msg: V2Message; now: number }) {
  const steps = msg.steps;
  const writing = !!msg.content;
  const lone = !steps.some((s) => s.thinking) && msg.thinking; // answers saved before per-step reasoning
  return (
    <ol className="trail" aria-label="Steps">
      {lone && (
        <li className="tstep">
          <div className="thead">
            <Ic icon={Check} className="t3" />
            <span>Reasoning</span>
          </div>
          <div className="thought">
            <Thought text={lone} />
          </div>
        </li>
      )}
      {steps.map((s, i) => {
        const last = i === steps.length - 1;
        const running = !!msg.streaming && last;
        const end = last ? (msg.streaming ? now : msg.elapsedMs) : steps[i + 1].at;
        // A step with a finished call shows the call's own time: calls can run side by side,
        // so the gap to the next step is not how long this one took.
        const dur =
          s.call && typeof s.call.ms === "number"
            ? s.call.ms
            : typeof s.at === "number" && typeof end === "number"
              ? end - s.at
              : null;
        return (
          <li key={i} className={"tstep" + (running ? " run" : "")}>
            <div className="thead">
              {running ? <Ic icon={Loader2} className="spin t3" /> : <Ic icon={Check} className="t3" />}
              <span className="tlabel">{stepLabel(s, last, writing)}</span>
              {dur !== null && dur >= 0 && <span className="tdur">{fmtMs(dur)}</span>}
            </div>
            {s.call && <CallDetails call={s.call} />}
            {s.thinking &&
              (running ? (
                <LiveThought text={s.thinking} />
              ) : (
                <div className="thought">
                  <Thought text={s.thinking} />
                </div>
              ))}
          </li>
        );
      })}
      <Activity msg={msg} now={now} />
    </ol>
  );
}

export function StatusLine({ msg }: { msg: V2Message }) {
  const showLive = useUi("reasoning");
  // null: follow the default (open while working, folded once writing or done)
  const [userOpen, setUserOpen] = useState<boolean | null>(null);
  const id = useId();
  useTick(!!msg.streaming);
  const now = msg.startedAt ? Date.now() - msg.startedAt : 0;

  const tasks = msg.research?.tasks ?? [];
  const hasTrail = msg.steps.length > 0 || tasks.length > 0 || !!msg.thinking;

  if (msg.streaming) {
    const last = msg.steps[msg.steps.length - 1];
    const label = tasks.length
      ? `Researching · ${researchProgress(tasks)}`
      : last
        ? stepLabel(last, true, !!msg.content)
        : msg.content
          ? "Writing the answer"
          : "Thinking";
    const open = hasTrail && (userOpen ?? (showLive && !msg.content));
    return (
      <div className="status-wrap">
        <div className="status" role="status" aria-live="polite">
          <Ic icon={Loader2} className="spin t3" />
          <span className="slabel">{label}</span>
          {now >= 1000 && <span className="t3">· {fmtMs(now)}</span>}
          <BackgroundToggle msg={msg} />
          {hasTrail && (
            <button
              className="stoggle"
              aria-expanded={open}
              aria-controls={id}
              aria-label={open ? "Hide steps and reasoning" : "Show steps and reasoning"}
              onClick={() => setUserOpen(!open)}
            >
              <Ic icon={open ? ChevronDown : ChevronRight} />
            </button>
          )}
        </div>
        <ReviewPrompt msg={msg} />
        {hasTrail && (
          <div id={id} className={"fold" + (open ? " open" : "")} inert={!open} aria-hidden={!open}>
            <div>
              <Trail msg={msg} now={now} />
            </div>
          </div>
        )}
      </div>
    );
  }

  const docs = new Set(msg.sources.filter((s) => !isOutside(s.source_type)).map((s) => s.document_id)).size;
  const web = msg.sources.filter((s) => s.source_type === "web").length;
  const tools = msg.sources.filter((s) => s.source_type === "tool").length;
  const parts: string[] = [];
  if (tasks.length) parts.push(`Researched ${tasks.length} question${tasks.length === 1 ? "" : "s"}`);
  if (docs) parts.push(`Searched ${docs} document${docs === 1 ? "" : "s"}`);
  if (web) parts.push(`${web} web page${web === 1 ? "" : "s"}`);
  if (tools) parts.push(`${tools} tool result${tools === 1 ? "" : "s"}`);
  if (msg.steps.length) parts.push(`${msg.steps.length} step${msg.steps.length === 1 ? "" : "s"}`);
  else if (msg.thinking) parts.push("Reasoned");
  if (msg.elapsedMs) parts.push(fmtMs(msg.elapsedMs));
  if (!parts.length) return null;
  const open = hasTrail && (userOpen ?? false);
  return (
    <div className="status-wrap">
      <button className="status" aria-expanded={open} aria-controls={id} onClick={() => setUserOpen(!open)} disabled={!hasTrail}>
        <Ic icon={CheckCircle2} className="ok" />
        <span>{parts.join(" · ")}</span>
        {hasTrail && <Ic icon={open ? ChevronDown : ChevronRight} />}
      </button>
      {hasTrail && (
        <div id={id} className={"fold" + (open ? " open" : "")} inert={!open} aria-hidden={!open}>
          <div>
            <Trail msg={msg} now={0} />
          </div>
        </div>
      )}
    </div>
  );
}
