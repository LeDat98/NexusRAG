/**
 * Marketplace (08 §F5): the organization's own catalog of skills and
 * connectors, reviewed by its admins.
 *
 * - Skills: install into this workspace in two clicks; an installed skill
 *   shows when a newer version is out, with what changes, and is never
 *   updated by itself. Editors send a workspace skill for review from the
 *   Skills page.
 * - Connectors: an owner adds a reviewed MCP server with the workspace's own
 *   key; its tools then start off, as on the Connected tools page.
 * - Review (admins): the queue of submitted skills, with the checks and what
 *   each version changes; connectors from the public MCP Registry, which
 *   nobody reviewed, after looking at the server's real tools.
 */
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertTriangle, ArrowUpCircle, Check, Download, Globe, PackageCheck, Plug, Plus, Search, ShieldAlert, Store,
} from "lucide-react";
import { toast } from "sonner";
import { ApiError } from "@/lib/api";
import {
  type CatalogSkill, type CatalogVersion, type Change, type Connector, type ConnectorIn, type Installed, type Probe,
  type RegistryEntry, probeConnector, serverNameFrom, useAddConnector, useApplyUpdate, useCatalogItem,
  useCatalogSkills, useConnectors, useInstallConnector, useInstallSkill, useInstalled, useRegistry, useReview,
  useSubmissions, useTakedown, useUpdatePreview, useVersion,
} from "./catalog";
import { useMcp } from "./data";
import { SERVER_NAME_RE, flagText } from "./Tools";
import { Dialog, Ic, PromptDialog, when } from "./ui";

type Tab = "skills" | "connectors" | "review";

const fail = (e: unknown) => toast.error((e as Error).message || "Something went wrong");

export const STATUS_TEXT: Record<string, string> = {
  pending: "Waiting for review", published: "Published", rejected: "Rejected", withdrawn: "Withdrawn",
};

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export function MarketplacePage({ ws }: { ws: number }) {
  const [tab, setTab] = useState<Tab>("skills");
  const skills = useCatalogSkills(ws, "");
  const admin = !!skills.data?.is_admin;
  const pending = useSubmissions("all", "pending", admin);
  const waiting = pending.data?.length ?? 0;

  return (
    <main className="main">
      <div className="scroll">
        <div className="page-col">
          <div className="row" style={{ gap: 8 }}>
            <h1 className="ph1">Marketplace</h1>
          </div>
          <p className="t2" style={{ marginTop: 4 }}>
            Skills and connectors your organization has reviewed. Install one into this workspace, and it works like
            your own: you can turn it off or change it, and it is never updated without you.
          </p>
          <div className="stabs" role="tablist" aria-label="Marketplace" style={{ margin: "16px 0 0" }}>
            <button role="tab" aria-selected={tab === "skills"} className={`stab ${tab === "skills" ? "on" : ""}`}
              onClick={() => setTab("skills")}>Skills</button>
            <button role="tab" aria-selected={tab === "connectors"} className={`stab ${tab === "connectors" ? "on" : ""}`}
              onClick={() => setTab("connectors")}>Connectors</button>
            {admin && (
              <button role="tab" aria-selected={tab === "review"} className={`stab ${tab === "review" ? "on" : ""}`}
                onClick={() => setTab("review")}>Review{waiting ? <span className="count">{waiting}</span> : null}</button>
            )}
          </div>
          {tab === "skills" && <SkillsTab ws={ws} />}
          {tab === "connectors" && <ConnectorsTab ws={ws} />}
          {tab === "review" && admin && <ReviewTab ws={ws} />}
        </div>
      </div>
    </main>
  );
}

// ---------------------------------------------------------------------------
// Skills
// ---------------------------------------------------------------------------

function SkillsTab({ ws }: { ws: number }) {
  const [q, setQ] = useState("");
  const list = useCatalogSkills(ws, q.trim());
  const installed = useInstalled(ws);
  const install = useInstallSkill(ws);
  const [open, setOpen] = useState<number | null>(null);
  const [updating, setUpdating] = useState<number | null>(null);
  const mine = useSubmissions("mine");
  const items = list.data?.items ?? [];
  const notListed = (installed.data ?? []).filter((x) => x.taken_down);

  const doInstall = (it: CatalogSkill) =>
    install.mutate(it.id, {
      onSuccess: () => toast.success(`/${it.name} added to this workspace`),
      onError: fail,
    });

  return (
    <>
      <div className="search" style={{ marginTop: 16 }}>
        <Ic icon={Search} className="t3" />
        <input className="input" aria-label="Search skills" placeholder="Search skills" value={q}
          onChange={(e) => setQ(e.target.value)} />
      </div>
      {list.isLoading && <div className="sk" style={{ height: 96, marginTop: 16 }} />}
      {list.isError && <div className="notice err" style={{ marginTop: 16 }}>The catalog could not be loaded.</div>}
      {list.isSuccess && items.length === 0 && (
        <div className="empty" style={{ marginTop: 16 }}>
          {q.trim() ? "No skill matches." : "No skills in the catalog yet. Editors can send one from the Skills page."}
        </div>
      )}
      {items.length > 0 && (
        <ul className="plist" aria-label="Catalog skills" style={{ marginTop: 16 }}>
          {items.map((it) => (
            <li key={it.id}>
              <button className="pmain" onClick={() => setOpen(it.id)} title="Details">
                <span className="tt mono">/{it.name}</span>
                <span className="t2 clamp2">{it.description}</span>
                <span className="cap">
                  {[`v${it.number}`, it.published_at ? `published ${when(it.published_at)}` : null,
                    `${it.installs} workspace${it.installs === 1 ? "" : "s"}`,
                    it.file_names.length ? `${it.file_names.length} file${it.file_names.length === 1 ? "" : "s"}` : null,
                  ].filter(Boolean).join(" · ")}
                </span>
              </button>
              <InstallButton it={it} busy={install.isPending && install.variables === it.id}
                onInstall={() => doInstall(it)} onUpdate={() => setUpdating(it.installed!.skill_id)} />
            </li>
          ))}
        </ul>
      )}

      {notListed.length > 0 && (
        <>
          <h2 className="ph2"><Ic icon={AlertTriangle} className="t3" />No longer in the catalog</h2>
          <ul className="plist" aria-label="Taken down">
            {notListed.map((x) => (
              <li key={x.skill_id}>
                <div className="pmain">
                  <span className="tt mono">/{x.skill_name}</span>
                  <span className="t2">Taken down by an admin: {x.takedown_reason || "no reason given"}.</span>
                  <span className="cap">Still installed here{x.enabled ? " and on" : ", off"}. Turn it off or delete it on the Skills page.</span>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}

      {(mine.data?.length ?? 0) > 0 && (
        <>
          <h2 className="ph2">Your submissions</h2>
          <ul className="plist" aria-label="Your submissions">
            {mine.data!.map((v) => (
              <li key={v.id}>
                <div className="pmain">
                  <span className="tt mono">/{v.name} · v{v.number}</span>
                  <span className={`cap st-${v.status}`}>{STATUS_TEXT[v.status]}{v.submitted_at ? ` · sent ${when(v.submitted_at)}` : ""}</span>
                  {v.review_note && v.status === "rejected" && <span className="t2">Reviewer: {v.review_note}</span>}
                </div>
              </li>
            ))}
          </ul>
        </>
      )}

      {open && <ItemDialog id={open} ws={ws} installed={!!items.find((x) => x.id === open)?.installed}
        onClose={() => setOpen(null)} />}
      {updating && <UpdateDialog ws={ws} skill={updating} onClose={() => setUpdating(null)} />}
    </>
  );
}

export function InstallButton({ it, busy, onInstall, onUpdate }: {
  it: CatalogSkill; busy: boolean; onInstall: () => void; onUpdate: () => void;
}) {
  const st = it.installed;
  if (!st) {
    return (
      <button className="btn sec" disabled={busy} onClick={onInstall} aria-label={`Install ${it.name}`}>
        <Ic icon={Download} />{busy ? "Installing…" : "Install"}
      </button>
    );
  }
  if (st.update_available) {
    return (
      <button className="btn pri" onClick={onUpdate} aria-label={`Update ${it.name}`}>
        <Ic icon={ArrowUpCircle} />Update to v{it.number}
      </button>
    );
  }
  return (
    <span className="cap row" style={{ gap: 4 }} title={st.modified ? "Installed, changed in this workspace" : "Installed"}>
      <Ic icon={Check} />{st.modified ? "Installed (changed here)" : "Installed"}
    </span>
  );
}

export function ItemDialog({ id, ws, installed, onClose }: {
  id: number; ws: number; installed: boolean; onClose: () => void;
}) {
  const item = useCatalogItem(id);
  const p = item.data?.published;
  const install = useInstallSkill(ws);
  return (
    <Dialog title={item.data ? `/${item.data.name}` : "Skill"} onClose={onClose}>
      {item.isLoading && <div className="sk" style={{ height: 120 }} />}
      {p && (
        <>
          <p className="t2">{p.description}</p>
          <p className="cap" style={{ margin: "8px 0" }}>
            v{p.number}{p.reviewed_at ? ` · published ${when(p.reviewed_at)}` : ""} · {item.data!.installs} workspace{item.data!.installs === 1 ? "" : "s"}
            {p.note ? ` · ${p.note}` : ""}
          </p>
          <pre className="mcode" aria-label="SKILL.md" style={{ maxHeight: 320, overflow: "auto" }}>{p.skill_md}</pre>
          {(p.file_names?.length ?? 0) > 0 && <p className="cap">Files: {p.file_names!.join(", ")}</p>}
          <div className="row" style={{ justifyContent: "flex-end", gap: 8, marginTop: 16 }}>
            <button className="btn sec" onClick={onClose}>Close</button>
            {installed ? <span className="cap row" style={{ gap: 4 }}><Ic icon={Check} />Installed in this workspace</span> : (
              <button className="btn pri" disabled={install.isPending} onClick={() => install.mutate(id, {
                onSuccess: () => { toast.success(`/${item.data!.name} added to this workspace`); onClose(); },
                onError: fail,
              })}><Ic icon={Download} />Install</button>
            )}
          </div>
        </>
      )}
    </Dialog>
  );
}

export function Diff({ changes, label }: { changes: Change[]; label: string }) {
  if (changes.length === 0) return <p className="cap">No changes.</p>;
  return (
    <div aria-label={label}>
      {changes.map((c) => (
        <details key={c.path} open={c.path === "SKILL.md"} className="diff">
          <summary className="mono">{c.path} <span className="cap">({c.change})</span></summary>
          <pre className="mcode">
            {c.diff.split("\n").map((line, i) => (
              <span key={i} className={line.startsWith("+") && !line.startsWith("+++") ? "add"
                : line.startsWith("-") && !line.startsWith("---") ? "del" : ""}>{line}{"\n"}</span>
            ))}
          </pre>
        </details>
      ))}
    </div>
  );
}

export function UpdateDialog({ ws, skill, onClose }: { ws: number; skill: number; onClose: () => void }) {
  const prev = useUpdatePreview(ws, skill);
  const apply = useApplyUpdate(ws);
  const d = prev.data;
  const go = (overwrite: boolean) => {
    if (!d?.latest) return;
    apply.mutate({ skill, version_id: d.latest.version_id, overwrite }, {
      onSuccess: () => { toast.success(`Updated to v${d.latest!.number}`); onClose(); },
      onError: (e) => {
        // the mutation refreshes the preview, which then shows the newer version
        if (e instanceof ApiError && (e.data as { code?: string } | undefined)?.code === "stale") {
          toast.error("A newer version was published meanwhile. Review it first.");
        } else fail(e);
      },
    });
  };
  return (
    <Dialog title="Update skill" onClose={onClose}>
      {prev.isLoading && <div className="sk" style={{ height: 120 }} />}
      {d && d.taken_down && <div className="notice err">This skill was taken down: {d.takedown_reason}</div>}
      {d && d.latest && (
        <>
          <p className="t2">
            v{d.version ?? "?"} → v{d.latest.number}{d.latest.note ? `: ${d.latest.note}` : ""}. Read what changes; the
            assistant follows the new text as soon as you update.
          </p>
          <Diff changes={d.changes} label="What changes" />
          {d.modified && (
            <div className="notice" style={{ marginTop: 12 }}>
              <Ic icon={AlertTriangle} /> This workspace changed its copy. Updating replaces these changes:
              <Diff changes={d.local_changes} label="Your changes" />
            </div>
          )}
          <div className="row" style={{ justifyContent: "flex-end", gap: 8, marginTop: 16 }}>
            <button className="btn sec" onClick={onClose}>Not now</button>
            <button className="btn pri" disabled={apply.isPending} onClick={() => go(d.modified)}>
              {d.modified ? "Replace my changes and update" : `Update to v${d.latest.number}`}
            </button>
          </div>
        </>
      )}
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Connectors
// ---------------------------------------------------------------------------

function ConnectorsTab({ ws }: { ws: number }) {
  const list = useConnectors(ws);
  const mcp = useMcp(ws);
  const nav = useNavigate();
  const owner = !!mcp.data?.can_manage;
  const admin = !!list.data?.is_admin;
  const [installing, setInstalling] = useState<Connector | null>(null);
  const [adding, setAdding] = useState<Partial<ConnectorIn> | null>(null);
  const [fromRegistry, setFromRegistry] = useState(false);
  const takedown = useTakedown(ws);
  const [removing, setRemoving] = useState<Connector | null>(null);
  const items = list.data?.connectors ?? [];

  return (
    <>
      {admin && (
        <div className="row" style={{ gap: 8, marginTop: 16 }}>
          <span className="grow" />
          {list.data?.registry && (
            <button className="btn sec" onClick={() => setFromRegistry(true)}><Ic icon={Globe} />From the MCP Registry</button>
          )}
          <button className="btn pri" onClick={() => setAdding({})}><Ic icon={Plus} />Add connector</button>
        </div>
      )}
      {!owner && mcp.isSuccess && (
        <p className="cap" style={{ marginTop: 12 }}>Only owners of this workspace can add connectors.</p>
      )}
      {list.isLoading && <div className="sk" style={{ height: 96, marginTop: 16 }} />}
      {list.isSuccess && items.length === 0 && (
        <div className="empty" style={{ marginTop: 16 }}>
          No connectors in the catalog yet.{admin ? " Add one by its address, or pick one from the MCP Registry." : ""}
        </div>
      )}
      {items.length > 0 && (
        <ul className="plist" aria-label="Catalog connectors" style={{ marginTop: 16 }}>
          {items.map((c) => (
            <li key={c.id} className={c.taken_down ? "off" : ""}>
              <div className="pmain">
                <span className="tt">{c.title} <span className="cap mono">{c.name}</span></span>
                {c.description && c.description !== c.title && <span className="t2 clamp2">{c.description}</span>}
                <span className="cap">
                  {[c.host, `${c.tools.length} tool${c.tools.length === 1 ? "" : "s"}`,
                    c.auth_required ? `needs ${c.auth_header || "a key"}` : "no key needed",
                    c.source === "registry" ? `from the registry (${c.registry_name})` : null,
                    `${c.installs} workspace${c.installs === 1 ? "" : "s"}`,
                    c.taken_down ? `taken down: ${c.takedown_reason}` : null,
                  ].filter(Boolean).join(" · ")}
                </span>
                {c.tools.some((t) => t.flags.length) && (
                  <span className="cap warn"><Ic icon={ShieldAlert} /> Some tools gave orders to the assistant when checked</span>
                )}
              </div>
              {c.installed ? (
                <button className="btn sec" onClick={() => nav(`/w/${ws}/tools`)}><Ic icon={Check} />Added · review tools</button>
              ) : owner && !c.taken_down ? (
                <button className="btn sec" aria-label={`Add ${c.title}`} onClick={() => setInstalling(c)}><Ic icon={Plug} />Add</button>
              ) : null}
              {admin && (
                <button className="btn ghost" onClick={() => (c.taken_down
                  ? takedown.mutate({ kind: "connectors", id: c.id, reason: null }, { onError: fail })
                  : setRemoving(c))}>{c.taken_down ? "Restore" : "Take down"}</button>
              )}
            </li>
          ))}
        </ul>
      )}
      {installing && <InstallConnectorDialog ws={ws} c={installing} onClose={() => setInstalling(null)}
        onDone={() => nav(`/w/${ws}/tools`)} />}
      {fromRegistry && <RegistryDialog onClose={() => setFromRegistry(false)}
        onPick={(e) => { setFromRegistry(false); setAdding(fromEntry(e)); }} />}
      {adding && <AddConnectorDialog ws={ws} initial={adding} onClose={() => setAdding(null)} />}
      {removing && (
        <PromptDialog title={`Take down ${removing.title}?`} label="Why? Workspaces that added it will see this."
          action="Take down" onClose={() => setRemoving(null)}
          onSubmit={(reason) => takedown.mutate({ kind: "connectors", id: removing.id, reason },
            { onSuccess: () => toast("Taken down"), onError: fail })} />
      )}
    </>
  );
}

export function fromEntry(e: RegistryEntry): Partial<ConnectorIn> {
  const header = e.headers.find((h) => h.required) ?? e.headers[0];
  return {
    name: serverNameFrom(e.name), title: e.title || e.name, description: e.description, url: e.url,
    auth_header: header?.name ?? null, auth_required: !!header?.required, auth_description: header?.description || null,
    registry_name: e.name, registry_version: e.version,
  };
}

export function InstallConnectorDialog({ ws, c, onClose, onDone }: {
  ws: number; c: Connector; onClose: () => void; onDone: () => void;
}) {
  const install = useInstallConnector(ws);
  const [name, setName] = useState(c.name);
  const [key, setKey] = useState("");
  const okName = SERVER_NAME_RE.test(name);
  const ready = okName && (!c.auth_required || key.trim().length > 0);
  const submit = () => {
    if (!ready || install.isPending) return;
    install.mutate({ id: c.id, name, auth_value: key.trim() || undefined }, {
      onSuccess: (r) => {
        const added = r.catalog?.tools_added_since_check ?? [];
        toast.success(`${c.title} added. Its tools are off until you review them.`);
        if (added.length) toast.warning(`New since the admin checked it: ${added.join(", ")}`);
        onClose();
        onDone();
      },
      onError: fail,
    });
  };
  return (
    <Dialog title={`Add ${c.title}`} onClose={onClose}>
      <p className="t2" style={{ marginBottom: 12 }}>
        NexusRAG connects to <span className="mono">{c.host}</span> and lists its tools. Every tool starts off; you choose
        which ones the assistant may use on the Connected tools page.
      </p>
      <label className="flab" htmlFor="ci-name">Name</label>
      <input id="ci-name" className="input mono" value={name} onChange={(e) => setName(e.target.value.toLowerCase())} />
      {!okName && <p className="cap err">2 to 24 lowercase letters, digits or _, starting with a letter.</p>}
      {c.auth_required && (
        <>
          <label className="flab" htmlFor="ci-key" style={{ marginTop: 12 }}>{c.auth_header || "Authorization"}</label>
          <input id="ci-key" className="input mono" type="password" autoComplete="off" value={key}
            placeholder={c.auth_header === "Authorization" ? "Bearer …" : ""} onChange={(e) => setKey(e.target.value)} />
          {c.auth_description && <p className="cap">{c.auth_description}</p>}
          <p className="cap">Stored encrypted for this workspace only; never shown again.</p>
        </>
      )}
      <div className="row" style={{ justifyContent: "flex-end", gap: 8, marginTop: 16 }}>
        <button className="btn sec" onClick={onClose}>Cancel</button>
        <button className="btn pri" disabled={!ready || install.isPending} onClick={submit}>
          {install.isPending ? "Connecting…" : "Add"}
        </button>
      </div>
    </Dialog>
  );
}

export function RegistryDialog({ onClose, onPick }: { onClose: () => void; onPick: (e: RegistryEntry) => void }) {
  const [q, setQ] = useState("");
  const [sent, setSent] = useState("");
  const res = useRegistry(sent, sent.length > 0);
  return (
    <Dialog title="MCP Registry" onClose={onClose}>
      <div className="notice" role="note">
        <Ic icon={AlertTriangle} /> The public registry lists servers that nobody has reviewed. Pick one only after
        you have looked at its tools; NexusRAG shows them before anything is added.
      </div>
      <form className="row" style={{ gap: 8, marginTop: 12 }} onSubmit={(e) => { e.preventDefault(); setSent(q.trim()); }}>
        <input className="input grow" aria-label="Search the registry" placeholder="e.g. tickets, github, notion"
          value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="btn sec" type="submit" disabled={!q.trim()}><Ic icon={Search} />Search</button>
      </form>
      {res.isFetching && <div className="sk" style={{ height: 80, marginTop: 12 }} />}
      {res.isError && <div className="notice err" style={{ marginTop: 12 }}>{(res.error as Error).message}</div>}
      {res.data && !res.isFetching && (
        <>
          <p className="cap" style={{ marginTop: 8 }}>
            {res.data.entries.length} server{res.data.entries.length === 1 ? "" : "s"} NexusRAG can connect to
            {res.data.complete ? "" : " (first results only; refine the search)"}.
          </p>
          <ul className="plist" aria-label="Registry results" style={{ maxHeight: 360, overflow: "auto" }}>
            {res.data.entries.map((e) => (
              <li key={e.name}>
                <div className="pmain">
                  <span className="tt">{e.title || e.name} <span className="cap mono">{e.title ? `${e.name} · ` : ""}v{e.version}</span></span>
                  <span className="t2 clamp2">{e.description}</span>
                  <span className="cap">
                    {new URL(e.url).hostname} · Unreviewed
                    {e.headers.length ? ` · needs ${e.headers.filter((h) => h.required).map((h) => h.name).join(", ") || "optional headers"}` : ""}
                  </span>
                </div>
                {e.installable ? (
                  <button className="btn sec" onClick={() => onPick(e)}>Check</button>
                ) : (
                  <span className="cap" title="NexusRAG sends one auth header per server">Needs several headers</span>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </Dialog>
  );
}

export function AddConnectorDialog({ ws, initial, onClose }: {
  ws: number; initial: Partial<ConnectorIn>; onClose: () => void;
}) {
  const add = useAddConnector(ws);
  const [c, setC] = useState<ConnectorIn>({
    name: "", url: "", title: "", description: "", auth_header: "Authorization", auth_required: false, ...initial,
  } as ConnectorIn);
  const [key, setKey] = useState("");
  const [probe, setProbe] = useState<Probe | null>(null);
  const [probing, setProbing] = useState(false);
  const set = (p: Partial<ConnectorIn>) => { setC((x) => ({ ...x, ...p })); setProbe(null); };
  const okName = SERVER_NAME_RE.test(c.name);
  const check = async () => {
    setProbing(true);
    try {
      setProbe(await probeConnector({ url: c.url, auth_header: c.auth_header, auth_value: key || null }));
    } catch (e) {
      fail(e);
    } finally {
      setProbing(false);
    }
  };
  const save = () =>
    add.mutate({ ...c, auth_value: key || null }, {
      onSuccess: () => { toast.success(`${c.title || c.name} is in the catalog`); onClose(); },
      onError: fail,
    });
  return (
    <Dialog title={initial.registry_name ? "Add from the registry" : "Add connector"} onClose={onClose}>
      {initial.registry_name && (
        <p className="cap" style={{ marginBottom: 8 }}>
          {initial.registry_name} v{initial.registry_version} · Unreviewed: check its tools before adding it.
        </p>
      )}
      <label className="flab" htmlFor="ac-url">Address</label>
      <input id="ac-url" className="input mono" value={c.url} placeholder="https://tickets.example.com/mcp"
        onChange={(e) => set({ url: e.target.value })} />
      <div className="row" style={{ gap: 12, marginTop: 12 }}>
        <div className="grow">
          <label className="flab" htmlFor="ac-name">Name</label>
          <input id="ac-name" className="input mono" value={c.name} onChange={(e) => set({ name: e.target.value.toLowerCase() })} />
        </div>
        <div className="grow">
          <label className="flab" htmlFor="ac-title">Title</label>
          <input id="ac-title" className="input" value={c.title} onChange={(e) => set({ title: e.target.value })} />
        </div>
      </div>
      {!okName && c.name && <p className="cap err">2 to 24 lowercase letters, digits or _, starting with a letter.</p>}
      <label className="flab" htmlFor="ac-desc" style={{ marginTop: 12 }}>Description</label>
      <textarea id="ac-desc" className="input" rows={2} value={c.description} onChange={(e) => set({ description: e.target.value })} />
      <label className="row" style={{ gap: 8, marginTop: 12 }}>
        <input type="checkbox" checked={!!c.auth_required} onChange={(e) => set({ auth_required: e.target.checked })} />
        Each workspace must enter a key
      </label>
      {c.auth_required && (
        <div className="row" style={{ gap: 12, marginTop: 8 }}>
          <div className="grow">
            <label className="flab" htmlFor="ac-header">Header</label>
            <input id="ac-header" className="input mono" value={c.auth_header ?? ""} onChange={(e) => set({ auth_header: e.target.value })} />
          </div>
          <div className="grow">
            <label className="flab" htmlFor="ac-key">Test key (used once, not saved)</label>
            <input id="ac-key" className="input mono" type="password" autoComplete="off" value={key}
              onChange={(e) => { setKey(e.target.value); setProbe(null); }} />
          </div>
        </div>
      )}
      {probe && (
        <div style={{ marginTop: 12 }} aria-label="Tools found">
          <p className="cap">{probe.server_name ?? "The server"} offers {probe.tools.length} tool{probe.tools.length === 1 ? "" : "s"}:</p>
          <ul className="tlist">
            {probe.tools.map((t) => (
              <li key={t.name}>
                <span className="mono">{t.name}</span> <span className="t2">{t.description}</span>
                {t.flags.length > 0 && <span className="cap warn"> <Ic icon={ShieldAlert} /> {t.flags.map(flagText).join("; ")}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="row" style={{ justifyContent: "flex-end", gap: 8, marginTop: 16 }}>
        <button className="btn sec" onClick={onClose}>Cancel</button>
        {!probe ? (
          <button className="btn pri" disabled={!c.url || probing} onClick={check}>
            <Ic icon={PackageCheck} />{probing ? "Checking…" : "Check server"}
          </button>
        ) : (
          <button className="btn pri" disabled={!okName || add.isPending} onClick={save}>Add to catalog</button>
        )}
      </div>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Review (admins)
// ---------------------------------------------------------------------------

function ReviewTab({ ws }: { ws: number }) {
  const queue = useSubmissions("all", "pending");
  const [open, setOpen] = useState<number | null>(null);
  const items = queue.data ?? [];
  return (
    <>
      <p className="t2" style={{ marginTop: 16 }}>
        Skills sent for the catalog. Once published, every workspace can install them, so read what the assistant will
        be told. A version that fails the checks cannot be published.
      </p>
      {queue.isLoading && <div className="sk" style={{ height: 96, marginTop: 16 }} />}
      {queue.isSuccess && items.length === 0 && <div className="empty" style={{ marginTop: 16 }}>Nothing waiting for review.</div>}
      {items.length > 0 && (
        <ul className="plist" aria-label="Waiting for review" style={{ marginTop: 16 }}>
          {items.map((v) => (
            <li key={v.id}>
              <button className="pmain" onClick={() => setOpen(v.id)}>
                <span className="tt mono">/{v.name} · v{v.number}</span>
                <span className="t2 clamp2">{v.description}</span>
                <span className="cap">{v.submitted_at ? `sent ${when(v.submitted_at)}` : ""}{v.note ? ` · “${v.note}”` : ""}</span>
              </button>
              <button className="btn sec" onClick={() => setOpen(v.id)}>Review</button>
            </li>
          ))}
        </ul>
      )}
      <TakenDownSkills ws={ws} />
      {open && <ReviewDialog ws={ws} id={open} onClose={() => setOpen(null)} />}
    </>
  );
}

function TakenDownSkills({ ws }: { ws: number }) {
  const published = useSubmissions("all", "published");
  const takedown = useTakedown(ws);
  const [removing, setRemoving] = useState<CatalogVersion | null>(null);
  const latest = (published.data ?? []).filter((v) => v.is_published);
  if (latest.length === 0) return null;
  return (
    <>
      <h2 className="ph2"><Ic icon={Store} className="t3" />Published</h2>
      <ul className="plist" aria-label="Published skills">
        {latest.map((v) => (
          <li key={v.id} className={v.taken_down ? "off" : ""}>
            <div className="pmain">
              <span className="tt mono">/{v.name} · v{v.number}</span>
              <span className="cap">{v.taken_down ? "Taken down" : "In the catalog"}</span>
            </div>
            <button className="btn ghost" onClick={() => (v.taken_down
              ? takedown.mutate({ kind: "skills", id: v.item_id, reason: null }, { onError: fail })
              : setRemoving(v))}>{v.taken_down ? "Restore" : "Take down"}</button>
          </li>
        ))}
      </ul>
      {removing && (
        <PromptDialog title={`Take down /${removing.name}?`} label="Why? Workspaces that installed it will see this."
          action="Take down" onClose={() => setRemoving(null)}
          onSubmit={(reason) => takedown.mutate({ kind: "skills", id: removing.item_id, reason },
            { onSuccess: () => toast("Taken down"), onError: fail })} />
      )}
    </>
  );
}

export function ReviewDialog({ ws, id, onClose }: { ws: number; id: number; onClose: () => void }) {
  const v = useVersion(id);
  const review = useReview(ws);
  const [rejecting, setRejecting] = useState(false);
  const d = v.data;
  const blocked = !!d && ((d.checks?.errors.length ?? 0) > 0 || d.hash_ok === false);
  const act = (action: "publish" | "reject", text?: string) =>
    review.mutate({ id, action, text }, {
      onSuccess: () => { toast.success(action === "publish" ? `/${d!.name} v${d!.number} published` : "Rejected"); onClose(); },
      onError: fail,
    });
  return (
    <Dialog title={d ? `/${d.name} · v${d.number}` : "Review"} onClose={onClose}>
      {v.isLoading && <div className="sk" style={{ height: 160 }} />}
      {d && (
        <>
          {d.note && <p className="t2">Note from the sender: “{d.note}”</p>}
          {d.checks && d.checks.errors.length > 0 && (
            <div className="notice err" role="alert">
              {d.checks.errors.map((e, i) => <div key={i}>{e.field}: {e.message}</div>)}
            </div>
          )}
          {d.hash_ok === false && <div className="notice err" role="alert">The stored content does not match its hash.</div>}
          {d.checks && d.checks.warnings.length > 0 && (
            <div className="notice">{d.checks.warnings.map((w, i) => <div key={i}>{w.message}</div>)}</div>
          )}
          <h3 className="ph3">{d.compared_to ? `Changes from v${d.compared_to}` : "Content"}</h3>
          {d.compared_to ? <Diff changes={d.changes ?? []} label="Changes" /> : (
            <pre className="mcode" aria-label="SKILL.md" style={{ maxHeight: 320, overflow: "auto" }}>{d.skill_md}</pre>
          )}
          {d.compared_to == null && (d.file_names?.length ?? 0) > 0 && <Diff changes={(d.changes ?? []).filter((c) => c.path !== "SKILL.md")} label="Files" />}
          <div className="row" style={{ justifyContent: "flex-end", gap: 8, marginTop: 16 }}>
            <button className="btn sec" onClick={() => setRejecting(true)} disabled={d.status !== "pending"}>Reject</button>
            <button className="btn pri" onClick={() => act("publish")} disabled={blocked || d.status !== "pending" || review.isPending}>
              Publish to every workspace
            </button>
          </div>
        </>
      )}
      {rejecting && (
        <PromptDialog title="Reject this version?" label="Why? The sender sees this." action="Reject"
          onClose={() => setRejecting(false)} onSubmit={(reason) => act("reject", reason)} />
      )}
    </Dialog>
  );
}

export type { Installed };
