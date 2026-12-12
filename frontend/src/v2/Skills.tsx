/**
 * Skills (08 §F3): instructions the assistant follows for a recurring kind of
 * request, in the open Agent Skills format (SKILL.md).
 *
 * The assistant loads a skill when a request matches its description, or when
 * the message starts with /name. Personal skills are the user's own, in every
 * workspace; workspace skills are shared with its members and written by its
 * editors and owners.
 *
 * Nothing is saved without the person reading it: imports and AI drafts open
 * in the editor, with the same checks the server applies on save.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { create } from "zustand";
import {
  AlertTriangle, Download, FileText, MoreHorizontal, Pencil, Plus, Send, Sparkles, Trash2, Upload, Users, User, X,
} from "lucide-react";
import { toast } from "sonner";
import { ApiError } from "@/lib/api";
import {
  type Skill, type SkillChecks, type SkillDraft, type SkillIssue, type SkillScope,
  checkSkill, draftSkill, exportSkill, importSkill, type DraftFrom,
  useCreateSkill, useDeleteSkill, useSkill, useSkills, useUpdateSkill,
} from "./data";
import { ConfirmDialog, Dialog, Ic, MenuButton, when } from "./ui";
import { useSubmitSkill } from "./catalog";

export const NAME_RE = /^[a-z0-9]+(-[a-z0-9]+)*$/;
const DESCRIPTION_MAX = 1024;
const BODY_SOFT_LINES = 500;

const times = (n: number) => (n === 1 ? "once" : n === 2 ? "twice" : `${n} times`);
const SOURCE: Record<string, string> = {
  manual: "", ai_chat: "Drafted from a chat", ai_brief: "Drafted by AI", import: "Imported", catalog: "From the catalog",
};

/** A draft handed to the editor from elsewhere (a chat's menu). */
interface DraftHandoff {
  draft: SkillDraft | null;
  checks: SkillChecks | null;
  put: (draft: SkillDraft, checks?: SkillChecks | null) => void;
  clear: () => void;
}

export const useSkillDraft = create<DraftHandoff>((set) => ({
  draft: null,
  checks: null,
  put: (draft, checks = null) => set({ draft, checks }),
  clear: () => set({ draft: null, checks: null }),
}));

/**
 * Ask the model for a skill drafted from a chat or a suggestion, then open it
 * in the editor. Nothing is saved until the person saves it there.
 */
export async function draftFrom(
  ws: number, from: DraftFrom, go: (path: string) => void,
): Promise<"opened" | "none" | "failed"> {
  const t = toast.loading("suggestion_id" in from ? "Writing the skill…" : "Writing a skill from this chat…");
  try {
    const r = await draftSkill(ws, from);
    if (!r.draft) {
      toast(r.reason || "There is no repeatable way of working in this chat.", { id: t });
      return "none";
    }
    toast.dismiss(t);
    useSkillDraft.getState().put(r.draft, { errors: r.errors, warnings: r.warnings });
    go(`/w/${ws}/skills?edit=new`);
    return "opened";
  } catch (e) {
    toast.error((e as Error).message || "Could not write a skill", { id: t });
    return "failed";
  }
}

export const draftFromChat = (ws: number, chatId: number, go: (path: string) => void) =>
  draftFrom(ws, { chat_id: chatId }, go);

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export function SkillsPage({ ws }: { ws: number }) {
  const [sp, setSp] = useSearchParams();
  const edit = sp.get("edit");
  const open = (v: string | null) => {
    const next = new URLSearchParams(sp);
    if (v) next.set("edit", v);
    else next.delete("edit");
    setSp(next);
  };
  if (edit)
    return <SkillEditor key={edit} ws={ws} id={edit === "new" ? null : Number(edit)} onDone={() => open(null)} />;
  return <SkillList ws={ws} onOpen={open} />;
}

function SkillList({ ws, onOpen }: { ws: number; onOpen: (v: string) => void }) {
  const list = useSkills(ws);
  const update = useUpdateSkill(ws);
  const del = useDeleteSkill(ws);
  const put = useSkillDraft((s) => s.put);
  const [deleting, setDeleting] = useState<Skill | null>(null);
  const [sending, setSending] = useState<Skill | null>(null);
  const [briefing, setBriefing] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  const skills = list.data?.skills ?? [];
  const personal = skills.filter((s) => s.scope === "personal");
  const shared = skills.filter((s) => s.scope === "workspace");
  const own = new Set(personal.filter((s) => s.enabled).map((s) => s.name));
  const fail = (e: unknown) => toast.error((e as Error).message || "Something went wrong");

  const onImport = async (f: File) => {
    const t = toast.loading(`Reading ${f.name}…`);
    try {
      const r = await importSkill(ws, f);
      toast.dismiss(t);
      put(r.draft, { errors: r.errors, warnings: r.warnings });
      onOpen("new");
    } catch (e) {
      toast.error((e as Error).message || "Could not read the file", { id: t });
    }
  };

  const row = (s: Skill) => (
    <li key={s.id} className={s.enabled ? "" : "off"}>
      <button className="pmain" onClick={() => onOpen(String(s.id))} title={s.can_edit ? "Edit" : "View"}>
        <span className="tt mono">/{s.name}</span>
        <span className="t2 clamp2">{s.description}</span>
        <span className="cap">
          {[
            s.enabled ? null : "Off",
            s.scope === "workspace" && s.enabled && own.has(s.name) ? `Your own /${s.name} is used instead` : null,
            s.use_count ? `Used ${times(s.use_count)}` : "Not used yet",
            s.last_used_at ? `last ${when(s.last_used_at)}` : null,
            SOURCE[s.source] || null,
            s.file_names.length ? `${s.file_names.length} file${s.file_names.length === 1 ? "" : "s"}` : null,
          ].filter(Boolean).join(" · ")}
        </span>
      </button>
      {s.can_edit && (
        <label className="switch" title={s.enabled ? "On: the assistant may use it" : "Off: the assistant ignores it"}>
          <input
            type="checkbox"
            role="switch"
            aria-label={`Use /${s.name}`}
            checked={s.enabled}
            onChange={(e) => update.mutate({ id: s.id, enabled: e.target.checked }, { onError: fail })}
          />
          <span aria-hidden />
        </label>
      )}
      <MenuButton className="ib" label={`More for ${s.name}`} align="right" width={180} items={[
        { label: s.can_edit ? "Edit" : "View", icon: Pencil, onSelect: () => onOpen(String(s.id)) },
        { label: "Export as .zip", icon: Download, onSelect: () => exportSkill(ws, s).catch(fail) },
        ...(s.can_edit && s.source !== "catalog"
          ? [{ label: "Send to the catalog", icon: Send, onSelect: () => setSending(s) }] : []),
        ...(s.can_edit ? [{ label: "Delete", icon: Trash2, onSelect: () => setDeleting(s) }] : []),
      ]}>
        <Ic icon={MoreHorizontal} />
      </MenuButton>
    </li>
  );

  return (
    <main className="main">
      <div className="scroll">
        <div className="page-col">
          <div className="row" style={{ gap: 8 }}>
            <h1 className="ph1">Skills</h1>
            <span className="grow" />
            <button className="btn sec" onClick={() => file.current?.click()}><Ic icon={Upload} />Import</button>
            <input ref={file} type="file" hidden accept=".md,.zip" aria-label="Import a skill"
              onChange={(e) => {
                const f = e.target.files?.[0];
                e.target.value = "";
                if (f) onImport(f);
              }} />
            <button className="btn sec" onClick={() => setBriefing(true)}><Ic icon={Sparkles} />Draft with AI</button>
            <button className="btn lg pri" onClick={() => onOpen("new")}><Ic icon={Plus} />New skill</button>
          </div>
          <p className="t2" style={{ marginTop: 4 }}>
            Instructions the assistant follows for a kind of request: the steps, the format, the checks. It uses a
            skill when your request matches its description, or when you start a message with <span className="mono">/name</span>.
            Skills change how it answers, never what it may read: answers still come from your documents, with sources.
          </p>

          {list.isLoading && <div className="sk" style={{ height: 96, marginTop: 24 }} />}
          {list.isError && <div className="notice err" style={{ marginTop: 24 }}>Skills could not be loaded.</div>}

          {list.isSuccess && (
            <>
              <h2 className="ph2"><Ic icon={User} className="t3" />Your skills</h2>
              <p className="cap" style={{ margin: "-4px 0 12px" }}>Only you can use them, in all your workspaces.</p>
              {personal.length === 0 ? (
                <div className="empty">
                  No skills yet. Write one, import a SKILL.md, or open a chat and choose
                  “Make a skill from this chat”.
                </div>
              ) : (
                <ul className="plist" aria-label="Your skills">{personal.map(row)}</ul>
              )}

              <h2 className="ph2"><Ic icon={Users} className="t3" />Workspace skills</h2>
              <p className="cap" style={{ margin: "-4px 0 12px" }}>
                Everyone in this workspace can use them.{" "}
                {list.data.can_share ? "Editors and owners can change them." : "Only editors and owners can add or change them."}
                {" "}Your own skill wins when the names are the same.
              </p>
              {shared.length === 0 ? (
                <div className="empty">No workspace skills.</div>
              ) : (
                <ul className="plist" aria-label="Workspace skills">{shared.map(row)}</ul>
              )}
            </>
          )}
        </div>
      </div>
      {deleting && (
        <ConfirmDialog
          title="Delete skill?"
          body={<>/{deleting.name} will be deleted{deleting.scope === "workspace" ? " for everyone in this workspace" : ""}.
            Export it first to keep a copy.</>}
          action="Delete"
          onClose={() => setDeleting(null)}
          onConfirm={() => del.mutate(deleting.id, { onSuccess: () => toast("Skill deleted"), onError: fail })}
        />
      )}
      {sending && <SendDialog ws={ws} skill={sending} onClose={() => setSending(null)} />}
      {briefing && <BriefDialog ws={ws} onClose={() => setBriefing(false)} onDraft={(d, c) => (put(d, c), onOpen("new"))} />}
    </main>
  );
}

/** Send a skill for review; once an admin publishes it, every workspace can install it. */
export function SendDialog({ ws, skill, onClose }: { ws: number; skill: Skill; onClose: () => void }) {
  const submit = useSubmitSkill(ws);
  const [note, setNote] = useState("");
  const send = () =>
    submit.mutate({ skill: skill.id, note: note.trim() }, {
      onSuccess: (v) => {
        toast.success(`/${skill.name} v${v.number} sent for review`);
        onClose();
      },
      onError: (e) => toast.error((e as Error).message || "Could not send the skill"),
    });
  return (
    <Dialog title={`Send /${skill.name} to the catalog`} onClose={onClose}>
      <p className="t2" style={{ marginBottom: 12 }}>
        An admin reviews it first. Once published, <strong>every workspace</strong> in your organization can see and
        install it, so leave out anything only this workspace should know. What is sent is the skill as it is now;
        later edits need a new submission.
      </p>
      <label className="flab" htmlFor="send-note">Note for the reviewer (optional)</label>
      <textarea id="send-note" className="input" style={{ maxWidth: "none" }} rows={3} maxLength={4000} value={note}
        placeholder="What it is for, who uses it" onChange={(e) => setNote(e.target.value)} />
      <div className="row" style={{ justifyContent: "flex-end", gap: 8, marginTop: 16 }}>
        <button className="btn ghost" onClick={onClose}>Cancel</button>
        <button className="btn pri" disabled={submit.isPending} onClick={send}><Ic icon={Send} />Send for review</button>
      </div>
    </Dialog>
  );
}

function BriefDialog({ ws, onClose, onDraft }: {
  ws: number; onClose: () => void; onDraft: (d: SkillDraft, c: SkillChecks) => void;
}) {
  const [brief, setBrief] = useState("");
  const [busy, setBusy] = useState(false);
  const [none, setNone] = useState<string | null>(null);
  const submit = async () => {
    if (!brief.trim() || busy) return;
    setBusy(true);
    setNone(null);
    try {
      const r = await draftSkill(ws, { brief: brief.trim() });
      if (!r.draft) setNone(r.reason || "The model found nothing to make a skill of. Say more about the task.");
      else {
        onDraft(r.draft, { errors: r.errors, warnings: r.warnings });
        onClose();
      }
    } catch (e) {
      toast.error((e as Error).message || "Could not write a draft");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog title="Draft a skill with AI" onClose={onClose}>
      <p className="t2" style={{ marginBottom: 16 }}>
        Say what the skill is for and how answers should look. You can edit the draft before saving it.
      </p>
      <label className="flab" htmlFor="sb-brief">What should it do?</label>
      <textarea id="sb-brief" className="input" style={{ maxWidth: "none" }} rows={5} maxLength={2000} value={brief}
        placeholder="e.g. Board briefs: compare this year with last year in a table, explain the biggest change, end with the decision needed"
        onChange={(e) => setBrief(e.target.value)}
        onKeyDown={(e) => (e.metaKey || e.ctrlKey) && e.key === "Enter" && submit()} />
      {none && <div className="notice" role="status" style={{ marginTop: 12 }}>{none}</div>}
      <div className="row" style={{ marginTop: 24 }}>
        <span className="grow" />
        <button className="btn ghost" onClick={onClose}>Cancel</button>
        <button className="btn pri" onClick={submit} disabled={!brief.trim() || busy}>
          {busy ? "Writing…" : "Write draft"}
        </button>
      </div>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Editor
// ---------------------------------------------------------------------------

/** Issues of one field ("files" also takes "files/<path>"). */
function issuesOf(checks: SkillChecks | null, field: string) {
  const match = (i: SkillIssue) => i.field === field || (field === "files" && i.field.startsWith("files"));
  return { errors: (checks?.errors ?? []).filter(match), warnings: (checks?.warnings ?? []).filter(match) };
}

function Issues({ checks, field, id }: { checks: SkillChecks | null; field: string; id?: string }) {
  const { errors, warnings } = issuesOf(checks, field);
  if (!errors.length && !warnings.length) return null;
  return (
    <ul className="issues" id={id}>
      {errors.map((i, k) => <li key={`e${k}`} className="err"><Ic icon={X} />{i.message}</li>)}
      {warnings.map((i, k) => <li key={`w${k}`} className="warn"><Ic icon={AlertTriangle} />{i.message}</li>)}
    </ul>
  );
}

const FIELDS = ["name", "description", "body", "files"];

function SkillEditor({ ws, id, onDone }: { ws: number; id: number | null; onDone: () => void }) {
  const existing = useSkill(ws, id);
  const list = useSkills(ws);
  const create = useCreateSkill(ws);
  const update = useUpdateSkill(ws);
  const handed = useMemo(() => {
    const s = useSkillDraft.getState();
    const out = { draft: s.draft, checks: s.checks };
    return out;
  }, []);
  useEffect(() => () => useSkillDraft.getState().clear(), []);

  const [name, setName] = useState(handed.draft?.name ?? "");
  const [description, setDescription] = useState(handed.draft?.description ?? "");
  const [body, setBody] = useState(handed.draft?.body ?? "");
  const [files, setFiles] = useState<Record<string, string>>(handed.draft?.files ?? {});
  const [scope, setScope] = useState<SkillScope>("personal");
  const [checks, setChecks] = useState<SkillChecks | null>(handed.checks);
  const [busy, setBusy] = useState(false);
  const loaded = useRef(false);
  const source = handed.draft?.source ?? "manual";

  // an existing skill: fill the form once
  useEffect(() => {
    const s = existing.data;
    if (!s || loaded.current) return;
    loaded.current = true;
    setName(s.name);
    setDescription(s.description);
    setBody(s.body);
    setFiles(s.files ?? {});
    setScope(s.scope);
  }, [existing.data]);

  const readOnly = !!existing.data && !existing.data.can_edit;
  const canShare = !!list.data?.can_share;

  // the server's checks, as the person types
  const seq = useRef(0);
  useEffect(() => {
    if (readOnly || (id && !loaded.current)) return;
    if (!name && !description && !body) return;
    const n = ++seq.current;
    const t = setTimeout(() => {
      checkSkill(ws, { name, description, body, files })
        .then((r) => n === seq.current && setChecks(r))
        .catch(() => undefined);
    }, 400);
    return () => clearTimeout(t);
  }, [ws, id, name, description, body, files, readOnly, existing.data]);

  const errors = checks?.errors ?? [];
  const lines = body ? body.split("\n").length : 0;
  const other = errors.filter((i) => !FIELDS.some((f) => i.field === f || i.field.startsWith("files")));

  const save = async () => {
    if (busy || readOnly) return;
    setBusy(true);
    try {
      const out = id
        ? await update.mutateAsync({ id, name, description, body, files })
        : await create.mutateAsync({
            name, description, body, files, scope, source,
            license: handed.draft?.license ?? null,
            compatibility: handed.draft?.compatibility ?? null,
            metadata: handed.draft?.metadata ?? null,
          });
      toast.success(id ? "Skill saved" : `/${out.name} is ready. Start a message with /${out.name} to use it.`);
      onDone();
    } catch (e) {
      if (e instanceof ApiError && e.status === 422 && e.data && typeof e.data === "object" && "errors" in e.data)
        setChecks(e.data as SkillChecks);
      toast.error((e as Error).message || "Could not save the skill");
    } finally {
      setBusy(false);
    }
  };

  if (id && existing.isLoading) return <main className="main"><div className="page-col"><div className="sk" style={{ height: 240 }} /></div></main>;
  if (id && existing.isError) return (
    <main className="main"><div className="page-col"><div className="notice err">This skill could not be loaded. It may have been deleted.</div>
      <button className="btn ghost" style={{ marginTop: 16 }} onClick={onDone}>Back to skills</button></div></main>
  );

  const heading = readOnly ? `/${name}` : id ? "Edit skill" : "New skill";
  return (
    <main className="main">
      <div className="scroll">
        <div className="page-col skilled">
          <div className="row">
            <h1 className="ph1">{heading}</h1>
            <span className="grow" />
            <button className="btn ghost" onClick={onDone}>{readOnly ? "Back" : "Cancel"}</button>
            {!readOnly && (
              <button className="btn pri" onClick={save} disabled={busy || errors.length > 0 || !name || !description || !body}>
                {busy ? "Saving…" : "Save"}
              </button>
            )}
          </div>
          {source !== "manual" && !id && (
            <div className="notice" role="note" style={{ marginTop: 16 }}>
              <strong>{source === "import" ? "Imported: read it before you save." : "Written by AI: read it before you save."}</strong>{" "}
              A skill changes how the assistant answers for everyone who uses it. Check that the steps are the ones you want.
            </div>
          )}
          {readOnly && (
            <div className="notice" role="note" style={{ marginTop: 16 }}>
              Only editors and owners can change workspace skills. You can use it, or export it and import a copy of your own.
            </div>
          )}

          <label className="flab" htmlFor="sk-name" style={{ marginTop: 24 }}>Name</label>
          <div className="row" style={{ gap: 4 }}>
            <span className="t3 mono">/</span>
            <input id="sk-name" className="input mono" style={{ maxWidth: 420 }} maxLength={64} value={name} disabled={readOnly}
              placeholder="board-brief" aria-describedby="sk-name-h"
              onChange={(e) => setName(e.target.value)}
              onBlur={() => setName((v) => v.trim())} />
          </div>
          <p className="cap" id="sk-name-h">Lowercase letters, digits and hyphens. People type it after / to choose the skill.</p>
          <Issues checks={checks} field="name" />

          <label className="flab" htmlFor="sk-desc" style={{ marginTop: 20 }}>Description</label>
          <textarea id="sk-desc" className="input" style={{ maxWidth: "none" }} rows={3} maxLength={DESCRIPTION_MAX}
            value={description} disabled={readOnly}
            placeholder="Writes a one-page board brief comparing two years. Use when someone asks for a board brief or a year-on-year summary."
            onChange={(e) => setDescription(e.target.value)} />
          <p className="cap">
            What it does and when to use it. The assistant reads only this to decide. {description.length}/{DESCRIPTION_MAX}
          </p>
          <Issues checks={checks} field="description" />

          <label className="flab" htmlFor="sk-body" style={{ marginTop: 20 }}>Instructions</label>
          <textarea id="sk-body" className="input mono" style={{ maxWidth: "none" }} rows={16} value={body} disabled={readOnly}
            placeholder={"1. Search the annual reports for both years.\n2. Answer with a table: Metric | Last year | This year | Change.\n3. Compute every change with calculate.\n4. End with a line that starts with 'Decision needed:'."}
            onChange={(e) => setBody(e.target.value)} />
          <p className="cap">
            Markdown. Loaded when the skill is used. {lines} line{lines === 1 ? "" : "s"}
            {lines > BODY_SOFT_LINES ? " (long instructions cost time on every use)" : ""}
          </p>
          <Issues checks={checks} field="body" />

          {Object.keys(files).length > 0 && (
            <>
              <div className="flab" style={{ marginTop: 20 }}>Files</div>
              <p className="cap" style={{ marginBottom: 8 }}>The assistant reads a file only when the instructions point to it.</p>
              <ul className="plist" aria-label="Files of this skill">
                {Object.entries(files).sort().map(([path, content]) => (
                  <li key={path}>
                    <span className="pmain" style={{ cursor: "default" }}>
                      <span className="row mono" style={{ gap: 6 }}><Ic icon={FileText} className="t3" />{path}</span>
                      <span className="cap">{content.length.toLocaleString()} characters</span>
                    </span>
                    {!readOnly && (
                      <button className="ib" aria-label={`Remove ${path}`} title="Remove"
                        onClick={() => setFiles(({ [path]: _, ...rest }) => rest)}>
                        <Ic icon={X} />
                      </button>
                    )}
                  </li>
                ))}
              </ul>
              <Issues checks={checks} field="files" />
            </>
          )}

          {!id && (
            <fieldset className="scope" style={{ marginTop: 20 }}>
              <legend className="flab">Who can use it</legend>
              <label className="row" style={{ gap: 8 }}>
                <input type="radio" name="scope" checked={scope === "personal"} onChange={() => setScope("personal")} />
                Only me, in all my workspaces
              </label>
              <label className="row" style={{ gap: 8 }} title={canShare ? undefined : "Only editors and owners can share skills"}>
                <input type="radio" name="scope" checked={scope === "workspace"} disabled={!canShare}
                  onChange={() => setScope("workspace")} />
                Everyone in this workspace{!canShare && <span className="t3"> (editors and owners)</span>}
              </label>
            </fieldset>
          )}
          {id && existing.data && (
            <p className="cap" style={{ marginTop: 20 }}>
              {existing.data.scope === "workspace" ? "Shared with everyone in this workspace." : "Only you can use it, in all your workspaces."}
              {existing.data.use_count ? ` Used ${times(existing.data.use_count)}.` : ""}
            </p>
          )}
          {other.length > 0 && (
            <ul className="issues">
              {other.map((i, k) => <li key={k} className="err"><Ic icon={X} />{i.field}: {i.message}</li>)}
            </ul>
          )}
          {!readOnly && (
            <p className="cap" style={{ marginTop: 24 }}>
              After saving, try it: start a message with <span className="mono">/{/^[a-z0-9]+(-[a-z0-9]+)*$/.test(name) ? name : "name"}</span>, or ask a
              question that matches the description.
            </p>
          )}
        </div>
      </div>
    </main>
  );
}
