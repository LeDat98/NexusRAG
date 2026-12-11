/** Types for the v2 UI: chats (D1) and number provenance (backend app/services/provenance.py). */
import type { AgentStep, ChatImageRef, ChatSourceChunk } from "@/types";

export interface Chat {
  id: number;
  workspace_id: number;
  title: string;
  title_source: "auto" | "user";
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
}

export interface StatusStep {
  step: string;
  detail: string;
  /** Set on the step where the agent loaded a skill (08 §F3). */
  skill?: string;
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
  research?: AgentStep["research"];
  streaming?: boolean;
  error?: string;
  startedAt?: number;
  elapsedMs?: number;
  /** Outside tool calls that asked the user first (08 F4); live turns only. */
  approvals?: Approval[];
  /** Follow-up questions saved with the answer; null until they are generated. */
  suggestions?: Suggestion[] | null;
}

/** A question the documents can answer (backend app/services/suggestions.py). */
export interface Suggestion {
  text: string;
  basis: { document_id: number; doc_name: string; page_no: number | null; heading: string; chunk_index: number | null };
  rank: number | null;
  relevance: number | null;
}

export type Mode = "Quick" | "Thorough" | "Research";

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
