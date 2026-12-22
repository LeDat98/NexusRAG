/**
 * Settings (08 §11): /w/:ws/settings?s=<section>. Personal sections first
 * (account, appearance and behaviour, notifications, usage), then the open
 * workspace. Preferences live on the server, so they follow the person to
 * another device; the theme stays per device.
 */
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bell, ChevronDown, Copy, ExternalLink, Gauge, KeyRound, Loader2, Palette, Trash2, User as UserIcon, Users,
} from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useAuthStore } from "@/stores/authStore";
import { useThemeStore } from "@/stores/useThemeStore";
import type { KnowledgeBase, WorkspaceMember, WorkspaceRole } from "@/types";
import { qk, useWorkspaceList } from "./data";
import { kindOn, usePrefs, useSavePreferences, type UiPrefs } from "./prefs";
import { fmtTokens, fmtUsd, shortModel } from "./usage";
import { ConfirmDialog, Ic } from "./ui";
import { EFFORT_LABEL, priceLine, useModels } from "./ModelPicker";
import type { Mode, ModelOptions } from "./types";

export const SECTIONS = [
  { id: "account", label: "Account", icon: UserIcon },
  { id: "appearance", label: "Appearance and behaviour", icon: Palette },
  { id: "notifications", label: "Notifications", icon: Bell },
  { id: "usage", label: "Usage and limits", icon: Gauge },
  { id: "workspace", label: "Workspace", icon: Users },
] as const;
export type Section = (typeof SECTIONS)[number]["id"];

export const sectionOf = (s: string | null): Section => (SECTIONS.some((x) => x.id === s) ? (s as Section) : "account");

function Switch({ on, onChange, label, disabled }: { on: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      disabled={disabled}
      className={`sw ${on ? "on" : ""}`}
      onClick={() => onChange(!on)}
    />
  );
}

function Field({ label, help, children }: { label: string; help?: ReactNode; children: ReactNode }) {
  return (
    <div className="fld">
      <div>
        <div className="lb">{label}</div>
        {help && <div className="hp">{help}</div>}
      </div>
      <div>{children}</div>
    </div>
  );
}

const errText = (e: unknown, fallback: string) => (e as Error)?.message || fallback;

// ---------------------------------------------------------------------------
// Account
// ---------------------------------------------------------------------------

interface TokenOut {
  id: number;
  name: string;
  prefix: string;
  created_at: string;
  expires_at: string | null;
  last_used_at: string | null;
  revoked: boolean;
}

function AccountSection() {
  const { user, config, setUser, clear } = useAuthStore();
  const qc = useQueryClient();
  const signedIn = config?.mode === "required" && !!user?.id;
  const [name, setName] = useState(user?.name ?? "");
  useEffect(() => setName(user?.name ?? ""), [user?.name]);
  const [pw, setPw] = useState({ current: "", next: "", again: "" });
  const [tokName, setTokName] = useState("");
  const [tokDays, setTokDays] = useState("90");
  const [fresh, setFresh] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<null | "everywhere" | { revoke: TokenOut }>(null);
  const tokens = useQuery({ queryKey: ["me", "tokens"], queryFn: () => api.get<TokenOut[]>("/auth/tokens"), enabled: signedIn });

  if (!signedIn) {
    return (
      <div className="notice">
        Nobody signs in on this server, so there is no account to manage. Your preferences are kept for this server.
      </div>
    );
  }

  const saveName = async () => {
    try {
      const r = await api.patch<{ name: string }>("/me/profile", { name });
      setUser({ ...user!, name: r.name });
      toast.success("Name saved");
    } catch (e) {
      toast.error(errText(e, "Could not save the name"));
    }
  };
  const pwProblem = !pw.next ? null : pw.next.length < 8 ? "At least 8 characters." : pw.again && pw.again !== pw.next ? "The two new passwords differ." : null;
  const changePw = async () => {
    try {
      await api.post("/auth/password", { current_password: pw.current, new_password: pw.next });
      toast.success("Password changed. Sign in again with the new password.");
      clear();
    } catch (e) {
      toast.error(errText(e, "Could not change the password"));
    }
  };
  const createToken = async () => {
    try {
      const days = Number(tokDays);
      const t = await api.post<TokenOut & { token: string }>("/auth/tokens", { name: tokName.trim(), expires_days: days > 0 ? days : null });
      setFresh(t.token);
      setTokName("");
      await qc.invalidateQueries({ queryKey: ["me", "tokens"] });
    } catch (e) {
      toast.error(errText(e, "Could not create the token"));
    }
  };
  const live = (tokens.data ?? []).filter((t) => !t.revoked);

  return (
    <>
      <Field label="Name" help={user?.email}>
        <div className="row" style={{ gap: 8 }}>
          <input className="input" aria-label="Name" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
          <button className="btn sec" disabled={!name.trim() || name.trim() === (user?.name ?? "")} onClick={saveName}>Save</button>
        </div>
      </Field>
      <Field label="Password" help="Changing it signs you out everywhere, including here.">
        <div style={{ display: "grid", gap: 8, maxWidth: 440 }}>
          <input className="input" type="password" aria-label="Current password" placeholder="Current password" autoComplete="current-password" value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} />
          <input className="input" type="password" aria-label="New password" placeholder="New password" autoComplete="new-password" value={pw.next} onChange={(e) => setPw({ ...pw, next: e.target.value })} />
          <input className="input" type="password" aria-label="New password again" placeholder="New password again" autoComplete="new-password" value={pw.again} onChange={(e) => setPw({ ...pw, again: e.target.value })} />
          {pwProblem && <span className="sm warn-text">{pwProblem}</span>}
          <div><button className="btn sec" disabled={!pw.next || pw.next !== pw.again || !!pwProblem} onClick={changePw}>Change password</button></div>
        </div>
      </Field>
      <Field label="API tokens" help="For the MCP server and scripts. A token is shown once, when it is made.">
        <div style={{ display: "grid", gap: 8 }}>
          {fresh && (
            <div className="notice sm" role="status">
              <div style={{ marginBottom: 6 }}>Copy it now: it will not be shown again.</div>
              <div className="row" style={{ gap: 8 }}>
                <code className="mono" style={{ wordBreak: "break-all", flex: 1 }}>{fresh}</code>
                <button className="ib cp" title="Copy" aria-label="Copy token" onClick={() => navigator.clipboard?.writeText(fresh).then(() => toast.success("Copied"))}><Ic icon={Copy} /></button>
              </div>
            </div>
          )}
          {tokens.isLoading ? <Ic icon={Loader2} className="spin" /> : live.length === 0 ? (
            <span className="sm t2">No tokens.</span>
          ) : (
            <ul className="tlist" aria-label="Your tokens">
              {live.map((t) => (
                <li key={t.id} className="row" style={{ gap: 8, padding: "4px 0" }}>
                  <Ic icon={KeyRound} className="t3" />
                  <span style={{ flex: 1, minWidth: 0 }}>
                    <span style={{ fontWeight: 500 }}>{t.name}</span> <span className="mono t3">{t.prefix}…</span>
                    <span className="cap" style={{ display: "block" }}>
                      {t.last_used_at ? `Last used ${new Date(t.last_used_at + "Z").toLocaleDateString()}` : "Never used"}
                      {t.expires_at ? ` · expires ${new Date(t.expires_at + "Z").toLocaleDateString()}` : " · does not expire"}
                    </span>
                  </span>
                  <button className="ib cp" title="Revoke" aria-label={`Revoke ${t.name}`} onClick={() => setConfirm({ revoke: t })}><Ic icon={Trash2} /></button>
                </li>
              ))}
            </ul>
          )}
          <div className="row" style={{ gap: 8, maxWidth: 440 }}>
            <input className="input" aria-label="Token name" placeholder="Token name, e.g. laptop MCP" value={tokName} maxLength={100} onChange={(e) => setTokName(e.target.value)} />
            <span className="sel" style={{ width: 150 }}>
              <select aria-label="Expires" value={tokDays} onChange={(e) => setTokDays(e.target.value)}>
                <option value="30">30 days</option>
                <option value="90">90 days</option>
                <option value="365">1 year</option>
                <option value="0">Never</option>
              </select>
              <Ic icon={ChevronDown} />
            </span>
            <button className="btn sec" disabled={!tokName.trim()} onClick={createToken}>Create</button>
          </div>
        </div>
      </Field>
      <Field label="Sessions" help="Signs out every browser and app where you are signed in, this one too. API tokens keep working.">
        <button className="btn sec dangerous" onClick={() => setConfirm("everywhere")}>Sign out everywhere</button>
      </Field>
      {confirm === "everywhere" && (
        <ConfirmDialog
          title="Sign out everywhere?"
          body="Every session ends, including this one. You will need to sign in again."
          action="Sign out everywhere"
          onClose={() => setConfirm(null)}
          onConfirm={async () => {
            try {
              await api.post("/auth/logout?everywhere=true");
            } finally {
              clear();
            }
          }}
        />
      )}
      {confirm && typeof confirm === "object" && (
        <ConfirmDialog
          title={`Revoke “${confirm.revoke.name}”?`}
          body="Scripts and MCP clients using it stop working at once."
          action="Revoke"
          onClose={() => setConfirm(null)}
          onConfirm={async () => {
            try {
              await api.delete(`/auth/tokens/${confirm.revoke.id}`);
              await qc.invalidateQueries({ queryKey: ["me", "tokens"] });
            } catch (e) {
              toast.error(errText(e, "Could not revoke the token"));
            }
          }}
        />
      )}
    </>
  );
}

// ---------------------------------------------------------------------------
// Appearance and behaviour
// ---------------------------------------------------------------------------

const TOGGLES: { key: keyof Omit<UiPrefs, "default_mode">; label: string; help: string }[] = [
  { key: "reasoning", label: "Show reasoning while answering", help: "Steps and the model's reasoning stay open while an answer is being prepared, then fold into one line. Thorough and Research modes reason; Quick does not." },
  { key: "followups", label: "Suggested questions", help: "Questions your documents can answer: starters on a new chat and follow-ups under an answer." },
  { key: "tab_complete", label: "Tab completes the question", help: "Shows a suggestion as grey text in the box; Tab accepts it." },
  { key: "usage_line", label: "Cost under each answer", help: "Model, tokens and cost of the answer (local models show no cost)." },
  { key: "skill_offers", label: "Offers to make a skill", help: "When you keep asking for the same kind of work, offers to save it as a skill." },
  { key: "toasts", label: "Pop-up for new notifications", help: "A short message in the corner when a notification arrives. The bell counts them either way." },
];

const MODE_HELP: Record<Mode, string> = {
  Quick: "Fast answer from the most relevant passages",
  Thorough: "Reads more, checks across documents",
  Research: "Plans sub-questions and writes a cited report",
};

function AppearanceSection() {
  const { theme, setTheme } = useThemeStore();
  const ui = usePrefs((s) => s.ui);
  const save = useSavePreferences();
  const set = (patch: Partial<UiPrefs>) => save({ ui: patch }).catch((e) => toast.error(errText(e, "Could not save")));
  return (
    <>
      <Field label="Theme" help="Kept on this device.">
        <div className="seg pol" role="radiogroup" aria-label="Theme" style={{ margin: 0 }}>
          {(["light", "dark"] as const).map((t) => (
            <button key={t} role="radio" aria-checked={theme === t} className={theme === t ? "on" : ""} onClick={() => setTheme(t)}>
              {t === "light" ? "Light" : "Dark"}
            </button>
          ))}
        </div>
      </Field>
      {TOGGLES.map((t) => (
        <Field key={t.key} label={t.label} help={t.help}>
          <Switch on={ui[t.key]} label={t.label} onChange={(v) => set({ [t.key]: v })} />
        </Field>
      ))}
      <Field label="Answer mode for a new chat" help="You can still change it for each question.">
        <div role="radiogroup" aria-label="Answer mode for a new chat" style={{ maxWidth: 440 }}>
          {(["Quick", "Thorough", "Research"] as const).map((m) => (
            <div
              key={m}
              role="radio"
              tabIndex={0}
              aria-checked={ui.default_mode === m}
              className={`radio ${ui.default_mode === m ? "on" : ""}`}
              onClick={() => set({ default_mode: m })}
              onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), set({ default_mode: m }))}
            >
              <i aria-hidden="true" />
              <span>
                <span style={{ display: "block", fontWeight: 500 }}>{m}</span>
                <span className="sm t2">{MODE_HELP[m]}</span>
              </span>
            </div>
          ))}
        </div>
      </Field>
    </>
  );
}

// ---------------------------------------------------------------------------
// Notifications
// ---------------------------------------------------------------------------

function NotificationsSection() {
  const { notify, kinds, loaded } = usePrefs();
  const save = useSavePreferences();
  if (!loaded) return <Ic icon={Loader2} className="spin" />;
  return (
    <>
      <p className="sm t2" style={{ margin: "0 0 8px" }}>
        Choose what reaches your bell. A used-up budget is always reported, so nobody is refused without knowing why.
      </p>
      {kinds.map((k) => (
        <Field key={k.kind} label={k.label} help={<>{k.description}<span style={{ display: "block", marginTop: 4 }} className="t3">Who gets it: {k.who}</span></>}>
          <Switch
            on={kindOn(notify, k.kind)}
            label={k.label}
            onChange={(v) => save({ notify: { [k.kind]: v } }).catch((e) => toast.error(errText(e, "Could not save")))}
          />
        </Field>
      ))}
    </>
  );
}

// ---------------------------------------------------------------------------
// Usage and limits
// ---------------------------------------------------------------------------

interface MyUsage {
  since: string;
  total_cost_usd: number;
  requests: number;
  unpriced_requests: number;
  by_model: { model: string; billing: string | null; requests: number; cost_usd: number; input_tokens: number; output_tokens: number }[];
  by_kind: Record<string, { requests: number; cost_usd: number; input_tokens: number; output_tokens: number }>;
  budget: { spent_usd: number; limit_usd: number; ratio: number; level: string | null; action: "block" | "warn"; forecast_at: string | null } | null;
  resets_at: string;
  levels: { notice: number; warn: number; exceeded: number };
}

export const KIND_LABEL: Record<string, string> = {
  chat: "Chat answers",
  query: "Searches",
  ingest: "Document processing",
  suggestions: "Suggested questions",
  prompt_library: "Prompt library",
  skill_draft: "Skill drafts",
  skill_suggest: "Skill offers",
  research: "Deep research",
};

const dateOf = (iso: string) => new Date(iso).toLocaleDateString(undefined, { month: "long", day: "numeric" });

function UsageSection() {
  const signedIn = useAuthStore((s) => s.config?.mode === "required");
  const q = useQuery({ queryKey: ["me", "usage"], queryFn: () => api.get<MyUsage>("/me/usage") });
  if (q.isLoading) return <Ic icon={Loader2} className="spin" />;
  if (q.isError || !q.data) return <div className="notice err">Could not load usage.</div>;
  const u = q.data;
  const b = u.budget;
  const kinds = Object.entries(u.by_kind).sort((x, y) => y[1].cost_usd - x[1].cost_usd || y[1].requests - x[1].requests);
  return (
    <>
      <p className="sm t2" style={{ margin: "0 0 16px" }}>
        {signedIn ? "Your use" : "Use on this server"} since {dateOf(u.since)}. Local models cost nothing and show $0.
      </p>
      <div className="kpis" style={{ display: "flex", gap: 32, marginBottom: 8 }}>
        <div><div className="cap">Spent this month</div><div className="ph2" data-testid="spent">{fmtUsd(u.total_cost_usd)}</div></div>
        <div><div className="cap">Requests</div><div className="ph2">{u.requests}</div></div>
        {b && <div><div className="cap">Monthly budget</div><div className="ph2">{fmtUsd(b.limit_usd)}</div></div>}
      </div>
      {u.unpriced_requests > 0 && (
        <p className="sm warn-text">{u.unpriced_requests} request{u.unpriced_requests === 1 ? " has" : "s have"} no known price, so the total leaves {u.unpriced_requests === 1 ? "it" : "them"} out.</p>
      )}
      {b ? (
        <Field
          label="Your budget"
          help={`Resets on ${dateOf(u.resets_at)}. Notices at ${Math.round(u.levels.notice * 100)}% and ${Math.round(u.levels.warn * 100)}%; at 100% ${b.action === "block" ? "questions on paid models are refused (local models still answer)" : "you are warned, questions still go through"}.`}
        >
          <div style={{ maxWidth: 440 }}>
            <div className="row" style={{ justifyContent: "space-between", fontSize: 13 }}>
              <span>{fmtUsd(b.spent_usd)} of {fmtUsd(b.limit_usd)}</span>
              <span className={b.level === "exceeded" ? "err-text" : b.level === "warn" ? "warn-text" : "t2"}>{Math.round(b.ratio * 100)}%</span>
            </div>
            <div className="prog" role="progressbar" aria-label="Budget used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(100, Math.round(b.ratio * 100))} style={{ height: 6, borderRadius: 3, background: "var(--surface-sunken)", marginTop: 6, overflow: "hidden" }}>
              <div style={{ width: `${Math.min(100, b.ratio * 100)}%`, height: "100%", background: b.level === "exceeded" ? "var(--danger)" : b.level === "warn" ? "var(--warning)" : "var(--accent)" }} />
            </div>
            {b.forecast_at && b.ratio < 1 && <div className="cap" style={{ marginTop: 6 }}>At this pace it runs out around {dateOf(b.forecast_at)}.</div>}
          </div>
        </Field>
      ) : (
        <Field label="Your budget" help="An administrator sets personal budgets.">
          <span className="sm t2">No personal budget.</span>
        </Field>
      )}
      <div className="secl">By model</div>
      {u.by_model.length === 0 ? <p className="sm t2">Nothing yet this month.</p> : (
        <table className="dt" aria-label="Usage by model">
          <thead><tr><th>Model</th><th className="num">Requests</th><th className="num">Tokens in / out</th><th className="num">Cost</th></tr></thead>
          <tbody>
            {u.by_model.map((m) => (
              <tr key={`${m.model}:${m.billing}`}>
                <td>{m.model === "unknown" ? <span className="t2" title="Calls that stopped before a model answered, or were recorded without one">Not recorded</span> : shortModel(m.model)}{m.billing === "local" && <span className="badge" style={{ marginLeft: 8 }}>Local</span>}</td>
                <td className="num">{m.requests}</td>
                <td className="num">{fmtTokens(m.input_tokens)} / {fmtTokens(m.output_tokens)}</td>
                <td className="num">{m.billing === "unpriced" ? "No price" : fmtUsd(m.cost_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {kinds.length > 0 && (
        <>
          <div className="secl">By kind of work</div>
          <table className="dt" aria-label="Usage by kind of work">
            <thead><tr><th>Work</th><th className="num">Requests</th><th className="num">Cost</th></tr></thead>
            <tbody>
              {kinds.map(([k, v]) => (
                <tr key={k}><td>{KIND_LABEL[k] ?? k}</td><td className="num">{v.requests}</td><td className="num">{fmtUsd(v.cost_usd)}</td></tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}

// ---------------------------------------------------------------------------
// Workspace
// ---------------------------------------------------------------------------

type WorkspaceFull = KnowledgeBase & { budget_action?: "block" | "warn" | null };

function MembersField({ ws }: { ws: number }) {
  const qc = useQueryClient();
  const me = useAuthStore((s) => s.user);
  const key = ["v2", "members", ws];
  const q = useQuery({ queryKey: key, queryFn: () => api.get<WorkspaceMember[]>(`/workspaces/${ws}/members`) });
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<WorkspaceRole>("viewer");
  const [remove, setRemove] = useState<WorkspaceMember | null>(null);
  const run = async (p: Promise<unknown>, fail: string) => {
    try {
      await p;
      await qc.invalidateQueries({ queryKey: key });
      return true;
    } catch (e) {
      toast.error(errText(e, fail));
      return false;
    }
  };
  return (
    <Field label="Members" help="Viewers ask questions; editors also add documents; owners manage settings and members.">
      <div style={{ display: "grid", gap: 8 }}>
        {q.isLoading ? <Ic icon={Loader2} className="spin" /> : (
          <ul className="tlist" aria-label="Members">
            {(q.data ?? []).map((m) => (
              <li key={m.user_id} className="row" style={{ gap: 8, padding: "4px 0" }}>
                <span style={{ flex: 1, minWidth: 0 }}>
                  <span style={{ fontWeight: 500 }}>{m.name || m.email}</span>{m.user_id === me?.id && <span className="t3"> (you)</span>}
                  {m.name && <span className="cap" style={{ display: "block" }}>{m.email}</span>}
                </span>
                <span className="sel" style={{ width: 120 }}>
                  <select aria-label={`Role of ${m.email}`} value={m.role} onChange={(e) => run(api.patch(`/workspaces/${ws}/members/${m.user_id}`, { role: e.target.value }), "Could not change the role")}>
                    <option value="viewer">Viewer</option>
                    <option value="editor">Editor</option>
                    <option value="owner">Owner</option>
                  </select>
                  <Ic icon={ChevronDown} />
                </span>
                <button className="ib cp" title="Remove" aria-label={`Remove ${m.email}`} onClick={() => setRemove(m)}><Ic icon={Trash2} /></button>
              </li>
            ))}
          </ul>
        )}
        <div className="row" style={{ gap: 8, maxWidth: 440 }}>
          <input className="input" type="email" aria-label="Email to add" placeholder="name@company.com" value={email} onChange={(e) => setEmail(e.target.value)} />
          <span className="sel" style={{ width: 120 }}>
            <select aria-label="Role for the new member" value={role} onChange={(e) => setRole(e.target.value as WorkspaceRole)}>
              <option value="viewer">Viewer</option>
              <option value="editor">Editor</option>
              <option value="owner">Owner</option>
            </select>
            <Ic icon={ChevronDown} />
          </span>
          <button
            className="btn sec"
            disabled={!/^\S+@\S+$/.test(email.trim())}
            onClick={async () => (await run(api.post(`/workspaces/${ws}/members`, { email: email.trim(), role }), "Could not add the member")) && setEmail("")}
          >
            Add
          </button>
        </div>
      </div>
      {remove && (
        <ConfirmDialog
          title={`Remove ${remove.email}?`}
          body="They lose access to this workspace and its notifications at once."
          action="Remove"
          onClose={() => setRemove(null)}
          onConfirm={() => void run(api.delete(`/workspaces/${ws}/members/${remove.user_id}`), "Could not remove the member")}
        />
      )}
    </Field>
  );
}

interface ModelForm {
  model: string; // "": the server's default
  effort: string; // "": the server's default
  limit: boolean;
  allowed: string[];
}

const modelForm = (kb: WorkspaceFull): ModelForm => ({
  model: kb.chat_model ?? "",
  effort: kb.chat_effort ?? "",
  limit: !!kb.allowed_models?.length,
  allowed: kb.allowed_models ?? [],
});

/** The workspace's default model and effort, and which models people can pick for a chat. */
function ModelsField({ form, options, onChange }: { form: ModelForm; options: ModelOptions; onChange: (f: ModelForm) => void }) {
  const def = form.model || options.server_model;
  // the server's default may be missing from the list while another model is the workspace's
  const efforts = options.models.find((m) => m.model === def)?.efforts ?? options.models[0]?.efforts ?? [];
  const toggle = (m: string, on: boolean) =>
    onChange({ ...form, allowed: on ? [...form.allowed, m] : form.allowed.filter((x) => x !== m) });
  return (
    <>
      <Field label="Default model" help="Used when nobody picks another one, and for suggested questions and drafts. A chat can use another model of the same provider.">
        <div style={{ display: "grid", gap: 8, maxWidth: 440 }}>
          <span className="sel">
            <select aria-label="Default model" value={form.model} onChange={(e) => onChange({ ...form, model: e.target.value })}>
              <option value="">Server default ({shortModel(options.server_model)})</option>
              {options.models.map((m) => (
                <option key={m.model} value={m.model}>{shortModel(m.model)} · {priceLine(m)}</option>
              ))}
            </select>
            <Ic icon={ChevronDown} />
          </span>
          {efforts.length > 0 && (
            <label className="row" style={{ gap: 8 }}>
              <span className="t2">Effort</span>
              <span className="sel" style={{ width: 220 }}>
                <select aria-label="Default effort" value={form.effort} onChange={(e) => onChange({ ...form, effort: e.target.value })}>
                  <option value="">Server default ({EFFORT_LABEL[options.server_effort]})</option>
                  {efforts.map((e) => <option key={e} value={e}>{EFFORT_LABEL[e]}</option>)}
                </select>
                <Ic icon={ChevronDown} />
              </span>
            </label>
          )}
        </div>
      </Field>
      <Field label="Models people can pick" help="For their own chats, from the model button in the question box. The default model is always one of them.">
        <div style={{ maxWidth: 440 }}>
          <div role="radiogroup" aria-label="Models people can pick">
            {([[false, "Every model", "New models on this server are included."], [true, "Only these", "Pick the ones that fit your budget."]] as const).map(([v, l, d]) => (
              <div key={l} role="radio" tabIndex={0} aria-checked={form.limit === v} className={`radio ${form.limit === v ? "on" : ""}`}
                onClick={() => onChange({ ...form, limit: v })}
                onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), onChange({ ...form, limit: v }))}>
                <i aria-hidden="true" />
                <span><span style={{ display: "block", fontWeight: 500 }}>{l}</span><span className="sm t2">{d}</span></span>
              </div>
            ))}
          </div>
          {form.limit && (
            <div className="mdlist">
              {options.models.map((m) => (
                <label key={m.model}>
                  <input type="checkbox" checked={m.model === def || form.allowed.includes(m.model)} disabled={m.model === def}
                    onChange={(e) => toggle(m.model, e.target.checked)} />
                  <span>{shortModel(m.model)}<span className="sm t2" style={{ display: "block" }}>{priceLine(m)}</span></span>
                </label>
              ))}
            </div>
          )}
        </div>
      </Field>
    </>
  );
}

function WorkspaceSection({ ws }: { ws: number }) {
  const qc = useQueryClient();
  const signedIn = useAuthStore((s) => s.config?.mode === "required");
  const q = useQuery({ queryKey: ["v2", "workspace", ws], queryFn: () => api.get<WorkspaceFull>(`/workspaces/${ws}`) });
  const [form, setForm] = useState<{ name: string; description: string; budget: string; action: "block" | "warn"; models: ModelForm } | null>(null);
  const options = useModels(ws).data;
  useEffect(() => {
    if (q.data)
      setForm({
        name: q.data.name,
        description: q.data.description ?? "",
        budget: q.data.monthly_budget_usd ? String(q.data.monthly_budget_usd) : "",
        action: q.data.budget_action ?? "block",
        models: modelForm(q.data),
      });
  }, [q.data]);
  const kb = q.data;
  const role = kb?.role ?? (signedIn ? "viewer" : "owner");
  const owner = role === "owner";
  const editor = owner || role === "editor";
  const dirty = useMemo(() => {
    if (!kb || !form) return false;
    return (
      form.name !== kb.name ||
      form.description !== (kb.description ?? "") ||
      (owner && (form.budget !== (kb.monthly_budget_usd ? String(kb.monthly_budget_usd) : "") || form.action !== (kb.budget_action ?? "block") ||
        JSON.stringify(form.models) !== JSON.stringify(modelForm(kb))))
    );
  }, [kb, form, owner]);
  if (q.isLoading || !form || !kb) return <Ic icon={Loader2} className="spin" />;
  const budgetNum = form.budget.trim() === "" ? null : Number(form.budget);
  const budgetBad = budgetNum !== null && (!Number.isFinite(budgetNum) || budgetNum < 0);

  const save = async () => {
    const body: Record<string, unknown> = { name: form.name.trim(), description: form.description };
    if (owner) {
      if (budgetNum === null || budgetNum === 0) body.clear_budget = true;
      else body.monthly_budget_usd = budgetNum;
      body.budget_action = form.action;
      const was = modelForm(kb);
      const m = form.models;
      if (m.model !== was.model) {
        // a model needs its provider named with it
        if (m.model && options) body.chat_provider = options.provider;
        body.chat_model = m.model;
      }
      if (m.effort !== was.effort) body.chat_effort = m.effort;
      if (m.limit !== was.limit || JSON.stringify(m.allowed) !== JSON.stringify(was.allowed))
        // "only these" with nothing ticked means the default model alone
        body.allowed_models = m.limit ? (m.allowed.length ? m.allowed : [m.model || (options?.server_model ?? "")]) : [];
    }
    try {
      await api.put(`/workspaces/${ws}`, body);
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["v2", "workspace", ws] }),
        qc.invalidateQueries({ queryKey: qk.workspaces }),
        qc.invalidateQueries({ queryKey: qk.budget(ws) }),
        qc.invalidateQueries({ queryKey: qk.models(ws) }),
      ]);
      toast.success("Workspace saved");
    } catch (e) {
      toast.error(errText(e, "Could not save the workspace"));
    }
  };

  return (
    <>
      {!editor && <div className="notice sm" style={{ marginBottom: 8 }}>You can view this workspace; its owners change its settings.</div>}
      <Field label="Name">
        <input className="input" aria-label="Workspace name" value={form.name} maxLength={255} disabled={!editor} onChange={(e) => setForm({ ...form, name: e.target.value })} />
      </Field>
      <Field label="Description" help="Shown on the home page.">
        <textarea className="input" aria-label="Workspace description" rows={3} value={form.description} disabled={!editor} onChange={(e) => setForm({ ...form, description: e.target.value })} />
      </Field>
      {owner && (
        <Field label="Monthly budget" help="Spend on paid models in this workspace, everyone together. Empty: no budget. Owners get notices at 50%, 80% and 100%.">
          <div style={{ display: "grid", gap: 8, maxWidth: 440 }}>
            <div className="row" style={{ gap: 8 }}>
              <span className="t2">$</span>
              <input className="input" inputMode="decimal" aria-label="Monthly budget in dollars" placeholder="No budget" value={form.budget} onChange={(e) => setForm({ ...form, budget: e.target.value })} style={{ maxWidth: 160 }} />
            </div>
            {budgetBad && <span className="sm err-text">Enter an amount of 0 or more.</span>}
            <div role="radiogroup" aria-label="When the budget is used up">
              {([["block", "Refuse questions on paid models", "Local models still answer."], ["warn", "Only warn", "Questions still go through."]] as const).map(([v, l, d]) => (
                <div key={v} role="radio" tabIndex={0} aria-checked={form.action === v} className={`radio ${form.action === v ? "on" : ""}`}
                  onClick={() => setForm({ ...form, action: v })}
                  onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), setForm({ ...form, action: v }))}>
                  <i aria-hidden="true" />
                  <span><span style={{ display: "block", fontWeight: 500 }}>{l}</span><span className="sm t2">{d}</span></span>
                </div>
              ))}
            </div>
          </div>
        </Field>
      )}
      {owner && options && <ModelsField form={form.models} options={options} onChange={(models) => setForm({ ...form, models })} />}
      {editor && (
        <div className="savebar">
          <button className="btn pri" disabled={!dirty || !form.name.trim() || budgetBad} onClick={save}>Save changes</button>
          {dirty && <span className="sm t2">Unsaved changes</span>}
        </div>
      )}
      {owner && signedIn && <MembersField ws={ws} />}
      {owner && (
        <Field label="Provider, key and more" help="The model provider and API key, research tools, retention, PII redaction and the knowledge graph are in the classic screen for now.">
          <a className="btn sec" href={`/knowledge-bases/${ws}`}>Open in the classic screen<Ic icon={ExternalLink} /></a>
        </Field>
      )}
    </>
  );
}

// ---------------------------------------------------------------------------

export function SettingsPage({ ws }: { ws: number }) {
  const [sp, setSp] = useSearchParams();
  const s = sectionOf(sp.get("s"));
  const wsName = useWorkspaceList().data?.find((w) => w.id === ws)?.name ?? "Workspace";
  const go = (id: Section) => {
    const next = new URLSearchParams(sp);
    next.set("s", id);
    setSp(next, { replace: true });
  };
  const cur = SECTIONS.find((x) => x.id === s)!;
  return (
    <main className="main">
      <div className="scroll">
        <div className="page-col setg">
          <nav className="setnav" aria-label="Settings sections">
            <h1 className="ph1" style={{ margin: "0 0 16px 8px" }}>Settings</h1>
            {SECTIONS.map((x) => (
              <button key={x.id} className={`nav ${s === x.id ? "on" : ""}`} aria-current={s === x.id ? "page" : undefined} onClick={() => go(x.id)}>
                <Ic icon={x.icon} />
                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{x.id === "workspace" ? wsName : x.label}</span>
              </button>
            ))}
          </nav>
          <section className="setbody" aria-labelledby="set-h">
            <h2 id="set-h" className="ph2" style={{ marginBottom: 8 }}>{cur.id === "workspace" ? `Workspace · ${wsName}` : cur.label}</h2>
            {s === "account" && <AccountSection />}
            {s === "appearance" && <AppearanceSection />}
            {s === "notifications" && <NotificationsSection />}
            {s === "usage" && <UsageSection />}
            {s === "workspace" && <WorkspaceSection ws={ws} />}
          </section>
        </div>
      </div>
    </main>
  );
}
