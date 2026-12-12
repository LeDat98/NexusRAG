/** Context window meter by the composer (08 §10.7): a ring with the share
 *  used on the latest answer, and on click the split by part. */
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import { contextView, type ContextView } from "./context";
import type { ContextMeter as Meter } from "./types";
import { fmtTokens } from "./usage";
import { Ic, LEVEL, useLayer } from "./ui";

const WIDTH = 360;

function Ring({ percent, level }: { percent: number | null; level: ContextView["level"] }) {
  const r = 7;
  const c = 2 * Math.PI * r;
  const p = percent === null ? 0 : Math.min(100, Math.max(0, percent));
  return (
    <svg className={`ring ${level}`} width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
      <circle cx="9" cy="9" r={r} className="track" />
      {percent !== null && (
        <circle cx="9" cy="9" r={r} className="fill" strokeDasharray={`${(p / 100) * c} ${c}`} transform="rotate(-90 9 9)" />
      )}
    </svg>
  );
}

function Popover({ anchor, view, onClose }: { anchor: HTMLElement; view: ContextView; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  const [toolsOpen, setToolsOpen] = useState(false);
  useLayer(true, LEVEL.popover, onClose);

  useLayoutEffect(() => {
    const r = anchor.getBoundingClientRect();
    const h = ref.current?.offsetHeight ?? 0;
    const left = Math.max(8, Math.min(r.right - WIDTH, innerWidth - WIDTH - 8));
    let top = r.top - h - 6;
    if (top < 8) top = r.bottom + 6;
    setPos({ left, top });
    ref.current?.focus();
  }, [anchor, toolsOpen]);

  useEffect(() => {
    const down = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node) && !anchor.contains(e.target as Node)) onClose();
    };
    document.addEventListener("mousedown", down);
    return () => document.removeEventListener("mousedown", down);
  }, [anchor, onClose]);

  return (
    <div
      ref={ref}
      className="ctxpop"
      role="dialog"
      aria-label="Context window"
      tabIndex={-1}
      style={{ width: WIDTH, left: pos?.left ?? -9999, top: pos?.top ?? -9999 }}
    >
      <div className="ctxhd">
        <span className="ttl">Context window</span>
        <span className={`hl ${view.level}`}>{view.headline}</span>
      </div>
      <div className="ctxbar" role="img" aria-label={view.aria}>
        {view.segments.map((s) => (
          <span key={s.key} className={`seg k-${s.key}`} style={{ flexGrow: s.share, flexBasis: 0 }} />
        ))}
        {view.percent !== null && <span className="seg k-free" style={{ flexGrow: Math.max(0, 1 - view.segments.reduce((a, s) => a + s.share, 0)), flexBasis: 0 }} />}
      </div>
      <div className="ctxamt">
        {view.amount} · {view.model}
      </div>
      <table className="ctxrows">
        <caption className="sr-only">Context by part</caption>
        <tbody>
          {view.rows.map((r) => (
            <tr key={r.key} className={r.key === "free" ? "free" : undefined}>
              <th scope="row">
                <span className={`swatch k-${r.key}`} aria-hidden="true" />
                {r.label}
              </th>
              <td>{fmtTokens(r.tokens)}</td>
              <td className="p">{r.pct}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {view.toolCount > 0 && (
        <div className="ctxtools">
          <button className="tg" aria-expanded={toolsOpen} onClick={() => setToolsOpen(!toolsOpen)}>
            <span>Tools sent</span>
            <span className="n">{view.toolCount}</span>
            <span className="grow" />
            <span className="t3">{fmtTokens(view.tools.reduce((a, t) => a + t.tokens, 0))}</span>
            <Ic icon={ChevronDown} className={toolsOpen ? "up" : ""} />
          </button>
          {toolsOpen && (
            <ul>
              {view.tools.map((t) => (
                <li key={t.name}>
                  <span className={`swatch k-${t.kind}`} aria-hidden="true" />
                  <span className="mono nm">{t.name}</span>
                  <span className="t3">≈{fmtTokens(t.tokens)}</span>
                </li>
              ))}
              {view.toolCount > view.tools.length && (
                <li className="t3">and {view.toolCount - view.tools.length} smaller tools</li>
              )}
            </ul>
          )}
        </div>
      )}
      <ul className="ctxnotes">
        {view.notes.map((n, i) => (
          <li key={i} className={n.tone}>
            {n.text}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ContextMeterButton({ ctx }: { ctx?: Meter }) {
  const [el, setEl] = useState<HTMLElement | null>(null);
  if (!ctx) return null;
  const view = contextView(ctx);
  return (
    <>
      <button
        className={`btn ghost ctxm ${view.level}`}
        aria-haspopup="dialog"
        aria-expanded={!!el}
        aria-label={view.aria}
        title="Context window"
        onClick={(e) => setEl(el ? null : e.currentTarget)}
      >
        <Ring percent={view.percent} level={view.level} />
        <span className="v">{view.short}</span>
      </button>
      {el && <Popover anchor={el} view={view} onClose={() => setEl(null)} />}
    </>
  );
}
