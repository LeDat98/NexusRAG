/**
 * WorkspaceGovernance — members, chat model, budget and data policies of a
 * workspace (multi-user mode). Owners edit; everyone else sees the members.
 */
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Bot, Database, Globe, KeyRound, Loader2, ShieldCheck, Trash2, UserPlus, Users, Wallet } from "lucide-react";
import { api } from "@/lib/api";
import { useAuthStore } from "@/stores/authStore";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import type { KnowledgeBase, UpdateWorkspace, WorkspaceMember, WorkspaceRole } from "@/types";

const ROLES: WorkspaceRole[] = ["viewer", "editor", "owner"];
const PROVIDERS = [
  { value: "", label: "Server default" },
  { value: "anthropic", label: "Anthropic (Claude)" },
  { value: "gemini", label: "Google Gemini" },
  { value: "ollama", label: "Ollama (local)" },
];

interface UsageReport {
  total_cost_usd: number;
  requests: number;
  monthly_budget_usd: number | null;
}

export function WorkspaceGovernance({
  workspace,
  onSave,
}: {
  workspace: KnowledgeBase;
  onSave: (data: UpdateWorkspace) => Promise<void>;
}) {
  const mode = useAuthStore((s) => s.config?.mode);
  const me = useAuthStore((s) => s.user);
  const isOwner = workspace.role === "owner" || mode !== "required";

  const [members, setMembers] = useState<WorkspaceMember[]>([]);
  const [newEmail, setNewEmail] = useState("");
  const [newRole, setNewRole] = useState<WorkspaceRole>("viewer");
  const [usage, setUsage] = useState<UsageReport | null>(null);

  const [provider, setProvider] = useState(workspace.chat_provider ?? "");
  const [model, setModel] = useState(workspace.chat_model ?? "");
  const [apiKey, setApiKey] = useState("");
  const [budget, setBudget] = useState(workspace.monthly_budget_usd?.toString() ?? "");
  const [redact, setRedact] = useState(!!workspace.redact_pii_at_index);
  const [retention, setRetention] = useState(workspace.retention_days?.toString() ?? "");
  const [allowWeb, setAllowWeb] = useState(!!workspace.allow_web_search);
  const [allowCode, setAllowCode] = useState(!!workspace.allow_code_execution);
  const [webDomains, setWebDomains] = useState((workspace.web_allowed_domains ?? []).join(", "));
  const [saving, setSaving] = useState(false);

  const base = `/workspaces/${workspace.id}`;

  const loadMembers = useCallback(() => {
    if (mode !== "required") return;
    api.get<WorkspaceMember[]>(`${base}/members`).then(setMembers).catch(() => setMembers([]));
  }, [base, mode]);

  useEffect(() => {
    loadMembers();
    api.get<UsageReport>(`${base}/usage`).then(setUsage).catch(() => setUsage(null));
  }, [base, loadMembers]);

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    try {
      await fn();
      toast.success(ok);
      loadMembers();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Request failed");
    }
  };

  const savePolicies = async () => {
    setSaving(true);
    try {
      const data: UpdateWorkspace = {
        chat_provider: provider,
        chat_model: model,
        redact_pii_at_index: redact,
        retention_days: retention ? Number(retention) : 0,
        allow_web_search: allowWeb,
        allow_code_execution: allowCode,
        web_allowed_domains: webDomains.split(/[\s,]+/).map((d) => d.trim()).filter(Boolean),
      };
      if (apiKey) data.chat_api_key = apiKey;
      if (budget) data.monthly_budget_usd = Number(budget);
      else data.clear_budget = true;
      await onSave(data);
      setApiKey("");
      toast.success("Workspace policies saved");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Failed to save");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-4">
      {mode === "required" && (
        <section className="space-y-2">
          <h3 className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <Users className="w-3.5 h-3.5" /> Members
          </h3>
          <ul className="space-y-1">
            {members.map((m) => (
              <li key={m.user_id} className="flex items-center gap-2 text-xs">
                <span className="flex-1 truncate" title={m.email}>
                  {m.name || m.email}
                  {me?.id === m.user_id && <span className="text-muted-foreground"> (you)</span>}
                </span>
                {isOwner ? (
                  <Select
                    value={m.role}
                    className="h-7 w-24 text-xs"
                    onChange={(e) =>
                      run(() => api.patch(`${base}/members/${m.user_id}`, { role: e.target.value }), "Role updated")
                    }
                  >
                    {ROLES.map((r) => (
                      <option key={r} value={r}>{r}</option>
                    ))}
                  </Select>
                ) : (
                  <span className="text-muted-foreground">{m.role}</span>
                )}
                {(isOwner || me?.id === m.user_id) && (
                  <button
                    className="p-1 text-muted-foreground hover:text-destructive"
                    title={me?.id === m.user_id ? "Leave workspace" : "Remove member"}
                    onClick={() => run(() => api.delete(`${base}/members/${m.user_id}`), "Member removed")}
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                )}
              </li>
            ))}
          </ul>
          {isOwner && (
            <div className="flex gap-1.5">
              <Input
                value={newEmail}
                onChange={(e) => setNewEmail(e.target.value)}
                placeholder="colleague@company.com"
                className="h-7 text-xs"
              />
              <Select value={newRole} onChange={(e) => setNewRole(e.target.value as WorkspaceRole)}
                      className="h-7 w-24 text-xs">
                {ROLES.map((r) => (
                  <option key={r} value={r}>{r}</option>
                ))}
              </Select>
              <Button
                size="sm"
                className="h-7 text-xs"
                disabled={!newEmail.trim()}
                onClick={() =>
                  run(async () => {
                    await api.post(`${base}/members`, { email: newEmail.trim(), role: newRole });
                    setNewEmail("");
                  }, "Member added")
                }
              >
                <UserPlus className="w-3.5 h-3.5" />
              </Button>
            </div>
          )}
        </section>
      )}

      {usage && (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Wallet className="w-3.5 h-3.5" />
          This month: ${usage.total_cost_usd.toFixed(2)} over {usage.requests} requests
          {usage.monthly_budget_usd != null && ` (limit $${usage.monthly_budget_usd.toFixed(2)})`}
        </p>
      )}

      {isOwner && (
        <section className="space-y-2">
          <h3 className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <Bot className="w-3.5 h-3.5" /> Chat model & policies (owner)
          </h3>
          <div className="grid grid-cols-2 gap-1.5">
            <Select value={provider} onChange={(e) => setProvider(e.target.value)} className="h-7 text-xs">
              {PROVIDERS.map((p) => (
                <option key={p.value} value={p.value}>{p.label}</option>
              ))}
            </Select>
            <Input value={model} onChange={(e) => setModel(e.target.value)} placeholder="Model (optional)"
                   className="h-7 text-xs" disabled={!provider} />
          </div>
          <div className="flex items-center gap-1.5">
            <KeyRound className="w-3.5 h-3.5 text-muted-foreground" />
            <Input
              type="password"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder={workspace.has_api_key ? "API key set (stored encrypted) — type to replace" : "API key (optional, stored encrypted)"}
              className="h-7 text-xs"
              disabled={!provider}
              autoComplete="off"
            />
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <Input type="number" min={0} step="0.01" value={budget} onChange={(e) => setBudget(e.target.value)}
                   placeholder="Monthly budget USD (none)" className="h-7 text-xs" />
            <Input type="number" min={0} value={retention} onChange={(e) => setRetention(e.target.value)}
                   placeholder="Keep chat N days (forever)" className="h-7 text-xs" />
          </div>
          <label className="flex items-center gap-2 text-xs">
            <input type="checkbox" checked={redact} onChange={(e) => setRedact(e.target.checked)} />
            <ShieldCheck className="w-3.5 h-3.5 text-muted-foreground" />
            Mask personal data (e-mails, phones, IDs, keys) when indexing new documents
          </label>
          <div className="pt-1 text-[11px] font-medium text-muted-foreground">Deep Research tools</div>
          <label className="flex items-start gap-2 text-xs">
            <input type="checkbox" className="mt-0.5" checked={allowWeb} onChange={(e) => setAllowWeb(e.target.checked)} />
            <Globe className="w-3.5 h-3.5 mt-0.5 text-muted-foreground shrink-0" />
            <span>
              Allow web search — research questions may be sent to a search engine
              (sub-questions are written to hold public context only)
            </span>
          </label>
          {allowWeb && (
            <Input value={webDomains} onChange={(e) => setWebDomains(e.target.value)}
                   placeholder="Allowed domains, comma separated (any domain when empty)" className="h-7 text-xs" />
          )}
          <label className="flex items-start gap-2 text-xs">
            <input type="checkbox" className="mt-0.5" checked={allowCode} onChange={(e) => setAllowCode(e.target.checked)} />
            <Database className="w-3.5 h-3.5 mt-0.5 text-muted-foreground shrink-0" />
            <span>
              Allow data analysis — spreadsheets (CSV, Excel) are uploaded to Anthropic's code sandbox and
              deleted after each run. Off while personal data masking is on.
            </span>
          </label>
          <Button size="sm" className="h-7 text-xs" onClick={savePolicies} disabled={saving}>
            {saving && <Loader2 className="w-3 h-3 mr-1 animate-spin" />} Save policies
          </Button>
        </section>
      )}
    </div>
  );
}
