/**
 * ChartBlock — draws a ```chart block from an answer (bar / line / area / pie).
 *
 * The spec is produced by the model from cited source numbers and validated by
 * the backend (research.validate_chart); it is validated again here, and an
 * invalid or still-streaming block falls back to its raw text.
 *
 * Colors: the validated reference categorical palette, fixed order, with
 * separate light and dark steps. Hover shows the values; a table view is one
 * click away.
 */
import { memo, useMemo, useState } from "react";
import { BarChart3, Table2 } from "lucide-react";
import { useThemeStore } from "@/stores/useThemeStore";
import { cn } from "@/lib/utils";

export interface ChartSpec {
  type: "bar" | "line" | "area" | "pie";
  title?: string;
  unit?: string;
  x: string[];
  series: { name: string; data: (number | null)[] }[];
  sources?: string[];
}

const PALETTE = {
  light: ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
  dark: ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
};

export function parseChartSpec(raw: string): ChartSpec | null {
  let spec: unknown;
  try {
    spec = JSON.parse(raw);
  } catch {
    return null;
  }
  const s = spec as ChartSpec;
  if (!s || !["bar", "line", "area", "pie"].includes(s.type)) return null;
  if (!Array.isArray(s.x) || s.x.length < 1 || s.x.length > 60) return null;
  if (!Array.isArray(s.series) || s.series.length < 1 || s.series.length > 8) return null;
  for (const ser of s.series) {
    if (!ser || !Array.isArray(ser.data) || ser.data.length !== s.x.length) return null;
    if (!ser.data.every((v) => v === null || (typeof v === "number" && Number.isFinite(v)))) return null;
  }
  if (s.type === "pie" && s.series.length !== 1) return null;
  return s;
}

const fmt = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 });
const fmtCompact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });

function niceTicks(min: number, max: number, count = 4): number[] {
  if (min === max) max = min + 1;
  const raw = (max - min) / count;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const ticks: number[] = [];
  for (let v = Math.floor(min / step) * step; v <= max + step * 0.001; v += step) ticks.push(+v.toFixed(10));
  if (ticks[ticks.length - 1] < max) ticks.push(ticks[ticks.length - 1] + step);
  return ticks;
}

// Geometry (viewBox units)
const W = 560;
const H = 240;
const M = { top: 12, right: 12, bottom: 34, left: 48 };
const PW = W - M.left - M.right;
const PH = H - M.top - M.bottom;

function CartesianChart({ spec, colors }: { spec: ChartSpec; colors: string[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const values = spec.series.flatMap((s) => s.data.filter((v): v is number => v !== null));
  const lo = Math.min(0, ...values);
  const hi = Math.max(0, ...values);
  const ticks = niceTicks(lo, hi);
  const y0 = ticks[0];
  const y1 = ticks[ticks.length - 1];
  const y = (v: number) => M.top + PH - ((v - y0) / (y1 - y0)) * PH;
  const n = spec.x.length;
  const band = PW / n;
  const cx = (i: number) => M.left + band * (i + 0.5);
  const labelEvery = Math.ceil(n / 10);

  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-auto" role="img" aria-label={spec.title || "chart"}>
        {/* grid + y axis */}
        {ticks.map((t) => (
          <g key={t}>
            <line x1={M.left} x2={W - M.right} y1={y(t)} y2={y(t)}
              className={t === 0 ? "stroke-muted-foreground/50" : "stroke-border/60"} strokeWidth={1} />
            <text x={M.left - 6} y={y(t)} dy="0.32em" textAnchor="end" className="fill-muted-foreground text-[10px]">
              {fmtCompact.format(t)}
            </text>
          </g>
        ))}
        {/* x labels */}
        {spec.x.map((label, i) =>
          i % labelEvery === 0 ? (
            <text key={i} x={cx(i)} y={H - M.bottom + 16} textAnchor="middle" className="fill-muted-foreground text-[10px]">
              {label.length > 14 ? label.slice(0, 13) + "…" : label}
            </text>
          ) : null,
        )}
        {/* hover band */}
        {hover !== null && (
          <rect x={M.left + band * hover} y={M.top} width={band} height={PH} className="fill-foreground/5" />
        )}
        {spec.type === "bar"
          ? spec.series.map((s, si) => {
              const groupW = Math.min(band * 0.72, 28 * spec.series.length);
              const barW = groupW / spec.series.length;
              return s.data.map((v, i) => {
                if (v === null) return null;
                const x = cx(i) - groupW / 2 + barW * si + 1; // 2px gap between adjacent bars
                const w = Math.max(barW - 2, 1);
                const top = y(Math.max(v, 0));
                const h = Math.max(Math.abs(y(v) - y(0)), 1);
                const r = Math.min(4, w / 2, h);
                // rounded at the data end, square at the baseline
                const d = v >= 0
                  ? `M${x},${top + h} V${top + r} Q${x},${top} ${x + r},${top} H${x + w - r} Q${x + w},${top} ${x + w},${top + r} V${top + h} Z`
                  : `M${x},${top} V${top + h - r} Q${x},${top + h} ${x + r},${top + h} H${x + w - r} Q${x + w},${top + h} ${x + w},${top + h - r} V${top} Z`;
                return <path key={`${si}-${i}`} d={d} fill={colors[si]} />;
              });
            })
          : spec.series.map((s, si) => {
              const pts = s.data.map((v, i) => (v === null ? null : [cx(i), y(v)] as const));
              const segs: string[] = [];
              let cur = "";
              pts.forEach((p) => {
                if (!p) {
                  if (cur) segs.push(cur);
                  cur = "";
                } else cur += `${cur ? "L" : "M"}${p[0]},${p[1]}`;
              });
              if (cur) segs.push(cur);
              return (
                <g key={si}>
                  {spec.type === "area" && spec.series.length === 1 &&
                    segs.map((seg, k) => {
                      const xs = [...seg.matchAll(/[ML]([\d.]+),/g)].map((m) => +m[1]);
                      return (
                        <path key={k} d={`${seg}L${xs[xs.length - 1]},${y(Math.max(y0, 0))}L${xs[0]},${y(Math.max(y0, 0))}Z`}
                          fill={colors[si]} fillOpacity={0.18} />
                      );
                    })}
                  {segs.map((seg, k) => (
                    <path key={k} d={seg} fill="none" stroke={colors[si]} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
                  ))}
                  {hover !== null && pts[hover] && (
                    <circle cx={pts[hover]![0]} cy={pts[hover]![1]} r={4} fill={colors[si]}
                      className="stroke-card" strokeWidth={2} />
                  )}
                </g>
              );
            })}
        {/* hit targets: one per category, full height */}
        {spec.x.map((_, i) => (
          <rect key={i} x={M.left + band * i} y={M.top} width={band} height={PH} fill="transparent"
            onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} />
        ))}
      </svg>
      {hover !== null && (
        <div
          className="pointer-events-none absolute top-1 z-10 rounded-md border border-border bg-card px-2 py-1.5 text-[11px] shadow-lg"
          style={{ left: `${((cx(hover) / W) * 100).toFixed(1)}%`, transform: `translateX(${hover > n / 2 ? "-105%" : "5%"})` }}
        >
          <div className="font-medium text-foreground mb-0.5">{spec.x[hover]}</div>
          {spec.series.map((s, si) => (
            <div key={si} className="flex items-center gap-1.5 text-muted-foreground whitespace-nowrap">
              <span className="inline-block w-2 h-2 rounded-sm" style={{ background: colors[si] }} />
              {s.name && <span>{s.name}:</span>}
              <span className="text-foreground tabular-nums">
                {s.data[hover] === null ? "—" : fmt.format(s.data[hover] as number)}
                {spec.unit ? ` ${spec.unit}` : ""}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function PieChart({ spec, colors }: { spec: ChartSpec; colors: string[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const data = spec.series[0].data.map((v) => Math.max(v ?? 0, 0));
  const total = data.reduce((a, b) => a + b, 0) || 1;
  // Past eight slices the hues would repeat: fold the rest into "Other".
  const items = data.map((v, i) => ({ label: spec.x[i], v })).sort((a, b) => b.v - a.v);
  const shown = items.length > 8 ? [...items.slice(0, 7), { label: "Other", v: items.slice(7).reduce((a, b) => a + b.v, 0) }] : items;
  const R = 90;
  const r = 52;
  let angle = -Math.PI / 2;
  const arcs = shown.map((it) => {
    const a0 = angle;
    const a1 = angle + (it.v / total) * Math.PI * 2;
    angle = a1;
    const large = a1 - a0 > Math.PI ? 1 : 0;
    const p = (rad: number, a: number) => `${100 + rad * Math.cos(a)},${100 + rad * Math.sin(a)}`;
    const d = shown.length === 1
      ? `M${p(R, 0)} A${R},${R} 0 1 1 ${p(R, Math.PI)} A${R},${R} 0 1 1 ${p(R, 0)} M${p(r, 0)} A${r},${r} 0 1 0 ${p(r, Math.PI)} A${r},${r} 0 1 0 ${p(r, 0)}Z`
      : `M${p(R, a0)} A${R},${R} 0 ${large} 1 ${p(R, a1)} L${p(r, a1)} A${r},${r} 0 ${large} 0 ${p(r, a0)}Z`;
    return { ...it, d };
  });
  return (
    <div className="flex items-center gap-4 flex-wrap">
      <svg viewBox="0 0 200 200" className="w-40 h-40 shrink-0" role="img" aria-label={spec.title || "chart"}>
        {arcs.map((a, i) => (
          <path key={i} d={a.d} fill={colors[i]} fillRule="evenodd" className="stroke-card" strokeWidth={2}
            opacity={hover === null || hover === i ? 1 : 0.45}
            onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} />
        ))}
        {hover !== null && (
          <text x={100} y={100} textAnchor="middle" dy="0.32em" className="fill-foreground text-[14px] font-semibold">
            {((arcs[hover].v / total) * 100).toFixed(1)}%
          </text>
        )}
      </svg>
      <ul className="text-[11px] space-y-1 min-w-0">
        {arcs.map((a, i) => (
          <li key={i} className="flex items-center gap-1.5 text-muted-foreground"
            onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
            <span className="inline-block w-2.5 h-2.5 rounded-sm shrink-0" style={{ background: colors[i] }} />
            <span className="truncate">{a.label}</span>
            <span className="text-foreground tabular-nums ml-auto pl-2">
              {fmt.format(a.v)}{spec.unit ? ` ${spec.unit}` : ""} · {((a.v / total) * 100).toFixed(1)}%
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function DataTable({ spec }: { spec: ChartSpec }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[11px]">
        <thead>
          <tr className="text-muted-foreground">
            <th className="text-left font-medium py-1 pr-3"></th>
            {spec.series.map((s, i) => (
              <th key={i} className="text-right font-medium py-1 px-2">{s.name || spec.unit || "value"}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {spec.x.map((label, r) => (
            <tr key={r} className="border-t border-border/50">
              <td className="py-1 pr-3 text-muted-foreground">{label}</td>
              {spec.series.map((s, i) => (
                <td key={i} className="py-1 px-2 text-right tabular-nums text-foreground">
                  {s.data[r] === null ? "—" : fmt.format(s.data[r] as number)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export const ChartBlock = memo(function ChartBlock({ spec }: { spec: ChartSpec }) {
  const theme = useThemeStore((s) => s.theme);
  const colors = theme === "dark" ? PALETTE.dark : PALETTE.light;
  const [showTable, setShowTable] = useState(false);
  const legend = useMemo(() => (spec.type !== "pie" && spec.series.length > 1 ? spec.series : []), [spec]);

  return (
    <figure className="my-3 rounded-lg border border-border bg-card/60 p-3 not-prose whitespace-normal font-sans">
      <div className="flex items-start gap-2 mb-2">
        <figcaption className="flex-1 min-w-0">
          {spec.title && <div className="text-[12px] font-semibold text-foreground">{spec.title}</div>}
          {spec.unit && <div className="text-[10px] text-muted-foreground">{spec.unit}</div>}
        </figcaption>
        <button
          onClick={() => setShowTable((v) => !v)}
          className="p-1 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
          title={showTable ? "Show chart" : "Show data table"}
        >
          {showTable ? <BarChart3 className="w-3.5 h-3.5" /> : <Table2 className="w-3.5 h-3.5" />}
        </button>
      </div>
      {legend.length > 0 && !showTable && (
        <div className="flex flex-wrap gap-x-3 gap-y-1 mb-1.5">
          {legend.map((s, i) => (
            <span key={i} className="flex items-center gap-1 text-[10px] text-muted-foreground">
              <span className={cn("inline-block w-2.5 rounded-sm", spec.type === "bar" ? "h-2.5" : "h-0.5")}
                style={{ background: colors[i] }} />
              {s.name}
            </span>
          ))}
        </div>
      )}
      {showTable ? (
        <DataTable spec={spec} />
      ) : spec.type === "pie" ? (
        <PieChart spec={spec} colors={colors} />
      ) : (
        <CartesianChart spec={spec} colors={colors} />
      )}
      {spec.sources && spec.sources.length > 0 && (
        <div className="mt-1.5 text-[10px] text-muted-foreground">
          Source: {spec.sources.map((s) => `[${s}]`).join(" ")}
        </div>
      )}
    </figure>
  );
});
