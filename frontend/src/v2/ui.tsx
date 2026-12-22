/** Small shared pieces of the v2 UI: icons, the Esc layer stack, menus. */
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { LucideIcon } from "lucide-react";

/** Lucide icon at the design size (16, stroke 1.5); `big` for 20. */
export function Ic({ icon: I, big, className = "" }: { icon: LucideIcon; big?: boolean; className?: string }) {
  return <I className={`i ${big ? "i20" : ""} ${className}`} size={big ? 20 : 16} strokeWidth={1.5} aria-hidden />;
}

// ---------------------------------------------------------------------------
// Esc closes the topmost layer first (H3): palette/menu/dialog, then the
// popover, then the context pane.
// ---------------------------------------------------------------------------
type Layer = { close: () => void; level: number };
const layers: Layer[] = [];

export const LEVEL = { pane: 1, popover: 2, menu: 3, dialog: 4 } as const;

if (typeof window !== "undefined") {
  window.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !layers.length) return;
    const top = layers.reduce((a, b) => (b.level >= a.level ? b : a));
    e.preventDefault();
    e.stopPropagation();
    top.close();
  });
}

/** Register a closable layer while `open` is true. */
export function useLayer(open: boolean, level: number, close: () => void) {
  const ref = useRef(close);
  ref.current = close;
  useEffect(() => {
    if (!open) return;
    const l: Layer = { level, close: () => ref.current() };
    layers.push(l);
    return () => {
      const i = layers.indexOf(l);
      if (i >= 0) layers.splice(i, 1);
    };
  }, [open, level]);
}

// ---------------------------------------------------------------------------
// Menu anchored to a button
// ---------------------------------------------------------------------------
export interface MenuItem {
  label: string;
  icon?: LucideIcon;
  desc?: string;
  on?: boolean;
  danger?: boolean;
  onSelect: () => void;
}

export function Menu({
  anchor,
  items,
  onClose,
  header,
  align = "left",
  up = false,
  width = 240,
  footer,
}: {
  anchor: HTMLElement;
  items: (MenuItem | "sep")[];
  onClose: () => void;
  header?: string;
  align?: "left" | "right";
  up?: boolean;
  width?: number;
  /** below the items; what it holds does not close the menu */
  footer?: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  useLayer(true, LEVEL.menu, onClose);

  useLayoutEffect(() => {
    const r = anchor.getBoundingClientRect();
    const h = ref.current?.offsetHeight ?? 0;
    let left = align === "right" ? r.right - width : r.left;
    left = Math.max(8, Math.min(left, innerWidth - width - 8));
    let top = up ? r.top - h - 4 : r.bottom + 4;
    if (!up && top + h > innerHeight - 8) top = r.top - h - 4;
    setPos({ left, top: Math.max(8, top) });
    const first = ref.current?.querySelector<HTMLButtonElement>("button.mi");
    first?.focus();
  }, [anchor, align, up, width]);

  useEffect(() => {
    const down = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node) && !anchor.contains(e.target as Node)) onClose();
    };
    document.addEventListener("mousedown", down);
    return () => document.removeEventListener("mousedown", down);
  }, [anchor, onClose]);

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const btns = Array.from(ref.current?.querySelectorAll<HTMLButtonElement>("button.mi") ?? []);
    const i = btns.indexOf(document.activeElement as HTMLButtonElement);
    btns[(i + (e.key === "ArrowDown" ? 1 : -1) + btns.length) % btns.length]?.focus();
  };

  return (
    <div
      ref={ref}
      className="menu"
      role="menu"
      style={{ width, left: pos?.left ?? -9999, top: pos?.top ?? -9999 }}
      onKeyDown={onKey}
    >
      {header && <div className="mhd">{header}</div>}
      {items.map((it, i) =>
        it === "sep" ? (
          <div key={i} className="msep" />
        ) : (
          <button
            key={i}
            role="menuitem"
            className={`mi ${it.desc ? "two" : ""} ${it.on ? "on" : ""}`}
            style={it.danger ? { color: "var(--danger)" } : undefined}
            onClick={() => {
              onClose();
              it.onSelect();
            }}
          >
            {it.icon && <Ic icon={it.icon} />}
            <span style={{ flex: 1 }}>
              {it.label}
              {it.desc && <span className="d">{it.desc}</span>}
            </span>
          </button>
        ),
      )}
      {footer && (
        <>
          <div className="msep" />
          {footer}
        </>
      )}
    </div>
  );
}

/** A button that opens a Menu. */
export function MenuButton({
  children,
  className,
  items,
  label,
  ...menu
}: {
  children: ReactNode;
  className: string;
  items: (MenuItem | "sep")[];
  label?: string;
  header?: string;
  align?: "left" | "right";
  up?: boolean;
  width?: number;
  footer?: ReactNode;
}) {
  const [el, setEl] = useState<HTMLElement | null>(null);
  return (
    <>
      <button
        className={className}
        aria-haspopup="menu"
        aria-expanded={!!el}
        aria-label={label}
        title={label}
        onClick={(e) => setEl(el ? null : e.currentTarget)}
      >
        {children}
      </button>
      {el && <Menu anchor={el} items={items} onClose={() => setEl(null)} {...menu} />}
    </>
  );
}

/** Relative time for lists: "16:36", "Yesterday", "3 Dec". */
export function when(iso: string): string {
  if (!iso) return "";
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z");
  const now = new Date();
  const day = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(now) - day(d)) / 86_400_000);
  if (diff === 0) return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (diff === 1) return "Yesterday";
  return d.toLocaleDateString([], { day: "numeric", month: "short" });
}

/** Sidebar group for a chat by last activity (02 §4). */
export function groupOf(iso: string): string {
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z");
  const now = new Date();
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const t = d.getTime();
  if (t >= start) return "Today";
  if (t >= start - 86_400_000) return "Yesterday";
  if (t >= start - 7 * 86_400_000) return "Previous 7 days";
  if (t >= start - 30 * 86_400_000) return "Previous 30 days";
  return "Older";
}

/** Modal dialog (03 §5.8): Esc or the scrim closes it; focus starts on the first field or button. */
export function Dialog({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useLayer(true, LEVEL.dialog, onClose);
  useEffect(() => {
    const el = ref.current?.querySelector<HTMLElement>("input, textarea, button.pri, button");
    el?.focus();
  }, []);
  return (
    <>
      <div className="ovl" onClick={onClose} />
      <div className="dlg" role="dialog" aria-modal="true" aria-label={title} ref={ref}>
        <h2>{title}</h2>
        {children}
      </div>
    </>
  );
}

/** A dialog asking for one line of text (rename, new workspace). */
export function PromptDialog({
  title, label, initial = "", help, action, onSubmit, onClose, placeholder,
}: {
  title: string; label: string; initial?: string; help?: string; action: string; placeholder?: string;
  onSubmit: (v: string) => void | Promise<unknown>; onClose: () => void;
}) {
  const [v, setV] = useState(initial);
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    if (!v.trim() || busy) return;
    setBusy(true);
    try {
      await onSubmit(v.trim());
      onClose();
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog title={title} onClose={onClose}>
      {help && <p className="t2" style={{ marginBottom: 16 }}>{help}</p>}
      <label style={{ display: "block", fontWeight: 500, marginBottom: 4 }}>{label}</label>
      <input
        className="input"
        style={{ maxWidth: "none" }}
        value={v}
        placeholder={placeholder}
        onChange={(e) => setV(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && submit()}
        maxLength={200}
      />
      <div className="row" style={{ marginTop: 24 }}>
        <span className="grow" />
        <button className="btn ghost" onClick={onClose}>Cancel</button>
        <button className="btn pri" onClick={submit} disabled={!v.trim() || busy}>{action}</button>
      </div>
    </Dialog>
  );
}

/** Confirm a destructive action. */
export function ConfirmDialog({
  title, body, action, onConfirm, onClose,
}: { title: string; body: ReactNode; action: string; onConfirm: () => void; onClose: () => void }) {
  return (
    <Dialog title={title} onClose={onClose}>
      <p className="t2">{body}</p>
      <div className="row" style={{ marginTop: 24 }}>
        <span className="grow" />
        <button className="btn ghost" onClick={onClose}>Cancel</button>
        <button className="btn pri" style={{ background: "var(--danger)" }} onClick={() => (onConfirm(), onClose())}>{action}</button>
      </div>
    </Dialog>
  );
}
