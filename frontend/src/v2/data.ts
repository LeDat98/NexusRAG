/** Server state for the v2 UI (react-query), on top of the shared api client. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { ChatImageRef, ChatSourceChunk, Document, KnowledgeBase } from "@/types";
import type { Chat, Provenance, StatusStep, V2Message } from "./types";

export const qk = {
  workspaces: ["workspaces"] as const,
  chats: (ws: number) => ["v2", "chats", ws] as const,
  history: (ws: number, chat: number) => ["v2", "history", ws, chat] as const,
  documents: (ws: number) => ["v2", "documents", ws] as const,
  markdown: (doc: number) => ["v2", "markdown", doc] as const,
};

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
  agent_steps: { step: string; detail: string; research?: V2Message["research"] }[] | null;
  provenance: Provenance | null;
  created_at: string;
}

export function toV2Message(m: PersistedMessage): V2Message {
  const steps: StatusStep[] = (m.agent_steps ?? [])
    .filter((s) => s.step !== "done" && s.step !== "sources_found")
    .map((s) => ({ step: s.step, detail: s.detail }));
  return {
    key: m.message_id,
    role: m.role,
    content: m.content,
    sources: m.sources ?? [],
    images: m.image_refs ?? [],
    provenance: m.provenance,
    steps,
    research: m.agent_steps?.find((s) => s.research)?.research,
  };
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
