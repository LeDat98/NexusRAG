/**
 * ChartBlock — an "evidence chart" drawn from a ```chart block in an answer.
 *
 * Every chart is an evidence object: a headline that states the takeaway, a
 * provenance line (computed with code, from N documents, from the web), the
 * cited sources as clickable chips, and the numbers one click away (table,
 * CSV, PNG). Analyst forms — bridge, slope, ranking, scatter, heatmap, KPI —
 * sit beside the usual columns and lines, with emphasis, projections and
 * annotations written by the model.
 */
import { memo, type ReactNode, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  BarChart3, Check, ClipboardCopy, Cpu, Download, FileText, Globe, Maximize2, Table2, X,
} from "lucide-react";
import { useThemeStore } from "@/stores/useThemeStore";
import type { ChatSourceChunk } from "@/types";
import {
  type ChartSpec, type ChartTheme, THEMES, dataDecimals, fmtValue, tableOf, toCsv,
} from "./charts/model";
import { CartesianChart } from "./charts/cartesian";
import {
  DonutChart, HBarChart, HeatmapChart, KpiTiles, ScatterChart, SlopeChart, WaterfallChart,
} from "./charts/analytic";
import { FONT } from "./charts/shared";

export { parseChartSpec } from "./charts/model";
export type { ChartSpec } from "./charts/model";

const KIND: Record<ChartSpec["type"], string> = {
  bar: "Comparison", hbar: "Ranking", stacked: "Composition", line: "Trend", area: "Trend",
  pie: "Share", donut: "Share", waterfall: "Bridge", slope: "Change", scatter: "Relationship",
  heatmap: "Matrix", kpi: "Key figures",
};

const LEGEND_TYPES = new Set(["bar", "stacked", "line", "area", "hbar"]);

function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(560);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setWidth(Math.max(240, Math.floor(el.clientWidth)));
    const ro = new ResizeObserver((entries) => {
      const w = Math.floor(entries[0].contentRect.width);
      if (w > 0) setWidth(Math.max(240, w));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, width];
}

function ChartBody({ spec, theme, width, large, hidden }: {
  spec: ChartSpec; theme: ChartTheme; width: number; large?: boolean; hidden: Set<number>;
}) {
  const props = { spec, theme, width, large, hidden };
  switch (spec.type) {
    case "hbar": return <HBarChart {...props} />;
    case "waterfall": return <WaterfallChart {...props} />;
    case "slope": return <SlopeChart {...props} />;
    case "scatter": return <ScatterChart {...props} />;
    case "heatmap": return <HeatmapChart {...props} />;
    case "pie":
    case "donut": return <DonutChart {...props} />;
    case "kpi": return <KpiTiles {...props} />;
    default: return <CartesianChart {...props} />;
  }
}

function DataTable({ spec, theme }: { spec: ChartSpec; theme: ChartTheme }) {
  const { head, rows } = tableOf(spec);
  const nums = rows.flatMap((r) => r.filter((v): v is number => typeof v === "number"));
  const dec = dataDecimals(nums);
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[11.5px]" style={{ fontFamily: FONT }}>
        <thead>
          <tr style={{ color: theme.ink2 }}>
            {head.map((h, i) => (
              <th key={i} className={`font-semibold py-1.5 px-2 ${i === 0 ? "text-left" : "text-right"}`}
                style={{ borderBottom: `1px solid ${theme.axis}` }}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, ri) => (
            <tr key={ri} style={{ background: r[0] === spec.highlight ? `${theme.series[0]}14` : undefined }}>
              {r.map((v, ci) => (
                <td key={ci} className={`py-1 px-2 ${ci === 0 ? "text-left" : "text-right tabular-nums"}`}
                  style={{ color: ci === 0 ? theme.ink2 : theme.ink, borderBottom: `1px solid ${theme.grid}` }}>
                  {typeof v === "number" ? fmtValue(v, undefined, dec) : v === null ? "—" : v}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Export
// ---------------------------------------------------------------------------
const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

async function exportPng(root: HTMLElement, spec: ChartSpec, theme: ChartTheme,
  legend: { label: string; color: string }[], sourceLabel: string) {
  const svg = root.querySelector("svg[data-nx-chart]") as SVGSVGElement | null;
  if (!svg) return;
  const w = svg.width.baseVal.value;
  const h = svg.height.baseVal.value;
  const pad = 22;
  let yy = pad;
  const head: string[] = [];
  if (spec.title) {
    head.push(`<text x="${pad}" y="${yy + 14}" font-size="16" font-weight="700" fill="${theme.ink}">${esc(spec.title)}</text>`);
    yy += 24;
  }
  const sub = spec.subtitle || spec.unit;
  if (sub) {
    head.push(`<text x="${pad}" y="${yy + 10}" font-size="12" fill="${theme.ink2}">${esc(sub)}</text>`);
    yy += 20;
  }
  if (legend.length) {
    let lx = pad;
    for (const it of legend) {
      head.push(`<rect x="${lx}" y="${yy + 2}" width="10" height="10" rx="2" fill="${it.color}"/>` +
        `<text x="${lx + 15}" y="${yy + 11}" font-size="11" fill="${theme.ink2}">${esc(it.label)}</text>`);
      lx += it.label.length * 6.2 + 34;
    }
    yy += 20;
  }
  yy += 6;
  const inner = new XMLSerializer().serializeToString(svg);
  const W = w + pad * 2;
  const H = yy + h + 34;
  const foot = `<text x="${pad}" y="${H - 14}" font-size="10.5" fill="${theme.ink2}">${esc(sourceLabel)}</text>` +
    `<text x="${W - pad}" y="${H - 14}" font-size="10.5" text-anchor="end" font-weight="700" fill="${theme.series[0]}">NexusRAG</text>`;
  const doc = `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" font-family='${FONT}'>` +
    `<rect width="${W}" height="${H}" rx="14" fill="${theme.surface}"/>` +
    `<rect x="0" y="0" width="${W}" height="3" fill="${theme.series[0]}"/>` +
    head.join("") + `<g transform="translate(${pad},${yy})">${inner}</g>` + foot + `</svg>`;
  const url = URL.createObjectURL(new Blob([doc], { type: "image/svg+xml;charset=utf-8" }));
  try {
    const img = new Image();
    await new Promise<void>((resolve, reject) => {
      img.onload = () => resolve();
      img.onerror = () => reject(new Error("render failed"));
      img.src = url;
    });
    const scale = 2;
    const canvas = document.createElement("canvas");
    canvas.width = W * scale;
    canvas.height = H * scale;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.scale(scale, scale);
    ctx.drawImage(img, 0, 0);
    const blob = await new Promise<Blob | null>((r) => canvas.toBlob(r, "image/png"));
    if (!blob) return;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${(spec.title || "chart").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").slice(0, 60) || "chart"}.png`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  } finally {
    URL.revokeObjectURL(url);
  }
}

// ---------------------------------------------------------------------------
// Frame
// ---------------------------------------------------------------------------
export interface ChartBlockProps {
  spec: ChartSpec;
  /** look up a citation id among the answer's sources */
  resolveSource?: (id: string) => ChatSourceChunk | undefined;
  /** render a citation chip (clickable, opens the source) */
  renderSource?: (id: string) => ReactNode;
}

function Provenance({ spec, resolveSource, theme }: Pick<ChartBlockProps, "spec" | "resolveSource"> & { theme: ChartTheme }) {
  const ids = spec.sources ?? [];
  const resolved = ids.map((id) => resolveSource?.(id)).filter((s): s is ChatSourceChunk => !!s);
  const computed = resolved.some((s) => s.source_type === "data");
  const web = resolved.filter((s) => s.source_type === "web").length;
  const docs = new Set(resolved.filter((s) => !["data", "web"].includes(s.source_type || "")).map((s) => s.document_id)).size;
  const chip = (icon: ReactNode, text: string, color: string, title: string) => (
    <span className="inline-flex items-center gap-1 rounded-full px-1.5 py-[1px] text-[10px] font-semibold tracking-wide"
      style={{ color, background: `${color}1f` }} title={title}>
      {icon}{text}
    </span>
  );
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="text-[10px] font-bold uppercase tracking-[0.12em]" style={{ color: theme.series[0] }}>{KIND[spec.type]}</span>
      {computed && chip(<Cpu className="w-2.5 h-2.5" />, "Computed with Python", theme.series[1],
        "The numbers were calculated by code over the source spreadsheet, not read off the text")}
      {docs > 0 && chip(<FileText className="w-2.5 h-2.5" />, `${docs} document${docs > 1 ? "s" : ""}`, theme.series[0], "Cited documents")}
      {web > 0 && chip(<Globe className="w-2.5 h-2.5" />, `${web} web source${web > 1 ? "s" : ""}`, theme.series[2], "Cited web pages")}
      {ids.length > 0 && resolved.length === 0 && (
        <span className="text-[10px]" style={{ color: theme.ink2 }}>{ids.length} source{ids.length > 1 ? "s" : ""}</span>
      )}
      {ids.length === 0 && (
        <span className="text-[10px] italic" style={{ color: theme.ink2 }}>No source cited</span>
      )}
    </div>
  );
}

function ChartFrame({ spec, resolveSource, renderSource, large, onExpand }: ChartBlockProps & {
  large?: boolean; onExpand?: () => void;
}) {
  const mode = useThemeStore((s) => s.theme);
  const theme = THEMES[mode === "dark" ? "dark" : "light"];
  const [ref, width] = useWidth<HTMLDivElement>();
  const figRef = useRef<HTMLElement>(null);
  const [showTable, setShowTable] = useState(false);
  const [hidden, setHidden] = useState<Set<number>>(() => new Set());
  const [copied, setCopied] = useState(false);
  const legend = useMemo(() => (LEGEND_TYPES.has(spec.type) && spec.series.length > 1 ? spec.series : []), [spec]);
  const hl = spec.highlight ? spec.series.findIndex((s) => s.name === spec.highlight) : -1;
  const legendColor = (i: number) => (hl >= 0 && i !== hl ? theme.muted : theme.series[i % theme.series.length]);
  const isLine = spec.type === "line" || spec.type === "area";

  const toggle = (i: number) => setHidden((prev) => {
    const next = new Set(prev);
    if (next.has(i)) next.delete(i);
    else if (next.size < spec.series.length - 1) next.add(i);
    return next;
  });
  const copyCsv = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(toCsv(spec));
      setCopied(true);
      setTimeout(() => setCopied(false), 1400);
    } catch {
      /* clipboard unavailable */
    }
  }, [spec]);
  const png = () => {
    if (!figRef.current) return;
    const src = (spec.sources ?? []).map((id) => {
      const s = resolveSource?.(id);
      if (!s) return `[${id}]`;
      if (s.source_type === "web" && s.url) {
        try { return new URL(s.url).hostname.replace(/^www\./, ""); } catch { return s.url; }
      }
      return s.title || `[${id}]`;
    });
    void exportPng(figRef.current, spec, theme,
      legend.map((s, i) => ({ label: s.name, color: legendColor(i) })).filter((_, i) => !hidden.has(i)),
      src.length ? `Sources: ${[...new Set(src)].join(" · ")}` : "");
  };

  const btn = "p-1.5 rounded-md transition-colors hover:bg-black/5 dark:hover:bg-white/10";
  return (
    <figure ref={figRef} className="relative my-4 rounded-xl border not-prose whitespace-normal overflow-hidden"
      style={{ background: theme.surface, borderColor: theme.mode === "dark" ? "rgba(255,255,255,0.08)" : "rgba(11,11,11,0.09)", fontFamily: FONT }}>
      <div className="h-[3px]" style={{ background: `linear-gradient(90deg, ${theme.series[0]}, ${theme.series[0]}00 70%)` }} />
      <div className={large ? "px-6 pt-5 pb-4" : "px-4 pt-3 pb-3"}>
        <div className="flex items-start gap-3">
          <figcaption className="flex-1 min-w-0">
            <Provenance spec={spec} resolveSource={resolveSource} theme={theme} />
            {spec.title && (
              <div className={`${large ? "text-[19px]" : "text-[14.5px]"} font-bold leading-snug mt-1`} style={{ color: theme.ink }}>
                {spec.title}
              </div>
            )}
            {(spec.subtitle || spec.unit) && (
              <div className="text-[11.5px] mt-0.5" style={{ color: theme.ink2 }}>{spec.subtitle || spec.unit}</div>
            )}
          </figcaption>
          <div className="flex items-center gap-0.5 shrink-0 -mr-1" style={{ color: theme.ink2 }}>
            {spec.type !== "kpi" && (
              <button className={btn} onClick={() => setShowTable((v) => !v)} title={showTable ? "Show chart" : "Show the numbers"}>
                {showTable ? <BarChart3 className="w-3.5 h-3.5" /> : <Table2 className="w-3.5 h-3.5" />}
              </button>
            )}
            <button className={btn} onClick={copyCsv} title="Copy data as CSV">
              {copied ? <Check className="w-3.5 h-3.5" style={{ color: theme.good }} /> : <ClipboardCopy className="w-3.5 h-3.5" />}
            </button>
            {spec.type !== "kpi" && !showTable && (
              <button className={btn} onClick={png} title="Download as image (PNG)"><Download className="w-3.5 h-3.5" /></button>
            )}
            {onExpand && (
              <button className={btn} onClick={onExpand} title="Expand"><Maximize2 className="w-3.5 h-3.5" /></button>
            )}
          </div>
        </div>
        {legend.length > 0 && !showTable && (
          <div className="flex flex-wrap gap-x-3.5 gap-y-1 mt-2.5">
            {legend.map((s, i) => (
              <button key={i} onClick={() => toggle(i)} className="flex items-center gap-1.5 text-[11px] transition-opacity"
                style={{ color: theme.ink2, opacity: hidden.has(i) ? 0.4 : 1 }}
                title={hidden.has(i) ? `Show ${s.name}` : `Hide ${s.name}`}>
                {isLine
                  ? <svg width="14" height="8" aria-hidden><line x1="0" x2="14" y1="4" y2="4" stroke={legendColor(i)} strokeWidth="2.5" strokeLinecap="round" /></svg>
                  : <span className="inline-block w-2.5 h-2.5 rounded-[3px]" style={{ background: legendColor(i) }} />}
                <span style={{ textDecoration: hidden.has(i) ? "line-through" : undefined, fontWeight: hl === i ? 700 : 500 }}>{s.name}</span>
                {s.projected_from && <span className="text-[10px] italic">(proj. from {s.projected_from})</span>}
              </button>
            ))}
          </div>
        )}
        <div ref={ref} className="mt-2.5">
          {showTable ? <DataTable spec={spec} theme={theme} /> : <ChartBody spec={spec} theme={theme} width={width} large={large} hidden={hidden} />}
        </div>
        {(spec.sources?.length ?? 0) > 0 && (
          <div className="flex flex-wrap items-center gap-x-1 gap-y-1 mt-2.5 pt-2 text-[10.5px]"
            style={{ borderTop: `1px solid ${theme.grid}`, color: theme.ink2 }}>
            <span className="font-semibold mr-1">Sources</span>
            {spec.sources!.map((id) => (
              <span key={id}>{renderSource ? renderSource(id) : <code className="text-[10px]">[{id}]</code>}</span>
            ))}
          </div>
        )}
      </div>
    </figure>
  );
}

export const ChartBlock = memo(function ChartBlock(props: ChartBlockProps) {
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setExpanded(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [expanded]);
  return (
    <>
      <ChartFrame {...props} onExpand={() => setExpanded(true)} />
      {expanded && createPortal(
        <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/55 backdrop-blur-sm p-4"
          onClick={() => setExpanded(false)}>
          <div className="relative w-[min(1100px,94vw)] max-h-[92vh] overflow-visible" onClick={(e) => e.stopPropagation()}>
            <button onClick={() => setExpanded(false)} title="Close (Esc)"
              className="absolute -right-3 -top-3 z-10 p-1.5 rounded-full bg-neutral-900/80 hover:bg-neutral-900 text-white shadow-lg">
              <X className="w-4 h-4" />
            </button>
            <div className="max-h-[92vh] overflow-auto rounded-xl"><ChartFrame {...props} large /></div>
          </div>
        </div>,
        document.body,
      )}
    </>
  );
});
