/** Server state for the organization's catalog (08 §F5): skills, connectors, review. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { type McpServer, type SkillIssue, qk as baseKeys } from "./data";

export const ck = {
  skills: (ws: number, q: string) => ["v2", "catalog", "skills", ws, q] as const,
  item: (id: number) => ["v2", "catalog", "item", id] as const,
  installed: (ws: number) => ["v2", "catalog", "installed", ws] as const,
  update: (ws: number, skill: number) => ["v2", "catalog", "update", ws, skill] as const,
  submissions: (scope: "mine" | "all", status: string) => ["v2", "catalog", "submissions", scope, status] as const,
  version: (id: number) => ["v2", "catalog", "version", id] as const,
  connectors: (ws: number) => ["v2", "catalog", "connectors", ws] as const,
  registry: (q: string) => ["v2", "catalog", "registry", q] as const,
};

export type VersionStatus = "pending" | "published" | "rejected" | "withdrawn";

export interface InstallState {
  skill_id: number;
  skill_name: string;
  enabled: boolean;
  version_id: number | null;
  update_available: boolean;
  modified: boolean;
  taken_down: boolean;
  takedown_reason: string | null;
}

export interface CatalogSkill {
  id: number;
  item_id: number;
  version_id: number;
  name: string;
  description: string;
  number: number;
  note: string | null;
  published_at: string | null;
  file_names: string[];
  installs: number;
  mine: boolean;
  installed?: InstallState | null;
}

export interface Snapshot {
  name: string;
  description: string;
  body: string;
  license: string | null;
  compatibility: string | null;
  metadata: Record<string, string> | null;
  files: Record<string, string> | null;
}

export interface Change {
  path: string;
  change: "added" | "removed" | "changed";
  diff: string;
}

export interface CatalogVersion {
  id: number;
  item_id: number;
  name: string;
  number: number;
  status: VersionStatus;
  description: string;
  note: string | null;
  submitted_by: number | null;
  submitted_at: string | null;
  reviewed_at: string | null;
  review_note: string | null;
  content_hash: string;
  is_published: boolean;
  taken_down?: boolean;
  // full view
  snapshot?: Snapshot;
  skill_md?: string;
  file_names?: string[];
  checks?: { errors: SkillIssue[]; warnings: SkillIssue[] };
  hash_ok?: boolean;
  compared_to?: number | null;
  changes?: Change[];
}

export interface CatalogItem {
  id: number;
  name: string;
  listed: boolean;
  mine: boolean;
  taken_down: boolean;
  takedown_reason: string | null;
  published: CatalogVersion | null;
  versions: CatalogVersion[];
  installs: number;
}

export interface Installed extends InstallState {
  item_id: number;
  name: string;
  version: number | null;
  latest_version: number | null;
}

export interface UpdatePreview extends InstallState {
  item_id: number;
  version: number | null;
  latest: { version_id: number; number: number; note: string | null; published_at: string | null } | null;
  changes: Change[];
  local_changes: Change[];
}

export interface ConnectorTool {
  name: string;
  title: string | null;
  description: string;
  flags: string[];
}

export interface Connector {
  id: number;
  name: string;
  version: number;
  version_id: number;
  title: string;
  description: string;
  url: string;
  host: string | null;
  auth_header: string | null;
  auth_required: boolean;
  auth_description: string | null;
  note: string | null;
  source: "manual" | "registry";
  registry_name: string | null;
  registry_version: string | null;
  tools: ConnectorTool[];
  checked_at: string | null;
  server_name: string | null;
  taken_down: boolean;
  takedown_reason: string | null;
  installs: number;
  installed?: { server_id: number; server_name: string; enabled: boolean } | null;
}

export interface RegistryEntry {
  name: string;
  title: string;
  description: string;
  version: string;
  url: string;
  headers: { name: string; description: string; required: boolean; secret: boolean }[];
  other_urls: string[];
  repository: string | null;
  website: string | null;
  published_at: string | null;
  reviewed: false;
  installable: boolean;
}

export interface Probe {
  url: string;
  server_name: string | null;
  server_version: string | null;
  tools: ConnectorTool[];
}

export interface ConnectorIn {
  name: string;
  title?: string;
  description?: string;
  url: string;
  auth_header?: string | null;
  auth_value?: string | null;
  auth_required?: boolean;
  auth_description?: string | null;
  note?: string | null;
  registry_name?: string | null;
  registry_version?: string | null;
}

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

export function useCatalogSkills(ws: number, q: string) {
  return useQuery({
    queryKey: ck.skills(ws, q),
    queryFn: () => api.get<{ items: CatalogSkill[]; is_admin: boolean }>(
      `/catalog/skills?workspace_id=${ws}${q ? `&q=${encodeURIComponent(q)}` : ""}`),
    staleTime: 15_000,
  });
}

export function useCatalogItem(id: number | null) {
  return useQuery({
    queryKey: ck.item(id ?? 0),
    queryFn: () => api.get<CatalogItem>(`/catalog/skills/${id}`),
    enabled: !!id,
  });
}

export function useInstalled(ws: number) {
  return useQuery({
    queryKey: ck.installed(ws),
    queryFn: async () => (await api.get<{ installed: Installed[] }>(`/workspaces/${ws}/catalog/installed`)).installed,
  });
}

export function useUpdatePreview(ws: number, skill: number | null) {
  return useQuery({
    queryKey: ck.update(ws, skill ?? 0),
    queryFn: () => api.get<UpdatePreview>(`/workspaces/${ws}/skills/${skill}/catalog-update`),
    enabled: !!skill,
  });
}

export function useSubmissions(scope: "mine" | "all", status = "", enabled = true) {
  return useQuery({
    queryKey: ck.submissions(scope, status),
    queryFn: async () => (await api.get<{ submissions: CatalogVersion[] }>(
      `/catalog/submissions?scope=${scope}${status ? `&status=${status}` : ""}`)).submissions,
    enabled,
  });
}

export function useVersion(id: number | null) {
  return useQuery({
    queryKey: ck.version(id ?? 0),
    queryFn: () => api.get<CatalogVersion>(`/catalog/versions/${id}`),
    enabled: !!id,
  });
}

export function useConnectors(ws: number) {
  return useQuery({
    queryKey: ck.connectors(ws),
    queryFn: () => api.get<{ connectors: Connector[]; is_admin: boolean; registry: boolean }>(
      `/catalog/connectors?workspace_id=${ws}`),
  });
}

export function useRegistry(q: string, enabled: boolean) {
  return useQuery({
    queryKey: ck.registry(q),
    queryFn: () => api.get<{ entries: RegistryEntry[]; seen: number; complete: boolean; cached: boolean; ms: number }>(
      `/catalog/registry?q=${encodeURIComponent(q)}`),
    enabled,
    retry: false,
    staleTime: 60_000,
  });
}

// ---------------------------------------------------------------------------
// Mutations
// ---------------------------------------------------------------------------

function useCatalogMutation<A, R>(ws: number, fn: (a: A) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["v2", "catalog"] });
      qc.invalidateQueries({ queryKey: baseKeys.skills(ws) });
      qc.invalidateQueries({ queryKey: baseKeys.mcp(ws) });
    },
  });
}

export const useInstallSkill = (ws: number) =>
  useCatalogMutation(ws, (item: number) =>
    api.post<{ id: number; name: string }>(`/workspaces/${ws}/catalog/skills/${item}/install`, {}));

export const useApplyUpdate = (ws: number) =>
  useCatalogMutation(ws, ({ skill, version_id, overwrite }: { skill: number; version_id: number; overwrite?: boolean }) =>
    api.post(`/workspaces/${ws}/skills/${skill}/catalog-update`, { version_id, overwrite: !!overwrite }));

export const useSubmitSkill = (ws: number) =>
  useCatalogMutation(ws, ({ skill, note }: { skill: number; note: string }) =>
    api.post<CatalogVersion & { warnings: SkillIssue[] }>("/catalog/submissions",
      { workspace_id: ws, skill_id: skill, note: note || null }));

export const useReview = (ws: number) =>
  useCatalogMutation(ws, ({ id, action, text }: { id: number; action: "publish" | "reject" | "withdraw"; text?: string }) =>
    api.post<CatalogVersion>(`/catalog/versions/${id}/${action}`,
      action === "reject" ? { reason: text ?? "" } : action === "publish" ? { note: text || null } : {}));

export const useTakedown = (ws: number) =>
  useCatalogMutation(ws, ({ kind, id, reason }: { kind: "skills" | "connectors"; id: number; reason: string | null }) =>
    reason === null
      ? api.post(`/catalog/${kind}/${id}/restore`, {})
      : api.post(`/catalog/${kind}/${id}/takedown`, { reason }));

export const useInstallConnector = (ws: number) =>
  useCatalogMutation(ws, ({ id, ...body }: { id: number; name?: string; auth_value?: string; min_role?: string }) =>
    api.post<McpServer & { catalog: { tools_added_since_check: string[]; tools_gone_since_check: string[] } }>(
      `/workspaces/${ws}/catalog/connectors/${id}/install`, body));

export const useAddConnector = (ws: number) =>
  useCatalogMutation(ws, (c: ConnectorIn) => api.post<Connector>("/catalog/connectors", c));

export const probeConnector = (c: { url: string; auth_header?: string | null; auth_value?: string | null }) =>
  api.post<Probe>("/catalog/connectors/probe", c);

/** A name the F4 server rules accept, from a registry name like "com.acme/tickets-api". */
export function serverNameFrom(registryName: string): string {
  const last = (registryName.split("/").pop() || registryName).toLowerCase();
  let name = last.replace(/[^a-z0-9_]+/g, "_").replace(/^_+|_+$/g, "").replace(/_+/g, "_");
  if (!/^[a-z]/.test(name)) name = `s_${name}`;
  name = name.slice(0, 24).replace(/_+$/, "");
  return name.length >= 2 ? name : "server";
}
