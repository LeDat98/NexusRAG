/** v2 pages: Home, New chat / Chat and Documents (Settings: Settings.tsx). */
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, CheckCircle2, ChevronDown, FileText, Loader2, MessageSquare, MoreHorizontal,
  Pencil, Search, Sparkles, Table2, Upload,
} from "lucide-react";
import { toast } from "sonner";
import { useAuthStore } from "@/stores/authStore";
import { BudgetBanner, useBudgetBanner } from "./Budget";
import { ContextMeterButton } from "./ContextMeter";
import { useUi } from "./prefs";
import { latestContext } from "./context";
import { Answer } from "./Answer";
import { UserText } from "./UserText";
import { plainText } from "./markdown";
import { ACCEPT, Composer, currentMode } from "./Composer";
import { ModelPicker, useModelChoice, usePicks } from "./ModelPicker";
import { useThread } from "./ctx";
import {
  useChats, useDocuments, useFollowups, useHistory, usePromptLibrary, useRenameChat, useRenameDocument, useStarters, useUpload,
  useWorkspaceList, type V2DocumentInfo,
} from "./data";
import { StatusCell } from "./Pane";
import { Followups, SkillOffer, Starters } from "./Suggest";
import { LibraryStrip, SaveToggle } from "./Prompts";
import { draftFromChat } from "./Skills";
import { completionList } from "./library";
import { followRun, newKey, sendTurn, stopTurn, useStream } from "./stream";
import { Ic, MenuButton, PromptDialog, when } from "./ui";
import type { Mode, V2Message } from "./types";

const HINT_KEY = "nexusrag_v2_opens";
/** H7: the hint shows until the user has opened a source three times. */
export function countOpen() {
  try {
    localStorage.setItem(HINT_KEY, String(Number(localStorage.getItem(HINT_KEY) || 0) + 1));
  } catch {
    /* storage unavailable */
  }
}
const hintSeen = () => Number(localStorage.getItem(HINT_KEY) || 0) >= 3;

function greeting(): string {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

function fileIcon(d: V2DocumentInfo) {
  return ["csv", "xlsx", "xls", "tsv"].includes(d.file_type.toLowerCase()) ? Table2 : FileText;
}

// ---------------------------------------------------------------------------
// Home
// ---------------------------------------------------------------------------
function RecentChats({ ws, name }: { ws: number; name: string }) {
  const chats = useChats(ws);
  return (
    <>
      {(chats.data ?? []).slice(0, 3).map((c) => (
        <Link key={c.id} className="lrow" to={`/w/${ws}/c/${c.id}`}>
          <Ic icon={MessageSquare} className="t2" />
          <span style={{ flex: 1, minWidth: 0 }}>
            <span className="tt" style={{ display: "block", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{c.title}</span>
            <span className="cap">Chat · {name}</span>
          </span>
          <span className="cap">{when(c.updated_at)}</span>
        </Link>
      ))}
    </>
  );
}

export function HomePage() {
  const user = useAuthStore((s) => s.user);
  const wsList = useWorkspaceList();
  const first = (user?.name || "").split(/\s+/)[0];
  const list = wsList.data ?? [];
  return (
    <main className="main">
      <div className="scroll">
        <div className="col" style={{ maxWidth: 880, padding: "64px 24px" }}>
          <h1 style={{ fontSize: 32, lineHeight: "40px", fontWeight: 600 }}>{greeting()}{first ? `, ${first}` : ""}</h1>
          <p className="t2" style={{ fontSize: 16, lineHeight: "26px", margin: "4px 0 32px" }}>Pick up where you left off, or start a new question.</p>
          {list.length > 0 && (
            <>
              <h2 style={{ fontSize: 16, fontWeight: 600, marginBottom: 8 }}>Continue</h2>
              <div className="card" style={{ marginBottom: 32 }}>
                {list.slice(0, 3).map((w) => <RecentChats key={w.id} ws={w.id} name={w.name} />)}
              </div>
            </>
          )}
          <div className="row" style={{ marginBottom: 8 }}>
            <h2 style={{ fontSize: 16, fontWeight: 600 }}>Workspaces</h2>
          </div>
          {wsList.isLoading && <div className="sk" style={{ height: 96 }} />}
          {!wsList.isLoading && list.length === 0 && (
            <div className="card empty">No workspaces yet. Create one from the sidebar to add documents.</div>
          )}
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}>
            {list.map((w) => (
              <Link key={w.id} className="card" to={`/w/${w.id}`} style={{ padding: 16, textAlign: "left" }}>
                <div style={{ fontWeight: 600, fontSize: 14 }}>{w.name}</div>
                <div className="sm t2" style={{ margin: "4px 0 16px" }}>{w.description || (w.document_count ? "" : "No documents yet")}</div>
                <div className="row">
                  {w.document_count > 0 ? (
                    <>
                      <span className="badge"><Ic icon={FileText} />{w.indexed_count} ready</span>
                      {w.document_count > w.indexed_count && (
                        <span className="badge warn"><Ic icon={Loader2} />{w.document_count - w.indexed_count} not ready</span>
                      )}
                    </>
                  ) : (
                    <span className="badge"><Ic icon={Upload} />Add documents</span>
                  )}
                </div>
              </Link>
            ))}
          </div>
        </div>
      </div>
    </main>
  );
}

// ---------------------------------------------------------------------------
// Chat (new and existing)
// ---------------------------------------------------------------------------
function Header({ title, ws, chatId }: { title?: string; ws: number; chatId: number | null }) {
  const rename = useRenameChat(ws);
  const nav = useNavigate();
  const [dlg, setDlg] = useState(false);
  return (
    <header className="mh">
      {title && chatId && (
        <MenuButton className="title" label="Chat options" width={260} items={[
          { label: "Rename", icon: Pencil, onSelect: () => setDlg(true) },
          { label: "Make a skill from this chat", icon: Sparkles, desc: "The way you asked for answers here, for next time",
            onSelect: () => draftFromChat(ws, chatId, nav) },
        ]}>
          <span>{title}</span>
          <Ic icon={ChevronDown} className="t3" />
        </MenuButton>
      )}
      <span className="grow" />
      {dlg && chatId && (
        <PromptDialog
          title="Rename chat"
          label="Name"
          initial={title}
          action="Rename"
          onClose={() => setDlg(false)}
          onSubmit={(t) => rename.mutateAsync({ id: chatId, title: t })}
        />
      )}
    </header>
  );
}

function EmptyWorkspace({ ws }: { ws: number }) {
  const upload = useUpload(ws);
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const add = (files: File[]) => {
    if (!files.length) return;
    const t = toast.loading(`Uploading ${files.length} file${files.length === 1 ? "" : "s"}…`);
    upload.mutate(files, {
      onSuccess: () => toast.success("Added. Answers use it once it is Ready.", { id: t }),
      onError: (e) => toast.error((e as Error).message || "Upload failed", { id: t }),
    });
  };
  return (
    <div
      className="drop"
      style={over ? { borderColor: "var(--accent)", background: "var(--accent-subtle)" } : undefined}
      onDragOver={(e) => (e.preventDefault(), setOver(true))}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        add(Array.from(e.dataTransfer.files));
      }}
    >
      <Ic icon={Upload} big className="t2" />
      <div style={{ fontSize: 16, fontWeight: 500, margin: "12px 0 4px" }}>Drop files here</div>
      <div className="sm t2" style={{ marginBottom: 16 }}>PDF, Word, Excel, CSV, email, web pages, audio and video</div>
      <button className="btn sec" onClick={() => input.current?.click()} disabled={upload.isPending}>
        <Ic icon={Upload} />Upload documents
      </button>
      <input ref={input} type="file" multiple hidden accept={ACCEPT} onChange={(e) => (add(Array.from(e.target.files ?? [])), (e.target.value = ""))} />
    </div>
  );
}

export function ChatPage({ ws, chatId }: { ws: number; chatId: number | null }) {
  const nav = useNavigate();
  const qc = useQueryClient();
  const hist = useHistory(ws, chatId);
  const docs = useDocuments(ws);
  const wsList = useWorkspaceList();
  const liveKey = chatId ? String(chatId) : newKey(ws);
  const live = useStream((s) => s.live[liveKey]);
  const elapsed = useStream((s) => s.elapsed);
  const setThread = useThread((s) => s.set);
  const scroller = useRef<HTMLDivElement>(null);
  const [showHint] = useState(() => !hintSeen());

  const messages: V2Message[] = useMemo(() => {
    let persisted = (chatId ? hist.data?.messages : []) ?? [];
    persisted = persisted.map((m) => (elapsed[m.key] ? { ...m, elapsedMs: elapsed[m.key] } : m));
    if (!live) return persisted;
    if (persisted.some((m) => m.key === live.answer.key)) return persisted; // saved copy is back
    const last = persisted[persisted.length - 1];
    if (last?.role === "user" && last.content === live.user.content) persisted = persisted.slice(0, -1);
    return [...persisted, live.user, live.answer];
  }, [chatId, hist.data, live, elapsed]);

  useEffect(() => setThread({ messages }), [messages, setThread]);

  // A research run of this chat still going (started on a page that went
  // away, or running in the background): follow it here (08 §13 C3).
  const histReady = !!hist.data;
  const checked = useRef<number | null>(null);
  useEffect(() => {
    if (!chatId || !histReady || checked.current === chatId) return;
    checked.current = chatId;
    void followRun(ws, chatId, qc);
  }, [chatId, histReady, ws, qc]);

  // follow the answer while it streams, unless the user scrolled up
  const pinned = useRef(true);
  useEffect(() => {
    const el = scroller.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [messages]);
  useEffect(() => {
    pinned.current = true;
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [chatId]);

  const running = !!live?.answer.streaming;
  const ready = (docs.data ?? []).filter((d) => d.status === "indexed");
  const notReady = (docs.data ?? []).filter((d) => d.status !== "indexed");
  const wsName = wsList.data?.find((w) => w.id === ws)?.name ?? "this workspace";
  const noDocs = docs.isSuccess && (docs.data ?? []).length === 0;

  const model = useModelChoice(ws, chatId, hist.data?.chat);
  const send = (text: string, mode: Mode) => {
    pinned.current = true;
    sendTurn({
      ws,
      chatId,
      message: text,
      mode,
      choice: model.picked,
      history: messages.filter((m) => !m.error).map((m) => ({ role: m.role, content: m.content })),
      qc,
      onChat: (c) => {
        if (chatId) return;
        usePicks.getState().move(newKey(ws), String(c.id));
        nav(`/w/${ws}/c/${c.id}`, { replace: true });
      },
    });
  };
  const retry = (i: number) => {
    const q = [...messages.slice(0, i)].reverse().find((m) => m.role === "user");
    if (q) send(q.content, currentMode());
  };

  // Suggested questions (08 §F1): starters on a new chat, follow-ups for the latest answer
  const last = messages[messages.length - 1];
  const latest = last?.role === "assistant" ? last : undefined;
  const showFollowups = useUi("followups");
  const tabComplete = useUi("tab_complete");
  const skillOffers = useUi("skill_offers");
  const followups = useFollowups(ws, showFollowups ? latest : undefined);
  const isNew = !chatId && !live;
  const docsVersion = ready.map((d) => `${d.id}:${d.updated_at}`).join(",");
  const starters = useStarters(ws, showFollowups && isNew && ready.length > 0, docsVersion);
  const library = usePromptLibrary(ws, !noDocs);
  const completions = useMemo(
    () =>
      running || !tabComplete
        ? []
        : completionList(((isNew ? starters.data : followups.data) ?? []).map((s) => s.text), library.data),
    [isNew, starters.data, followups.data, running, library.data, tabComplete],
  );

  const [banner, dismissBanner] = useBudgetBanner(ws);
  const paused = !!banner?.blocked;
  const composer = (big: boolean) => (
    <Composer
      ws={ws}
      big={big}
      autoFocus
      placeholder={
        noDocs ? "Add a document to ask questions" : paused ? "Monthly budget used up" : big ? "Ask about your documents…" : "Ask a follow-up…"
      }
      running={running}
      disabled={noDocs || paused}
      onSend={send}
      onStop={() => stopTurn(liveKey)}
      completions={completions}
      picker={(mode) => (
        <ModelPicker options={model.options} current={model.current} mode={mode} onChange={model.set} up={!big} />
      )}
      meter={big ? undefined : <ContextMeterButton ctx={latestContext(messages)} />}
      hint={
        !big && showHint && messages.some((m) => m.provenance?.traces.length) ? (
          <>
            Numbers with a <span className="tn" style={{ background: "none" }}>dotted underline</span> link to their source. Hover to check, click to open.
          </>
        ) : undefined
      }
    />
  );

  if (!chatId && !live) {
    return (
      <main className="main">
        <Header ws={ws} chatId={null} />
        <div className="scroll">
          <div className="col" style={{ padding: "96px 24px 0" }}>
            {noDocs ? (
              <>
                <h1 style={{ fontSize: 32, lineHeight: "40px", fontWeight: 600, textAlign: "center" }}>Add documents to start</h1>
                <p className="t2" style={{ fontSize: 16, lineHeight: "26px", textAlign: "center", margin: "8px 0 32px" }}>
                  Answers in this workspace come only from documents you add here.
                </p>
                <EmptyWorkspace ws={ws} />
              </>
            ) : (
              <>
                <h1 style={{ fontSize: 32, lineHeight: "40px", fontWeight: 600, textAlign: "center" }}>What do you want to know?</h1>
                <p className="t2" style={{ fontSize: 16, lineHeight: "26px", textAlign: "center", margin: "8px 0 0" }}>
                  Answers come from the {ready.length} ready document{ready.length === 1 ? "" : "s"} in{" "}
                  <b style={{ fontWeight: 500, color: "var(--text-1)" }}>{wsName}</b>, with sources you can check.
                </p>
              </>
            )}
          </div>
          {!noDocs && (
            <div className="col" style={{ padding: "32px 24px 0" }}>
              <BudgetBanner banner={banner} onDismiss={dismissBanner} />
              {composer(true)}
              <div className="row sm t2" style={{ marginTop: 12, gap: 16, flexWrap: "wrap" }}>
                {ready.slice(0, 4).map((d) => (
                  <span key={d.id} className="row" style={{ gap: 4 }}><Ic icon={CheckCircle2} className="t3" />{d.display_name}</span>
                ))}
                {ready.length > 4 && <span className="t3">+{ready.length - 4} more</span>}
                {notReady.length > 0 && (
                  <Link className="row" style={{ gap: 4, color: "var(--warning)", minHeight: 24 }} to={`/w/${ws}/documents`}>
                    <Ic icon={AlertTriangle} />
                    {notReady.length} not ready
                  </Link>
                )}
              </div>
              <Starters ws={ws} enabled={showFollowups && ready.length > 0} docsVersion={docsVersion} onPick={(t) => send(t, currentMode())} />
              <LibraryStrip ws={ws} onAsk={(t) => send(t, currentMode())} />
            </div>
          )}
        </div>
      </main>
    );
  }

  const title = hist.data?.chat?.title ?? (live ? plainText(live.user.content).slice(0, 60) : "");
  return (
    <main className="main">
      <Header ws={ws} chatId={chatId} title={title} />
      <div
        className="scroll"
        ref={scroller}
        onScroll={(e) => {
          const el = e.currentTarget;
          pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
      >
        <div className="thread">
          <div className="col">
            {hist.isLoading && chatId && !live && (
              <div>{[70, 90, 60].map((w, i) => <div key={i} className="sk" style={{ width: `${w}%` }} />)}</div>
            )}
            {hist.isError && <div className="notice err">This chat could not be loaded. It may have been deleted.</div>}
            {messages.map((m, i) =>
              m.role === "user" ? (
                <div key={m.key} className="mu">
                  {!m.error && m.content.trim() && <SaveToggle ws={ws} text={m.content} />}
                  <div className="bubble"><UserText text={m.content} /></div>
                </div>
              ) : (
                <Answer key={m.key} msg={m} onRetry={running ? undefined : () => retry(i)} />
              ),
            )}
            {latest && !latest.streaming && !latest.error && (
              <>
                {skillOffers && <SkillOffer ws={ws} msg={latest} disabled={running} />}
                {showFollowups && <Followups ws={ws} msg={latest} onPick={(t) => send(t, currentMode())} disabled={running} />}
              </>
            )}
          </div>
        </div>
      </div>
      <div className="cwrap">
        <BudgetBanner banner={banner} onDismiss={dismissBanner} />
        {composer(false)}
      </div>
    </main>
  );
}

// ---------------------------------------------------------------------------
// Documents
// ---------------------------------------------------------------------------
export function DocumentsPage({ ws, selected, onSelect }: { ws: number; selected: number | null; onSelect: (id: number) => void }) {
  const docs = useDocuments(ws);
  const upload = useUpload(ws);
  const rename = useRenameDocument(ws);
  const input = useRef<HTMLInputElement>(null);
  const [q, setQ] = useState("");
  const [renaming, setRenaming] = useState<V2DocumentInfo | null>(null);
  const all = docs.data ?? [];
  const list = all.filter((d) => `${d.display_name} ${d.original_filename}`.toLowerCase().includes(q.toLowerCase()));
  const attention = all.filter((d) => d.status === "failed").length;

  const add = (files: File[]) => {
    if (!files.length) return;
    const t = toast.loading(`Uploading ${files.length} file${files.length === 1 ? "" : "s"}…`);
    upload.mutate(files, {
      onSuccess: () => toast.success("Added. It is being read now.", { id: t }),
      onError: (e) => toast.error((e as Error).message || "Upload failed", { id: t }),
    });
  };

  return (
    <main className="main">
      <div className="scroll">
        <div className="page-col">
          <div className="row">
            <h1 className="ph1">Documents</h1>
            <span className="grow" />
            <button className="btn lg pri" onClick={() => input.current?.click()} disabled={upload.isPending}>
              <Ic icon={Upload} />Upload documents
            </button>
            <input ref={input} type="file" multiple hidden accept={ACCEPT} onChange={(e) => (add(Array.from(e.target.files ?? [])), (e.target.value = ""))} />
          </div>
          <p className="t2" style={{ marginTop: 4 }}>Answers in this workspace come only from documents marked Ready.</p>
          <div className="toolbar">
            <label className="search">
              <Ic icon={Search} />
              <input placeholder="Search documents" aria-label="Search documents" value={q} onChange={(e) => setQ(e.target.value)} />
            </label>
            <span className="grow" />
            <span className="cap">
              {all.length} document{all.length === 1 ? "" : "s"}
              {attention > 0 && ` · ${attention} need${attention === 1 ? "s" : ""} attention`}
            </span>
          </div>
          {docs.isLoading && <div className="sk" style={{ height: 120 }} />}
          {docs.isSuccess && all.length === 0 && <EmptyWorkspace ws={ws} />}
          {list.length > 0 && (
            <table className="dt">
              <thead>
                <tr><th>Name</th><th>Status</th><th>Size</th><th>Added</th><th style={{ width: 40 }} aria-label="Actions" /></tr>
              </thead>
              <tbody>
                {list.map((d) => (
                  <tr
                    key={d.id}
                    className={selected === d.id ? "on" : ""}
                    tabIndex={0}
                    onClick={() => onSelect(d.id)}
                    onKeyDown={(e) => e.key === "Enter" && onSelect(d.id)}
                  >
                    <td>
                      <div className="dname">
                        <span className="ic"><Ic icon={fileIcon(d)} /></span>
                        <span style={{ minWidth: 0 }}>
                          <span className="tt" style={{ display: "block" }}>{d.display_name}</span>
                          <span className="cap" style={{ display: "block", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: 360 }}>
                            {d.file_type.toUpperCase()} · {d.original_filename}
                          </span>
                        </span>
                      </div>
                    </td>
                    <td><StatusCell status={d.status} error={d.error_message} /></td>
                    <td className="num t2 nw">{d.page_count ? `${d.page_count} page${d.page_count === 1 ? "" : "s"}` : "—"}</td>
                    <td className="t2 nw">{when(d.created_at)}</td>
                    <td onClick={(e) => e.stopPropagation()}>
                      <MenuButton className="ib cp" label={`More for ${d.display_name}`} align="right" width={180}
                        items={[{ label: "Rename", icon: Pencil, onSelect: () => setRenaming(d) }]}>
                        <Ic icon={MoreHorizontal} />
                      </MenuButton>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {all.length > 0 && list.length === 0 && <div className="empty">No document matches “{q}”.</div>}
        </div>
      </div>
      {renaming && (
        <PromptDialog
          title="Rename document"
          label="Name"
          help="The name shown in answers and sources. The file itself is not changed; leave it empty to go back to the name from the file."
          initial={renaming.display_name}
          action="Rename"
          onClose={() => setRenaming(null)}
          onSubmit={(name) => rename.mutateAsync({ id: renaming.id, name }).catch((e) => toast.error((e as Error).message))}
        />
      )}
    </main>
  );
}

// ---------------------------------------------------------------------------
// Settings: hand-off to the classic screen for now (07_BUILD.md)
// ---------------------------------------------------------------------------
