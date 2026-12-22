/**
 * Composer (03 §5.6): [+] add files · Mode · Send/Stop. Enter sends,
 * Shift+Enter adds a line; grows to 8 lines. The mode is remembered.
 * Suggested questions (08 §F1) show as ghost text: Tab accepts, Esc hides.
 * "/" at the start lists the user's skills (08 §F3): arrows move, Enter or
 * Tab picks, Esc closes; "/name rest" sends the message with that skill.
 * Text is Markdown (08 §14): ⌘/Ctrl+B, I, E, K format the selection, a URL
 * pasted over a selection links it, Shift+Enter continues a list, Enter adds
 * a line inside an open code block (⌘/Ctrl+Enter still sends), and Preview
 * shows the question as it will appear.
 */
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { BookOpen, ChevronDown, Eye, ListTree, Plus, Send, Sparkles, Square, Zap } from "lucide-react";
import { toast } from "sonner";
import { completionFor } from "./complete";
import { type Skill, useSkills, useUpload } from "./data";
import { useDraft } from "./library";
import { Ic, MenuButton } from "./ui";
import { usePrefs } from "./prefs";
import type { Mode } from "./types";
import { applyEdit, continueList, type Edit, inOpenFence, makeLink, modKey, pasteLink, toggleCode, toggleWrap } from "./mdedit";
import { UserText } from "./UserText";

/** ⌘/Ctrl + key: the formatting it applies to the selection. */
const FORMAT: Record<string, (v: string, s: number, e: number) => Edit> = {
  b: (v, s, e) => toggleWrap(v, s, e, "**"),
  i: (v, s, e) => toggleWrap(v, s, e, "_"),
  e: toggleCode,
  k: makeLink,
};

const MODE_KEY = "nexusrag_v2_mode";
const MODES: { m: Mode; icon: typeof Zap; desc: string }[] = [
  { m: "Quick", icon: Zap, desc: "Fast answer from the most relevant passages · seconds" },
  { m: "Thorough", icon: BookOpen, desc: "Reads more, checks across documents · ~30s" },
  { m: "Research", icon: ListTree, desc: "Plans sub-questions, writes a cited report · 2–5 min" },
];

/**
 * The answer mode. ``start``: the mode a new chat begins in (the person's
 * preference, 08 §11); otherwise the last mode used.
 */
export function useMode(start?: Mode): [Mode, (m: Mode) => void] {
  const [mode, set] = useState<Mode>(() => {
    if (start) {
      localStorage.setItem(MODE_KEY, start);
      return start;
    }
    // Thorough by default (02 §1, D5), the closest to the classic default of thinking on
    const v = localStorage.getItem(MODE_KEY);
    return v === "Quick" || v === "Research" ? v : "Thorough";
  });
  return [mode, (m) => (localStorage.setItem(MODE_KEY, m), set(m))];
}

/** The remembered answer mode, for sends that do not come from the composer. */
export function currentMode(): Mode {
  const v = localStorage.getItem(MODE_KEY);
  return v === "Quick" || v === "Research" ? v : "Thorough";
}

const SLASH_OPEN = /^\/([a-z0-9-]*)$/;
const SLASH_CHOSEN = /^\/([a-z0-9]+(?:-[a-z0-9]+)*)(?=\s|$)/;
const SLASH_MAX = 6;

/**
 * The skills "/name" can reach: enabled ones, where your own skill hides a
 * workspace skill of the same name, as the server decides
 * (app/services/skills.py merge_visible). Offering the hidden one would run the
 * other.
 */
export function usableSkills(skills: readonly Skill[]): Skill[] {
  const own = new Set(skills.filter((s) => s.enabled && s.scope === "personal").map((s) => s.name));
  return skills.filter((s) => s.enabled && !(s.scope === "workspace" && own.has(s.name)));
}

/** Skills for "/" + typed letters: names that start with them first, then names that contain them. */
export function slashMatches(skills: readonly Skill[], q: string): Skill[] {
  const on = usableSkills(skills);
  const starts = on.filter((s) => s.name.startsWith(q));
  const contains = q ? on.filter((s) => !s.name.startsWith(q) && s.name.includes(q)) : [];
  const rank = (a: Skill, b: Skill) => b.use_count - a.use_count || a.name.localeCompare(b.name);
  return [...starts.sort(rank), ...contains.sort(rank)].slice(0, SLASH_MAX);
}

export const ACCEPT = ".pdf,.docx,.pptx,.xlsx,.xls,.csv,.tsv,.txt,.md,.html,.htm,.eml,.json,.png,.jpg,.jpeg,.mp3,.wav,.m4a,.mp4";

export function Composer({
  ws, placeholder, running, onSend, onStop, disabled, hint, big, autoFocus, completions = [], meter, picker,
}: {
  ws: number;
  placeholder: string;
  running: boolean;
  onSend: (text: string, mode: Mode) => void;
  onStop: () => void;
  disabled?: boolean;
  hint?: React.ReactNode;
  big?: boolean;
  autoFocus?: boolean;
  /** Questions the documents can answer, offered as Tab completions. */
  completions?: readonly string[];
  /** context window meter of the latest answer (08 §10.7) */
  meter?: React.ReactNode;
  /** the model button; what it shows depends on the answer mode */
  picker?: (mode: Mode) => React.ReactNode;
}) {
  const [text, setText] = useState("");
  const [caret, setCaret] = useState(0);
  const [preview, setPreview] = useState(false);
  const pendingSel = useRef<[number, number] | null>(null);
  const mod = useMemo(modKey, []);
  const [hidden, setHidden] = useState(false); // Esc hides the ghost until the text changes
  const ghostRef = useRef<HTMLDivElement>(null);
  const descId = useId();
  const prefMode = usePrefs((s) => (s.loaded ? s.ui.default_mode : undefined));
  const [mode, setMode] = useMode(big ? prefMode : undefined);
  const ta = useRef<HTMLTextAreaElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const upload = useUpload(ws);
  const skillList = useSkills(ws);
  const skills = useMemo(() => skillList.data?.skills ?? [], [skillList.data]);
  const [sel, setSel] = useState(0);
  const [slashClosed, setSlashClosed] = useState(false);
  const listId = useId();
  const slashQ = SLASH_OPEN.exec(text)?.[1];
  const matches = useMemo(
    () => (slashQ === undefined || slashClosed || running || disabled ? [] : slashMatches(skills, slashQ)),
    [slashQ, slashClosed, running, disabled, skills],
  );
  const menuOpen = matches.length > 0;
  const chosenName = SLASH_CHOSEN.exec(text)?.[1];
  const chosen = chosenName ? usableSkills(skills).find((s) => s.name === chosenName) : undefined;
  useEffect(() => setSel(0), [slashQ]);
  const pick = (s: Skill) => {
    setText(`/${s.name} `);
    setSlashClosed(false);
    ta.current?.focus();
  };

  const ghost = useMemo(
    () => (hidden || running || disabled || preview ? null : completionFor(text, completions)),
    [hidden, running, disabled, preview, text, completions],
  );
  const inFence = !preview && inOpenFence(text, caret);
  const empty = !text;

  useEffect(() => {
    const el = ta.current;
    if (!el) return;
    el.style.height = "auto";
    // a wrapped completion needs room too, while it is shown after typed text
    const g = ghost && !empty ? ghostRef.current?.scrollHeight ?? 0 : 0;
    el.style.height = Math.min(Math.max(el.scrollHeight, g), 208) + "px";
  }, [text, ghost, empty]);
  useLayoutEffect(() => {
    const sel = pendingSel.current;
    const el = ta.current;
    if (!sel || !el) return;
    pendingSel.current = null;
    el.setSelectionRange(sel[0], sel[1]);
    setCaret(sel[1]);
  }, [text]);
  useEffect(() => {
    if (!text) setPreview(false);
  }, [text]);
  useEffect(() => {
    if (autoFocus) ta.current?.focus();
  }, [autoFocus, ws]);
  // a prompt picked in the palette or the library: put it here to edit or send
  const draft = useDraft((s) => s.text);
  useEffect(() => {
    if (draft == null) return;
    useDraft.getState().clear();
    setText(draft);
    setHidden(false);
    const el = ta.current;
    if (el) {
      el.focus();
      requestAnimationFrame(() => el.setSelectionRange(draft.length, draft.length));
    }
  }, [draft]);

  const send = () => {
    const t = text.trim();
    if (!t || running || disabled) return;
    onSend(t, mode);
    setText("");
    setCaret(0);
  };
  /**
   * Make an edit the way typing would, so ⌘Z undoes it: the browser's own
   * "insert text" when it has one, else set the text and the selection.
   */
  const edit = (el: HTMLTextAreaElement, ed: Edit) => {
    const next = applyEdit(el.value, ed);
    el.focus();
    el.setSelectionRange(ed.start, ed.end);
    let done = false;
    try {
      done = typeof document.execCommand === "function" &&
        document.execCommand(ed.insert ? "insertText" : "delete", false, ed.insert) &&
        el.value === next;
    } catch {
      done = false;
    }
    if (done) {
      el.setSelectionRange(ed.selStart, ed.selEnd);
      setText(next);
      setCaret(ed.selEnd);
    } else {
      pendingSel.current = [ed.selStart, ed.selEnd];
      setText(next);
    }
    setHidden(false);
  };
  const closePreview = () => {
    setPreview(false);
    requestAnimationFrame(() => {
      const el = ta.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(el.value.length, el.value.length);
      setCaret(el.value.length);
    });
  };
  const cur = MODES.find((x) => x.m === mode)!;

  return (
    <>
    <div className="composer" style={big ? { boxShadow: "var(--shadow-1)" } : undefined}>
      {menuOpen && (
        <div className="slashm" role="listbox" id={listId} aria-label="Skills">
          <div className="cap slh">Skills</div>
          {matches.map((s, i) => (
            <div
              key={s.id}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === sel}
              className={`slo ${i === sel ? "on" : ""}`}
              onMouseDown={(e) => (e.preventDefault(), pick(s))}
              onMouseEnter={() => setSel(i)}
            >
              <span className="mono nm">/{s.name}</span>
              <span className="t2 ds">{s.description}</span>
              {s.scope === "workspace" && <span className="cap">Workspace</span>}
            </div>
          ))}
        </div>
      )}
      <div className="cfield">
        {ghost && (
          <div ref={ghostRef} className={`cghost ${empty ? "one" : ""}`} aria-hidden style={big ? { minHeight: 52 } : undefined}>
            {empty ? (
              <>
                <span className="gr">{ghost.rest}</span>
                <kbd className="tabk">Tab</kbd>
              </>
            ) : (
              <>
                <span className="gt">{text}</span>
                {ghost.rest}
                <kbd className="tabk">Tab</kbd>
              </>
            )}
          </div>
        )}
        {preview && (
          <div
            className="cpreview"
            tabIndex={0}
            role="region"
            aria-label="Preview of your message"
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                e.stopPropagation();
                closePreview();
              }
            }}
          >
            <UserText text={text} />
          </div>
        )}
        <textarea
          ref={ta}
          hidden={preview}
          rows={big ? 2 : 1}
          style={big ? { minHeight: 52 } : undefined}
          placeholder={ghost ? "" : placeholder}
          aria-label="Message"
          aria-describedby={ghost ? descId : undefined}
          aria-controls={menuOpen ? listId : undefined}
          aria-activedescendant={menuOpen ? `${listId}-${sel}` : undefined}
          aria-autocomplete={skills.length ? "list" : undefined}
          value={text}
          onChange={(e) => (
            setText(e.target.value), setCaret(e.target.selectionEnd), setHidden(false), setSlashClosed(false)
          )}
          onSelect={(e) => setCaret(e.currentTarget.selectionEnd)}
          onPaste={(e) => {
            const el = e.currentTarget;
            const ed = pasteLink(el.value, el.selectionStart, el.selectionEnd, e.clipboardData.getData("text/plain"));
            if (!ed) return;
            e.preventDefault();
            edit(el, ed);
          }}
          onScroll={(e) => {
            if (ghostRef.current) ghostRef.current.scrollTop = e.currentTarget.scrollTop;
          }}
          onKeyDown={(e) => {
            if (menuOpen && !e.nativeEvent.isComposing) {
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                const d = e.key === "ArrowDown" ? 1 : -1;
                setSel((i) => (i + d + matches.length) % matches.length);
                return;
              }
              if ((e.key === "Enter" && !e.shiftKey) || e.key === "Tab") {
                e.preventDefault();
                pick(matches[Math.min(sel, matches.length - 1)]);
                return;
              }
              if (e.key === "Escape") {
                e.stopPropagation();
                setSlashClosed(true);
                return;
              }
            }
            if (e.nativeEvent.isComposing) return; // the IME owns the keys while composing
            const el = e.currentTarget;
            const cmd = (e.metaKey || e.ctrlKey) && !e.altKey;
            const k = e.key.toLowerCase();
            // ⌘K is the search palette everywhere; here it links only selected text
            const fmt = cmd && !e.shiftKey && (k !== "k" || el.selectionStart !== el.selectionEnd) ? FORMAT[k] : undefined;
            if (fmt) {
              e.preventDefault();
              e.stopPropagation();
              edit(el, fmt(el.value, el.selectionStart, el.selectionEnd));
              return;
            }
            if (e.key === "Enter" && cmd) {
              e.preventDefault();
              send();
            } else if (e.key === "Enter" && e.shiftKey) {
              const ed = continueList(el.value, el.selectionStart, el.selectionEnd);
              if (ed) {
                e.preventDefault();
                edit(el, ed);
              }
            } else if (e.key === "Enter" && !inOpenFence(el.value, el.selectionStart)) {
              e.preventDefault();
              send();
            } else if (e.key === "Tab" && !e.shiftKey && ghost && e.currentTarget.selectionStart === text.length) {
              e.preventDefault();
              setText(ghost.full);
            } else if (e.key === "Escape" && ghost) {
              e.stopPropagation();
              setHidden(true);
            }
          }}
        />
        {ghost && <span id={descId} className="sr-only">Suggested question: “{ghost.full}” Press Tab to use it.</span>}
      </div>
      <div className="cnote" role="status">
        {inFence && (
          <>
            In a code block · <kbd>Enter</kbd> adds a line · <kbd>{mod}</kbd>+<kbd>Enter</kbd> sends
          </>
        )}
      </div>
      <div className="cbar">
        <button className="ib" title="Add files" aria-label="Add files" onClick={() => file.current?.click()} disabled={upload.isPending}>
          <Ic icon={Plus} />
        </button>
        <input
          ref={file}
          type="file"
          multiple
          hidden
          accept={ACCEPT}
          onChange={(e) => {
            const files = Array.from(e.target.files ?? []);
            e.target.value = "";
            if (!files.length) return;
            const t = toast.loading(`Uploading ${files.length} file${files.length === 1 ? "" : "s"}…`);
            upload.mutate(files, {
              onSuccess: () => toast.success("Added. Answers use it once it is Ready.", { id: t }),
              onError: (err) => toast.error((err as Error).message || "Upload failed", { id: t }),
            });
          }}
        />
        <MenuButton
          className="btn ghost"
          label="Answer mode"
          header="Answer mode"
          width={320}
          up={!big}
          items={MODES.map((x) => ({ label: x.m, icon: x.icon, desc: x.desc, on: x.m === mode, onSelect: () => setMode(x.m) }))}
        >
          <Ic icon={cur.icon} />
          {mode}
          <Ic icon={ChevronDown} />
        </MenuButton>
        {picker?.(mode)}
        <button
          className="ib"
          aria-pressed={preview}
          aria-label="Preview"
          title={`Preview. Markdown works: ${mod}+B bold, ${mod}+I italic, ${mod}+E code, ${mod}+K link (on selected text)`}
          disabled={!text.trim()}
          onClick={() => (preview ? closePreview() : setPreview(true))}
        >
          <Ic icon={Eye} />
        </button>
        {chosen && (
          <span className="sktag" title={chosen.description}>
            <Ic icon={Sparkles} />
            <span className="mono">/{chosen.name}</span>
          </span>
        )}
        <span className="grow" />
        {meter}
        {running ? (
          <button className="btn sec" onClick={onStop}>
            <Ic icon={Square} />
            Stop
          </button>
        ) : (
          <button className="send" disabled={!text.trim() || disabled} aria-label="Send" onClick={send}>
            <Ic icon={Send} />
          </button>
        )}
      </div>
    </div>
    {hint && <div className="hint">{hint}</div>}
    </>
  );
}
