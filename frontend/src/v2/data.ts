/** Server state for the v2 UI (react-query), on top of the shared api client. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { ChatImageRef, ChatSourceChunk, Document, KnowledgeBase } from "@/types";
import type { Budget, Chat, Provenance, StatusStep, Suggestion, Usage, V2Message } from "./types";

export const qk = {
  workspaces: ["workspaces"] as const,
  chats: (ws: number) => ["v2", "chats", ws] as const,
  history: (ws: number, chat: number) => ["v2", "history", ws, chat] as const,
  documents: (ws: number) => ["v2", "documents", ws] as const,
  markdown: (doc: number) => ["v2", "markdown", doc] as const,
  followups: (ws: number, message: string) => ["v2", "followups", ws, message] as const,
  starters: (ws: number) => ["v2", "starters", ws] as const,
  prompts: (ws: number) => ["v2", "prompts", ws] as const,
  skills: (ws: number) => ["v2", "skills", ws] as const,
  skill: (ws: number, id: number) => ["v2", "skill", ws, id] as const,
  skillSuggestion: (ws: number, message: string) => ["v2", "skill-suggestion", ws, message] as const,
  mcp: (ws: number) => ["v2", "mcp", ws] as const,
  mcpCalls: (ws: number) => ["v2", "mcp-calls", ws] as const,
  budget: (ws: number) => ["v2", "budget", ws] as const,
  models: (ws: number) => ["v2", "models", ws] as const,
};

/** Sources that are not a document of the workspace: they have no page to open. */
export const isOutside = (t: string | null | undefined) => t === "web" || t === "tool";

export function useWorkspaceList() {
  return useQuery({ queryKey: qk.workspaces, queryFn: () => api.get<KnowledgeBase[]>("/workspaces") });
}

export function useChats(ws: number | null) {
  return useQuery({
    queryKey: qk.chats(ws ?? 0),
    queryFn: async () => (await api.get<{ chats: Chat[] }>(`/rag/chat/${ws}/chats`)).chats,
    enabled: !!ws,
  });
}

export interface V2DocumentInfo extends Document {
  display_name: string;
}

export function useDocuments(ws: number | null, poll = false) {
  return useQuery({
    queryKey: qk.documents(ws ?? 0),
    queryFn: () => api.get<V2DocumentInfo[]>(`/documents/workspace/${ws}`),
    enabled: !!ws,
    // documents being processed change status on their own
    refetchInterval: (q) =>
      poll || (q.state.data ?? []).some((d) => !["indexed", "failed"].includes(d.status)) ? 4000 : false,
  });
}

export function useDocumentMarkdown(doc: number | null) {
  return useQuery({
    queryKey: qk.markdown(doc ?? 0),
    queryFn: () => api.getText(`/documents/${doc}/markdown`),
    enabled: !!doc,
    staleTime: 5 * 60_000,
  });
}

interface PersistedMessage {
  id: number;
  message_id: string;
  role: "user" | "assistant";
  content: string;
  sources: ChatSourceChunk[] | null;
  image_refs: ChatImageRef[] | null;
  agent_steps:
    | {
        step: string;
        detail: string;
        skill?: string;
        at?: number;
        thinking?: string;
        call?: StatusStep["call"];
        research?: V2Message["research"];
      }[]
    | null;
  thinking?: string | null;
  provenance: Provenance | null;
  suggestions?: Suggestion[] | null;
  usage?: Usage | null;
  created_at: string;
}

export function toV2Message(m: PersistedMessage): V2Message {
  const steps: StatusStep[] = [];
  for (const s of m.agent_steps ?? []) {
    if (s.step === "done" || s.step === "sources_found") {
      // keep reasoning saved on a hidden step with the step before it
      const prev = steps[steps.length - 1];
      if (s.thinking && prev) prev.thinking = (prev.thinking ?? "") + s.thinking;
      continue;
    }
    const out: StatusStep = { step: s.step, detail: s.detail };
    if (s.skill) out.skill = s.skill;
    if (typeof s.at === "number") out.at = s.at;
    if (s.thinking) out.thinking = s.thinking;
    if (s.call && typeof s.call === "object") out.call = s.call;
    steps.push(out);
  }
  return {
    key: m.message_id,
    role: m.role,
    content: m.content,
    sources: m.sources ?? [],
    images: m.image_refs ?? [],
    provenance: m.provenance,
    steps,
    thinking: m.thinking || null,
    research: m.agent_steps?.find((s) => s.research)?.research,
    suggestions: m.suggestions ?? null,
    usage: m.usage ?? null,
  };
}

/** The workspace's chat model and the caller's budgets (08 §10). */
export function useBudget(ws: number | null) {
  return useQuery({
    queryKey: qk.budget(ws ?? 0),
    queryFn: () => api.get<Budget>(`/workspaces/${ws}/budget`),
    enabled: !!ws,
    staleTime: 60_000,
  });
}

export function useHistory(ws: number | null, chat: number | null) {
  return useQuery({
    queryKey: qk.history(ws ?? 0, chat ?? 0),
    queryFn: async () => {
      const r = await api.get<{ chat: Chat | null; messages: PersistedMessage[] }>(
        `/rag/chat/${ws}/history?chat_id=${chat}`,
      );
      return { chat: r.chat, messages: r.messages.map(toV2Message) };
    },
    enabled: !!ws && !!chat,
  });
}

/** True for an answer the server has saved (live answers have a temporary key). */
export const isSaved = (m: V2Message) => m.role === "assistant" && !m.key.startsWith("live-") && !m.streaming && !m.error;

/**
 * Follow-up questions for a saved answer. The server generates them once,
 * keeps only those the documents can answer, and stores them with the message.
 */
export function useFollowups(ws: number, msg: V2Message | undefined) {
  const id = msg && isSaved(msg) && msg.content ? msg.key : "";
  return useQuery({
    queryKey: qk.followups(ws, id),
    queryFn: async () =>
      (await api.get<{ suggestions: Suggestion[] }>(`/rag/chat/${ws}/messages/${encodeURIComponent(id)}/suggestions`)).suggestions,
    initialData: msg?.suggestions ?? undefined,
    enabled: !!id,
    staleTime: Infinity,
    retry: false,
  });
}

/** Starter questions for a new chat, drawn from the workspace's documents. */
export function useStarters(ws: number, enabled: boolean, docsVersion: string) {
  return useQuery({
    queryKey: [...qk.starters(ws), docsVersion],
    queryFn: async () => (await api.get<{ suggestions: Suggestion[] }>(`/rag/chat/${ws}/suggestions/starters`)).suggestions,
    enabled,
    staleTime: 10 * 60_000,
    retry: false,
  });
}

export function useRenameChat(ws: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, title }: { id: number; title: string }) =>
      api.patch<Chat>(`/rag/chat/${ws}/chats/${id}`, { title }),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.chats(ws) }),
  });
}

export function useDeleteChat(ws: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api.delete(`/rag/chat/${ws}/chats/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.chats(ws) }),
  });
}

export function useRenameDocument(ws: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, name }: { id: number; name: string }) =>
      api.patch<V2DocumentInfo>(`/documents/${id}`, { display_name: name }),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.documents(ws) }),
  });
}

/** Upload files and start processing each one. */
export function useUpload(ws: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (files: File[]) => {
      for (const f of files) {
        const doc = await api.uploadFile<{ id: number }>(`/documents/upload/${ws}`, f);
        await api.post(`/rag/process/${doc.id}`);
      }
    },
    onSettled: () => qc.invalidateQueries({ queryKey: qk.documents(ws) }),
  });
}

/** "Helios annual report 2024 · p.3" style label for a source chunk. */
export function sourceLabel(
  s: Pick<ChatSourceChunk, "document_id" | "page_no" | "source_type" | "title" | "url">,
  docs: Map<number, V2DocumentInfo>,
): string {
  if (s.source_type === "tool") return s.title || "Outside tool";
  if (s.source_type === "web") {
    if (s.title) return s.title;
    try {
      return new URL(s.url || "").hostname;
    } catch {
      return "Web page";
    }
  }
  const d = docs.get(s.document_id);
  const name = d?.display_name || d?.original_filename || "Document";
  return s.page_no ? `${name} · p.${s.page_no}` : name;
}

// ---------------------------------------------------------------------------
// Prompt library (08 §F2): saved prompts and frequent questions, private to the user
// ---------------------------------------------------------------------------
export interface SavedPrompt {
  id: number;
  text: string;
  title: string | null;
  all_workspaces: boolean;
  use_count: number;
  last_used_at: string | null;
  created_at: string | null;
}

export interface FrequentQuestion {
  /** The group of questions that mean the same thing. */
  id: number;
  /** The wording used most often. */
  text: string;
  count: number;
  variants: number;
  last_asked: string;
  saved: boolean;
}

export interface PromptLibrary {
  saved: SavedPrompt[];
  frequent: FrequentQuestion[];
  /** Questions not grouped yet (tried again on the next read). */
  pending: number;
}

/** Reading also groups the questions asked since the last read (server side). */
export function usePromptLibrary(ws: number | null, enabled = true) {
  return useQuery({
    queryKey: qk.prompts(ws ?? 0),
    queryFn: () => api.get<PromptLibrary>(`/rag/chat/${ws}/prompts`),
    enabled: !!ws && enabled,
    staleTime: 30_000,
    retry: false,
  });
}

function useLibraryMutation<A, R>(ws: number, fn: (a: A) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: fn, onSettled: () => qc.invalidateQueries({ queryKey: qk.prompts(ws) }) });
}

export function useSavePrompt(ws: number) {
  return useLibraryMutation(ws, (p: { text: string; title?: string | null; all_workspaces?: boolean }) =>
    api.post<SavedPrompt>(`/rag/chat/${ws}/prompts`, p));
}

export function useEditPrompt(ws: number) {
  return useLibraryMutation(ws, ({ id, ...patch }: { id: number; text?: string; title?: string | null; all_workspaces?: boolean }) =>
    api.patch<SavedPrompt>(`/rag/chat/${ws}/prompts/${id}`, patch));
}

export function useDeletePrompt(ws: number) {
  return useLibraryMutation(ws, (id: number) => api.delete(`/rag/chat/${ws}/prompts/${id}`));
}

export function useMarkPromptUsed(ws: number) {
  return useLibraryMutation(ws, (id: number) => api.post<SavedPrompt>(`/rag/chat/${ws}/prompts/${id}/use`));
}

export function useForgetFrequent(ws: number) {
  return useLibraryMutation(ws, (id: number) => api.post(`/rag/chat/${ws}/prompts/frequent/${id}/forget`));
}

// ---------------------------------------------------------------------------
// Skills (08 §F3)
// ---------------------------------------------------------------------------

export interface SkillIssue {
  field: string;
  code: string;
  message: string;
}

export interface SkillChecks {
  errors: SkillIssue[];
  warnings: SkillIssue[];
}

export type SkillScope = "personal" | "workspace";
export type SkillSource = "manual" | "ai_chat" | "ai_brief" | "import" | "catalog";

export interface Skill {
  id: number;
  name: string;
  description: string;
  body: string;
  scope: SkillScope;
  license: string | null;
  compatibility: string | null;
  metadata: Record<string, string> | null;
  file_names: string[];
  files?: Record<string, string>;
  enabled: boolean;
  source: SkillSource;
  use_count: number;
  last_used_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  can_edit: boolean;
  /** Installed from the organization's catalog (08 §F5). */
  catalog_item_id?: number | null;
}

/** A skill being written: from scratch, imported, or drafted by the model. */
export interface SkillDraft {
  name: string;
  description: string;
  body: string;
  license?: string | null;
  compatibility?: string | null;
  metadata?: Record<string, string> | null;
  files?: Record<string, string>;
  source: SkillSource;
}

export function useSkills(ws: number | null, enabled = true) {
  return useQuery({
    queryKey: qk.skills(ws ?? 0),
    queryFn: () => api.get<{ skills: Skill[]; can_share: boolean }>(`/workspaces/${ws}/skills`),
    enabled: !!ws && enabled,
    staleTime: 30_000,
  });
}

export function useSkill(ws: number, id: number | null) {
  return useQuery({
    queryKey: qk.skill(ws, id ?? 0),
    queryFn: () => api.get<Skill>(`/workspaces/${ws}/skills/${id}`),
    enabled: !!id,
  });
}

function useSkillMutation<A, R>(ws: number, fn: (a: A) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => {
      qc.invalidateQueries({ queryKey: qk.skills(ws) });
      qc.invalidateQueries({ queryKey: ["v2", "skill", ws] });
    },
  });
}

export type SkillSave = SkillDraft & { scope: SkillScope; enabled?: boolean };

export function useCreateSkill(ws: number) {
  return useSkillMutation(ws, (s: SkillSave) =>
    api.post<Skill & { warnings: SkillIssue[] }>(`/workspaces/${ws}/skills`, s));
}

export function useUpdateSkill(ws: number) {
  return useSkillMutation(ws, ({ id, ...patch }: { id: number } & Partial<Omit<SkillSave, "scope" | "source">>) =>
    api.patch<Skill & { warnings: SkillIssue[] }>(`/workspaces/${ws}/skills/${id}`, patch));
}

export function useDeleteSkill(ws: number) {
  return useSkillMutation(ws, (id: number) => api.delete(`/workspaces/${ws}/skills/${id}`));
}

export const checkSkill = (ws: number, s: Pick<SkillDraft, "name" | "description" | "body" | "files">) =>
  api.post<SkillChecks>(`/workspaces/${ws}/skills/check`, s);

export const importSkill = (ws: number, file: File) =>
  api.uploadFile<SkillChecks & { draft: SkillDraft }>(`/workspaces/${ws}/skills/import`, file);

export type DraftFrom = { chat_id: number } | { brief: string } | { suggestion_id: number };

export const draftSkill = (ws: number, from: DraftFrom) =>
  api.post<SkillChecks & { draft: SkillDraft | null; reason: string }>(`/workspaces/${ws}/skills/draft`, from);

/** A wish the user gave about how to answer, offered as a skill (08 F3.5). */
export interface SkillSuggestion {
  id: number;
  wish: string;
  why: "lasting" | "repeated";
  chats: number;
}

/**
 * Whether to offer a skill under a finished answer. The server reads the
 * question once (most questions cost nothing) and answers null when there is
 * nothing to offer; a failure just shows no card.
 */
export function useSkillSuggestion(ws: number, msg: V2Message | undefined) {
  const id = msg && isSaved(msg) && msg.content ? msg.key : "";
  return useQuery({
    queryKey: qk.skillSuggestion(ws, id),
    queryFn: async () =>
      (await api.get<{ suggestion: SkillSuggestion | null }>(
        `/workspaces/${ws}/skills/suggestion?message_id=${encodeURIComponent(id)}`)).suggestion,
    enabled: !!id,
    staleTime: Infinity,
    retry: false,
  });
}

export const dismissSkillSuggestion = (ws: number, id: number) =>
  api.post<{ dismissed: number }>(`/workspaces/${ws}/skills/suggestions/${id}/dismiss`, {});

export const exportSkill = (ws: number, s: Pick<Skill, "id" | "name">) =>
  api.downloadFile(`/workspaces/${ws}/skills/${s.id}/export`, `${s.name}.zip`);

// ---------------------------------------------------------------------------
// Connected tools (08 §F4): outside MCP servers, their tools and the call log
// ---------------------------------------------------------------------------
export type ToolPolicy = "off" | "ask" | "auto";
export type ToolStatus = "ok" | "changed" | "gone";

export interface McpTool {
  id: number;
  name: string;
  model_name: string | null;
  title: string | null;
  description: string;
  input_schema: Record<string, unknown> | null;
  hints: { readOnlyHint?: boolean; destructiveHint?: boolean; idempotentHint?: boolean; openWorldHint?: boolean };
  policy: ToolPolicy;
  status: ToolStatus;
  reviewed: boolean;
  flags: string[];
  usable: boolean;
  why_not: "server_off" | "off" | "gone" | "changed" | null;
  nameable: boolean;
  updated_at: string | null;
}

export interface McpServer {
  id: number;
  name: string;
  enabled: boolean;
  min_role: "viewer" | "editor";
  server_name: string | null;
  server_version: string | null;
  last_checked_at: string | null;
  last_error: string | null;
  tools: McpTool[];
  // owners only
  url?: string;
  auth_header?: string | null;
  has_auth?: boolean;
}

export interface McpList {
  enabled: boolean;
  can_manage: boolean;
  role: string;
  servers: McpServer[];
}

export interface McpSync {
  new: string[];
  changed: string[];
  gone: string[];
}

export interface McpCall {
  id: number;
  server: string;
  tool: string;
  args: Record<string, unknown>;
  status: "pending" | "approved" | "denied" | "expired" | "ran" | "failed" | "blocked";
  ask_reason: string | null;
  ok: boolean | null;
  ms: number | null;
  result_chars: number | null;
  error: string | null;
  user_id: number;
  chat_id: number | null;
  created_at: string | null;
}

export interface ServerIn {
  name: string;
  url: string;
  auth_header?: string;
  auth_value?: string;
  min_role?: "viewer" | "editor";
}

export function useMcp(ws: number) {
  return useQuery({ queryKey: qk.mcp(ws), queryFn: () => api.get<McpList>(`/workspaces/${ws}/mcp/servers`) });
}

export function useMcpCalls(ws: number, enabled: boolean) {
  return useQuery({
    queryKey: qk.mcpCalls(ws),
    queryFn: () => api.get<McpCall[]>(`/workspaces/${ws}/mcp/calls?limit=50`),
    enabled,
  });
}

function useMcpMutation<A, R>(ws: number, fn: (a: A) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: fn, onSuccess: () => qc.invalidateQueries({ queryKey: qk.mcp(ws) }) });
}

export const useAddServer = (ws: number) =>
  useMcpMutation(ws, (s: ServerIn) => api.post<McpServer>(`/workspaces/${ws}/mcp/servers`, s));

export const useUpdateServer = (ws: number) =>
  useMcpMutation(ws, ({ id, ...patch }: { id: number } & Partial<ServerIn & { enabled: boolean }>) =>
    api.patch<McpServer>(`/workspaces/${ws}/mcp/servers/${id}`, patch));

export const useRefreshServer = (ws: number) =>
  useMcpMutation(ws, (id: number) => api.post<McpServer & { sync: McpSync }>(`/workspaces/${ws}/mcp/servers/${id}/refresh`, {}));

export const useDeleteServer = (ws: number) =>
  useMcpMutation(ws, (id: number) => api.delete(`/workspaces/${ws}/mcp/servers/${id}`));

export const useSetPolicy = (ws: number) =>
  useMcpMutation(ws, ({ server, tool, policy }: { server: number; tool: number; policy: ToolPolicy }) =>
    api.patch<McpTool>(`/workspaces/${ws}/mcp/servers/${server}/tools/${tool}`, { policy }));

export const decideCall = (ws: number, id: number, approve: boolean) =>
  api.post<{ id: number; status: string }>(`/workspaces/${ws}/mcp/calls/${id}/decision`, { approve });
