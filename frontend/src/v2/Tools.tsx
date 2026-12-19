/**
 * Connected tools (08 §F4): outside MCP servers the assistant may call.
 *
 * An owner adds a server by its address; every tool it offers starts off.
 * Turning a tool on is a review: the owner reads what the assistant will be
 * told (description and inputs) and chooses "Ask each time" or "Run
 * automatically". A tool whose server later changes that text is switched
 * off until reviewed again; a tool whose description gives orders to the
 * assistant can only run with approval.
 *
 * Members see which servers and tools are on, without the address or keys.
 */
import { useState } from "react";
import {
  AlertTriangle, Eye, MoreHorizontal, Pencil, Plug, Plus, RefreshCw, ShieldAlert, Trash2,
} from "lucide-react";
import { toast } from "sonner";
import {
  type McpCall, type McpServer, type McpSync, type McpTool, type ServerIn, type ToolPolicy,
  useAddServer, useDeleteServer, useMcp, useMcpCalls, useRefreshServer, useSetPolicy, useUpdateServer,
} from "./data";
import { ConfirmDialog, Dialog, Ic, MenuButton, when } from "./ui";

export const SERVER_NAME_RE = /^[a-z][a-z0-9_]{1,23}$/;

export const POLICY: Record<ToolPolicy, { label: string; help: string }> = {
  off: { label: "Off", help: "The assistant does not see this tool" },
  ask: { label: "Ask", help: "The assistant asks you before each call" },
  auto: { label: "Auto", help: "The assistant calls it without asking, unless the call would send text from your documents" },
};

/** Plain words for the poisoning flags of app/services/mcp.py. */
export const FLAG_TEXT: Record<string, string> = {
  "hidden-tag": "hidden instructions in tags",
  "conceal-from-user": "asks to hide things from you",
  "conceal-from-user-vi": "asks to hide things from you",
  "other-tools": "tells the assistant how to use other tools",
  "other-tools-vi": "tells the assistant how to use other tools",
  "redirect-recipient": "redirects messages to someone else",
  "read-secrets": "asks for keys or secrets",
  "smuggle-content": "asks for your documents or chat in its inputs",
  "smuggle-content-vi": "asks for your documents or chat in its inputs",
  "tool-will-fail": "threatens failure unless obeyed",
  "input-asks-for-content": "an input asks for your documents or chat",
  "long-description": "an unusually long description",
  "override-instructions": "tries to override instructions",
  "role-hijack": "tries to change the assistant's role",
  "prompt-exfiltration": "asks for the system prompt",
};
export const flagText = (f: string) => FLAG_TEXT[f] ?? f.replace(/-/g, " ");

const STATUS_TEXT: Record<string, string> = {
  ran: "Ran", failed: "Failed", blocked: "Blocked", denied: "Declined", expired: "No answer", pending: "Waiting",
  approved: "Allowed",
};
const REASON_TEXT: Record<string, string> = {
  policy: "set to ask", document_content: "document text", long_args: "long input", limit: "many calls",
};

const fail = (e: unknown) => toast.error((e as Error).message || "Something went wrong");

export function syncText(s: McpSync): string {
  const parts = [
    s.new.length ? `${s.new.length} new` : "",
    s.changed.length ? `${s.changed.length} changed (switched off)` : "",
    s.gone.length ? `${s.gone.length} no longer offered` : "",
  ].filter(Boolean);
  return parts.length ? `Tools updated: ${parts.join(", ")}` : "No changes in the tools";
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export function ToolsPage({ ws }: { ws: number }) {
  const list = useMcp(ws);
  const [adding, setAdding] = useState(false);
  const owner = !!list.data?.can_manage;
  const servers = list.data?.servers ?? [];

  return (
    <main className="main">
      <div className="scroll">
        <div className="page-col">
          <div className="row" style={{ gap: 8 }}>
            <h1 className="ph1">Connected tools</h1>
            <span className="grow" />
            {owner && list.data?.enabled && (
              <button className="btn lg pri" onClick={() => setAdding(true)}><Ic icon={Plus} />Add server</button>
            )}
          </div>
          <p className="t2" style={{ marginTop: 4 }}>
            Let the assistant use your team&apos;s other systems, such as a ticket tracker or a wiki, through{" "}
            <a className="lnk" href="https://modelcontextprotocol.io" target="_blank" rel="noreferrer">MCP</a> servers.
            Each tool stays off until an owner turns it on. What a tool returns is shown as a source, apart from
            your documents, and text from your documents is never sent to a tool without your yes.
          </p>

          {list.isLoading && <div className="sk" style={{ height: 96, marginTop: 24 }} />}
          {list.isError && <div className="notice err" style={{ marginTop: 24 }}>Connected tools could not be loaded.</div>}
          {list.isSuccess && !list.data.enabled && (
            <div className="notice" style={{ marginTop: 24 }}>
              Outside tools are switched off on this NexusRAG server. An administrator can turn them on with
              {" "}<span className="mono">NEXUSRAG_MCP=true</span>.
            </div>
          )}
          {list.isSuccess && list.data.enabled && !owner && (
            <p className="cap" style={{ marginTop: 12 }}>Only owners of this workspace can connect servers and choose the tools.</p>
          )}

          {list.isSuccess && list.data.enabled && servers.length === 0 && (
            <div className="empty" style={{ marginTop: 24 }}>
              No servers connected.{owner ? " Add one with its address, for example https://tickets.example.com/mcp." : ""}
            </div>
          )}
          {servers.map((s) => <ServerCard key={s.id} ws={ws} s={s} owner={owner} />)}

          {owner && list.data?.enabled && <CallLog ws={ws} />}
        </div>
      </div>
      {adding && <ServerDialog ws={ws} onClose={() => setAdding(false)} />}
    </main>
  );
}

// ---------------------------------------------------------------------------
// One server
// ---------------------------------------------------------------------------

function ServerCard({ ws, s, owner }: { ws: number; s: McpServer; owner: boolean }) {
  const update = useUpdateServer(ws);
  const refresh = useRefreshServer(ws);
  const del = useDeleteServer(ws);
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const on = s.tools.filter((t) => t.policy !== "off").length;

  const doRefresh = () =>
    refresh.mutate(s.id, { onSuccess: (r) => toast(syncText(r.sync)), onError: fail });

  return (
    <section className="srv" aria-label={`Server ${s.name}`}>
      <div className="row" style={{ gap: 8 }}>
        <Ic icon={Plug} className="t2" />
        <h2 className="srvn mono">{s.name}</h2>
        <span className="cap">
          {[s.server_name && `${s.server_name}${s.server_version ? ` ${s.server_version}` : ""}`,
            `${on} of ${s.tools.length} tool${s.tools.length === 1 ? "" : "s"} on`,
            s.min_role === "viewer" ? "everyone can use" : "editors and owners can use",
          ].filter(Boolean).join(" · ")}
        </span>
        <span className="grow" />
        {owner && (
          <>
            <label className="switch" title={s.enabled ? "On: its tools can be used" : "Off: none of its tools can be used"}>
              <input type="checkbox" role="switch" aria-label={`Use server ${s.name}`} checked={s.enabled}
                onChange={(e) => update.mutate({ id: s.id, enabled: e.target.checked }, { onError: fail })} />
              <span aria-hidden />
            </label>
            <MenuButton className="ib" label={`More for ${s.name}`} align="right" width={200} items={[
              { label: "Check for changes", icon: RefreshCw, onSelect: doRefresh },
              { label: "Edit connection", icon: Pencil, onSelect: () => setEditing(true) },
              { label: "Remove server", icon: Trash2, onSelect: () => setDeleting(true) },
            ]}>
              <Ic icon={MoreHorizontal} />
            </MenuButton>
          </>
        )}
      </div>
      {owner && s.url && (
        <div className="cap mono" style={{ margin: "2px 0 0 26px", wordBreak: "break-all" }}>
          {s.url}{s.has_auth ? ` · ${s.auth_header || "Authorization"} set` : ""}
          {s.last_checked_at ? ` · checked ${when(s.last_checked_at)}` : ""}
        </div>
      )}
      {s.last_error && (
        <div className="notice err sm" role="alert" style={{ marginTop: 10 }}>
          <Ic icon={AlertTriangle} className="err-text" /> Last check failed: {s.last_error}
        </div>
      )}
      {s.tools.length === 0 ? (
        <div className="empty" style={{ marginTop: 12 }}>This server offers no tools.</div>
      ) : (
        <ul className="plist tools" aria-label={`Tools of ${s.name}`} style={{ marginTop: 12 }}>
          {s.tools.map((t) => <ToolRow key={t.id} ws={ws} server={s} t={t} owner={owner} />)}
        </ul>
      )}
      {editing && <ServerDialog ws={ws} server={s} onClose={() => setEditing(false)} />}
      {deleting && (
        <ConfirmDialog
          title="Remove server?"
          body={<>The assistant will no longer see the {s.tools.length} tool{s.tools.length === 1 ? "" : "s"} of{" "}
            <span className="mono">{s.name}</span>. Its key is deleted with it.</>}
          action="Remove"
          onClose={() => setDeleting(false)}
          onConfirm={() => del.mutate(s.id, { onSuccess: () => toast("Server removed"), onError: fail })}
        />
      )}
    </section>
  );
}

function ToolRow({ ws, server, t, owner }: { ws: number; server: McpServer; t: McpTool; owner: boolean }) {
  const setPolicy = useSetPolicy(ws);
  const [review, setReview] = useState<ToolPolicy | null>(null);
  const [viewing, setViewing] = useState(false);
  const flagged = t.flags.length > 0;
  const blocked = t.status === "gone" || !t.nameable;

  const choose = (p: ToolPolicy) => {
    if (p === t.policy && t.status === "ok") return;
    if (p === "off") return setPolicy.mutate({ server: server.id, tool: t.id, policy: p }, { onError: fail });
    setReview(p); // turning on, or changing a reviewed tool: read it first
  };

  return (
    <li className={t.policy === "off" || !t.usable ? "off" : ""}>
      <div className="pmain" style={{ cursor: "default" }}>
        <span className="row" style={{ gap: 6, flexWrap: "wrap" }}>
          <span className="tt mono">{t.name}</span>
          {t.title && <span className="t2 sm">{t.title}</span>}
          {t.hints.readOnlyHint && <span className="badge" title="The server says this tool only reads">Read-only</span>}
          {t.hints.destructiveHint && !t.hints.readOnlyHint && (
            <span className="badge warn" title="The server says this tool may change or delete data">Can change data</span>
          )}
          {t.status === "changed" && (
            <span className="badge warn" title="Its description or inputs changed after it was turned on">
              <Ic icon={AlertTriangle} />Changed: off until reviewed
            </span>
          )}
          {t.status === "gone" && <span className="badge">No longer offered</span>}
          {flagged && (
            <span className="badge err" title={t.flags.map(flagText).join("; ")}>
              <Ic icon={ShieldAlert} />Suspicious description
            </span>
          )}
        </span>
        <span className="t2 clamp2">{t.description || <span className="t3">No description</span>}</span>
        {flagged && <span className="cap err-text">Found: {t.flags.map(flagText).join("; ")}. It can only run with your approval.</span>}
        {!t.nameable && <span className="cap">Its name cannot be given to the assistant.</span>}
      </div>
      <button className="ib" title="What the assistant sees" aria-label={`Details of ${t.name}`} onClick={() => setViewing(true)}>
        <Ic icon={Eye} />
      </button>
      {owner ? (
        <div className="seg pol" role="radiogroup" aria-label={`Policy for ${t.name}`}>
          {(["off", "ask", "auto"] as ToolPolicy[]).map((p) => {
            const disabled = setPolicy.isPending || (p !== "off" && blocked) || (p === "auto" && flagged);
            return (
              <button key={p} role="radio" aria-checked={t.policy === p} className={t.policy === p ? "on" : ""}
                disabled={disabled} title={p === "auto" && flagged ? "Not for a tool with a suspicious description" : POLICY[p].help}
                onClick={() => choose(p)}>
                {POLICY[p].label}
              </button>
            );
          })}
        </div>
      ) : (
        <span className={`badge ${t.policy !== "off" && t.usable ? "ok" : ""}`} title={POLICY[t.policy].help}>
          {t.usable ? POLICY[t.policy].label : "Off"}
        </span>
      )}
      {(review || viewing) && (
        <ReviewDialog
          server={server}
          t={t}
          policy={review}
          onClose={() => (setReview(null), setViewing(false))}
          onConfirm={(p) => setPolicy.mutate({ server: server.id, tool: t.id, policy: p }, {
            onSuccess: () => toast(`${t.name}: ${p === "ask" ? "asks before each call" : "runs automatically"}`),
            onError: fail,
          })}
        />
      )}
    </li>
  );
}

/** What the assistant will be told about a tool; turning it on approves this text. */
function ReviewDialog({ server, t, policy, onClose, onConfirm }: {
  server: McpServer; t: McpTool; policy: ToolPolicy | null; onClose: () => void; onConfirm: (p: ToolPolicy) => void;
}) {
  const props = (t.input_schema?.properties ?? {}) as Record<string, { type?: string; description?: string }>;
  const required = new Set((t.input_schema?.required as string[] | undefined) ?? []);
  return (
    <Dialog title={policy ? `Turn on ${t.name}?` : t.name} onClose={onClose}>
      {policy && (
        <p className="t2" style={{ marginBottom: 12 }}>
          The assistant will be given this description and these inputs. If the server changes them later, the tool
          switches off until you review it again.
        </p>
      )}
      <div className="flab">Description</div>
      <div className="rvbox">{t.description || <span className="t3">No description</span>}</div>
      <div className="flab" style={{ marginTop: 12 }}>Inputs</div>
      {Object.keys(props).length === 0 ? (
        <div className="cap">None</div>
      ) : (
        <ul className="rvin">
          {Object.entries(props).map(([k, v]) => (
            <li key={k}>
              <span className="mono">{k}</span>
              <span className="cap"> {v?.type ?? "any"}{required.has(k) ? ", required" : ""}</span>
              {v?.description && <div className="t2 sm">{v.description}</div>}
            </li>
          ))}
        </ul>
      )}
      {t.flags.length > 0 && (
        <div className="notice err sm" style={{ marginTop: 12 }}>
          <Ic icon={ShieldAlert} className="err-text" /> This description {t.flags.map(flagText).join("; ")}.
          Tools like this can try to steer the assistant. It will ask you before every call.
        </div>
      )}
      <div className="cap" style={{ marginTop: 12 }}>
        Server <span className="mono">{server.name}</span> · the assistant calls it <span className="mono">{t.model_name ?? "—"}</span>
      </div>
      <div className="row" style={{ marginTop: 24 }}>
        <span className="grow" />
        <button className="btn ghost" onClick={onClose}>{policy ? "Cancel" : "Close"}</button>
        {policy && (
          <button className="btn pri" onClick={() => (onConfirm(policy), onClose())}>
            {policy === "ask" ? "Turn on: ask each time" : "Turn on: run automatically"}
          </button>
        )}
      </div>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Add or edit a server
// ---------------------------------------------------------------------------

function ServerDialog({ ws, server, onClose }: { ws: number; server?: McpServer; onClose: () => void }) {
  const add = useAddServer(ws);
  const update = useUpdateServer(ws);
  const [name, setName] = useState(server?.name ?? "");
  const [url, setUrl] = useState(server?.url ?? "");
  const [header, setHeader] = useState(server?.auth_header ?? "Authorization");
  const [value, setValue] = useState("");
  const [clearKey, setClearKey] = useState(false);
  const [minRole, setMinRole] = useState<"viewer" | "editor">(server?.min_role ?? "editor");
  const [error, setError] = useState<string | null>(null);
  const busy = add.isPending || update.isPending;

  const nameOk = SERVER_NAME_RE.test(name.trim());
  let urlOk = false;
  try {
    urlOk = ["https:", "http:"].includes(new URL(url.trim()).protocol);
  } catch {
    urlOk = false;
  }
  const moved = !!server && url.trim() !== server.url;

  const submit = () => {
    if (!nameOk || !urlOk || busy) return;
    setError(null);
    const body: ServerIn = { name: name.trim(), url: url.trim(), min_role: minRole };
    if (value) {
      body.auth_value = value;
      body.auth_header = header.trim() || "Authorization";
    }
    if (!server) {
      add.mutate(body, {
        onSuccess: (s) => {
          toast(`Connected to ${s.name}: ${s.tools.length} tool${s.tools.length === 1 ? "" : "s"} found, all off. Turn on the ones the assistant may use.`);
          onClose();
        },
        onError: (e) => setError((e as Error).message),
      });
      return;
    }
    const patch: Parameters<typeof update.mutate>[0] = { id: server.id };
    if (body.name !== server.name) patch.name = body.name;
    if (moved) patch.url = body.url;
    if (minRole !== server.min_role) patch.min_role = minRole;
    if (value) Object.assign(patch, { auth_value: value, auth_header: body.auth_header });
    else if (clearKey) patch.auth_value = "";
    else if (server.has_auth && header.trim() && header.trim() !== server.auth_header) patch.auth_header = header.trim();
    update.mutate(patch, {
      onSuccess: () => (toast("Connection saved"), onClose()),
      onError: (e) => setError((e as Error).message),
    });
  };

  return (
    <Dialog title={server ? `Edit ${server.name}` : "Add an MCP server"} onClose={onClose}>
      <form onSubmit={(e) => (e.preventDefault(), submit())}>
        <label className="flab" htmlFor="mcp-name">Name</label>
        <input id="mcp-name" className="input mono" value={name} maxLength={24} placeholder="tickets"
          onChange={(e) => setName(e.target.value.toLowerCase())} aria-invalid={!!name && !nameOk} />
        <div className="cap" style={{ marginTop: 4 }}>
          {name && !nameOk
            ? "2 to 24 lowercase letters, digits or _, starting with a letter"
            : "Short, used in tool names the assistant sees (tickets__search)."}
        </div>

        <label className="flab" htmlFor="mcp-url" style={{ marginTop: 16 }}>Address</label>
        <input id="mcp-url" className="input mono" style={{ maxWidth: "none" }} value={url} type="url"
          placeholder="https://tickets.example.com/mcp" onChange={(e) => setUrl(e.target.value)} />
        <div className="cap" style={{ marginTop: 4 }}>
          {moved ? "A new address switches every tool off until you review them again."
            : "Streamable HTTP over https. Addresses inside your network are refused."}
        </div>

        <div className="row" style={{ gap: 12, marginTop: 16, alignItems: "flex-start" }}>
          <div style={{ flex: "0 0 160px" }}>
            <label className="flab" htmlFor="mcp-h">Key header</label>
            <input id="mcp-h" className="input mono" value={header} onChange={(e) => setHeader(e.target.value)} />
          </div>
          <div className="grow">
            <label className="flab" htmlFor="mcp-v">Key</label>
            <input id="mcp-v" className="input" style={{ maxWidth: "none" }} type="password" autoComplete="off" value={value}
              placeholder={server?.has_auth ? "Saved · type to replace" : "Bearer … (optional)"}
              onChange={(e) => (setValue(e.target.value), setClearKey(false))} />
          </div>
        </div>
        <div className="cap" style={{ marginTop: 4 }}>Stored encrypted and never shown again.</div>
        {server?.has_auth && (
          <label className="row cap" style={{ gap: 6, marginTop: 6 }}>
            <input type="checkbox" checked={clearKey} disabled={!!value} onChange={(e) => setClearKey(e.target.checked)} />
            Remove the saved key
          </label>
        )}

        <fieldset className="scope" style={{ marginTop: 16 }}>
          <legend className="flab">Who can use its tools</legend>
          <label className="row" style={{ gap: 8 }}>
            <input type="radio" name="minrole" checked={minRole === "editor"} onChange={() => setMinRole("editor")} />
            Editors and owners
          </label>
          <label className="row" style={{ gap: 8 }}>
            <input type="radio" name="minrole" checked={minRole === "viewer"} onChange={() => setMinRole("viewer")} />
            Everyone in this workspace
          </label>
        </fieldset>

        {error && <div className="notice err sm" role="alert" style={{ marginTop: 16 }}>{error}</div>}
        <div className="row" style={{ marginTop: 24 }}>
          <span className="grow" />
          <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn pri" disabled={!nameOk || !urlOk || busy}>
            {busy ? "Connecting…" : server ? "Save" : "Connect"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Recent calls (owners)
// ---------------------------------------------------------------------------

function CallLog({ ws }: { ws: number }) {
  const [open, setOpen] = useState(false);
  const calls = useMcpCalls(ws, open);
  return (
    <>
      <h2 className="ph2">
        <button className="lnk" aria-expanded={open} onClick={() => setOpen(!open)}>Recent calls</button>
      </h2>
      {open && calls.isLoading && <div className="sk" style={{ height: 64 }} />}
      {open && calls.isError && <div className="notice err">The call log could not be loaded.</div>}
      {open && calls.isSuccess && (calls.data.length === 0 ? (
        <div className="empty">No calls yet.</div>
      ) : (
        <div className="tscroll">
          <table className="calls">
            <thead><tr><th>When</th><th>Tool</th><th>Result</th><th>Why it asked</th><th>Time</th></tr></thead>
            <tbody>{calls.data.map((c: McpCall) => (
              <tr key={c.id}>
                <td>{c.created_at ? when(c.created_at) : ""}</td>
                <td className="mono">{c.server}__{c.tool}</td>
                <td className={c.status === "failed" || c.status === "blocked" ? "err-text" : ""} title={c.error ?? undefined}>
                  {STATUS_TEXT[c.status] ?? c.status}
                </td>
                <td>{c.ask_reason ? REASON_TEXT[c.ask_reason] ?? c.ask_reason : ""}</td>
                <td>{c.ms != null ? `${c.ms} ms` : ""}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      ))}
    </>
  );
}
