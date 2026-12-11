/**
 * Hover popover for traced numbers and chips (03 §5.2): shows after 250 ms
 * of hover (at once on keyboard focus), hides 160 ms after the pointer leaves
 * both the anchor and the popover, flips above when there is no room below.
 */
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { resolveRef, useThread } from "./ctx";
import { PopoverBody } from "./Evidence";
import { LEVEL, useLayer } from "./ui";

const SHOW_MS = 250;
const HIDE_MS = 160;
const W = 360;
const ANCHORS = ".v2 .thread [data-ref], .v2 .pane-b [data-ref]";

export function HoverPopover({ onOpen }: { onOpen: (ref: string) => void }) {
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const showT = useRef<number>(0);
  const hideT = useRef<number>(0);
  const messages = useThread((s) => s.messages);

  const hide = (now = false) => {
    clearTimeout(showT.current);
    clearTimeout(hideT.current);
    if (now) setAnchor(null);
    else hideT.current = window.setTimeout(() => setAnchor(null), HIDE_MS);
  };
  useLayer(!!anchor, LEVEL.popover, () => hide(true));

  useEffect(() => {
    const over = (e: MouseEvent) => {
      const t = e.target as HTMLElement;
      if (box.current?.contains(t)) return clearTimeout(hideT.current);
      const el = t.closest<HTMLElement>(ANCHORS);
      if (!el) return;
      clearTimeout(hideT.current);
      clearTimeout(showT.current);
      showT.current = window.setTimeout(() => setAnchor(el), SHOW_MS);
    };
    const out = (e: MouseEvent) => {
      const t = e.target as HTMLElement;
      const from = t.closest(ANCHORS) || (box.current?.contains(t) ? box.current : null);
      if (!from) return;
      const to = e.relatedTarget as Node | null;
      if (to && (from.contains(to) || box.current?.contains(to))) return;
      hide();
    };
    const focusIn = (e: FocusEvent) => {
      const el = (e.target as HTMLElement).closest<HTMLElement>(ANCHORS);
      if (el) {
        clearTimeout(hideT.current);
        setAnchor(el);
      }
    };
    const focusOut = (e: FocusEvent) => {
      if ((e.target as HTMLElement).closest(ANCHORS) && !box.current?.contains(e.relatedTarget as Node)) hide();
    };
    const down = (e: MouseEvent) => {
      if ((e.target as HTMLElement).closest(ANCHORS)) hide(true);
    };
    document.addEventListener("mouseover", over);
    document.addEventListener("mouseout", out);
    document.addEventListener("focusin", focusIn);
    document.addEventListener("focusout", focusOut);
    document.addEventListener("mousedown", down);
    const scroll = () => hide(true);
    window.addEventListener("scroll", scroll, true);
    return () => {
      document.removeEventListener("mouseover", over);
      document.removeEventListener("mouseout", out);
      document.removeEventListener("focusin", focusIn);
      document.removeEventListener("focusout", focusOut);
      document.removeEventListener("mousedown", down);
      window.removeEventListener("scroll", scroll, true);
      clearTimeout(showT.current);
      clearTimeout(hideT.current);
    };
  }, []);

  const ref = anchor?.dataset.ref ?? null;
  const resolved = ref ? resolveRef(ref, messages) : null;

  useLayoutEffect(() => {
    if (!anchor || !box.current) return setPos(null);
    const r = anchor.getBoundingClientRect();
    const h = box.current.offsetHeight;
    const left = Math.min(Math.max(8, r.left + r.width / 2 - W / 2), innerWidth - W - 8);
    let top = r.bottom + 8;
    if (top + h > innerHeight - 8) top = Math.max(8, r.top - h - 8);
    setPos({ left, top });
  }, [anchor, ref]);

  // the anchor looks hovered while its popover is open
  useEffect(() => {
    anchor?.classList.add("hov");
    return () => anchor?.classList.remove("hov");
  }, [anchor]);

  if (!anchor || !resolved || resolved.kind === "doc") return null;
  return (
    <div
      ref={box}
      className={`pop ${pos ? "show" : ""}`}
      role="dialog"
      aria-label="Source preview"
      style={{ left: pos?.left ?? -9999, top: pos?.top ?? -9999 }}
    >
      <PopoverBody
        r={resolved}
        onOpen={() => {
          hide(true);
          onOpen(ref!);
        }}
      />
    </div>
  );
}
