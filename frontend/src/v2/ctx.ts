/**
 * Thread state shared by the chat page, the hover popover and the context
 * pane. A "ref" names what the user pointed at, and is kept in the URL
 * (`?src=<ref>&tab=source|doc`) so the pane survives reloads and Back:
 *
 *   t:<msg>/<trace id>     a traced number
 *   s:<msg>/<id>.<id>      a source chip (one or more citation ids)
 *   d:<document id>        a whole document
 */
import { create } from "zustand";
import type { ChatSourceChunk } from "@/types";
import type { V2DocumentInfo } from "./data";
import type { Trace, V2Message } from "./types";

interface ThreadState {
  ws: number | null;
  messages: V2Message[];
  docs: Map<number, V2DocumentInfo>;
  set: (s: Partial<Pick<ThreadState, "ws" | "messages" | "docs">>) => void;
}

export const useThread = create<ThreadState>((set) => ({
  ws: null,
  messages: [],
  docs: new Map(),
  set: (s) => set(s),
}));

export type Resolved =
  | { kind: "trace"; msg: V2Message; trace: Trace }
  | { kind: "chip"; msg: V2Message; sources: ChatSourceChunk[] }
  | { kind: "doc"; docId: number }
  | null;

/** Source chunk by citation id: this message first, then the rest of the thread. */
export function findSource(messages: V2Message[], msg: V2Message | undefined, id: string): ChatSourceChunk | undefined {
  const hit = (m: V2Message) => m.sources.find((s) => String(s.index) === id);
  return (msg && hit(msg)) || messages.map(hit).find(Boolean);
}

export function resolveRef(ref: string | null, messages: V2Message[]): Resolved {
  if (!ref) return null;
  const kind = ref.slice(0, 2);
  const rest = ref.slice(2);
  if (kind === "d:") {
    const id = Number(rest);
    return Number.isFinite(id) && id > 0 ? { kind: "doc", docId: id } : null;
  }
  const slash = rest.lastIndexOf("/");
  if (slash < 0) return null;
  const msg = messages.find((m) => m.key === rest.slice(0, slash));
  if (!msg) return null;
  const tail = rest.slice(slash + 1);
  if (kind === "t:") {
    const trace = msg.provenance?.traces.find((t) => t.id === tail);
    return trace ? { kind: "trace", msg, trace } : null;
  }
  if (kind === "s:") {
    const sources = tail
      .split(".")
      .map((id) => findSource(messages, msg, id))
      .filter((s): s is ChatSourceChunk => !!s);
    return sources.length ? { kind: "chip", msg, sources } : null;
  }
  return null;
}

/** The document a ref points into (for the Document tab). */
export function docOf(r: Resolved): number | null {
  if (!r) return null;
  if (r.kind === "doc") return r.docId;
  if (r.kind === "chip") return r.sources[0]?.document_id ?? null;
  if (r.trace.kind === "quote") return r.trace.evidence.document_id;
  const ev = r.trace.calc.inputs.find((i) => i.evidence)?.evidence ?? r.trace.calc.check;
  return ev?.document_id ?? null;
}
