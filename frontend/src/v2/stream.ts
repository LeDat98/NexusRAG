/**
 * Live turns for the v2 UI.
 *
 * A turn streams into a store keyed by chat ("new:<ws>" until the server
 * names the chat), so leaving a chat while it answers keeps the answer
 * going and coming back shows it. When the turn completes the persisted
 * history is refetched and the live copy is dropped.
 */
import { create } from "zustand";
import type { QueryClient } from "@tanstack/react-query";
import { BASE_URL, api, authHeaders, toApiError } from "@/lib/api";
import type { ResearchInfo, ResearchRun, ResearchTask, ToolCall } from "@/types";
import { qk } from "./data";
import type { Approval, Chat, Mode, ModelChoice, StatusStep, V2Message } from "./types";

export const newKey = (ws: number) => `new:${ws}`;

/** Adds a piece of reasoning to the step that is running (a first "analyzing" step if none yet). */
export function addThinking(m: V2Message, text: string, at: number): V2Message {
  const steps = m.steps.length ? [...m.steps] : [{ step: "analyzing", detail: "Thinking", at }];
  const last = steps[steps.length - 1];
  steps[steps.length - 1] = { ...last, thinking: (last.thinking ?? "") + text };
  return { ...m, steps, thinking: (m.thinking ?? "") + text };
}

interface Live {
  user: V2Message;
  answer: V2Message;
  abort: AbortController;
}

interface StreamState {
  live: Record<string, Live>;
  /** set when the server names the chat of a "new:<ws>" turn */
  moved: Record<string, number>;
  /** live answer key -> id of the saved message, so open refs can follow it */
  renamed: Record<string, string>;
  /** answer time by saved message id (the server does not keep it) */
  elapsed: Record<string, number>;
  put: (key: string, live: Live | null) => void;
  patch: (key: string, f: (a: V2Message) => V2Message) => void;
  move: (from: string, to: string, chatId: number) => void;
}

export const useStream = create<StreamState>((set) => ({
  live: {},
  moved: {},
  renamed: {},
  elapsed: {},
  put: (key, live) =>
    set((s) => {
      const next = { ...s.live };
      if (live) next[key] = live;
      else delete next[key];
      return { live: next };
    }),
  patch: (key, f) =>
    set((s) => (s.live[key] ? { live: { ...s.live, [key]: { ...s.live[key], answer: f(s.live[key].answer) } } } : s)),
  move: (from, to, chatId) =>
    set((s) => {
      if (!s.live[from]) return s;
      const next = { ...s.live, [to]: s.live[from] };
      delete next[from];
      return { live: next, moved: { ...s.moved, [from]: chatId } };
    }),
}));

export interface SendArgs {
  ws: number;
  chatId: number | null; // null: start a new chat
  message: string;
  mode: Mode;
  /** a model and effort picked on this page; absent: the chat keeps its own */
  choice?: ModelChoice;
  history: { role: string; content: string }[];
  qc: QueryClient;
  onChat?: (chat: Chat & { created: boolean }) => void;
}

/** Request flags for each answer mode (02 D5; 07_BUILD.md explains Thorough). */
export function modeFlags(mode: Mode) {
  // this UI can ask what to do about failed sub-questions (08 §13 C3)
  if (mode === "Research") return { mode: "research", research_depth: "standard", include_web: false, can_review: true };
  return { enable_thinking: mode === "Thorough", force_search: false };
}

let seq = 0;
const k = () => `live-${Date.now()}-${seq++}`;

/** Steps a finished tool call belongs to (backend chat_agent WORK_STEPS). */
const WORK_STEPS = new Set(["retrieving", "tool", "skill"]);

/**
 * Adds a finished tool call (08 §13 C2), the way the server saves it: a
 * worker's call goes to its research task; any other call to the step that
 * announced it, or a step of its own when that step has one already or is
 * not a tool step.
 */
export function addCall(m: V2Message, call: ToolCall, at: number): V2Message {
  if (call.task) {
    if (!m.research) return m;
    return {
      ...m,
      research: {
        ...m.research,
        tasks: m.research.tasks.map((t) =>
          t.id === call.task ? { ...t, steps: [...(t.steps ?? []).filter((x) => x.id !== call.id), call] } : t,
        ),
      },
    };
  }
  const steps = [...m.steps];
  const last = steps[steps.length - 1];
  if (last && !last.call && WORK_STEPS.has(last.step)) steps[steps.length - 1] = { ...last, call };
  else steps.push({ step: "tool", detail: call.label || call.name || "Tool", at, call });
  return { ...m, steps };
}

/** A new state of one research task; its tool calls stay (the event does not carry them). */
export function updateTask(m: V2Message, t: ResearchTask): V2Message {
  if (!m.research) return m;
  return {
    ...m,
    research: {
      ...m.research,
      tasks: m.research.tasks.map((x) => (x.id === t.id ? { ...x, ...t, steps: t.steps ?? x.steps } : x)),
    },
  };
}

interface Turn {
  key: string;
  ws: number;
  chatId: number | null;
  /** Date.now() at the start of the turn */
  started: number;
  qc: QueryClient;
  /** the chat is new: follow it to its id when the server names it */
  fresh: boolean;
  onChat?: (chat: Chat & { created: boolean }) => void;
}

/** Reads a turn's event stream into its live answer. */
async function readTurn(res: Response, t: Turn): Promise<void> {
  const patch = (f: (m: V2Message) => V2Message) => useStream.getState().patch(t.key, f);
  const started = t.started;
  const reader = res.body?.getReader();
  if (!reader) throw new Error("No response body");
  const dec = new TextDecoder();
  let buf = "";
  let ev = "message";
  let text = "";
  let frame = 0;
  const flush = () => {
    frame = 0;
    const s = text;
    patch((m) => ({ ...m, content: s }));
  };
  // reasoning arrives in many small pieces: add them to the running step once a frame
  let thought = "";
  let thoughtFrame = 0;
  const flushThought = () => {
    thoughtFrame = 0;
    const s = thought;
    thought = "";
    if (s) patch((m) => addThinking(m, s, Date.now() - started));
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const lines = buf.split("\n");
    buf = lines.pop() ?? "";
    for (const line of lines) {
      if (line.startsWith("event: ")) {
        ev = line.slice(7).trim();
        continue;
      }
      if (!line.startsWith("data: ")) continue;
      let d: Record<string, unknown>;
      try {
        d = JSON.parse(line.slice(6));
      } catch {
        continue;
      }
      switch (ev) {
        case "chat": {
          const chat = d as unknown as Chat & { created: boolean };
          if (t.fresh) {
            const to = String(chat.id);
            useStream.getState().move(t.key, to, chat.id);
            t.key = to;
            t.fresh = false;
          }
          t.chatId = chat.id;
          t.qc.invalidateQueries({ queryKey: qk.chats(t.ws) });
          t.onChat?.(chat);
          break;
        }
        case "status": {
          const step = String(d.step || "");
          const detail = String(d.detail || "");
          // the same steps the saved answer keeps (data.ts toV2Message)
          if (!step || step === "done" || step === "sources_found") break;
          if (thoughtFrame) cancelAnimationFrame(thoughtFrame);
          flushThought(); // reasoning so far belongs to the step before this one
          const at = Date.now() - started;
          const next: StatusStep = { step, detail, at };
          if (step === "skill" && typeof d.skill === "string") next.skill = d.skill;
          patch((m) => ({ ...m, steps: [...m.steps, next] }));
          break;
        }
        case "tool_call": {
          const call = d as unknown as ToolCall;
          if (!call.task) {
            if (thoughtFrame) cancelAnimationFrame(thoughtFrame);
            flushThought();
          }
          const at = Date.now() - started;
          patch((m) => addCall(m, call, at));
          break;
        }
        case "thinking":
          thought += String(d.text || "");
          if (!thoughtFrame) thoughtFrame = requestAnimationFrame(flushThought);
          break;
        case "sources":
          patch((m) => ({ ...m, sources: [...m.sources, ...((d.sources as V2Message["sources"]) || [])] }));
          break;
        case "research_run": {
          // a followed run's log starts with the run as it began: the state
          // fetched when following it is newer (e.g. moved to the background since)
          const run = d as unknown as ResearchRun;
          patch((m) => ({ ...m, run: m.run?.id === run.id ? { ...run, ...m.run } : run }));
          break;
        }
        case "research_plan":
          patch((m) => ({ ...m, research: d as unknown as ResearchInfo }));
          break;
        case "research_task":
          patch((m) => updateTask(m, d as unknown as ResearchTask));
          break;
        case "research_review": {
          const tasks = Array.isArray(d.tasks) ? d.tasks.map(String) : [];
          const wait = Number(d.wait_seconds) || 0;
          patch((m) => ({ ...m, review: { tasks, wait_seconds: wait, asked_at: Date.now() } }));
          break;
        }
        case "research_review_done":
          patch((m) => ({ ...m, review: null }));
          break;
        case "token":
          text += String(d.text || "");
          if (!frame) frame = requestAnimationFrame(flush);
          break;
        case "token_rollback":
          text = "";
          if (frame) cancelAnimationFrame(frame);
          flush();
          break;
        case "complete": {
          if (frame) cancelAnimationFrame(frame);
          frame = 0;
          if (thoughtFrame) cancelAnimationFrame(thoughtFrame);
          flushThought();
          const saved = typeof d.message_id === "string" ? d.message_id : null;
          const was = useStream.getState().live[t.key]?.answer.key;
          if (saved && was)
            useStream.setState((s) => ({
              renamed: { ...s.renamed, [was]: saved },
              elapsed: { ...s.elapsed, [saved]: Date.now() - started },
            }));
          patch((m) => ({
            ...m,
            key: saved ?? m.key,
            content: String(d.answer || ""),
            sources: (d.sources as V2Message["sources"]) || m.sources,
            images: (d.image_refs as V2Message["images"]) || [],
            provenance: (d.provenance as V2Message["provenance"]) || null,
            research: (d.research as ResearchInfo) || m.research,
            thinking: typeof d.thinking === "string" && d.thinking ? d.thinking : m.thinking ?? null,
            usage: (d.usage as V2Message["usage"]) ?? m.usage ?? null,
            run: m.run ? { ...m.run, finished: true, status: "done" } : m.run,
            review: null,
            streaming: false,
            elapsedMs: Date.now() - started,
          }));
          break;
        }
        case "tool_approval": {
          const ask: Approval = { ...(d as unknown as Omit<Approval, "status" | "asked_at">), status: "pending", asked_at: Date.now() };
          patch((m) => ({ ...m, approvals: [...(m.approvals ?? []).filter((x) => x.id !== ask.id), ask] }));
          break;
        }
        case "tool_approval_done": {
          const id = Number(d.id);
          const status = String(d.status) as Approval["status"];
          patch((m) => ({ ...m, approvals: (m.approvals ?? []).map((x) => (x.id === id ? { ...x, status } : x)) }));
          break;
        }
        case "budget":
          // shown by the budget banner above the composer (08 §10)
          t.qc.invalidateQueries({ queryKey: qk.budget(t.ws) });
          break;
        case "error":
          patch((m) => ({
            ...m,
            streaming: false,
            review: null,
            run: m.run ? { ...m.run, finished: true, status: "failed" } : m.run,
            error: String(d.message || "The assistant failed to answer"),
          }));
          break;
      }
    }
  }
  if (thoughtFrame) cancelAnimationFrame(thoughtFrame);
  flushThought();
  patch((m) => (m.streaming ? { ...m, streaming: false, review: null, elapsedMs: Date.now() - started } : m));
}

/** Runs one turn's stream to its end, then swaps the live answer for the saved one. */
async function runTurn(t: Turn, open: () => Promise<Response>): Promise<void> {
  const patch = (f: (m: V2Message) => V2Message) => useStream.getState().patch(t.key, f);
  try {
    const res = await open();
    if (!res.ok) throw await toApiError(res, "The request failed");
    await readTurn(res, t);
  } catch (e) {
    const aborted = (e as Error).name === "AbortError";
    patch((m) => ({
      ...m,
      streaming: false,
      review: null,
      error: aborted ? (m.content ? undefined : "Stopped") : (e as Error).message || "The request failed",
      elapsedMs: Date.now() - t.started,
    }));
    // a stopped turn is still charged for what it used; a 402 means a budget ran out
    t.qc.invalidateQueries({ queryKey: qk.budget(t.ws) });
    return; // keep what was written; the server persists nothing partial
  }
  t.qc.invalidateQueries({ queryKey: qk.budget(t.ws) });
  // The persisted turn replaces the live one once it is back.
  if (t.chatId) {
    await t.qc.refetchQueries({ queryKey: qk.history(t.ws, t.chatId) });
    const cur = useStream.getState().live[t.key];
    if (cur && !cur.answer.error) useStream.getState().put(t.key, null);
    t.qc.invalidateQueries({ queryKey: qk.chats(t.ws) });
  }
}

function blankAnswer(started: number): V2Message {
  return {
    key: k(), role: "assistant", content: "", sources: [], images: [], provenance: null, steps: [],
    streaming: true, startedAt: started,
  };
}

export async function sendTurn(a: SendArgs): Promise<void> {
  const st = useStream.getState();
  const key = a.chatId ? String(a.chatId) : newKey(a.ws);
  if (st.live[key]?.answer.streaming) return; // one turn at a time per chat
  const abort = new AbortController();
  const started = Date.now();
  st.put(key, {
    abort,
    user: { key: k(), role: "user", content: a.message, sources: [], images: [], provenance: null, steps: [] },
    answer: blankAnswer(started),
  });
  const turn: Turn = { key, ws: a.ws, chatId: a.chatId, started, qc: a.qc, fresh: !a.chatId, onChat: a.onChat };
  await runTurn(turn, () =>
    fetch(`${BASE_URL}/rag/chat/${a.ws}/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({
        message: a.message,
        history: a.history.slice(-20),
        ...(a.chatId ? { chat_id: a.chatId } : { new_chat: true }),
        ...modeFlags(a.mode),
        ...(a.choice ? { model: a.choice.model ?? "default", effort: a.choice.effort ?? "default" } : {}),
        can_approve: true, // this UI shows the approval card for outside tools (08 F4)
      }),
      signal: abort.signal,
    }),
  );
}

export interface AttachArgs {
  ws: number;
  chatId: number;
  run: ResearchRun;
  /** the question as the chat saved it (the run keeps a clipped copy) */
  question: string;
  qc: QueryClient;
}

/**
 * Follows a research run that is still going, for a chat opened after the
 * page that started it went away (08 §13 C3): the run's events are played
 * from the start, then live until it ends.
 */
export async function attachRun(a: AttachArgs): Promise<void> {
  const st = useStream.getState();
  const key = String(a.chatId);
  if (st.live[key]) return;
  const abort = new AbortController();
  const started = a.run.started_at || Date.now();
  st.put(key, {
    abort,
    user: { key: k(), role: "user", content: a.question, sources: [], images: [], provenance: null, steps: [] },
    answer: { ...blankAnswer(started), run: a.run },
  });
  const turn: Turn = { key, ws: a.ws, chatId: a.chatId, started, qc: a.qc, fresh: false };
  await runTurn(turn, () =>
    fetch(`${BASE_URL}/rag/research/runs/${encodeURIComponent(a.run.id)}/events`, {
      headers: { ...authHeaders() },
      signal: abort.signal,
    }),
  );
}

/** The caller's research runs still going in a chat. */
export async function activeRuns(ws: number, chatId: number): Promise<ResearchRun[]> {
  return api.get<ResearchRun[]>(`/rag/research/${ws}/runs?chat_id=${chatId}`);
}

/**
 * Opening a chat: follows its research run if one is still going (started on
 * a page that went away, or running in the background). Returns the run it
 * follows, or null. The question shown is the one the chat saved, when the
 * history has it.
 */
export async function followRun(ws: number, chatId: number, qc: QueryClient): Promise<ResearchRun | null> {
  const key = String(chatId);
  if (useStream.getState().live[key]) return null;
  let runs: ResearchRun[];
  try {
    runs = await activeRuns(ws, chatId);
  } catch {
    return null; // nothing to follow
  }
  const run = (Array.isArray(runs) ? runs : []).find((r) => !r.finished);
  if (!run || useStream.getState().live[key]) return null;
  const saved = qc.getQueryData<{ messages: V2Message[] }>(qk.history(ws, chatId))?.messages ?? [];
  const lastUser = [...saved].reverse().find((m) => m.role === "user");
  void attachRun({ ws, chatId, run, question: lastUser?.content ?? run.question, qc });
  return run;
}

function runOf(key: string): ResearchRun | null {
  const run = useStream.getState().live[key]?.answer.run;
  return run && !run.finished ? run : null;
}

/**
 * Steering a live research run (08 §13 C3). Each returns null when the
 * server took it, or the reason it did not (e.g. a worker already ran twice).
 */
async function control(key: string, path: string): Promise<string | null> {
  const run = runOf(key);
  if (!run) return "The research has already ended";
  try {
    const out = await api.post<ResearchRun | { stopped: boolean }>(`/rag/research/runs/${encodeURIComponent(run.id)}${path}`);
    if (out && "id" in out) useStream.getState().patch(key, (m) => (m.run ? { ...m, run: { ...m.run, ...out } } : m));
    return null;
  } catch (e) {
    return (e as Error).message || "That did not work";
  }
}

export const runControl = {
  background: (key: string, on: boolean) => control(key, `/background?on=${on}`),
  stopTask: (key: string, task: string) => control(key, `/tasks/${encodeURIComponent(task)}/stop`),
  retryTask: (key: string, task: string) => control(key, `/tasks/${encodeURIComponent(task)}/retry`),
  proceed: (key: string) => control(key, "/proceed"),
};

/** Mark an approval of a live turn (while its decision is being sent). */
export function setApproval(id: number, status: Approval["status"]) {
  const st = useStream.getState();
  for (const [key, live] of Object.entries(st.live)) {
    if (live.answer.approvals?.some((x) => x.id === id))
      st.patch(key, (m) => ({ ...m, approvals: (m.approvals ?? []).map((x) => (x.id === id ? { ...x, status } : x)) }));
  }
}

export function stopTurn(key: string) {
  // a run in the background goes on without its page: ask the server to stop it too
  const run = runOf(key);
  if (run) api.post(`/rag/research/runs/${encodeURIComponent(run.id)}/stop`).catch(() => undefined);
  useStream.getState().live[key]?.abort.abort();
}
