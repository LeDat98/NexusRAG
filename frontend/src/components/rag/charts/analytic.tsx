/**
 * Analyst forms: ranked bars, waterfall (bridge), slope, scatter / bubble,
 * heatmap, donut and KPI tiles.
 */
import { type ReactElement, useMemo, useState } from "react";
import {
  dataDecimals, fmtSigned, fmtValue, inkOn, isPercentUnit, niceTicks, seqColor, textWidth, tickDecimals,
} from "./model";
import {
  type BodyProps, FONT, SvgLegend, TipRow, Tooltip, clampLabel, roundedBar, roundedHBar, spreadLabels, wrapLabel,
} from "./shared";

const svgProps = (width: number, height: number, label: string) => ({
  width, height, viewBox: `0 0 ${width} ${height}`, role: "img" as const, "data-nx-chart": true,
  "aria-label": label || "chart", style: { fontFamily: FONT, display: "block" as const },
});
const aria = (b: BodyProps) => [b.spec.title, b.spec.subtitle].filter(Boolean).join(" — ");

// ---------------------------------------------------------------------------
// Ranked horizontal bars
// ---------------------------------------------------------------------------
export function HBarChart(props: BodyProps) {
  const { spec, theme, width, hidden } = props;
  const [hover, setHover] = useState<number | null>(null);
  const visible = spec.series.map((s, i) => ({ s, i })).filter(({ i }) => !hidden.has(i));
  const values = visible.flatMap(({ s }) => s.data.filter((v): v is number => v !== null));
  const decimals = dataDecimals(values);
  const pct = isPercentUnit(spec.unit);
  const k = Math.max(visible.length, 1);
  const barH = k === 1 ? 18 : Math.max(8, Math.min(14, 30 / k));
  const fullLabelW = Math.max(...spec.x.map((l) => textWidth(l, 11))) + 14;
  // Narrow: the name goes on its own line above the bar instead of being cut.
  const stackedNames = fullLabelW > width * 0.36 && width < 560;
  const nameH = stackedNames ? 16 : 0;
  const rowH = barH * k + 2 * (k - 1) + 14 + nameH;
  const labelW = stackedNames ? 0 : Math.min(width * 0.36, fullLabelW);
  const valW = Math.max(...values.map((v) => textWidth(fmtValue(v, pct ? "%" : undefined, decimals), 10.5))) + 12;
  const top = 8;
  const height = top + rowH * spec.x.length + 6;
  const lo = Math.min(0, ...values);
  const hi = Math.max(0, ...values);
  const plotL = labelW;
  const plotW = Math.max(width - labelW - valW - (lo < 0 ? valW : 0), 40);
  const x0 = plotL + (lo < 0 ? valW : 0);
  const sx = (v: number) => x0 + ((v - lo) / (hi - lo || 1)) * plotW;
  const hlX = spec.highlight ? spec.x.indexOf(spec.highlight) : -1;
  const hlS = spec.highlight ? spec.series.findIndex((s) => s.name === spec.highlight) : -1;
  const colorOf = (si: number, i: number) => {
    const base = theme.series[si % theme.series.length];
    if (hlS >= 0) return si === hlS ? base : theme.muted;
    if (hlX >= 0) return i === hlX ? base : theme.muted;
    return base;
  };
  const lineAnn = (spec.annotations ?? []).filter((a) => a.type === "line" && a.value !== undefined && a.value >= lo && a.value <= hi);

  return (
    <div className="relative" onMouseLeave={() => setHover(null)}>
      <svg {...svgProps(width, height + (lineAnn.length ? 14 : 0), aria(props))}>
        <g transform={`translate(0,${lineAnn.length ? 14 : 0})`}>
          <line x1={sx(0)} x2={sx(0)} y1={top - 4} y2={height - 4} stroke={theme.axis} />
          {spec.x.map((label, i) => {
            const ry = top + i * rowH;
            const emph = hlX === i;
            return (
              <g key={i} onMouseEnter={() => setHover(i)}>
                {hover === i && <rect x={0} y={ry} width={width} height={rowH - 4} rx={4} fill={theme.ink} fillOpacity={0.045} />}
                {stackedNames
                  ? <text x={sx(0) + 2} y={ry + 11} fontSize={11} fill={emph ? theme.ink : theme.ink2}
                    fontWeight={emph ? 700 : 500}>{clampLabel(label, width - 8, 11)}</text>
                  : <text x={labelW - 10} y={ry + (rowH - 4) / 2} dy="0.32em" textAnchor="end" fontSize={11}
                    fill={emph ? theme.ink : theme.ink2} fontWeight={emph ? 700 : 500}>{clampLabel(label, labelW - 14, 11)}</text>}
                {visible.map(({ s, i: si }, vi) => {
                  const v = s.data[i];
                  if (v === null) return null;
                  const by = ry + 5 + nameH + vi * (barH + 2);
                  const a = sx(Math.min(0, v));
                  const w = Math.max(Math.abs(sx(v) - sx(0)), 1);
                  return (
                    <g key={si}>
                      <path d={roundedHBar(a, by, w, barH, v >= 0)} fill={colorOf(si, i)} className="nx-grow-x"
                        style={{ animationDelay: `${i * 35}ms`, transformOrigin: v >= 0 ? "left" : "right" }} />
                      <text x={v >= 0 ? a + w + 6 : a - 6} y={by + barH / 2} dy="0.32em" fontSize={10.5}
                        textAnchor={v >= 0 ? "start" : "end"} fill={emph || hlS === si ? theme.ink : theme.ink2}
                        fontWeight={emph || hlS === si ? 700 : 500} style={{ fontVariantNumeric: "tabular-nums" }}
                        className="nx-fade" >
                        {fmtValue(v, pct ? "%" : undefined, decimals)}
                      </text>
                    </g>
                  );
                })}
              </g>
            );
          })}
          {lineAnn.map((a, j) => (
            <g key={j}>
              <line x1={sx(a.value!)} x2={sx(a.value!)} y1={top - 8} y2={height - 4} stroke={theme.ink} strokeDasharray="5 3" strokeOpacity={0.7} />
              <text x={sx(a.value!)} y={top - 11} fontSize={10} textAnchor="middle" fontWeight={600} fill={theme.ink}>
                {a.label} · {fmtValue(a.value!, pct ? "%" : undefined, decimals)}
              </text>
            </g>
          ))}
        </g>
      </svg>
      {hover !== null && visible.length > 1 && (
        <Tooltip x={labelW + plotW / 2} y={top + hover * rowH} width={width} theme={theme} title={spec.x[hover]}>
          {visible.map(({ s, i: si }) => (
            <TipRow key={si} color={colorOf(si, hover)} label={s.name} value={fmtValue(s.data[hover], spec.unit, decimals)} theme={theme} />
          ))}
        </Tooltip>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Waterfall (bridge)
// ---------------------------------------------------------------------------
export function WaterfallChart(props: BodyProps) {
  const { spec, theme, width, large } = props;
  const [hover, setHover] = useState<number | null>(null);
  const height = large ? 420 : width < 420 ? 240 : 290;
  const data = spec.series[0].data;
  const totals = new Set(spec.totals ?? []);
  const steps = useMemo(() => {
    let run = 0;
    return spec.x.map((label, i) => {
      const v = data[i] ?? 0;
      if (totals.has(label) || (i === 0 && totals.size === 0)) {
        run = v;
        return { label, from: 0, to: v, v, kind: "total" as const };
      }
      const from = run;
      run += v;
      return { label, from, to: run, v, kind: v >= 0 ? ("up" as const) : ("down" as const) };
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [spec]);
  const decimals = dataDecimals(data.filter((v): v is number => v !== null));
  const pct = isPercentUnit(spec.unit);
  const all = steps.flatMap((s) => [s.from, s.to]);
  const ticks = niceTicks(Math.min(0, ...all), Math.max(0, ...all), 4);
  const tickLabels = ticks.map((t) => fmtValue(t, pct ? "%" : undefined, tickDecimals(ticks), Math.max(...ticks.map(Math.abs)) >= 10000));
  const M = { top: 34, right: 10, bottom: 34, left: Math.max(...tickLabels.map((t) => textWidth(t, 10.5))) + 14 };
  const PW = width - M.left - M.right;
  const PH = height - M.top - M.bottom;
  const n = steps.length;
  const band = PW / n;
  const barW = Math.min(band * 0.62, 44);
  const cx = (i: number) => M.left + band * (i + 0.5);
  const y = (v: number) => M.top + PH - ((v - ticks[0]) / (ticks[ticks.length - 1] - ticks[0] || 1)) * PH;
  const colorOf = (k: string) => (k === "total" ? theme.total : k === "up" ? theme.up : theme.down);

  return (
    <div className="relative" onMouseLeave={() => setHover(null)}>
      <svg {...svgProps(width, height, aria(props))}>
        <SvgLegend x={M.left} y={12} theme={theme} maxWidth={PW} items={[
          { label: "Increase", color: theme.up, kind: "up" }, { label: "Decrease", color: theme.down, kind: "down" },
          { label: "Total", color: theme.total, kind: "total" },
        ].filter((it) => steps.some((st) => st.kind === it.kind))} />
        {ticks.map((t, j) => (
          <g key={t}>
            <line x1={M.left} x2={M.left + PW} y1={y(t)} y2={y(t)} stroke={t === 0 ? theme.axis : theme.grid} />
            <text x={M.left - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={10.5} fill={theme.ink2}>{tickLabels[j]}</text>
          </g>
        ))}
        {steps.map((s, i) => {
          const top = y(Math.max(s.from, s.to));
          const h = Math.max(Math.abs(y(s.from) - y(s.to)), 1.5);
          const x = cx(i) - barW / 2;
          const up = s.kind === "total" ? s.to >= 0 : s.v >= 0;
          const text = s.kind === "total" ? fmtValue(s.v, pct ? "%" : undefined, decimals) : fmtSigned(s.v, pct ? "%" : undefined, decimals);
          const lines = wrapLabel(s.label, band - 4, 10.5);
          return (
            <g key={i} onMouseEnter={() => setHover(i)}>
              {hover === i && <rect x={cx(i) - band / 2} y={M.top} width={band} height={PH} rx={4} fill={theme.ink} fillOpacity={0.05} />}
              <path d={s.kind === "total" ? roundedBar(x, top, barW, h, up) : `M${x},${top}h${barW}v${h}h${-barW}Z`}
                fill={colorOf(s.kind)} className="nx-grow" style={{ animationDelay: `${i * 70}ms`, transformOrigin: up ? "bottom" : "top" }} />
              {i < n - 1 && (
                <line x1={x + barW} x2={cx(i + 1) - barW / 2} y1={y(s.to)} y2={y(s.to)} stroke={theme.ink2}
                  strokeOpacity={0.55} strokeDasharray="2 2" />
              )}
              <text x={cx(i)} y={top - 6} textAnchor="middle" fontSize={10.5}
                fontWeight={s.kind === "total" ? 700 : 600} fill={s.kind === "total" ? theme.ink : s.v >= 0 ? theme.good : theme.bad}
                className="nx-fade" style={{ animationDelay: `${250 + i * 70}ms` }}>{text}</text>
              {lines.map((l, k) => (
                <text key={k} x={cx(i)} y={M.top + PH + 16 + k * 12} textAnchor="middle" fontSize={10.5}
                  fill={s.kind === "total" ? theme.ink : theme.ink2} fontWeight={s.kind === "total" ? 700 : 400}>{l}</text>
              ))}
            </g>
          );
        })}
      </svg>
      {hover !== null && (
        <Tooltip x={cx(hover)} y={M.top} width={width} theme={theme} title={steps[hover].label}>
          {steps[hover].kind === "total"
            ? <TipRow color={theme.total} label="Total" value={fmtValue(steps[hover].v, spec.unit, decimals)} theme={theme} strong />
            : <>
              <TipRow color={colorOf(steps[hover].kind)} label="Change" value={fmtSigned(steps[hover].v, spec.unit, decimals)} theme={theme} strong />
              <TipRow color="transparent" label="Running total" value={fmtValue(steps[hover].to, spec.unit, decimals)} theme={theme} />
            </>}
        </Tooltip>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Slope (before → after per item)
// ---------------------------------------------------------------------------
export function SlopeChart(props: BodyProps) {
  const { spec, theme, hidden } = props;
  // two columns read best close together: cap the span on wide screens
  const fullWidth = props.width;
  const width = Math.min(fullWidth, 680);
  const [hover, setHover] = useState<number | null>(null);
  const items = spec.series.map((s, i) => ({ s, i })).filter(({ i, s }) => !hidden.has(i) && s.data[0] !== null && s.data[1] !== null);
  const vals = items.flatMap(({ s }) => [s.data[0]!, s.data[1]!]);
  const decimals = dataDecimals(vals);
  const pct = isPercentUnit(spec.unit);
  const narrow = width < 520;
  const height = Math.max(220, items.length * (narrow ? 28 : 20) + 70);
  const top = 36;
  const bottom = height - 14;
  let lo = Math.min(...vals);
  let hi = Math.max(...vals);
  if (lo === hi) { lo -= 1; hi += 1; }
  const y = (v: number) => bottom - ((v - lo) / (hi - lo)) * (bottom - top);
  const hl = spec.highlight ? spec.series.findIndex((s) => s.name === spec.highlight) : -1;
  const leftText = (s: (typeof items)[number]["s"]) => `${s.name}  ${fmtValue(s.data[0], pct ? "%" : undefined, decimals)}`;
  const change = (a: number, b: number) =>
    pct ? fmtSigned(b - a, "pts", 1) : a !== 0 ? fmtSigned(((b - a) / Math.abs(a)) * 100, "%", 1) : fmtSigned(b - a, undefined, decimals);
  const rightText = (s: (typeof items)[number]["s"]) => `${fmtValue(s.data[1], pct ? "%" : undefined, decimals)}  ${change(s.data[0]!, s.data[1]!)}`;
  const fullLw = Math.max(...items.map(({ s }) => textWidth(leftText(s), 10.5))) + 16;
  // Narrow: name and value on two lines rather than a cut-off name.
  const twoLine = fullLw > width * 0.36;
  const lw = twoLine
    ? Math.min(width * 0.36, Math.max(...items.map(({ s }) => textWidth(s.name, 10.5))) + 16)
    : fullLw;
  const rw = Math.min(width * 0.3, Math.max(...items.map(({ s }) => textWidth(rightText(s), 10.5))) + 16);
  const xL = lw;
  const xR = width - rw;
  const ly = spreadLabels(items.map(({ s }) => y(s.data[0]!)), twoLine ? 28 : 13, top, bottom);
  const ry = spreadLabels(items.map(({ s }) => y(s.data[1]!)), 13, top, bottom);
  const colorOf = (i: number, a: number, b: number) => {
    if (hl >= 0) return i === hl ? theme.series[0] : theme.muted;
    return b >= a ? theme.up : theme.down;
  };
  const order = [...items.keys()].sort((a, b) => (items[a].i === hl ? 1 : 0) - (items[b].i === hl ? 1 : 0));

  return (
    <div className="relative" onMouseLeave={() => setHover(null)} style={{ marginLeft: (fullWidth - width) / 2 }}>
      <svg {...svgProps(width, height, aria(props))}>
        <line x1={xL} x2={xL} y1={top - 8} y2={bottom + 6} stroke={theme.axis} />
        <line x1={xR} x2={xR} y1={top - 8} y2={bottom + 6} stroke={theme.axis} />
        <text x={xL} y={16} textAnchor="middle" fontSize={11} fontWeight={700} fill={theme.ink2}>{spec.x[0]}</text>
        <text x={xR} y={16} textAnchor="middle" fontSize={11} fontWeight={700} fill={theme.ink2}>{spec.x[1]}</text>
        {order.map((k) => {
          const { s, i } = items[k];
          const a = s.data[0]!;
          const b = s.data[1]!;
          const c = colorOf(i, a, b);
          const dim = hover !== null && hover !== k;
          const emph = hl === i || hover === k;
          return (
            <g key={i} opacity={dim ? 0.35 : 1} onMouseEnter={() => setHover(k)} style={{ cursor: "default" }}>
              <line x1={xL} x2={xR} y1={y(a)} y2={y(b)} stroke={c} strokeWidth={emph ? 3 : 2} strokeLinecap="round"
                pathLength={1} className="nx-draw" />
              <line x1={xL} x2={xR} y1={y(a)} y2={y(b)} stroke="transparent" strokeWidth={12} />
              <circle cx={xL} cy={y(a)} r={4} fill={c} stroke={theme.surface} strokeWidth={2} />
              <circle cx={xR} cy={y(b)} r={4} fill={c} stroke={theme.surface} strokeWidth={2} />
              {twoLine ? (
                <text x={xL - 10} y={ly[k] - 6} dy="0.32em" textAnchor="end" fontSize={10.5} fill={emph ? theme.ink : theme.ink2}
                  fontWeight={emph ? 700 : 500}>
                  {clampLabel(s.name, lw - 14, 10.5)}
                  <tspan x={xL - 10} dy={12} fill={theme.ink} fontWeight={600}>{fmtValue(a, pct ? "%" : undefined, decimals)}</tspan>
                </text>
              ) : (
                <text x={xL - 10} y={ly[k]} dy="0.32em" textAnchor="end" fontSize={10.5} fill={emph ? theme.ink : theme.ink2}
                  fontWeight={emph ? 700 : 500}>{clampLabel(leftText(s), lw - 14, 10.5)}</text>
              )}
              <text x={xR + 10} y={ry[k]} dy="0.32em" fontSize={10.5} fill={theme.ink} fontWeight={emph ? 700 : 500}>
                {fmtValue(b, pct ? "%" : undefined, decimals)}
                <tspan dx={6} fill={b >= a ? theme.good : theme.bad} fontWeight={600}>{change(a, b)}</tspan>
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Scatter / bubble
// ---------------------------------------------------------------------------
export function ScatterChart(props: BodyProps) {
  const { spec, theme, width, large } = props;
  const [hover, setHover] = useState<number | null>(null);
  const pts = spec.points ?? [];
  const height = large ? 460 : width < 420 ? 260 : 320;
  const groups = [...new Set(pts.map((p) => p.group).filter((g): g is string => !!g))];
  const colorGroup = (g?: string) => {
    if (!g || !groups.length) return theme.series[0];
    const k = groups.indexOf(g);
    return k >= 0 && k < 3 ? theme.series[k] : theme.muted;
  };
  const xs = pts.map((p) => p.x);
  const ys = pts.map((p) => p.y);
  const pad = (lo: number, hi: number) => {
    const span = hi - lo || Math.abs(hi) || 1;
    return [lo - span * 0.08, hi + span * 0.08];
  };
  const [xl, xh] = pad(Math.min(...xs), Math.max(...xs));
  const [yl, yh] = pad(Math.min(...ys), Math.max(...ys));
  const xt = niceTicks(xl, xh, 4);
  const yt = niceTicks(yl, yh, 4);
  const xpct = isPercentUnit(spec.x_unit);
  const ypct = isPercentUnit(spec.unit);
  const dx = dataDecimals(xs);
  const dy = dataDecimals(ys);
  const yLabels = yt.map((t) => fmtValue(t, ypct ? "%" : undefined, tickDecimals(yt), Math.max(...yt.map(Math.abs)) >= 10000));
  const legendH = groups.length > 1 ? 20 : 0;
  const M = { top: 22 + legendH, right: 16, bottom: 40, left: Math.max(...yLabels.map((t) => textWidth(t, 10.5))) + 16 };
  const PW = width - M.left - M.right;
  const PH = height - M.top - M.bottom;
  const sx = (v: number) => M.left + ((v - xt[0]) / (xt[xt.length - 1] - xt[0] || 1)) * PW;
  const sy = (v: number) => M.top + PH - ((v - yt[0]) / (yt[yt.length - 1] - yt[0] || 1)) * PH;
  const maxSize = Math.max(0, ...pts.map((p) => p.size ?? 0));
  const radius = (p: (typeof pts)[number]) => (p.size !== undefined && maxSize > 0 ? 4 + 14 * Math.sqrt(p.size / maxSize) : 5);
  const mx = xs.reduce((a, b) => a + b, 0) / xs.length;
  const my = ys.reduce((a, b) => a + b, 0) / ys.length;
  const hl = spec.highlight ? pts.findIndex((p) => p.label === spec.highlight) : -1;
  const labelled = new Set<number>();
  if (pts.length <= 14) pts.forEach((_, i) => labelled.add(i));
  else {
    if (hl >= 0) labelled.add(hl);
    [ys.indexOf(Math.max(...ys)), ys.indexOf(Math.min(...ys)), xs.indexOf(Math.max(...xs))].forEach((i) => labelled.add(i));
  }
  const order = [...pts.keys()].sort((a, b) => radius(pts[b]) - radius(pts[a]));

  return (
    <div className="relative" onMouseLeave={() => setHover(null)}>
      <svg {...svgProps(width, height, aria(props))}>
        {groups.length > 1 && (
          <SvgLegend x={M.left} y={12} theme={theme} maxWidth={PW}
            items={[...groups.slice(0, 3).map((g, k) => ({ label: g, color: theme.series[k] })),
              ...(groups.length > 3 ? [{ label: "Other", color: theme.muted }] : [])]} />
        )}
        {yt.map((t, j) => (
          <g key={`y${t}`}>
            <line x1={M.left} x2={M.left + PW} y1={sy(t)} y2={sy(t)} stroke={theme.grid} />
            <text x={M.left - 8} y={sy(t)} dy="0.32em" textAnchor="end" fontSize={10.5} fill={theme.ink2}>{yLabels[j]}</text>
          </g>
        ))}
        {xt.map((t) => (
          <g key={`x${t}`}>
            <line x1={sx(t)} x2={sx(t)} y1={M.top} y2={M.top + PH} stroke={theme.grid} />
            <text x={sx(t)} y={M.top + PH + 15} textAnchor="middle" fontSize={10.5} fill={theme.ink2}>
              {fmtValue(t, xpct ? "%" : undefined, tickDecimals(xt), Math.max(...xt.map(Math.abs)) >= 10000)}
            </text>
          </g>
        ))}
        {/* average guides split the plane into quadrants */}
        <line x1={sx(mx)} x2={sx(mx)} y1={M.top} y2={M.top + PH} stroke={theme.ink2} strokeOpacity={0.5} strokeDasharray="4 3" />
        <line x1={M.left} x2={M.left + PW} y1={sy(my)} y2={sy(my)} stroke={theme.ink2} strokeOpacity={0.5} strokeDasharray="4 3" />
        <text x={sx(mx) + 4} y={M.top + 9} fontSize={9.5} fill={theme.ink2} fontWeight={600}>AVG</text>
        <text x={M.left + PW - 2} y={sy(my) - 4} fontSize={9.5} fill={theme.ink2} textAnchor="end" fontWeight={600}>AVG</text>
        {spec.x_label && <text x={M.left + PW} y={height - 6} textAnchor="end" fontSize={10.5} fontWeight={600} fill={theme.ink2}>{spec.x_label} →</text>}
        {spec.y_label && <text x={M.left} y={M.top - 8} fontSize={10.5} fontWeight={600} fill={theme.ink2}>↑ {spec.y_label}</text>}
        {order.map((i) => {
          const p = pts[i];
          const c = hl >= 0 && i !== hl ? theme.muted : colorGroup(p.group);
          return (
            <g key={i} onMouseEnter={() => setHover(i)}>
              <circle cx={sx(p.x)} cy={sy(p.y)} r={Math.max(radius(p), 9)} fill="transparent" />
              <circle cx={sx(p.x)} cy={sy(p.y)} r={radius(p)} fill={c} fillOpacity={p.size !== undefined ? 0.78 : 1}
                stroke={theme.surface} strokeWidth={2} className="nx-fade" style={{ animationDelay: `${(i % 30) * 15}ms` }} />
              {hover === i && <circle cx={sx(p.x)} cy={sy(p.y)} r={radius(p) + 4} fill="none" stroke={theme.ink} strokeWidth={1.25} />}
            </g>
          );
        })}
        {[...labelled].map((i) => {
          const p = pts[i];
          const rx = sx(p.x);
          const right = rx < M.left + PW * 0.75;
          return (
            <text key={`t${i}`} x={rx + (right ? radius(p) + 5 : -radius(p) - 5)} y={sy(p.y)} dy="0.32em"
              textAnchor={right ? "start" : "end"} fontSize={10.5} fontWeight={i === hl ? 700 : 500}
              fill={i === hl ? theme.ink : theme.ink2} pointerEvents="none">{clampLabel(p.label, 120, 10.5)}</text>
          );
        })}
      </svg>
      {hover !== null && (
        <Tooltip x={sx(pts[hover].x)} y={sy(pts[hover].y) - 10} width={width} theme={theme} title={pts[hover].label}>
          <TipRow color={colorGroup(pts[hover].group)} label={spec.x_label || "x"} value={fmtValue(pts[hover].x, spec.x_unit, dx)} theme={theme} />
          <TipRow color="transparent" label={spec.y_label || "y"} value={fmtValue(pts[hover].y, spec.unit, dy)} theme={theme} />
          {pts[hover].size !== undefined && <TipRow color="transparent" label="Size" value={fmtValue(pts[hover].size, undefined, 2)} theme={theme} />}
          {pts[hover].group && <TipRow color="transparent" label="Group" value={pts[hover].group!} theme={theme} />}
        </Tooltip>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Heatmap (rows = series, columns = x)
// ---------------------------------------------------------------------------
export function HeatmapChart(props: BodyProps) {
  const { spec, theme, width } = props;
  const [hover, setHover] = useState<[number, number] | null>(null);
  const vals = spec.series.flatMap((s) => s.data.filter((v): v is number => v !== null));
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const decimals = dataDecimals(vals);
  const pct = isPercentUnit(spec.unit);
  const labelW = Math.min(width * 0.3, Math.max(...spec.series.map((s) => textWidth(s.name, 11))) + 14);
  const cols = spec.x.length;
  const cw = (width - labelW - 4) / cols;
  const ch = Math.max(22, Math.min(34, cw * 0.62));
  const headH = 22;
  const height = headH + ch * spec.series.length + 40;
  const showValues = spec.series.every((s) => s.data.every((v) => v === null || textWidth(fmtValue(v, pct ? "%" : undefined, decimals), 10) <= cw - 6));
  const colEvery = Math.max(1, Math.ceil((Math.max(...spec.x.map((l) => Math.min(textWidth(l, 10.5), 80))) + 6) / cw));
  const gradId = `nx-seq-${theme.mode}`;
  const legendW = Math.min(180, width - labelW - 20);

  return (
    <div className="relative" onMouseLeave={() => setHover(null)}>
      <svg {...svgProps(width, height, aria(props))}>
        <defs>
          <linearGradient id={gradId}>
            {theme.seq.map((c, i) => <stop key={i} offset={`${(i / (theme.seq.length - 1)) * 100}%`} stopColor={c} />)}
          </linearGradient>
        </defs>
        {spec.x.map((label, c) => (c % colEvery === 0 ? (
          <text key={c} x={labelW + cw * (c + 0.5)} y={14} textAnchor="middle" fontSize={10.5}
            fill={hover?.[1] === c ? theme.ink : theme.ink2} fontWeight={hover?.[1] === c ? 700 : 500}>
            {clampLabel(label, cw * colEvery - 4, 10.5)}
          </text>
        ) : null))}
        {spec.series.map((s, r) => (
          <g key={r}>
            <text x={labelW - 8} y={headH + ch * (r + 0.5)} dy="0.32em" textAnchor="end" fontSize={11}
              fill={hover?.[0] === r || spec.highlight === s.name ? theme.ink : theme.ink2}
              fontWeight={hover?.[0] === r || spec.highlight === s.name ? 700 : 500}>{clampLabel(s.name, labelW - 12, 11)}</text>
            {s.data.map((v, c) => {
              const fill = v === null ? theme.grid : seqColor(theme, (v - lo) / (hi - lo || 1));
              return (
                <g key={c} onMouseEnter={() => setHover([r, c])}>
                  <rect x={labelW + cw * c + 1} y={headH + ch * r + 1} width={Math.max(cw - 2, 1)} height={ch - 2} rx={3}
                    fill={fill} className="nx-fade" style={{ animationDelay: `${(r * cols + c) * 6}ms` }} />
                  {showValues && (
                    <text x={labelW + cw * (c + 0.5)} y={headH + ch * (r + 0.5)} dy="0.32em" textAnchor="middle" fontSize={10}
                      fontWeight={600} fill={v === null ? theme.ink2 : inkOn(fill)} pointerEvents="none">
                      {v === null ? "—" : fmtValue(v, pct ? "%" : undefined, decimals, true)}
                    </text>
                  )}
                </g>
              );
            })}
          </g>
        ))}
        {hover && (
          <rect x={labelW + cw * hover[1] + 0.5} y={headH + ch * hover[0] + 0.5} width={cw - 1} height={ch - 1} rx={3}
            fill="none" stroke={theme.ink} strokeWidth={1.5} pointerEvents="none" />
        )}
        <g transform={`translate(${labelW},${headH + ch * spec.series.length + 14})`}>
          <rect width={legendW} height={8} rx={4} fill={`url(#${gradId})`} />
          <text y={22} fontSize={10} fill={theme.ink2}>{fmtValue(lo, spec.unit, decimals, true)}</text>
          <text x={legendW} y={22} fontSize={10} textAnchor="end" fill={theme.ink2}>{fmtValue(hi, spec.unit, decimals, true)}</text>
        </g>
      </svg>
      {hover && (
        <Tooltip x={labelW + cw * (hover[1] + 0.5)} y={headH + ch * hover[0]} width={width} theme={theme}
          title={`${spec.series[hover[0]].name} · ${spec.x[hover[1]]}`}>
          <TipRow color={spec.series[hover[0]].data[hover[1]] === null ? theme.grid : seqColor(theme, ((spec.series[hover[0]].data[hover[1]] ?? lo) - lo) / (hi - lo || 1))}
            label={spec.unit || "value"} value={fmtValue(spec.series[hover[0]].data[hover[1]], spec.unit, decimals)} theme={theme} strong />
        </Tooltip>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Donut (pie): parts of one whole
// ---------------------------------------------------------------------------
export function DonutChart(props: BodyProps) {
  const { spec, theme, width } = props;
  const [hover, setHover] = useState<number | null>(null);
  const raw = spec.series[0].data.map((v, i) => ({ label: spec.x[i], v: Math.max(v ?? 0, 0) }));
  const total = raw.reduce((a, b) => a + b.v, 0) || 1;
  const sorted = [...raw].sort((a, b) => b.v - a.v);
  // Past six parts the eye cannot compare slices: fold the tail into "Other".
  const parts = sorted.length > 6 ? [...sorted.slice(0, 5), { label: "Other", v: sorted.slice(5).reduce((a, b) => a + b.v, 0) }] : sorted;
  const decimals = dataDecimals(raw.map((r) => r.v));
  const stackedLegend = width < 400;
  const D = Math.min(170, stackedLegend ? width * 0.55 : width * 0.36);
  const R = D / 2;
  const r = R * 0.62;
  const cxp = stackedLegend ? width / 2 : R + 8;
  const cyp = R + 8;
  const legendX = stackedLegend ? 12 : D + 40;
  const legendY = stackedLegend ? D + 30 : Math.max(18, cyp - (parts.length * 22) / 2 + 6);
  const height = stackedLegend ? D + 40 + parts.length * 22 : D + 16;
  const hl = spec.highlight ? parts.findIndex((p) => p.label === spec.highlight) : -1;
  const colorOf = (i: number) => (hl >= 0 ? (i === hl ? theme.series[0] : theme.muted) : parts[i].label === "Other" ? theme.muted : theme.series[i]);
  let angle = -Math.PI / 2;
  const arcs = parts.map((p) => {
    const a0 = angle;
    const a1 = angle + (p.v / total) * Math.PI * 2;
    angle = a1;
    const large = a1 - a0 > Math.PI ? 1 : 0;
    const pt = (rad: number, a: number) => `${(cxp + rad * Math.cos(a)).toFixed(2)},${(cyp + rad * Math.sin(a)).toFixed(2)}`;
    const d = parts.length === 1 || p.v / total > 0.9999
      ? `M${pt(R, 0)}A${R},${R} 0 1 1 ${pt(R, Math.PI)}A${R},${R} 0 1 1 ${pt(R, 0)}M${pt(r, 0)}A${r},${r} 0 1 0 ${pt(r, Math.PI)}A${r},${r} 0 1 0 ${pt(r, 0)}Z`
      : `M${pt(R, a0)}A${R},${R} 0 ${large} 1 ${pt(R, a1)}L${pt(r, a1)}A${r},${r} 0 ${large} 0 ${pt(r, a0)}Z`;
    return { ...p, d };
  });
  const legendW = width - legendX - 8;
  const centre = hover !== null ? arcs[hover] : null;

  return (
    <div className="relative">
      <svg {...svgProps(width, height, aria(props))}>
        {arcs.map((a, i) => (
          <path key={i} d={a.d} fill={colorOf(i)} fillRule="evenodd" stroke={theme.surface} strokeWidth={2}
            opacity={hover === null || hover === i ? 1 : 0.4} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}
            className="nx-fade" style={{ animationDelay: `${i * 60}ms` }} />
        ))}
        <text x={cxp} y={cyp - 6} textAnchor="middle" fontSize={centre ? 20 : 19} fontWeight={700} fill={theme.ink}>
          {centre ? `${((centre.v / total) * 100).toFixed(1)}%` : fmtValue(total, undefined, decimals, true)}
        </text>
        <text x={cxp} y={cyp + 13} textAnchor="middle" fontSize={10.5} fill={theme.ink2}>
          {centre ? clampLabel(centre.label, r * 1.7, 10.5) : spec.unit ? `Total · ${spec.unit}` : "Total"}
        </text>
        {arcs.map((a, i) => {
          const share = `${((a.v / total) * 100).toFixed(1)}%`;
          const val = fmtValue(a.v, undefined, decimals, true);
          return (
            <g key={`l${i}`} transform={`translate(${legendX},${legendY + i * 22})`} onMouseEnter={() => setHover(i)}
              onMouseLeave={() => setHover(null)} opacity={hover === null || hover === i ? 1 : 0.55}>
              <rect x={0} y={-5} width={10} height={10} rx={2} fill={colorOf(i)} />
              <text x={16} y={0} dy="0.32em" fontSize={11} fill={theme.ink} fontWeight={hl === i ? 700 : 500}>
                {clampLabel(a.label, legendW - 130, 11)}
              </text>
              <text x={legendW - 52} y={0} dy="0.32em" fontSize={11} textAnchor="end" fill={theme.ink2}
                style={{ fontVariantNumeric: "tabular-nums" }}>{val}</text>
              <text x={legendW} y={0} dy="0.32em" fontSize={11} textAnchor="end" fill={theme.ink} fontWeight={700}
                style={{ fontVariantNumeric: "tabular-nums" }}>{share}</text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

// ---------------------------------------------------------------------------
// KPI tiles
// ---------------------------------------------------------------------------
export function KpiTiles(props: BodyProps) {
  const { spec, theme, width } = props;
  const items = spec.items ?? [];
  const cols = Math.max(1, Math.min(items.length, Math.floor(width / 170)));
  return (
    <div className="grid gap-2" style={{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))`, fontFamily: FONT }}>
      {items.map((it, i) => {
        const up = (it.delta ?? 0) >= 0;
        const goodDir = it.good === "down" ? !up : up;
        const deltaColor = it.delta === undefined || it.delta === 0 ? theme.ink2 : goodDir ? theme.good : theme.bad;
        return (
          <div key={i} className="rounded-lg px-3 py-2.5 nx-fade" style={{
            animationDelay: `${i * 70}ms`,
            background: theme.mode === "dark" ? "rgba(255,255,255,0.03)" : "rgba(11,30,20,0.025)",
            border: `1px solid ${theme.mode === "dark" ? "rgba(255,255,255,0.07)" : "rgba(11,11,11,0.07)"}`,
          }}>
            <div className="text-[11px] font-medium truncate" style={{ color: theme.ink2 }} title={it.label}>{it.label}</div>
            <div className="flex items-end justify-between gap-2 mt-0.5">
              <div className="flex items-baseline gap-1 min-w-0">
                <span className="text-[24px] font-semibold leading-tight tracking-tight" style={{ color: theme.ink }}>
                  {fmtValue(it.value, isPercentUnit(it.unit) ? "%" : undefined, dataDecimals([it.value]), true)}
                </span>
                {it.unit && !isPercentUnit(it.unit) && <span className="text-[11px] truncate" style={{ color: theme.ink2 }}>{it.unit}</span>}
              </div>
              {it.trend && <Sparkline data={it.trend} theme={theme} />}
            </div>
            {it.delta !== undefined && (
              <div className="text-[11px] leading-tight mt-1 truncate">
                <span className="font-semibold tabular-nums" style={{ color: deltaColor }}>
                  {it.delta > 0 ? "▲" : it.delta < 0 ? "▼" : "■"} {fmtSigned(it.delta, it.delta_unit, dataDecimals([it.delta])).replace(/^[+−]/, "")}
                </span>
                {it.delta_label && <span style={{ color: theme.ink2 }}> {it.delta_label}</span>}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

function Sparkline({ data, theme }: { data: number[]; theme: BodyProps["theme"] }) {
  const W = 76;
  const H = 24;
  const lo = Math.min(...data);
  const hi = Math.max(...data);
  const px = (i: number) => 2 + (i * (W - 6)) / (data.length - 1);
  const py = (v: number) => H - 3 - ((v - lo) / (hi - lo || 1)) * (H - 6);
  const d = data.map((v, i) => `${i ? "L" : "M"}${px(i).toFixed(1)},${py(v).toFixed(1)}`).join("");
  const parts: ReactElement[] = [
    <path key="a" d={`${d}L${px(data.length - 1)},${H}L${px(0)},${H}Z`} fill={theme.series[0]} fillOpacity={0.1} />,
    <path key="l" d={d} fill="none" stroke={theme.ink2} strokeOpacity={0.75} strokeWidth={1.5} strokeLinejoin="round" />,
    <circle key="c" cx={px(data.length - 1)} cy={py(data[data.length - 1])} r={3} fill={theme.series[0]} stroke={theme.surface} strokeWidth={1.5} />,
  ];
  return <svg width={W} height={H} className="shrink-0" aria-hidden>{parts}</svg>;
}
