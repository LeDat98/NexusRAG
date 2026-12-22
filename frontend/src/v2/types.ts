/** Types for the v2 UI: chats (D1) and number provenance (backend app/services/provenance.py). */
import type { AgentStep, ChatImageRef, ChatSourceChunk, ResearchRun, ToolCall } from "@/types";

export interface Chat {
  id: number;
  workspace_id: number;
  title: string;
  title_source: "auto" | "user";
  /** picked for this chat; null: the workspace's setting */
  model?: string | null;
  effort?: Effort | null;
  created_at: string;
  updated_at: string;
}

export interface TableContext {
  header: string[];
  row: string[];
  col: number;
  row_no: number | null;
}

export interface Evidence {
  source: string; // citation id of the source chunk
  document_id: number;
  page_no: number;
  heading: string;
  source_type: string;
  cited: boolean;
  match: "exact" | "rounded";
  found: string;
  at?: [number, number]; // offsets in the source chunk content
  quote: string;
  mark: [number, number];
  table: TableContext | null;
  url?: string;
}

interface TraceBase {
  id: string;
  start: number;
  end: number;
  text: string;
  value: number;
  unit: string;
  currency: string;
  in_analysis: boolean;
}

export interface QuoteTrace extends TraceBase {
  kind: "quote";
  evidence: Evidence;
}

export interface CalcInput {
  text: string;
  value: number;
  evidence: Evidence | null;
}

export interface CalcTrace extends TraceBase {
  kind: "calc";
  calc: { expression: string; result: string; inputs: CalcInput[]; check: Evidence | null };
}

export type Trace = QuoteTrace | CalcTrace;

export interface NotFound {
  searched: string[];
  sources_seen: number;
  indexing_documents?: number;
}

export interface Provenance {
  version: number;
  traces: Trace[];
  analysis_blocks: { start: number; end: number }[];
  unsourced: { start: number; end: number; text: string }[];
  summary: { numbers: number; traced: number; calculated: number; unsourced_statements: number };
  not_found?: NotFound;
  /** The provider rejected the request (a retired model, a bad key): nothing was answered. */
  model_error?: ModelError;
  /** The model's safety filter stopped the answer (Claude's stop_details category). */
  declined?: { category: string };
}

export interface ModelError {
  message: string;
  provider?: string | null;
  model?: string | null;
}

export interface StatusStep {
  step: string;
  detail: string;
  /** Set on the step where the agent loaded a skill (08 §F3). */
  skill?: string;
  /** When the step started, in ms from the start of the turn. */
  at?: number;
  /** Reasoning the model wrote while this was the latest step. */
  thinking?: string;
  /** The tool call this step made (08 §13 C2). */
  call?: ToolCall;
}

/** Deep Research is waiting for the user: retry the failed questions or write the report. */
export interface ResearchReview {
  tasks: string[];
  wait_seconds: number;
  /** Date.now() when it arrived, for the countdown */
  asked_at: number;
}

/** One message as the v2 thread shows it (persisted or streaming). */
export interface V2Message {
  key: string;
  role: "user" | "assistant";
  content: string;
  sources: ChatSourceChunk[];
  images: ChatImageRef[];
  provenance: Provenance | null;
  steps: StatusStep[];
  /** The whole reasoning of the answer (summarised by the provider); null when it had none. */
  thinking?: string | null;
  research?: AgentStep["research"];
  streaming?: boolean;
  error?: string;
  startedAt?: number;
  elapsedMs?: number;
  /** Outside tool calls that asked the user first (08 F4); live turns only. */
  approvals?: Approval[];
  /** Follow-up questions saved with the answer; null until they are generated. */
  suggestions?: Suggestion[] | null;
  /** Model usage of the answer (08 §10); null for answers saved before it existed. */
  usage?: Usage | null;
  /** The Deep Research run behind a live answer (08 §13 C3). */
  run?: ResearchRun;
  review?: ResearchReview | null;
}

/** How a model is billed (backend app/services/llm/pricing.py). */
export type Billing = "paid" | "local" | "unpriced" | "mixed";

/** Usage of one answer (backend usage_to_dict). estimated_cost_usd is null
 * when nothing in it has a price: never read that as $0. */
export interface Usage {
  model: string | null;
  provider?: string | null;
  billing: Billing | null;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens?: number;
  cache_write_tokens?: number;
  latency_ms?: number;
  web_search_requests?: number;
  unpriced_requests?: number;
  /** tokens written and the time spent writing them (Ollama): speed without reading the prompt */
  generation?: { tokens: number; ms: number };
  estimated_cost_usd: number | null;
  /** context window meter of the turn's largest request (08 §10.7) */
  context?: ContextMeter;
}

export type ContextPartKey = "messages" | "results" | "tools" | "mcp" | "skills" | "system" | "reserved" | "free";

export interface ContextMeter {
  provider: string | null;
  model: string | null;
  /** the model's input context; null when unknown */
  window: number | null;
  window_source: "provider" | "setting" | "table" | "default" | null;
  /** size of the largest request; exact when the provider reported it */
  used: number;
  exact: boolean;
  /** present when the window is known; parts then add up to the window */
  percent?: number;
  truncated?: boolean;
  parts: { key: ContextPartKey; label: string; tokens: number }[];
  tools: { name: string; tokens: number; kind: "tools" | "mcp" | "skills" }[];
  tool_count: number;
  history_sent: number;
  history_dropped: number;
  requests: number;
}

export interface BudgetLimit {
  scope: "user" | "workspace";
  /** null for a member looking at the workspace budget (owners see amounts) */
  spent_usd: number | null;
  limit_usd: number | null;
  ratio: number;
  level: "notice" | "warn" | "exceeded" | null;
  action: "block" | "warn";
  forecast_at: string | null;
}

/** GET /workspaces/{id}/budget */
export interface Budget {
  model: { provider: string; model: string; billing: Exclude<Billing, "mixed">; price: unknown };
  limits: BudgetLimit[];
  blocked: boolean;
  resets_at: string;
  unpriced_requests: number;
  thresholds: { notice: number; warn: number };
}

/** A question the documents can answer (backend app/services/suggestions.py). */
export interface Suggestion {
  text: string;
  basis: { document_id: number; doc_name: string; page_no: number | null; heading: string; chunk_index: number | null };
  rank: number | null;
  relevance: number | null;
}

export type Mode = "Quick" | "Thorough" | "Research";

export type Effort = "low" | "medium" | "high" | "xhigh" | "max";

/** null: the workspace's setting. */
export interface ModelChoice {
  model: string | null;
  effort: Effort | null;
}

export interface ModelOption {
  model: string;
  provider: string;
  billing: Exclude<Billing, "mixed">;
  price: { input: number; output: number } | null;
  /** the owner lets people pick it (the default always is) */
  allowed: boolean;
  /** empty: the model takes no effort */
  efforts: Effort[];
  /** what plans and writes a Research report when this model is picked */
  research_model: string;
}

/** GET /workspaces/{id}/models */
export interface ModelOptions {
  provider: string;
  default_model: string;
  /** the server's own default for this provider */
  server_model: string;
  default_effort: Effort;
  server_effort: Effort;
  research_effort: Effort;
  models: ModelOption[];
}

/** Why an outside tool call waits for the user (backend app/services/mcp_agent.py). */
export type AskReason = "policy" | "document_content" | "long_args" | "limit";

/** An outside tool call waiting for the user's decision, or decided. */
export interface Approval {
  id: number;
  server: string;
  tool: string;
  title: string | null;
  args: Record<string, unknown>;
  reason: AskReason;
  why: string;
  wait_seconds: number;
  /** pending until the user decides; "sending" while the decision is posted */
  status: "pending" | "sending" | "approved" | "denied" | "expired";
  /** Date.now() when the request arrived, for the countdown */
  asked_at: number;
}
