/**
 * The v2 shell (02 §3): sidebar · main · context pane, with the breakpoints
 * of the prototype. Below 1280px the pane overlays the page; the sidebar
 * folds to a rail when the user chose it or the pane needs the room.
 *
 * Routes (behind the feature flag, see flag.ts):
 *   /                       Home
 *   /w/:ws                  New chat
 *   /w/:ws/c/:chatId        Chat
 *   /w/:ws/documents        Documents
 *   /w/:ws/prompts          Prompt library (saved prompts, frequent questions)
 *   /w/:ws/skills           Skills (?edit=new|<id> opens the editor)
 *   /w/:ws/tools            Connected tools (outside MCP servers)
 *   /w/:ws/marketplace      Marketplace (the organization's catalog of skills and connectors)
 *   /w/:ws/settings         Settings (?s=account|appearance|notifications|usage|workspace)
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useThemeStore } from "@/stores/useThemeStore";
import { ContextPane } from "./Pane";
import { Palette } from "./Palette";
import { HoverPopover } from "./Popover";
import { Sidebar } from "./Sidebar";
import { ChatPage, DocumentsPage, HomePage, countOpen } from "./pages";
import { SettingsPage } from "./Settings";
import { PromptsPage } from "./Prompts";
import { SkillsPage } from "./Skills";
import { ToolsPage } from "./Tools";
import { MarketplacePage } from "./Marketplace";
import { useThread } from "./ctx";
import { useChats, useDocuments, useWorkspaceList } from "./data";
import { useLoadPreferences } from "./prefs";
import { useLiveNotifications } from "./live";
import { useStream } from "./stream";
import "./v2.css";

const SB_KEY = "nexusrag_v2_sidebar";
const PANE_KEY = "nexusrag_v2_pane";

function useWidth() {
  const [w, setW] = useState(() => window.innerWidth);
  useEffect(() => {
    const on = () => setW(window.innerWidth);
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  return w;
}

export function V2Shell() {
  const params = useParams();
  const loc = useLocation();
  const nav = useNavigate();
  const [sp, setSp] = useSearchParams();
  const theme = useThemeStore((s) => s.theme);
  const W = useWidth();

  const ws = params.ws ? Number(params.ws) : null;
  const chatId = params.chatId ? Number(params.chatId) : null;
  const section = !ws ? "home" : loc.pathname.endsWith("/documents") ? "documents" : loc.pathname.endsWith("/prompts") ? "prompts" : loc.pathname.endsWith("/skills") ? "skills" : loc.pathname.endsWith("/tools") ? "tools" : loc.pathname.endsWith("/marketplace") ? "marketplace" : loc.pathname.endsWith("/settings") ? "settings" : chatId ? "c" : "new";
  const src = sp.get("src");
  const tab = sp.get("tab") || "source";

  // documents and chats of the open workspace, shared with the pane and popover
  const docs = useDocuments(ws);
  const chats = useChats(ws);
  const setThread = useThread((s) => s.set);
  const docMap = useMemo(() => new Map((docs.data ?? []).map((d) => [d.id, d])), [docs.data]);
  useEffect(() => setThread({ ws, docs: docMap }), [ws, docMap, setThread]);
  useEffect(() => {
    if (section !== "c" && section !== "new") setThread({ messages: [] });
  }, [section, setThread]);

  // preferences and the live notification stream (08 §11)
  useLoadPreferences();
  const wsList = useWorkspaceList();
  useLiveNotifications(ws, wsList.data?.[0]?.id ?? null);

  // theme: on the v2 root and on <html> (scrollbars, toasts, charts)
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    document.documentElement.classList.toggle("dark", theme === "dark");
  }, [theme]);

  // ---- pane (?src=&tab=) ----
  const setPane = useCallback(
    (ref: string | null, t?: string) => {
      const next = new URLSearchParams(sp);
      if (ref) next.set("src", ref);
      else next.delete("src");
      if (t && ref) next.set("tab", t);
      else next.delete("tab");
      setSp(next, { replace: !!sp.get("src") && !!ref });
    },
    [sp, setSp],
  );
  const openRef = useCallback(
    (ref: string) => {
      countOpen();
      setPane(ref, "source");
    },
    [setPane],
  );

  // a live answer saved under a new id: keep the open ref pointing at it
  const renamed = useStream((s) => s.renamed);
  useEffect(() => {
    if (!src) return;
    const m = /^([ts]:)(.+)\/([^/]+)$/.exec(src);
    if (m && renamed[m[2]]) setPane(`${m[1]}${renamed[m[2]]}/${m[3]}`, tab);
  }, [src, renamed, tab, setPane]);

  // the pane is for chats and documents only
  const paneOpen = !!src && (section === "c" || section === "new" || section === "documents");

  // clicks and Enter on traced numbers and chips open the pane
  useEffect(() => {
    const sel = ".v2 .thread [data-ref], .v2 .pane-b [data-ref]";
    const click = (e: MouseEvent) => {
      const el = (e.target as HTMLElement).closest<HTMLElement>(sel);
      if (!el) return;
      e.preventDefault();
      openRef(el.dataset.ref!);
    };
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const el = (e.target as HTMLElement).closest<HTMLElement>(".v2 .thread .tn[data-ref]");
      if (!el) return;
      e.preventDefault();
      openRef(el.dataset.ref!);
    };
    document.addEventListener("click", click);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("click", click);
      document.removeEventListener("keydown", key);
    };
  }, [openRef]);

  // mark the anchor of the open ref
  useEffect(() => {
    const els = document.querySelectorAll<HTMLElement>(".v2 .thread [data-ref]");
    els.forEach((e) => e.classList.toggle("on", e.dataset.ref === src));
  });

  // ---- palette and shortcuts ----
  const [palette, setPalette] = useState(false);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      if (mod && !e.shiftKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPalette((p) => !p);
      }
      if (mod && e.shiftKey && e.key.toLowerCase() === "o" && ws) {
        e.preventDefault();
        nav(`/w/${ws}`);
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [nav, ws]);

  // ---- layout ----
  const [sbUser, setSbUser] = useState<"auto" | "mini" | "full">(() => (localStorage.getItem(SB_KEY) as "mini" | "full") || "auto");
  const setSb = (v: "mini" | "full") => (localStorage.setItem(SB_KEY, v), setSbUser(v));
  const [want, setWant] = useState(() => Number(localStorage.getItem(PANE_KEY)) || 560);
  const overlay = W < 1280;
  const mini = sbUser === "mini" || overlay || (paneOpen && W < 1600 && sbUser !== "full");
  const sbW = mini ? 56 : 260;
  const pw = overlay ? Math.min(want, W - 56 - 48) : Math.max(480, Math.min(720, want, W - sbW - 640));

  const grip = (e: React.PointerEvent) => {
    e.preventDefault();
    const move = (ev: PointerEvent) => setWant(Math.max(400, Math.min(900, window.innerWidth - ev.clientX)));
    const up = (ev: PointerEvent) => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      localStorage.setItem(PANE_KEY, String(Math.max(400, Math.min(900, window.innerWidth - ev.clientX))));
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  // tab title
  const chatTitle = chats.data?.find((c) => c.id === chatId)?.title;
  useEffect(() => {
    const t = { home: "Home", new: "New chat", c: chatTitle || "Chat", documents: "Documents", prompts: "Prompts", skills: "Skills", tools: "Connected tools", marketplace: "Marketplace", settings: "Settings" }[section];
    document.title = `NexusRAG · ${t}`;
  }, [section, chatTitle]);

  let main;
  if (section === "home") main = <HomePage />;
  else if (section === "documents")
    main = <DocumentsPage ws={ws!} selected={src?.startsWith("d:") ? Number(src.slice(2)) : null} onSelect={(id) => setPane(`d:${id}`, "source")} />;
  else if (section === "prompts") main = <PromptsPage ws={ws!} />;
  else if (section === "skills") main = <SkillsPage ws={ws!} />;
  else if (section === "tools") main = <ToolsPage ws={ws!} />;
  else if (section === "marketplace") main = <MarketplacePage ws={ws!} />;
  else if (section === "settings") main = <SettingsPage ws={ws!} />;
  else main = <ChatPage key={`${ws}:${chatId ?? "new"}`} ws={ws!} chatId={chatId} />;

  return (
    <div className="v2" data-theme={theme}>
      <div className="app">
        <Sidebar
          ws={ws}
          section={section}
          chatId={chatId}
          mini={mini}
          onCollapse={() => setSb("mini")}
          onExpand={() => setSb("full")}
          onSearch={() => setPalette(true)}
        />
        {main}
        {paneOpen && (
          <>
            {overlay && <div className="scrim" onClick={() => setPane(null)} />}
            <section className={`pane ${overlay ? "overlay" : ""}`} style={{ width: pw }} aria-label="Context pane">
              <ContextPane
                src={src!}
                tab={tab}
                onTab={(t) => setPane(src, t)}
                onClose={() => setPane(null)}
                onNav={(ref, t) => setPane(ref, t ?? "source")}
              />
              <div className="grip" onPointerDown={grip} aria-hidden />
            </section>
          </>
        )}
      </div>
      <HoverPopover onOpen={openRef} />
      {palette && <Palette ws={ws} onClose={() => setPalette(false)} onOpenDoc={(id) => nav(`/w/${ws}/documents?src=d:${id}&tab=source`)} />}
    </div>
  );
}
