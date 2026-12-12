/**
 * Sidebar (02 §4): workspace switcher, New chat, Search, Documents, chats
 * grouped by last activity, Settings and the account menu. Collapses to a
 * 56px rail (user choice, or when the context pane needs the room).
 */
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import {
  Bookmark, ChevronDown, FileText, Folder, Home, LayoutGrid, Loader2, LogOut, MessageSquare, Moon, MoreHorizontal,
  PanelLeft, Pencil, Plug, Plus, Search, Settings, Shield, Sparkles, Store, Sun, Trash2,
} from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useAuthStore } from "@/stores/authStore";
import { useThemeStore } from "@/stores/useThemeStore";
import type { KnowledgeBase } from "@/types";
import { qk, useChats, useDeleteChat, useDocuments, useRenameChat, useWorkspaceList } from "./data";
import { useStream } from "./stream";
import { BellButton } from "./Bell";
import { switchUi } from "./flag";
import { ConfirmDialog, Ic, MenuButton, PromptDialog, groupOf, type MenuItem } from "./ui";
import type { Chat } from "./types";

const GROUPS = ["Today", "Yesterday", "Previous 7 days", "Previous 30 days", "Older"];

export function initials(name: string): string {
  const p = name.trim().split(/\s+/).filter(Boolean);
  return ((p[0]?.[0] ?? "") + (p.length > 1 ? p[p.length - 1][0] : p[0]?.[1] ?? "")).toUpperCase() || "N";
}

function useAccountItems(): (MenuItem | "sep")[] {
  const { theme, setTheme } = useThemeStore();
  const { user, config, clear } = useAuthStore();
  const nav = useNavigate();
  const items: (MenuItem | "sep")[] = [
    { label: theme === "dark" ? "Light theme" : "Dark theme", icon: theme === "dark" ? Sun : Moon, onSelect: () => setTheme(theme === "dark" ? "light" : "dark") },
    { label: "Switch to classic UI", icon: LayoutGrid, onSelect: () => switchUi(false) },
  ];
  if (user?.is_admin) items.push({ label: "Admin", icon: Shield, onSelect: () => nav("/admin") });
  if (config?.mode === "required") items.push("sep", { label: "Sign out", icon: LogOut, onSelect: clear });
  return items;
}

function AccountButton({ mini }: { mini: boolean }) {
  const user = useAuthStore((s) => s.user);
  const name = user?.name || user?.email || "You";
  return (
    <MenuButton className="user" label="Account" items={useAccountItems()} up width={240}>
      <span className="av">{initials(name)}</span>
      {!mini && (
        <>
          <span style={{ flex: 1, minWidth: 0 }}>
            <span style={{ display: "block", fontSize: 14, fontWeight: 500, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{name}</span>
            {user?.email && user.name && <span className="cap" style={{ display: "block", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{user.email}</span>}
          </span>
          <Ic icon={MoreHorizontal} className="t3" />
        </>
      )}
    </MenuButton>
  );
}

function ChatRow({ ws, chat, on }: { ws: number; chat: Chat; on: boolean }) {
  const nav = useNavigate();
  const running = useStream((s) => !!s.live[String(chat.id)]?.answer.streaming);
  const rename = useRenameChat(ws);
  const del = useDeleteChat(ws);
  const [dlg, setDlg] = useState<"rename" | "delete" | null>(null);
  return (
    <div className="row ci-row" style={{ gap: 0, position: "relative" }}>
      <button className={`nav ci ${on ? "on" : ""}`} title={chat.title} onClick={() => nav(`/w/${ws}/c/${chat.id}`)} aria-current={on ? "page" : undefined}>
        <span className="l">{chat.title}</span>
        {running && <span className="n"><Ic icon={Loader2} className="spin" /></span>}
      </button>
      <MenuButton
        className="ib cp ci-more"
        label={`More for ${chat.title}`}
        align="right"
        width={180}
        items={[
          { label: "Rename", icon: Pencil, onSelect: () => setDlg("rename") },
          { label: "Delete", icon: Trash2, danger: true, onSelect: () => setDlg("delete") },
        ]}
      >
        <Ic icon={MoreHorizontal} />
      </MenuButton>
      {dlg === "rename" && (
        <PromptDialog
          title="Rename chat"
          label="Name"
          initial={chat.title}
          action="Rename"
          onClose={() => setDlg(null)}
          onSubmit={(title) => rename.mutateAsync({ id: chat.id, title }).catch((e) => toast.error((e as Error).message))}
        />
      )}
      {dlg === "delete" && (
        <ConfirmDialog
          title="Delete this chat?"
          body={`“${chat.title}” and its answers will be deleted for good.`}
          action="Delete"
          onClose={() => setDlg(null)}
          onConfirm={() =>
            del.mutate(chat.id, {
              onSuccess: () => on && nav(`/w/${ws}`),
              onError: (e) => toast.error((e as Error).message),
            })
          }
        />
      )}
    </div>
  );
}

export function Sidebar({
  ws, section, chatId, mini, onCollapse, onExpand, onSearch,
}: {
  ws: number | null; section: string; chatId: number | null; mini: boolean;
  onCollapse: () => void; onExpand: () => void; onSearch: () => void;
}) {
  const nav = useNavigate();
  const qc = useQueryClient();
  const wsList = useWorkspaceList();
  const chats = useChats(ws);
  const docs = useDocuments(ws);
  const [newWs, setNewWs] = useState(false);
  const cur = wsList.data?.find((w) => w.id === ws);
  const firstWs = wsList.data?.[0]?.id ?? null;
  const docCount = docs.data?.length ?? cur?.document_count ?? 0;
  const attention = (docs.data ?? []).filter((d) => d.status === "failed").length;

  const grouped = useMemo(() => {
    const out: [string, Chat[]][] = [];
    for (const g of GROUPS) {
      const list = (chats.data ?? []).filter((c) => groupOf(c.updated_at) === g);
      if (list.length) out.push([g, list]);
    }
    return out;
  }, [chats.data]);

  const newWorkspace = (
    newWs && (
      <PromptDialog
        title="New workspace"
        help="A workspace keeps documents, chats and access together."
        label="Name"
        placeholder="e.g. Q4 vendor contracts"
        action="Create"
        onClose={() => setNewWs(false)}
        onSubmit={async (name) => {
          try {
            const w = await api.post<KnowledgeBase>("/workspaces", { name });
            await qc.invalidateQueries({ queryKey: qk.workspaces });
            nav(`/w/${w.id}`);
          } catch (e) {
            toast.error((e as Error).message || "Could not create the workspace");
            throw e;
          }
        }}
      />
    )
  );

  if (mini) {
    return (
      <aside className="sb mini" aria-label="Sidebar">
        <button className="nav" onClick={onExpand} title="Expand sidebar" aria-label="Expand sidebar"><Ic icon={PanelLeft} /></button>
        <BellButton ws={ws} fallbackWs={firstWs} rail />
        {ws ? (
          <button className="newm" onClick={() => nav(`/w/${ws}`)} title="New chat (⌘⇧O)" aria-label="New chat"><Ic icon={Plus} /></button>
        ) : (
          <button className="newm" onClick={() => setNewWs(true)} title="New workspace" aria-label="New workspace"><Ic icon={Plus} /></button>
        )}
        <button className="nav" onClick={onSearch} title="Search (⌘K)" aria-label="Search"><Ic icon={Search} /></button>
        {ws ? (
          <>
            <button className={`nav ${section === "documents" ? "on" : ""}`} onClick={() => nav(`/w/${ws}/documents`)} title="Documents" aria-label="Documents"><Ic icon={FileText} /></button>
            <button className={`nav ${section === "prompts" ? "on" : ""}`} onClick={() => nav(`/w/${ws}/prompts`)} title="Prompts" aria-label="Prompts"><Ic icon={Bookmark} /></button>
            <button className={`nav ${section === "skills" ? "on" : ""}`} onClick={() => nav(`/w/${ws}/skills`)} title="Skills" aria-label="Skills"><Ic icon={Sparkles} /></button>
            <button className={`nav ${section === "tools" ? "on" : ""}`} onClick={() => nav(`/w/${ws}/tools`)} title="Connected tools" aria-label="Connected tools"><Ic icon={Plug} /></button>
            <button className={`nav ${section === "marketplace" ? "on" : ""}`} onClick={() => nav(`/w/${ws}/marketplace`)} title="Marketplace" aria-label="Marketplace"><Ic icon={Store} /></button>
            <button className={`nav ${section === "c" ? "on" : ""}`} onClick={onExpand} title="Chats" aria-label="Chats"><Ic icon={MessageSquare} /></button>
          </>
        ) : (
          <button className="nav on" onClick={() => nav("/")} title="Home" aria-label="Home"><Ic icon={Home} /></button>
        )}
        <div className="grow" />
        {ws && <button className={`nav ${section === "settings" ? "on" : ""}`} onClick={() => nav(`/w/${ws}/settings`)} title="Settings" aria-label="Settings"><Ic icon={Settings} /></button>}
        <AccountButton mini />
        {newWorkspace}
      </aside>
    );
  }

  if (!ws) {
    return (
      <aside className="sb" aria-label="Sidebar">
        <div className="row" style={{ width: "100%" }}>
          <div className="ws"><span className="logo">N</span><span className="nm">NexusRAG</span></div>
          <BellButton ws={ws} fallbackWs={firstWs} />
          <button className="ib" onClick={onCollapse} title="Collapse sidebar" aria-label="Collapse sidebar"><Ic icon={PanelLeft} /></button>
        </div>
        <button className="btn lg pri newchat" onClick={() => setNewWs(true)}><Ic icon={Plus} />New workspace</button>
        <button className="nav" onClick={onSearch}><Ic icon={Search} />Search<span className="n kbd">⌘K</span></button>
        <button className="nav on" onClick={() => nav("/")}><Ic icon={Home} />Home</button>
        <div className="list">
          <div className="grp">Workspaces</div>
          {(wsList.data ?? []).map((w) => (
            <button key={w.id} className="nav" onClick={() => nav(`/w/${w.id}`)} title={w.name}>
              <Ic icon={Folder} />
              <span className="l" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1 }}>{w.name}</span>
              <span className="n">{w.document_count}</span>
            </button>
          ))}
        </div>
        <AccountButton mini={false} />
        {newWorkspace}
      </aside>
    );
  }

  const wsItems: (MenuItem | "sep")[] = [
    ...(wsList.data ?? []).map((w) => ({ label: w.name, icon: Folder, on: w.id === ws, onSelect: () => nav(`/w/${w.id}`) })),
    "sep",
    { label: "All workspaces", icon: Home, onSelect: () => nav("/") },
    { label: "New workspace", icon: Plus, onSelect: () => setNewWs(true) },
  ];

  return (
    <aside className="sb" aria-label="Sidebar">
      <div className="row" style={{ width: "100%" }}>
        <MenuButton className="ws" label="Switch workspace" header="Workspaces" items={wsItems} width={260}>
          <span className="logo">{initials(cur?.name ?? "W")[0]}</span>
          <span className="nm">{cur?.name ?? "Workspace"}</span>
          <Ic icon={ChevronDown} className="t3" />
        </MenuButton>
        <BellButton ws={ws} fallbackWs={firstWs} />
        <button className="ib" onClick={onCollapse} title="Collapse sidebar" aria-label="Collapse sidebar"><Ic icon={PanelLeft} /></button>
      </div>
      <button className="btn lg pri newchat" onClick={() => nav(`/w/${ws}`)}>
        <Ic icon={Plus} />New chat<span className="grow" /><span style={{ fontSize: 12, opacity: 0.8 }}>⌘⇧O</span>
      </button>
      <button className="nav" onClick={onSearch}><Ic icon={Search} />Search<span className="n kbd">⌘K</span></button>
      <button className={`nav ${section === "documents" ? "on" : ""}`} onClick={() => nav(`/w/${ws}/documents`)}>
        <Ic icon={FileText} />Documents
        <span className="n">
          {attention > 0 && <span className="dot" title={`${attention} document${attention === 1 ? " needs" : "s need"} attention`} />}
          {docCount}
        </span>
      </button>
      <button className={`nav ${section === "prompts" ? "on" : ""}`} onClick={() => nav(`/w/${ws}/prompts`)}>
        <Ic icon={Bookmark} />Prompts
      </button>
      <button className={`nav ${section === "skills" ? "on" : ""}`} onClick={() => nav(`/w/${ws}/skills`)}>
        <Ic icon={Sparkles} />Skills
      </button>
      <button className={`nav ${section === "tools" ? "on" : ""}`} onClick={() => nav(`/w/${ws}/tools`)}>
        <Ic icon={Plug} />Connected tools
      </button>
      <button className={`nav ${section === "marketplace" ? "on" : ""}`} onClick={() => nav(`/w/${ws}/marketplace`)}>
        <Ic icon={Store} />Marketplace
      </button>
      <div className="list">
        {grouped.length === 0 ? (
          <>
            <div className="grp">Chats</div>
            <div className="cap" style={{ padding: "4px 8px" }}>{chats.isLoading ? "Loading…" : "No chats yet"}</div>
          </>
        ) : (
          grouped.map(([g, list]) => (
            <div key={g}>
              <div className="grp">{g}</div>
              {list.map((c) => <ChatRow key={c.id} ws={ws} chat={c} on={section === "c" && chatId === c.id} />)}
            </div>
          ))
        )}
      </div>
      <button className={`nav ${section === "settings" ? "on" : ""}`} onClick={() => nav(`/w/${ws}/settings`)}><Ic icon={Settings} />Settings</button>
      <AccountButton mini={false} />
      {newWorkspace}
    </aside>
  );
}
