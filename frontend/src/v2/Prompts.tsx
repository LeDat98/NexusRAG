/**
 * Prompt library (08 §F2): prompts the user saved, and the questions they ask
 * most often in this workspace (grouped by meaning on the server). Private to
 * the user.
 *
 * Picking a saved prompt puts it in the composer to edit or send; a frequent
 * question is a complete question, so on a new chat it is asked at once (as
 * a starter is). On the library page both open a new chat with the text in
 * the composer.
 */
import { plainText } from "./markdown";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Bookmark, BookmarkCheck, MoreHorizontal, Pencil, Plus, Repeat, Search, Trash2, X } from "lucide-react";
import { toast } from "sonner";
import {
  type FrequentQuestion, type SavedPrompt,
  useDeletePrompt, useEditPrompt, useForgetFrequent, useMarkPromptUsed, usePromptLibrary, useSavePrompt,
} from "./data";
import { normKey, useDraft } from "./library";
import { ConfirmDialog, Dialog, Ic, MenuButton, when } from "./ui";

const times = (n: number) => (n === 1 ? "once" : n === 2 ? "twice" : `${n} times`);

function useSavedLookup(ws: number) {
  const lib = usePromptLibrary(ws);
  return useMemo(() => {
    const m = new Map<string, SavedPrompt>();
    for (const p of lib.data?.saved ?? []) m.set(normKey(p.text), p);
    return m;
  }, [lib.data]);
}

/** Bookmark on a question the user asked: save it, or remove it again. */
export function SaveToggle({ ws, text }: { ws: number; text: string }) {
  const saved = useSavedLookup(ws).get(normKey(text));
  const save = useSavePrompt(ws);
  const del = useDeletePrompt(ws);
  const nav = useNavigate();
  const busy = save.isPending || del.isPending;
  const click = () => {
    if (busy) return;
    if (saved) {
      del.mutate(saved.id, {
        onSuccess: () => toast("Removed from your prompts"),
        onError: (e) => toast.error((e as Error).message || "Could not remove the prompt"),
      });
    } else {
      save.mutate({ text }, {
        onSuccess: () => toast.success("Saved to your prompts", {
          action: { label: "Open", onClick: () => nav(`/w/${ws}/prompts`) },
        }),
        onError: (e) => toast.error((e as Error).message || "Could not save the prompt"),
      });
    }
  };
  return (
    <button
      className={`ib savep ${saved ? "on" : ""}`}
      onClick={click}
      disabled={busy}
      aria-pressed={!!saved}
      aria-label={saved ? "Remove from saved prompts" : "Save as a prompt"}
      title={saved ? "Saved. Click to remove from your prompts" : "Save as a prompt"}
    >
      <Ic icon={saved ? BookmarkCheck : Bookmark} />
    </button>
  );
}

function lastAsked(iso: string) {
  const w = when(iso);
  return w === "Yesterday" ? "yesterday" : w;
}

/** Under the starters of a new chat: what the user asks most, and their saved prompts. */
export function LibraryStrip({ ws, onAsk }: { ws: number; onAsk: (text: string) => void }) {
  const lib = usePromptLibrary(ws);
  const used = useMarkPromptUsed(ws);
  const put = useDraft((s) => s.put);
  const nav = useNavigate();
  const frequent = (lib.data?.frequent ?? []).slice(0, 3);
  const saved = (lib.data?.saved ?? []).slice(0, 3);
  if (!frequent.length && !saved.length) return null;
  return (
    <div className={frequent.length && saved.length ? "lib two" : "lib"}>
      {frequent.length > 0 && (
        <div className="sugg" role="group" aria-label="Questions you ask often">
          <div className="cap" style={{ marginBottom: -4 }}>You often ask</div>
          {frequent.map((f) => (
            <button key={f.id} onClick={() => onAsk(f.text)} title={`Asked ${times(f.count)}`}>
              <Ic icon={Repeat} className="t3" />
              <span className="grow sq clamp2">{plainText(f.text)}</span>
              <span className="cap sgsrc">{f.count}×</span>
            </button>
          ))}
        </div>
      )}
      {saved.length > 0 && (
        <div className="sugg" role="group" aria-label="Your saved prompts">
          <div className="cap" style={{ marginBottom: -4 }}>Your saved prompts</div>
          {saved.map((p) => (
            <button key={p.id} onClick={() => (put(p.text), used.mutate(p.id))} title="Put in the message box">
              <Ic icon={Bookmark} className="t3" />
              <span className="grow sq clamp2">{p.title || plainText(p.text)}</span>
              {p.all_workspaces && <span className="cap sgsrc">All workspaces</span>}
            </button>
          ))}
        </div>
      )}
      <button className="btn ghost cp libmore" onClick={() => nav(`/w/${ws}/prompts`)}>All prompts</button>
    </div>
  );
}

/** New or edited prompt: text, optional title, scope. */
function PromptEditor({
  initial, onClose, onSubmit, heading,
}: {
  initial?: Partial<SavedPrompt>;
  heading: string;
  onClose: () => void;
  onSubmit: (p: { text: string; title: string | null; all_workspaces: boolean }) => Promise<unknown>;
}) {
  const [text, setText] = useState(initial?.text ?? "");
  const [title, setTitle] = useState(initial?.title ?? "");
  const [all, setAll] = useState(initial?.all_workspaces ?? false);
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    try {
      await onSubmit({ text: text.trim(), title: title.trim() || null, all_workspaces: all });
      onClose();
    } catch (e) {
      toast.error((e as Error).message || "Could not save the prompt");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog title={heading} onClose={onClose}>
      <label className="flab" htmlFor="pe-text">Prompt</label>
      <textarea
        id="pe-text"
        className="input"
        style={{ maxWidth: "none" }}
        rows={5}
        maxLength={4000}
        value={text}
        placeholder="e.g. Summarize the main risks and cite each source"
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => (e.metaKey || e.ctrlKey) && e.key === "Enter" && submit()}
      />
      <label className="flab" htmlFor="pe-title" style={{ marginTop: 16 }}>Name <span className="t3">(optional)</span></label>
      <input id="pe-title" className="input" style={{ maxWidth: "none" }} maxLength={120} value={title}
        placeholder="Shown instead of the prompt in lists" onChange={(e) => setTitle(e.target.value)} />
      <label className="row" style={{ gap: 8, marginTop: 16 }}>
        <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />
        Offer it in all my workspaces
      </label>
      <div className="row" style={{ marginTop: 24 }}>
        <span className="grow" />
        <button className="btn ghost" onClick={onClose}>Cancel</button>
        <button className="btn pri" onClick={submit} disabled={!text.trim() || busy}>Save</button>
      </div>
    </Dialog>
  );
}

export function PromptsPage({ ws }: { ws: number }) {
  const lib = usePromptLibrary(ws);
  const save = useSavePrompt(ws);
  const edit = useEditPrompt(ws);
  const del = useDeletePrompt(ws);
  const used = useMarkPromptUsed(ws);
  const forget = useForgetFrequent(ws);
  const put = useDraft((s) => s.put);
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<SavedPrompt | "new" | null>(null);
  const [deleting, setDeleting] = useState<SavedPrompt | null>(null);

  const saved = lib.data?.saved ?? [];
  const frequent = lib.data?.frequent ?? [];
  const v = q.trim().toLowerCase();
  const shown = v ? saved.filter((p) => `${p.title ?? ""} ${p.text}`.toLowerCase().includes(v)) : saved;
  const useText = (text: string) => (put(text), nav(`/w/${ws}`));
  const fail = (e: unknown) => toast.error((e as Error).message || "Something went wrong");

  const forgetOne = (f: FrequentQuestion) =>
    forget.mutate(f.id, { onSuccess: () => toast("Removed from your frequent questions"), onError: fail });

  return (
    <main className="main">
      <div className="scroll">
        <div className="page-col">
          <div className="row">
            <h1 className="ph1">Prompts</h1>
            <span className="grow" />
            <button className="btn lg pri" onClick={() => setEditing("new")}><Ic icon={Plus} />New prompt</button>
          </div>
          <p className="t2" style={{ marginTop: 4 }}>
            Prompts you saved, and the questions you ask most in this workspace. Only you can see them.
          </p>

          <h2 className="ph2">Saved</h2>
          {saved.length > 4 && (
            <div className="toolbar" style={{ marginTop: 8 }}>
              <label className="search">
                <Ic icon={Search} />
                <input placeholder="Search prompts" aria-label="Search prompts" value={q} onChange={(e) => setQ(e.target.value)} />
              </label>
            </div>
          )}
          {lib.isLoading && <div className="sk" style={{ height: 96 }} />}
          {lib.isError && <div className="notice err">Your prompts could not be loaded.</div>}
          {lib.isSuccess && saved.length === 0 && (
            <div className="empty">
              No saved prompts yet. Save a question from a chat with <Ic icon={Bookmark} className="t3" />, or add one with New prompt.
            </div>
          )}
          {shown.length > 0 && (
            <ul className="plist" aria-label="Saved prompts">
              {shown.map((p) => (
                <li key={p.id}>
                  <button className="pmain" onClick={() => (used.mutate(p.id), useText(p.text))} title="Use in a new chat">
                    {p.title && <span className="tt">{p.title}</span>}
                    <span className={p.title ? "t2 clamp2" : "clamp2"}>{plainText(p.text)}</span>
                    <span className="cap">
                      {p.all_workspaces ? "All workspaces · " : ""}
                      {p.use_count ? `Used ${times(p.use_count)}` : "Not used yet"}
                    </span>
                  </button>
                  <MenuButton className="ib" label={`More for ${p.title || plainText(p.text)}`} align="right" width={180} items={[
                    { label: "Edit", icon: Pencil, onSelect: () => setEditing(p) },
                    { label: "Delete", icon: Trash2, onSelect: () => setDeleting(p) },
                  ]}>
                    <Ic icon={MoreHorizontal} />
                  </MenuButton>
                </li>
              ))}
            </ul>
          )}
          {saved.length > 0 && shown.length === 0 && <div className="empty">No prompt matches “{q}”.</div>}

          <h2 className="ph2">Asked most often</h2>
          <p className="cap" style={{ margin: "-4px 0 12px" }}>
            Your questions in this workspace, counted by meaning: different wordings of the same question count together.
          </p>
          {lib.isSuccess && frequent.length === 0 && (
            <div className="empty">Questions you ask at least twice show up here.</div>
          )}
          {frequent.length > 0 && (
            <ul className="plist" aria-label="Questions you ask most often">
              {frequent.map((f) => (
                <li key={f.id}>
                  <button className="pmain" onClick={() => useText(f.text)} title="Ask in a new chat">
                    <span className="clamp2">{plainText(f.text)}</span>
                    <span className="cap">
                      Asked {times(f.count)}
                      {f.variants > 1 ? ` in ${f.variants} wordings` : ""} · last asked {lastAsked(f.last_asked)}
                    </span>
                  </button>
                  {!f.saved && (
                    <button className="ib" aria-label={`Save “${plainText(f.text)}”`} title="Save as a prompt"
                      onClick={() => save.mutate({ text: f.text }, { onSuccess: () => toast.success("Saved to your prompts"), onError: fail })}>
                      <Ic icon={Bookmark} />
                    </button>
                  )}
                  <button className="ib" aria-label={`Remove “${plainText(f.text)}” from this list`} title="Remove from this list"
                    onClick={() => forgetOne(f)}>
                    <Ic icon={X} />
                  </button>
                </li>
              ))}
            </ul>
          )}
          {(lib.data?.pending ?? 0) > 0 && (
            <p className="cap" style={{ marginTop: 8 }}>
              {lib.data!.pending} recent question{lib.data!.pending === 1 ? " is" : "s are"} not counted yet; they are counted on the next visit.
            </p>
          )}
        </div>
      </div>
      {editing && (
        <PromptEditor
          heading={editing === "new" ? "New prompt" : "Edit prompt"}
          initial={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
          onSubmit={(p) => (editing === "new" ? save.mutateAsync(p) : edit.mutateAsync({ id: editing.id, ...p }))}
        />
      )}
      {deleting && (
        <ConfirmDialog
          title="Delete prompt?"
          body={<>“{deleting.title || plainText(deleting.text)}” will be removed from your prompts.</>}
          action="Delete"
          onClose={() => setDeleting(null)}
          onConfirm={() => del.mutate(deleting.id, { onError: fail })}
        />
      )}
    </main>
  );
}
