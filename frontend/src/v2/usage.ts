/**
 * Cost on the chat screen (08 §10): the usage line under an answer and the
 * budget banner above the composer. Pure functions, so every state is tested.
 *
 * Billing kinds come from the server (backend app/services/llm/pricing.py):
 * paid (priced), local (runs on the operator's hardware, no charge),
 * unpriced (a paid provider without a known price: never shown as $0) and
 * mixed (a turn with priced and unpriced parts).
 */
import type { Budget, BudgetLimit, Usage } from "./types";

/** "claude-sonnet-5-5" -> "Sonnet 5.5"; other models keep their id. */
export function shortModel(model: string | null | undefined): string {
  if (!model) return "Model";
  const m = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?$/.exec(model);
  if (!m) return model;
  return `${m[1][0].toUpperCase()}${m[1].slice(1)} ${m[2]}${m[3] ? `.${m[3]}` : ""}`;
}

/** 820 -> "820", 12400 -> "12.4k", 1250000 -> "1.25M". */
export function fmtTokens(n: number): string {
  if (n < 1000) return String(n);
  if (n < 1_000_000) {
    const k = n / 1000;
    return `${k >= 100 ? Math.round(k) : Number(k.toFixed(1))}k`;
  }
  return `${Number((n / 1_000_000).toFixed(2))}M`;
}

/** $12.30, $0.043, $0.0043, $0 */
export function fmtUsd(x: number): string {
  if (x === 0) return "$0";
  if (x >= 1) return `$${x.toFixed(2)}`;
  if (x >= 0.01) return `$${x.toFixed(3)}`;
  return `$${Number(x.toPrecision(2))}`;
}

export interface UsageLine {
  text: string;
  /** details for the tooltip */
  title: string;
  kind: Usage["billing"];
}

/** The line under an answer; null when there is nothing to show. */
export function usageLine(u: Usage | null | undefined): UsageLine | null {
  if (!u || !(u.input_tokens || u.output_tokens)) return null;
  const name = shortModel(u.model);
  const total = u.input_tokens + u.output_tokens + (u.cache_read_tokens ?? 0) + (u.cache_write_tokens ?? 0);
  const details = [
    `${u.input_tokens.toLocaleString("en-US")} input tokens`,
    `${u.output_tokens.toLocaleString("en-US")} output tokens`,
    u.cache_read_tokens ? `${u.cache_read_tokens.toLocaleString("en-US")} read from cache` : "",
    u.cache_write_tokens ? `${u.cache_write_tokens.toLocaleString("en-US")} written to cache` : "",
    u.web_search_requests ? `${u.web_search_requests} web search${u.web_search_requests === 1 ? "" : "es"}` : "",
  ].filter(Boolean);
  switch (u.billing) {
    case "local": {
      const gen = u.generation && u.generation.ms > 0 && u.generation.tokens > 0 ? u.generation : null;
      const secs = (gen ? gen.ms : (u.latency_ms ?? 0)) / 1000;
      const rate = secs > 0 && u.output_tokens > 0 ? (gen ? gen.tokens : u.output_tokens) / secs : 0;
      const speed = rate > 0 ? ` · ${gen ? "" : "≈"}${rate < 10 ? Number(rate.toFixed(1)) : Math.round(rate)} tok/s` : "";
      const reading =
        gen && u.latency_ms && u.latency_ms > gen.ms
          ? `Writing the answer: ${(gen.ms / 1000).toFixed(1)} s of ${(u.latency_ms / 1000).toFixed(1)} s (the rest is reading the prompt)`
          : "";
      return {
        kind: "local",
        text: `${name} · ${fmtTokens(total)} tokens${speed} · local, no charge`,
        title: [...details, reading, "Runs on your own hardware: no per-token charge"].filter(Boolean).join("\n"),
      };
    }
    case "unpriced":
      return {
        kind: "unpriced",
        text: `${name} · ${fmtTokens(total)} tokens · no price set`,
        title: [...details, "This model has no price yet, so its cost is unknown and not counted in budgets. An administrator can add it (NEXUSRAG_MODEL_PRICES)."].join("\n"),
      };
    case "mixed":
      return {
        kind: "mixed",
        text: `${name} · ${fmtTokens(u.input_tokens)} in · ${fmtTokens(u.output_tokens)} out · ${fmtUsd(u.estimated_cost_usd ?? 0)} + unpriced part`,
        title: [...details, `Part of this answer used a model with no price: ${u.unpriced_requests ?? 0} request(s) not counted`].join("\n"),
      };
    default:
      return {
        kind: "paid",
        text: `${name} · ${fmtTokens(u.input_tokens + (u.cache_read_tokens ?? 0) + (u.cache_write_tokens ?? 0))} in · ${fmtTokens(u.output_tokens)} out · ${fmtUsd(u.estimated_cost_usd ?? 0)}`,
        title: [...details, "Estimated from the provider's token counts and list prices"].join("\n"),
      };
  }
}

// ---------------------------------------------------------------------------
// Budget banner
// ---------------------------------------------------------------------------

export interface Banner {
  level: "notice" | "warn" | "exceeded";
  /** the composer is paused until the budget resets */
  blocked: boolean;
  text: string;
  note?: string;
  /** dismissing hides the banner until the level changes or the month resets */
  dismissKey: string;
  dismissible: boolean;
}

const RANK = { notice: 1, warn: 2, exceeded: 3 } as const;

function day(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}

function amounts(l: BudgetLimit): string {
  return l.spent_usd != null && l.limit_usd != null ? ` (${fmtUsd(l.spent_usd)} of ${fmtUsd(l.limit_usd)})` : "";
}

/** What to show above the composer; null when nothing (no budget, below the
 * notice share, a local model, or dismissed at this level). */
export function budgetBanner(b: Budget | null | undefined, dismissed?: string | null): Banner | null {
  if (!b || b.model.billing === "local") return null;
  const shown = b.limits.filter((l) => l.level);
  if (!shown.length) return null;
  // the blocking budget first, then the most used one
  const top = [...shown].sort((x, y) => {
    const bx = x.level === "exceeded" && x.action === "block" ? 1 : 0;
    const by = y.level === "exceeded" && y.action === "block" ? 1 : 0;
    return by - bx || RANK[y.level!] - RANK[x.level!] || y.ratio - x.ratio;
  })[0];
  const level = top.level!;
  const whose = top.scope === "user" ? "You've used" : "This workspace has used";
  const pct = Math.min(999, Math.round(top.ratio * 100));
  const resets = day(b.resets_at);
  const blocked = b.blocked && level === "exceeded" && top.action === "block";
  let text: string;
  if (blocked) {
    text = `${top.scope === "user" ? "Your" : "This workspace's"} monthly budget is used up${amounts(top)}. New questions are paused until ${resets}. Ask an administrator to raise it.`;
  } else if (level === "exceeded") {
    text = `${whose} ${pct}% of the monthly budget${amounts(top)}. Answers continue because this budget only warns.`;
  } else {
    const at = top.forecast_at ? ` At this rate it runs out on ${day(top.forecast_at)}.` : ` Resets ${resets}.`;
    text = `${whose} ${pct}% of the monthly budget${amounts(top)}.${at}`;
  }
  const note = b.unpriced_requests
    ? `${b.unpriced_requests} request${b.unpriced_requests === 1 ? "" : "s"} this month used a model with no price and ${b.unpriced_requests === 1 ? "is" : "are"} not counted.`
    : undefined;
  const dismissKey = `${top.scope}:${level}:${b.resets_at}`;
  if (!blocked && dismissed === dismissKey) return null;
  return { level, blocked, text, note, dismissKey, dismissible: !blocked };
}
