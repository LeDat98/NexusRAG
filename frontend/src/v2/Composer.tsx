/**
 * Composer (03 §5.6): [+] add files · Mode · Send/Stop. Enter sends,
 * Shift+Enter adds a line; grows to 8 lines. The mode is remembered.
 */
import { useEffect, useRef, useState } from "react";
import { BookOpen, ChevronDown, ListTree, Plus, Send, Square, Zap } from "lucide-react";
import { toast } from "sonner";
import { useUpload } from "./data";
import { Ic, MenuButton } from "./ui";
import type { Mode } from "./types";

const MODE_KEY = "nexusrag_v2_mode";
const MODES: { m: Mode; icon: typeof Zap; desc: string }[] = [
  { m: "Quick", icon: Zap, desc: "Fast answer from the most relevant passages · seconds" },
  { m: "Thorough", icon: BookOpen, desc: "Reads more, checks across documents · ~30s" },
  { m: "Research", icon: ListTree, desc: "Plans sub-questions, writes a cited report · 2–5 min" },
];

export function useMode(): [Mode, (m: Mode) => void] {
  const [mode, set] = useState<Mode>(() => {
    // Thorough by default (02 §1, D5), the closest to the classic default of thinking on
    const v = localStorage.getItem(MODE_KEY);
    return v === "Quick" || v === "Research" ? v : "Thorough";
  });
  return [mode, (m) => (localStorage.setItem(MODE_KEY, m), set(m))];
}

export const ACCEPT = ".pdf,.docx,.pptx,.xlsx,.xls,.csv,.tsv,.txt,.md,.html,.htm,.eml,.json,.png,.jpg,.jpeg,.mp3,.wav,.m4a,.mp4";

export function Composer({
  ws, placeholder, running, onSend, onStop, disabled, hint, big, autoFocus,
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
}) {
  const [text, setText] = useState("");
  const [mode, setMode] = useMode();
  const ta = useRef<HTMLTextAreaElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const upload = useUpload(ws);

  useEffect(() => {
    const el = ta.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 208) + "px";
  }, [text]);
  useEffect(() => {
    if (autoFocus) ta.current?.focus();
  }, [autoFocus, ws]);

  const send = () => {
    const t = text.trim();
    if (!t || running || disabled) return;
    onSend(t, mode);
    setText("");
  };
  const cur = MODES.find((x) => x.m === mode)!;

  return (
    <>
    <div className="composer" style={big ? { boxShadow: "var(--shadow-1)" } : undefined}>
      <textarea
        ref={ta}
        rows={big ? 2 : 1}
        style={big ? { minHeight: 52 } : undefined}
        placeholder={placeholder}
        aria-label="Message"
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            send();
          }
        }}
      />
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
        <span className="grow" />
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
