import type { ReactNode } from "react";
import { type ChartSpec, type ChartTheme, textWidth } from "./model";

export const FONT = '"DM Sans", system-ui, -apple-system, "Segoe UI", sans-serif';

export interface BodyProps {
  spec: ChartSpec;
  theme: ChartTheme;
  width: number;
  large?: boolean;
  /** series indices the reader switched off in the legend */
  hidden: Set<number>;
}

/** A column with a 4px rounded data end and a square baseline end. */
export function roundedBar(x: number, top: number, w: number, h: number, up: boolean): string {
  const r = Math.min(4, w / 2, h);
  return up
    ? `M${x},${top + h}V${top + r}Q${x},${top} ${x + r},${top}H${x + w - r}Q${x + w},${top} ${x + w},${top + r}V${top + h}Z`
    : `M${x},${top}V${top + h - r}Q${x},${top + h} ${x + r},${top + h}H${x + w - r}Q${x + w},${top + h} ${x + w},${top + h - r}V${top}Z`;
}

/** A horizontal bar with a rounded data end (right when positive). */
export function roundedHBar(x: number, y: number, w: number, h: number, right: boolean): string {
  const r = Math.min(4, h / 2, w);
  return right
    ? `M${x},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h - r}Q${x + w},${y + h} ${x + w - r},${y + h}H${x}Z`
    : `M${x + w},${y}H${x + r}Q${x},${y} ${x},${y + r}V${y + h - r}Q${x},${y + h} ${x + r},${y + h}H${x + w}Z`;
}

/** Shorten a label to fit `max` px, with an ellipsis. */
export function clampLabel(label: string, max: number, size = 11): string {
  if (textWidth(label, size) <= max) return label;
  const chars = Math.max(1, Math.floor(max / (size * 0.56)) - 1);
  return label.slice(0, chars) + "…";
}

/** Split a label into at most two lines of `max` px. */
export function wrapLabel(label: string, max: number, size = 11): string[] {
  if (textWidth(label, size) <= max) return [label];
  const words = label.split(/\s+/);
  let first = "";
  let i = 0;
  while (i < words.length && textWidth((first ? first + " " : "") + words[i], size) <= max) {
    first = (first ? first + " " : "") + words[i];
    i++;
  }
  if (!first) return [clampLabel(label, max, size)];
  const rest = words.slice(i).join(" ");
  return rest ? [first, clampLabel(rest, max, size)] : [first];
}

/**
 * Nudge label positions apart (min gap) while keeping their order and the
 * [lo, hi] band. Returns the new positions in the input order.
 */
export function spreadLabels(ys: number[], gap: number, lo: number, hi: number): number[] {
  const order = ys.map((y, i) => ({ y, i })).sort((a, b) => a.y - b.y);
  const out = order.map((o) => o.y);
  for (let k = 1; k < out.length; k++) out[k] = Math.max(out[k], out[k - 1] + gap);
  const over = out.length ? out[out.length - 1] - hi : 0;
  if (over > 0) {
    out[out.length - 1] -= over;
    for (let k = out.length - 2; k >= 0; k--) out[k] = Math.min(out[k], out[k + 1] - gap);
  }
  if (out.length && out[0] < lo) {
    const shift = lo - out[0];
    for (let k = 0; k < out.length; k++) out[k] += shift;
  }
  const res = new Array<number>(ys.length);
  order.forEach((o, k) => (res[o.i] = out[k]));
  return res;
}

export function Tooltip({ x, y, width, theme, title, children }: {
  x: number; y: number; width: number; theme: ChartTheme; title?: string; children: ReactNode;
}) {
  const flip = x > width * 0.6;
  return (
    <div
      className="pointer-events-none absolute z-20 rounded-lg px-2.5 py-2 text-[11px] leading-snug shadow-xl"
      style={{
        left: x,
        top: y,
        transform: `translateX(${flip ? "calc(-100% - 12px)" : "12px"})`,
        background: theme.mode === "dark" ? "rgba(17,24,19,0.96)" : "rgba(254,254,251,0.97)",
        border: `1px solid ${theme.mode === "dark" ? "rgba(255,255,255,0.10)" : "rgba(11,11,11,0.10)"}`,
        color: theme.ink,
        backdropFilter: "blur(6px)",
        minWidth: 120,
        maxWidth: 280,
        fontFamily: FONT,
      }}
    >
      {title && <div style={{ fontWeight: 700, marginBottom: 4, color: theme.ink }}>{title}</div>}
      {children}
    </div>
  );
}

export function TipRow({ color, label, value, theme, strong }: {
  color: string; label: string; value: string; theme: ChartTheme; strong?: boolean;
}) {
  return (
    <div className="flex items-center gap-1.5 whitespace-nowrap">
      <span className="inline-block w-2 h-2 rounded-[2px] shrink-0" style={{ background: color }} />
      <span style={{ color: theme.ink2 }} className="truncate">{label}</span>
      <span className="ml-auto pl-3 tabular-nums" style={{ color: theme.ink, fontWeight: strong ? 700 : 600 }}>{value}</span>
    </div>
  );
}

/** An in-SVG legend row (so it is part of an exported image). */
export function SvgLegend({ items, x, y, theme, maxWidth }: {
  items: { label: string; color: string; shape?: "square" | "line" | "dash" }[];
  x: number; y: number; theme: ChartTheme; maxWidth: number;
}) {
  let cx = x;
  let cy = y;
  return (
    <g>
      {items.map((it, i) => {
        const w = textWidth(it.label, 10.5) + 24;
        if (cx + w > x + maxWidth && cx > x) {
          cx = x;
          cy += 16;
        }
        const node = (
          <g key={i} transform={`translate(${cx},${cy})`}>
            {it.shape === "line" || it.shape === "dash"
              ? <line x1={0} x2={12} y1={0} y2={0} stroke={it.color} strokeWidth={2.5} strokeDasharray={it.shape === "dash" ? "3 2" : undefined} />
              : <rect x={0} y={-5} width={10} height={10} rx={2} fill={it.color} />}
            <text x={16} y={0} dy="0.32em" fontSize={10.5} fill={theme.ink2}>{it.label}</text>
          </g>
        );
        cx += w;
        return node;
      })}
    </g>
  );
}
