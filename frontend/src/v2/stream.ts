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
import { BASE_URL, authHeaders, toApiError } from "@/lib/api";
import type { ResearchInfo, ResearchTask } from "@/types";
import { qk } from "./data";
import type { Approval, Chat, Mode, StatusStep, V2Message } from "./types";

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
  history: { role: string; content: string }[];
  qc: QueryClient;
  onChat?: (chat: Chat & { created: boolean }) => void;
}

/** Request flags for each answer mode (02 D5; 07_BUILD.md explains Thorough). */
function modeFlags(mode: Mode) {
  if (mode === "Research") return { mode: "research", research_depth: "standard", include_web: false };
  return { enable_thinking: mode === "Thorough", force_search: false };
}

let seq = 0;
const k = () => `live-${Date.now()}-${seq++}`;

export async function sendTurn(a: SendArgs): Promise<void> {
  const st = useStream.getState();
  let key = a.chatId ? String(a.chatId) : newKey(a.ws);
  if (st.live[key]?.answer.streaming) return; // one turn at a time per chat
  const abort = new AbortController();
  const started = Date.now();
  st.put(key, {
    abort,
    user: { key: k(), role: "user", content: a.message, sources: [], images: [], provenance: null, steps: [] },
    answer: {
      key: k(), role: "assistant", content: "", sources: [], images: [], provenance: null, steps: [],
      streaming: true, startedAt: started,
    },
  });
  const patch = (f: (m: V2Message) => V2Message) => useStream.getState().patch(key, f);
  let chatId = a.chatId;

  try {
    const res = await fetch(`${BASE_URL}/rag/chat/${a.ws}/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({
        message: a.message,
        history: a.history.slice(-20),
        ...(a.chatId ? { chat_id: a.chatId } : { new_chat: true }),
        ...modeFlags(a.mode),
        can_approve: true, // this UI shows the approval card for outside tools (08 F4)
      }),
      signal: abort.signal,
    });
    if (!res.ok) throw await toApiError(res, "The request failed");
    const reader = res.body?.getReader();
    if (!reader) throw new Error("No response body");
    const dec = new TextDecoder();
    let buf = "";
    let ev = "message";
    let text = "";
    let frame = 0;
    const flush = () => {
      frame = 0;
      const t = text;
      patch((m) => ({ ...m, content: t }));
    };
    // reasoning arrives in many small pieces: add them to the running step once a frame
    let thought = "";
    let thoughtFrame = 0;
    const flushThought = () => {
      thoughtFrame = 0;
      const t = thought;
      thought = "";
      if (t) patch((m) => addThinking(m, t, Date.now() - started));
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
            if (!a.chatId) {
              const to = String(chat.id);
              useStream.getState().move(key, to, chat.id);
              key = to;
            }
            chatId = chat.id;
            a.qc.invalidateQueries({ queryKey: qk.chats(a.ws) });
            a.onChat?.(chat);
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
          case "thinking":
            thought += String(d.text || "");
            if (!thoughtFrame) thoughtFrame = requestAnimationFrame(flushThought);
            break;
          case "sources":
            patch((m) => ({ ...m, sources: [...m.sources, ...((d.sources as V2Message["sources"]) || [])] }));
            break;
          case "research_plan":
            patch((m) => ({ ...m, research: d as unknown as ResearchInfo }));
            break;
          case "research_task": {
            const t = d as unknown as ResearchTask;
            patch((m) =>
              m.research ? { ...m, research: { ...m.research, tasks: m.research.tasks.map((x) => (x.id === t.id ? t : x)) } } : m,
            );
            break;
          }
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
            const was = useStream.getState().live[key]?.answer.key;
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
            a.qc.invalidateQueries({ queryKey: qk.budget(a.ws) });
            break;
          case "error":
            patch((m) => ({ ...m, streaming: false, error: String(d.message || "The assistant failed to answer") }));
            break;
        }
      }
    }
    if (thoughtFrame) cancelAnimationFrame(thoughtFrame);
    flushThought();
    patch((m) => (m.streaming ? { ...m, streaming: false, elapsedMs: Date.now() - started } : m));
  } catch (e) {
    const aborted = (e as Error).name === "AbortError";
    patch((m) => ({
      ...m,
      streaming: false,
      error: aborted ? (m.content ? undefined : "Stopped") : (e as Error).message || "The request failed",
      elapsedMs: Date.now() - started,
    }));
    // a stopped turn is still charged for what it used; a 402 means a budget ran out
    a.qc.invalidateQueries({ queryKey: qk.budget(a.ws) });
    if (aborted) return; // keep what was written; the server persists nothing partial
    return;
  }
  a.qc.invalidateQueries({ queryKey: qk.budget(a.ws) });
  // The persisted turn replaces the live one once it is back.
  if (chatId) {
    await a.qc.refetchQueries({ queryKey: qk.history(a.ws, chatId) });
    const cur = useStream.getState().live[key];
    if (cur && !cur.answer.error) useStream.getState().put(key, null);
    a.qc.invalidateQueries({ queryKey: qk.chats(a.ws) });
  }
}

/** Mark an approval of a live turn (while its decision is being sent). */
export function setApproval(id: number, status: Approval["status"]) {
  const st = useStream.getState();
  for (const [key, live] of Object.entries(st.live)) {
    if (live.answer.approvals?.some((x) => x.id === id))
      st.patch(key, (m) => ({ ...m, approvals: (m.approvals ?? []).map((x) => (x.id === id ? { ...x, status } : x)) }));
  }
}

export function stopTurn(key: string) {
  useStream.getState().live[key]?.abort.abort();
}
