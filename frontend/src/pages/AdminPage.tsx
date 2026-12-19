/**
 * AdminPage — user accounts and the audit trail (administrators, multi-user mode).
 */
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Loader2, RefreshCw, ScrollText, UserPlus, Users } from "lucide-react";
import { api } from "@/lib/api";
import { useAuthStore, type AuthUser } from "@/stores/authStore";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

interface AdminUser extends AuthUser {
  is_active: boolean;
  created_at: string | null;
  last_login_at: string | null;
}

interface AuditEntry {
  id: number;
  ts: string;
  actor: string;
  action: string;
  method: string;
  path: string;
  status: number;
  workspace_id: number | null;
  ip: string | null;
}

export function AdminPage() {
  const me = useAuthStore((s) => s.user);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [audit, setAudit] = useState<{ total: number; entries: AuditEntry[] }>({ total: 0, entries: [] });
  const [actionFilter, setActionFilter] = useState("");
  const [loading, setLoading] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const q = actionFilter ? `&action=${encodeURIComponent(actionFilter)}` : "";
      const [u, a] = await Promise.all([
        api.get<AdminUser[]>("/users"),
        api.get<{ total: number; entries: AuditEntry[] }>(`/audit?limit=200${q}`),
      ]);
      setUsers(u);
      setAudit(a);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Failed to load");
    } finally {
      setLoading(false);
    }
  }, [actionFilter]);

  useEffect(() => {
    load();
  }, [load]);

  if (!me?.is_admin) {
    return <div className="p-6 text-sm text-muted-foreground">Administrators only.</div>;
  }

  const update = async (id: number, data: Record<string, unknown>, ok: string) => {
    try {
      await api.patch(`/users/${id}`, data);
      toast.success(ok);
      load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Update failed");
    }
  };

  const create = async () => {
    try {
      await api.post("/users", { email, password });
      setEmail("");
      setPassword("");
      toast.success("User created");
      load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Create failed");
    }
  };

  return (
    <div className="h-full overflow-y-auto p-6 space-y-8 max-w-6xl">
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="flex items-center gap-2 text-base font-semibold">
            <Users className="w-4 h-4" /> Users
          </h2>
          <Button variant="ghost" size="sm" onClick={load} disabled={loading}>
            {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />}
          </Button>
        </div>
        <div className="flex gap-2 max-w-xl">
          <Input placeholder="new.user@company.com" value={email} onChange={(e) => setEmail(e.target.value)} />
          <Input type="password" placeholder="Initial password" value={password}
                 onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" />
          <Button onClick={create} disabled={!email || !password}>
            <UserPlus className="w-4 h-4" />
          </Button>
        </div>
        <table className="w-full text-sm">
          <thead className="text-xs text-muted-foreground text-left">
            <tr>
              <th className="py-1">E-mail</th><th>Sign-in</th><th>Admin</th><th>Active</th>
              <th>Monthly budget (USD)</th><th>Last login</th>
            </tr>
          </thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id} className="border-t border-border">
                <td className="py-1.5">{u.email}</td>
                <td className="text-xs text-muted-foreground">{u.auth_provider}</td>
                <td>
                  <input type="checkbox" checked={u.is_admin} disabled={u.id === me.id}
                         onChange={(e) => update(u.id!, { is_admin: e.target.checked }, "Role updated")} />
                </td>
                <td>
                  <input type="checkbox" checked={u.is_active} disabled={u.id === me.id}
                         onChange={(e) => update(u.id!, { is_active: e.target.checked }, "Account updated")} />
                </td>
                <td>
                  <Input
                    type="number" min={0} step="0.01" className="h-7 w-28 text-xs"
                    defaultValue={u.monthly_budget_usd ?? ""}
                    placeholder="default"
                    onBlur={(e) => {
                      const v = e.target.value;
                      if (String(u.monthly_budget_usd ?? "") === v) return;
                      update(u.id!, v ? { monthly_budget_usd: Number(v) } : { clear_budget: true }, "Budget updated");
                    }}
                  />
                </td>
                <td className="text-xs text-muted-foreground">
                  {u.last_login_at ? new Date(u.last_login_at + "Z").toLocaleString() : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-base font-semibold">
            <ScrollText className="w-4 h-4" /> Audit log
            <span className="text-xs font-normal text-muted-foreground">({audit.total} entries)</span>
          </h2>
          <Input className="h-8 w-56 text-xs" placeholder="Filter by action…" value={actionFilter}
                 onChange={(e) => setActionFilter(e.target.value)} />
        </div>
        <table className="w-full text-xs">
          <thead className="text-muted-foreground text-left">
            <tr><th className="py-1">Time</th><th>Actor</th><th>Action</th><th>Request</th><th>Status</th>
              <th>Workspace</th><th>IP</th></tr>
          </thead>
          <tbody>
            {audit.entries.map((a) => (
              <tr key={a.id} className="border-t border-border">
                <td className="py-1 whitespace-nowrap">{new Date(a.ts).toLocaleString()}</td>
                <td className="truncate max-w-[180px]" title={a.actor}>{a.actor}</td>
                <td>{a.action}</td>
                <td className="font-mono truncate max-w-[280px]" title={a.path}>{a.method} {a.path}</td>
                <td className={cn(a.status >= 400 ? "text-destructive" : "text-emerald-600")}>{a.status}</td>
                <td>{a.workspace_id ?? "—"}</td>
                <td className="text-muted-foreground">{a.ip ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}
