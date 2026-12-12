/**
 * Evidence charts: the spec of a ```chart block, its validation, number
 * formatting and the NexusRAG chart theme.
 *
 * The backend (research.validate_chart) validates and canonicalises every
 * block; the checks here mirror it so a block still streaming, or one from an
 * older message, never reaches a renderer half-formed.
 */

export const CHART_TYPES = [
  "bar", "hbar", "stacked", "line", "area", "pie", "donut",
  "waterfall", "slope", "scatter", "heatmap", "kpi",
] as const;
export type ChartType = (typeof CHART_TYPES)[number];

export interface ChartSeries {
  name: string;
  data: (number | null)[];
  /** x label from which the values are a projection (drawn dashed) */
  projected_from?: string;
}

export interface ChartAnnotation {
  /** line: reference value · event: marker at an x · range: shaded x span · point: callout on a value */
  type: "line" | "event" | "range" | "point";
  label: string;
  value?: number;
  x?: string;
  from?: string;
  to?: string;
  series?: string;
}

export interface KpiItem {
  label: string;
  value: number;
  unit?: string;
  delta?: number;
  delta_unit?: string;
  delta_label?: string;
  /** which direction is good for this measure (default up) */
  good?: "up" | "down";
  trend?: number[];
}

export interface ScatterPoint {
  label: string;
  x: number;
  y: number;
  group?: string;
  size?: number;
}

export interface ChartSpec {
  type: ChartType;
  /** the takeaway, written as a headline */
  title?: string;
  /** what is plotted: measure, unit, period */
  subtitle?: string;
  unit?: string;
  x: string[];
  series: ChartSeries[];
  /** an x label or a series name to emphasise; the rest goes gray */
  highlight?: string;
  annotations?: ChartAnnotation[];
  /** waterfall: the x labels that are totals, not changes */
  totals?: string[];
  points?: ScatterPoint[];
  x_label?: string;
  y_label?: string;
  x_unit?: string;
  items?: KpiItem[];
  sources?: string[];
}

const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const str = (v: unknown, max = 200) => (typeof v === "string" ? v.slice(0, max) : v == null ? "" : String(v).slice(0, max));

/** Parse and check a chart block. Returns null when it cannot be drawn. */
export function parseChartSpec(raw: string): ChartSpec | null {
  let s: Record<string, unknown>;
  try {
    s = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!s || typeof s !== "object" || !CHART_TYPES.includes(s.type as ChartType)) return null;
  const type = s.type as ChartType;
  const spec: ChartSpec = {
    type,
    title: str(s.title, 200) || undefined,
    subtitle: str(s.subtitle, 200) || undefined,
    unit: str(s.unit, 40) || undefined,
    x: [],
    series: [],
    highlight: str(s.highlight, 80) || undefined,
    sources: Array.isArray(s.sources) ? s.sources.map((v) => str(v, 16)).slice(0, 20) : undefined,
  };

  if (type === "kpi") {
    const items = Array.isArray(s.items) ? s.items : [];
    if (items.length < 1 || items.length > 6) return null;
    spec.items = [];
    for (const it of items as Record<string, unknown>[]) {
      if (!it || !isNum(it.value)) return null;
      spec.items.push({
        label: str(it.label, 60),
        value: it.value,
        unit: str(it.unit, 20) || undefined,
        delta: isNum(it.delta) ? it.delta : undefined,
        delta_unit: str(it.delta_unit, 12) || undefined,
        delta_label: str(it.delta_label, 40) || undefined,
        good: it.good === "down" ? "down" : "up",
        trend: Array.isArray(it.trend) && it.trend.every(isNum) && it.trend.length >= 2 ? (it.trend as number[]).slice(-40) : undefined,
      });
    }
    return spec;
  }

  if (type === "scatter") {
    const pts = Array.isArray(s.points) ? s.points : [];
    if (pts.length < 2 || pts.length > 300) return null;
    spec.points = [];
    for (const p of pts as Record<string, unknown>[]) {
      if (!p || !isNum(p.x) || !isNum(p.y)) return null;
      spec.points.push({
        label: str(p.label, 60), x: p.x, y: p.y,
        group: str(p.group, 40) || undefined,
        size: isNum(p.size) && p.size >= 0 ? p.size : undefined,
      });
    }
    spec.x_label = str(s.x_label, 60) || undefined;
    spec.y_label = str(s.y_label, 60) || undefined;
    spec.x_unit = str(s.x_unit, 20) || undefined;
    spec.annotations = parseAnnotations(s.annotations);
    return spec;
  }

  if (!Array.isArray(s.x) || s.x.length < 1 || s.x.length > 60) return null;
  if (!Array.isArray(s.series) || s.series.length < 1 || s.series.length > 12) return null;
  spec.x = s.x.map((v) => str(v, 60));
  for (const raw of s.series as Record<string, unknown>[]) {
    if (!raw || !Array.isArray(raw.data) || raw.data.length !== spec.x.length) return null;
    if (!raw.data.every((v) => v === null || isNum(v))) return null;
    const ser: ChartSeries = { name: str(raw.name, 60), data: raw.data as (number | null)[] };
    const pf = str(raw.projected_from, 60);
    if (pf && spec.x.includes(pf)) ser.projected_from = pf;
    spec.series.push(ser);
  }
  const n = spec.series.length;
  if ((type === "pie" || type === "donut" || type === "waterfall") && n !== 1) return null;
  if ((type === "pie" || type === "donut") && spec.series[0].data.some((v) => v !== null && v < 0)) return null;
  if (type === "slope" && spec.x.length !== 2) return null;
  if (type !== "heatmap" && type !== "slope" && n > 8) return null;
  if (type === "heatmap" && spec.x.length > 31) return null;
  if (type === "waterfall") {
    spec.totals = Array.isArray(s.totals) ? s.totals.map((v) => str(v, 60)).filter((v) => spec.x.includes(v)) : [];
  }
  spec.annotations = parseAnnotations(s.annotations);
  return spec;
}

function parseAnnotations(raw: unknown): ChartAnnotation[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const out: ChartAnnotation[] = [];
  for (const a of raw.slice(0, 8) as Record<string, unknown>[]) {
    if (!a || !["line", "event", "range", "point"].includes(a.type as string)) continue;
    const ann: ChartAnnotation = { type: a.type as ChartAnnotation["type"], label: str(a.label, 60) };
    if (ann.type === "line" && !isNum(a.value)) continue;
    if (ann.type === "line") ann.value = a.value as number;
    if (ann.type === "event" || ann.type === "point") {
      if (a.x == null) continue;
      ann.x = str(a.x, 60);
      ann.series = str(a.series, 60) || undefined;
    }
    if (ann.type === "range") {
      if (a.from == null || a.to == null) continue;
      ann.from = str(a.from, 60);
      ann.to = str(a.to, 60);
    }
    out.push(ann);
  }
  return out.length ? out : undefined;
}

// ---------------------------------------------------------------------------
// Numbers
// ---------------------------------------------------------------------------

const PERCENT_UNITS = new Set(["%", "pct", "percent", "pp", "pts", "điểm %"]);
export const isPercentUnit = (unit?: string) => !!unit && PERCENT_UNITS.has(unit.trim().toLowerCase());

/** Decimals the data itself carries (0–2), so labels never invent precision. */
export function dataDecimals(values: number[]): number {
  let d = 0;
  for (const v of values) {
    const s = String(v);
    const i = s.indexOf(".");
    if (i >= 0) d = Math.max(d, Math.min(2, s.length - i - 1));
  }
  return d;
}

export function fmtNumber(v: number, decimals = 2, compact = false): string {
  if (compact && Math.abs(v) >= 10000) {
    return new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(v);
  }
  // fixed decimals: a column of 40.0 / 40.4 reads as one measure, 40 / 40.4 does not
  return new Intl.NumberFormat(undefined, { maximumFractionDigits: decimals, minimumFractionDigits: decimals }).format(v);
}

/** A value with its unit: "38.4%", "311.5 M USD", "12.9K tỷ VNĐ". */
export function fmtValue(v: number | null | undefined, unit?: string, decimals = 2, compact = false): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const n = fmtNumber(v, decimals, compact);
  if (!unit) return n;
  const u = unit.trim();
  if (u === "%" || u.toLowerCase() === "pct" || u.toLowerCase() === "percent") return `${n}%`;
  if (u === "$" || u === "€" || u === "£") return `${v < 0 ? "−" : ""}${u}${fmtNumber(Math.abs(v), decimals, compact)}`;
  return `${n} ${u}`;
}

export function fmtSigned(v: number, unit?: string, decimals = 2): string {
  const s = fmtValue(Math.abs(v), unit, decimals);
  return v > 0 ? `+${s}` : v < 0 ? `−${s}` : s;
}

export function niceTicks(min: number, max: number, count = 4): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [0, 1];
  if (min === max) {
    if (min === 0) max = 1;
    else if (min > 0) min = 0;
    else max = 0;
  }
  const raw = (max - min) / count;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((st) => st >= raw) ?? raw;
  const ticks: number[] = [];
  const start = Math.floor(min / step + 1e-9) * step;
  for (let v = start; v <= max + step * 1e-6; v += step) ticks.push(+v.toFixed(10));
  if (ticks[ticks.length - 1] < max - 1e-9) ticks.push(+(ticks[ticks.length - 1] + step).toFixed(10));
  return ticks;
}

/** Approximate rendered width of a label (system sans at `size` px). */
export const textWidth = (s: string, size = 11) => s.length * size * 0.56;

// ---------------------------------------------------------------------------
// Theme — NexusRAG "Sage": brand-derived categorical hues, validated for
// colour-vision deficiency on the app's own card surfaces (adjacent pairs:
// all eight slots; all pairs: the first three), light and dark selected
// separately rather than flipped.
// ---------------------------------------------------------------------------

export interface ChartTheme {
  mode: "light" | "dark";
  series: string[];
  /** de-emphasis gray for context marks */
  muted: string;
  surface: string;
  ink: string;
  ink2: string;
  grid: string;
  axis: string;
  /** waterfall / slope polarity */
  up: string;
  down: string;
  total: string;
  /** delta text */
  good: string;
  bad: string;
  /** sequential sage ramp, low → high */
  seq: string[];
  /** label inside a filled mark */
  onFill: string;
}

export const THEMES: Record<"light" | "dark", ChartTheme> = {
  light: {
    mode: "light",
    series: ["#008a67", "#ea8a18", "#2971c6", "#db5392", "#734ac3", "#da4433", "#00b3c2", "#d1b72b"],
    muted: "#ced3ca",
    surface: "#fefefb",
    ink: "#131d17",
    ink2: "#4e6053",
    grid: "#e7e7df",
    axis: "#bfbeb4",
    up: "#008a67",
    down: "#da4433",
    total: "#3b4d41",
    good: "#067132",
    bad: "#ba2c25",
    seq: ["#e7f8f1", "#c6ebdc", "#9edac2", "#75c4a6", "#42ab88", "#00906c", "#007454", "#00573e"],
    onFill: "#ffffff",
  },
  dark: {
    mode: "dark",
    series: ["#00a57d", "#e17f08", "#468de5", "#e25a98", "#9b7be9", "#e9523f", "#27afbc", "#b49d12"],
    muted: "#424a44",
    surface: "#111813",
    ink: "#e6e5da",
    ink2: "#8e9d90",
    grid: "#202722",
    axis: "#3f4b43",
    up: "#00a57d",
    down: "#e9523f",
    total: "#bfbfb0",
    good: "#68ca80",
    bad: "#f9786a",
    seq: ["#12261f", "#143b2e", "#165440", "#166e54", "#168c6b", "#2fa984", "#5ec4a1", "#96dcc1"],
    onFill: "#ffffff",
  },
};

/** Relative luminance of a #rrggbb colour (0–1). */
export function luminance(hex: string): number {
  const c = hex.replace("#", "");
  const ch = [0, 2, 4].map((i) => parseInt(c.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4)));
  return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
}

/** White or near-black text on a fill, whichever reads. */
export const inkOn = (fill: string) => (luminance(fill) > 0.42 ? "#0b0f0c" : "#ffffff");

/** Interpolate the sequential ramp at t ∈ [0, 1]. */
export function seqColor(theme: ChartTheme, t: number): string {
  const ramp = theme.seq;
  const x = Math.max(0, Math.min(1, t)) * (ramp.length - 1);
  const i = Math.min(ramp.length - 2, Math.floor(x));
  const f = x - i;
  const a = ramp[i].slice(1);
  const b = ramp[i + 1].slice(1);
  const mix = [0, 2, 4].map((k) => Math.round(parseInt(a.slice(k, k + 2), 16) * (1 - f) + parseInt(b.slice(k, k + 2), 16) * f));
  return "#" + mix.map((v) => v.toString(16).padStart(2, "0")).join("");
}

// ---------------------------------------------------------------------------
// Table view / CSV
// ---------------------------------------------------------------------------

export function tableOf(spec: ChartSpec): { head: string[]; rows: (string | number | null)[][] } {
  if (spec.type === "kpi") {
    return {
      head: ["Measure", "Value", "Change", ""],
      rows: (spec.items ?? []).map((it) => [it.label, it.value, it.delta ?? null, it.delta_label ?? ""]),
    };
  }
  if (spec.type === "scatter") {
    const groups = (spec.points ?? []).some((p) => p.group);
    const sizes = (spec.points ?? []).some((p) => p.size !== undefined);
    return {
      head: ["", spec.x_label || "x", spec.y_label || "y", ...(groups ? ["Group"] : []), ...(sizes ? ["Size"] : [])],
      rows: (spec.points ?? []).map((p) => [p.label, p.x, p.y, ...(groups ? [p.group ?? ""] : []), ...(sizes ? [p.size ?? null] : [])]),
    };
  }
  if (spec.type === "heatmap" || spec.type === "slope") {
    return {
      head: ["", ...spec.x],
      rows: spec.series.map((s) => [s.name, ...s.data]),
    };
  }
  return {
    head: ["", ...spec.series.map((s) => s.name || spec.unit || "value")],
    rows: spec.x.map((label, r) => [label, ...spec.series.map((s) => s.data[r])]),
  };
}

export function toCsv(spec: ChartSpec): string {
  const { head, rows } = tableOf(spec);
  const cell = (v: string | number | null) => {
    if (v === null) return "";
    const s = String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [head, ...rows].map((r) => r.map(cell).join(",")).join("\n");
}

/** Decimals a tick step needs (0.25 → 2, 2.5 → 1, 50 → 0). */
export function tickDecimals(ticks: number[]): number {
  if (ticks.length < 2) return 0;
  const step = Math.abs(ticks[1] - ticks[0]);
  for (let d = 0; d <= 2; d++) if (Math.abs(Math.round(step * 10 ** d) - step * 10 ** d) < 1e-6) return d;
  return 2;
}
