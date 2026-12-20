/**
 * Context window meter (08 §10.7): how full the model's context was on the
 * latest answer. The total comes from the provider (exact) unless a local
 * model reported only part of it; the split by part is always estimated.
 * Pure functions, so every state is tested.
 */
import type { ContextMeter, ContextPartKey, V2Message } from "./types";
import { fmtTokens, shortModel } from "./usage";

export type ContextLevel = "ok" | "high" | "full";

export interface ContextRow {
  key: ContextPartKey;
  label: string;
  tokens: number;
  /** share of the window (or of the request when the window is unknown), 0..1 */
  share: number;
  pct: string;
}

export interface ContextNote {
  tone: "warn" | "info";
  text: string;
}

export interface ContextView {
  /** "60% used", "≈60% used", or "12.4k tokens" when the window is unknown */
  headline: string;
  /** "241.2k / 400k tokens" */
  amount: string;
  /** short text on the button */
  short: string;
  percent: number | null;
  level: ContextLevel;
  /** bar segments (every part but free space); shares of the window */
  segments: { key: ContextPartKey; share: number }[];
  rows: ContextRow[];
  notes: ContextNote[];
  tools: ContextMeter["tools"];
  toolCount: number;
  model: string;
  aria: string;
}

const PROVIDERS: Record<string, string> = { anthropic: "Claude", gemini: "Gemini", ollama: "Ollama" };
export const HIGH = 80;
export const FULL = 95;

function pct(share: number): string {
  if (share <= 0) return "0%";
  if (share < 0.001) return "<0.1%";
  return `${(share * 100).toFixed(1)}%`;
}

function whole(p: number): string {
  if (p > 0 && p < 1) return "<1%";
  return `${Math.round(p)}%`;
}

/** The meter of the most recent answer that has one. */
export function latestContext(messages: readonly V2Message[]): ContextMeter | undefined {
  for (let i = messages.length - 1; i >= 0; i--) {
    const c = messages[i].role === "assistant" ? messages[i].usage?.context : undefined;
    if (c) return c;
  }
  return undefined;
}

export function contextView(c: ContextMeter): ContextView {
  const known = !!c.window && c.percent !== undefined;
  const percent = known ? (c.percent as number) : null;
  const approx = c.exact ? "" : "≈";
  const base = known ? (c.window as number) : Math.max(1, c.used);
  const rows: ContextRow[] = c.parts.map((p) => ({ ...p, share: p.tokens / base, pct: pct(p.tokens / base) }));
  const level: ContextLevel =
    c.truncated || (percent !== null && percent >= FULL) ? "full" : percent !== null && percent >= HIGH ? "high" : "ok";
  const provider = PROVIDERS[c.provider ?? ""] ?? c.provider ?? "the provider";
  const model = shortModel(c.model);

  const notes: ContextNote[] = [];
  if (c.truncated) {
    notes.push({
      tone: "warn",
      text: `This request was larger than the model's context (${fmtTokens(c.window ?? 0)} tokens), so the local model dropped its beginning. Fewer documents in scope or a new chat leave more room.`,
    });
  } else if (level !== "ok") {
    notes.push({
      tone: "warn",
      text: "Close to the model's limit. A shorter question, fewer documents in scope or a new chat leave more room.",
    });
  }
  if (c.history_dropped > 0) {
    notes.push({
      tone: "info",
      text: `${c.history_dropped} earlier message${c.history_dropped === 1 ? " was" : "s were"} not sent: each question carries the last ${c.history_sent}.`,
    });
  }
  notes.push({
    tone: "info",
    text: c.exact
      ? `Total reported by ${provider}; the split by part is estimated.`
      : `Estimated: ${provider} reused part of the previous prompt and reported only the new tokens.`,
  });
  if (!known) {
    notes.push({
      tone: "info",
      text: "This model's context size is unknown. An administrator can set it (NEXUSRAG_MODEL_CONTEXT) to show how full it is.",
    });
  } else if (c.window_source === "default") {
    notes.push({
      tone: "info",
      text: `Context size assumed: Ollama's default of ${fmtTokens(c.window as number)} tokens. The model may be set to more (num_ctx).`,
    });
  } else if (c.window_source === "table") {
    notes.push({ tone: "info", text: "Context size from NexusRAG's model list." });
  } else if (c.window_source === "setting") {
    notes.push({ tone: "info", text: "Context size set by an administrator." });
  }
  if (c.requests > 1) {
    notes.push({ tone: "info", text: `The largest of ${c.requests} model requests in this answer.` });
  }

  const headline = known ? `${approx}${whole(percent as number)} used` : `${approx}${fmtTokens(c.used)} tokens`;
  const amount = known
    ? `${approx}${fmtTokens(c.used)} / ${fmtTokens(c.window as number)} tokens`
    : `${approx}${fmtTokens(c.used)} tokens · context size unknown`;
  return {
    headline,
    amount,
    short: known ? `${approx}${whole(percent as number)}` : `${approx}${fmtTokens(c.used)}`,
    percent,
    level,
    segments: rows.filter((r) => r.key !== "free" && r.tokens > 0).map((r) => ({ key: r.key, share: r.share })),
    rows,
    notes,
    tools: c.tools,
    toolCount: c.tool_count,
    model,
    aria: known
      ? `Context window: ${approx}${whole(percent as number)} used, ${fmtTokens(c.used)} of ${fmtTokens(c.window as number)} tokens`
      : `Context: ${approx}${fmtTokens(c.used)} tokens, context size unknown`,
  };
}
