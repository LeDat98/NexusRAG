/**
 * Column, stacked-column, line and area charts on one category axis, with
 * emphasis, projections, reference lines, events, ranges and callouts.
 */
import { type ReactElement, useMemo, useState } from "react";
import {
  type ChartSpec, type ChartTheme, dataDecimals, fmtSigned, fmtValue, isPercentUnit, niceTicks, textWidth, tickDecimals,
} from "./model";
import { Tooltip, TipRow, type BodyProps, FONT, roundedBar, clampLabel, spreadLabels } from "./shared";

export function CartesianChart({ spec, theme, width, large, hidden }: BodyProps) {
  const [hover, setHover] = useState<number | null>(null);
  const height = large ? 420 : width < 420 ? 220 : 270;
  const g = useMemo(() => layout(spec, theme, width, height, hidden), [spec, theme, width, height, hidden]);
  const { M, PW, PH, n, cx, band, y, ticks, tickLabels, decimals, visible, colorOf, isBar, stacked, isLine,
    projIndex, labelEvery, hlX, hlS } = g;
  const unit = spec.unit;
  const pct = isPercentUnit(unit);
  const baseY = y(Math.max(ticks[0], Math.min(0, ticks[ticks.length - 1])));
  const xi = (label?: string) => (label === undefined ? -1 : spec.x.indexOf(label));

  // ---- bars -------------------------------------------------------------
  const k = stacked ? 1 : visible.length;
  const slot = band * 0.76;
  const barW = Math.max(3, Math.min(24, (slot - 2 * (k - 1)) / Math.max(k, 1)));
  const groupW = barW * k + 2 * (k - 1);
  const singleBars = isBar && !stacked && visible.length === 1;
  const labelAll = isBar && n <= 8 && (singleBars || stacked);

  const bars: ReactElement[] = [];
  const barLabels: ReactElement[] = [];
  if (isBar && !stacked) {
    visible.forEach(({ s, i: si }, vi) => {
      s.data.forEach((v, i) => {
        if (v === null) return;
        const x = cx(i) - groupW / 2 + vi * (barW + 2);
        const top = y(Math.max(v, 0));
        const h = Math.max(Math.abs(y(v) - y(0)), 1);
        bars.push(
          <path key={`b${si}-${i}`} d={roundedBar(x, top, barW, h, v >= 0)} fill={colorOf(si, i)}
            className={v >= 0 ? "nx-grow" : "nx-grow-neg"} style={{ animationDelay: `${i * 28}ms` }} />,
        );
        const emphasised = hlX === i || (hlS === si && hlX < 0);
        if (singleBars && (labelAll || emphasised || (hlX < 0 && hlS < 0 && (i === n - 1)))) {
          const text = fmtValue(v, pct ? "%" : undefined, decimals);
          if (textWidth(text, 10) <= band + 6) {
            barLabels.push(
              <text key={`l${si}-${i}`} x={x + barW / 2} y={v >= 0 ? top - 5 : top + h + 12} textAnchor="middle"
                fontSize={10} fontWeight={emphasised ? 700 : 500} fill={emphasised ? theme.ink : theme.ink2}
                className="nx-fade" style={{ animationDelay: `${300 + i * 28}ms` }}>{text}</text>,
            );
          }
        }
      });
    });
  }
  if (stacked) {
    for (let i = 0; i < n; i++) {
      let pos = 0;
      let neg = 0;
      const segs = visible.map(({ s, i: si }) => ({ si, v: s.data[i] ?? 0 })).filter((d) => d.v !== 0);
      const lastPos = [...segs].reverse().find((d) => d.v > 0)?.si;
      const lastNeg = [...segs].reverse().find((d) => d.v < 0)?.si;
      segs.forEach(({ si, v }, j) => {
        const from = v >= 0 ? pos : neg;
        const to = from + v;
        if (v >= 0) pos = to;
        else neg = to;
        const yTop = y(Math.max(from, to));
        const yBot = y(Math.min(from, to));
        // 2px surface gap toward the previous segment of the stack
        const gap = j > 0 ? 2 : 0;
        const h = Math.max(yBot - yTop - gap, 0.8);
        const start = v >= 0 ? yTop : yTop + gap;
        const x = cx(i) - barW / 2;
        const isEnd = si === (v >= 0 ? lastPos : lastNeg);
        bars.push(
          <path key={`s${si}-${i}`}
            d={isEnd ? roundedBar(x, start, barW, h, v >= 0) : `M${x},${start}h${barW}v${h}h${-barW}Z`}
            fill={colorOf(si, i)} className="nx-grow" style={{ animationDelay: `${i * 28}ms` }} />,
        );
      });
      if (labelAll && segs.length) {
        const total = segs.reduce((a, d) => a + d.v, 0);
        barLabels.push(
          <text key={`t${i}`} x={cx(i)} y={y(Math.max(pos, 0)) - 5} textAnchor="middle" fontSize={10}
            fontWeight={hlX === i ? 700 : 600} fill={theme.ink} className="nx-fade" style={{ animationDelay: `${300 + i * 28}ms` }}>
            {fmtValue(total, pct ? "%" : undefined, decimals)}
          </text>,
        );
      }
    }
  }

  // ---- lines / areas ---------------------------------------------------
  const lines: ReactElement[] = [];
  const endLabels: { y: number; text: string; color: string; si: number; ex: number; ey: number }[] = [];
  if (isLine) {
    const order = [...visible].sort((a, b) => (a.i === hlS ? 1 : 0) - (b.i === hlS ? 1 : 0));
    order.forEach(({ s, i: si }) => {
      const color = colorOf(si, -1);
      const pts = s.data.map((v, i) => (v === null ? null : ([cx(i), y(v)] as [number, number])));
      const p = s.projected_from ? spec.x.indexOf(s.projected_from) : -1;
      const runs = (from: number, to: number) => {
        const out: string[] = [];
        let cur = "";
        for (let i = from; i <= to; i++) {
          const pt = pts[i];
          if (!pt) {
            if (cur) out.push(cur);
            cur = "";
          } else cur += `${cur ? "L" : "M"}${pt[0].toFixed(1)},${pt[1].toFixed(1)}`;
        }
        if (cur) out.push(cur);
        return out;
      };
      const solid = runs(0, p >= 0 ? p : n - 1);
      const dashed = p >= 0 ? runs(p, n - 1) : [];
      const emph = hlS < 0 || hlS === si;
      if (spec.type === "area" && emph) {
        const fillOpacity = visible.length === 1 || hlS === si ? (theme.mode === "dark" ? 0.16 : 0.12) : 0.06;
        runs(0, n - 1).forEach((seg, j) => {
          const xs = [...seg.matchAll(/[ML]([-\d.]+),/g)].map((m) => +m[1]);
          lines.push(
            <path key={`a${si}-${j}`} d={`${seg}L${xs[xs.length - 1]},${baseY}L${xs[0]},${baseY}Z`}
              fill={color} fillOpacity={fillOpacity} className="nx-fade" />,
          );
        });
      }
      const sw = hlS === si ? 2.75 : 2;
      solid.forEach((seg, j) => lines.push(
        <path key={`l${si}-${j}`} d={seg} pathLength={1} fill="none" stroke={color} strokeWidth={sw}
          strokeLinejoin="round" strokeLinecap="round" className="nx-draw" />,
      ));
      dashed.forEach((seg, j) => lines.push(
        <path key={`d${si}-${j}`} d={seg} fill="none" stroke={color} strokeWidth={sw} strokeDasharray="5 4"
          strokeLinecap="round" className="nx-fade" style={{ animationDelay: "700ms" }} />,
      ));
      // end marker + label
      let last = -1;
      for (let i = n - 1; i >= 0; i--) if (pts[i]) { last = i; break; }
      if (last >= 0) {
        const [ex, ey] = pts[last]!;
        lines.push(<circle key={`e${si}`} cx={ex} cy={ey} r={emph ? 4 : 3} fill={color} stroke={theme.surface}
          strokeWidth={2} className="nx-fade" style={{ animationDelay: "800ms" }} />);
        if (g.endLabelMode) {
          const val = fmtValue(s.data[last], pct ? "%" : undefined, decimals);
          endLabels.push({ y: ey, ex, ey, si, color, text: visible.length > 1 ? `${s.name}  ${val}` : val });
        }
      }
    });
  }
  const placed = spreadLabels(endLabels.map((l) => l.y), 13, M.top, M.top + PH);

  // ---- annotations ----------------------------------------------------
  const under: ReactElement[] = [];
  const over: ReactElement[] = [];
  const pos = (label?: string) => {
    const i = xi(label);
    return i < 0 ? null : i;
  };
  (spec.annotations ?? []).forEach((a, j) => {
    if (a.type === "range") {
      const i0 = pos(a.from);
      const i1 = pos(a.to);
      if (i0 === null || i1 === null) return;
      const [lo, hi] = i0 <= i1 ? [i0, i1] : [i1, i0];
      const x0 = isLine ? cx(lo) : cx(lo) - band / 2;
      const x1 = isLine ? cx(hi) : cx(hi) + band / 2;
      under.push(
        <g key={`r${j}`}>
          <rect x={x0} y={M.top} width={Math.max(x1 - x0, 2)} height={PH} fill={theme.ink} fillOpacity={0.045} />
          <text x={x0 + 4} y={M.top + 11} fontSize={9.5} fill={theme.ink2} fontWeight={600} letterSpacing={0.4}>
            {clampLabel(a.label.toUpperCase(), Math.max(x1 - x0 - 8, 40), 9.5)}
          </text>
        </g>,
      );
    } else if (a.type === "event") {
      const i = pos(a.x);
      if (i === null) return;
      const ex = cx(i);
      over.push(
        <g key={`ev${j}`} className="nx-fade" style={{ animationDelay: "600ms" }}>
          <line x1={ex} x2={ex} y1={M.top - 2} y2={M.top + PH} stroke={theme.ink2} strokeOpacity={0.55} strokeWidth={1} />
          <circle cx={ex} cy={M.top - 2} r={3} fill={theme.ink2} />
          <text x={ex + (ex > M.left + PW * 0.7 ? -6 : 6)} y={M.top + 2} fontSize={10} fill={theme.ink}
            fontWeight={600} textAnchor={ex > M.left + PW * 0.7 ? "end" : "start"}>
            {clampLabel(a.label, PW * 0.45, 10)}
          </text>
        </g>,
      );
    } else if (a.type === "line" && a.value !== undefined) {
      const ly = y(a.value);
      over.push(
        <g key={`ln${j}`} className="nx-fade" style={{ animationDelay: "600ms" }}>
          <line x1={M.left} x2={M.left + PW} y1={ly} y2={ly} stroke={theme.ink} strokeOpacity={0.7}
            strokeWidth={1.25} strokeDasharray="5 3" />
          <text x={M.left + 6} y={ly - 5} fontSize={10} fill={theme.ink} fontWeight={600}>
            {clampLabel(`${a.label} · ${fmtValue(a.value, pct ? "%" : undefined, decimals)}`, PW * 0.6, 10)}
          </text>
        </g>,
      );
    } else if (a.type === "point") {
      const i = pos(a.x);
      if (i === null) return;
      const sIdx = a.series ? spec.series.findIndex((s) => s.name === a.series) : visible[0]?.i ?? 0;
      const v = spec.series[sIdx]?.data[i];
      if (v === null || v === undefined || hidden.has(sIdx)) return;
      const px = isBar && !stacked
        ? cx(i) - groupW / 2 + Math.max(0, visible.findIndex((d) => d.i === sIdx)) * (barW + 2) + barW / 2
        : cx(i);
      const py = y(v);
      const refYs = (spec.annotations ?? []).filter((r) => r.type === "line" && r.value !== undefined).map((r) => y(r.value!));
      // above the point unless a reference line's label sits there
      const above = py > M.top + 34 && !refYs.some((ry) => py - ry > -4 && py - ry < 36);
      const ty = above ? py - 26 : py + 30;
      const right = px < M.left + PW * 0.6;
      over.push(
        <g key={`pt${j}`} className="nx-fade" style={{ animationDelay: "900ms" }}>
          <circle cx={px} cy={py} r={7} fill="none" stroke={theme.ink} strokeWidth={1.5} />
          <path d={`M${px + (right ? 5 : -5)},${py + (above ? -5 : 5)} L${px + (right ? 14 : -14)},${ty + (above ? 3 : -9)}`}
            stroke={theme.ink} strokeWidth={1} fill="none" />
          <text x={px + (right ? 16 : -16)} y={ty} fontSize={10.5} fontWeight={600} fill={theme.ink}
            textAnchor={right ? "start" : "end"}>
            {clampLabel(a.label, PW * 0.5, 10.5)}
          </text>
        </g>,
      );
    }
  });
  if (projIndex >= 0) {
    const x0 = isLine ? cx(projIndex) : cx(projIndex) - band / 2;
    under.push(
      <g key="proj">
        <rect x={x0} y={M.top} width={M.left + PW - x0} height={PH} fill="url(#nx-hatch)" />
        <text x={M.left + PW - 4} y={M.top + PH - 6} fontSize={9.5} fill={theme.ink2} textAnchor="end"
          fontWeight={600} letterSpacing={0.4}>PROJECTED</text>
      </g>,
    );
  }

  // ---- tooltip ---------------------------------------------------------
  const tip = hover !== null && (() => {
    const rows = visible.map(({ s, i: si }) => ({ s, si, v: s.data[hover] }));
    const single = visible.length === 1 ? visible[0].s : null;
    const prevV = single && hover > 0 ? single.data[hover - 1] : null;
    const curV = single ? single.data[hover] : null;
    const proj = (s: (typeof rows)[number]["s"]) => s.projected_from && hover >= spec.x.indexOf(s.projected_from) && hover > spec.x.indexOf(s.projected_from);
    return (
      <Tooltip x={cx(hover)} y={M.top + 8} width={width} theme={theme} title={spec.x[hover]}>
        {rows.map(({ s, si, v }) => (
          <TipRow key={si} color={colorOf(si, hover)} label={s.name || unit || ""}
            value={`${fmtValue(v, unit, decimals)}${proj(s) ? " (proj.)" : ""}`} theme={theme} strong={hlS === si} />
        ))}
        {stacked && rows.length > 1 && (
          <TipRow color="transparent" label="Total" theme={theme} strong
            value={fmtValue(rows.reduce((a, r) => a + (r.v ?? 0), 0), unit, decimals)} />
        )}
        {single && prevV !== null && curV !== null && prevV !== undefined && curV !== undefined && (
          <div style={{ marginTop: 4, fontSize: 10.5, color: curV >= prevV ? theme.good : theme.bad }}>
            {pct ? fmtSigned(curV - prevV, "pts", 2)
              : prevV !== 0 ? `${fmtSigned(((curV - prevV) / Math.abs(prevV)) * 100, "%", 1)}`
              : fmtSigned(curV - prevV, unit, decimals)}
            <span style={{ color: theme.ink2 }}> vs {spec.x[hover - 1]}</span>
          </div>
        )}
      </Tooltip>
    );
  })();

  return (
    <div className="relative" onMouseLeave={() => setHover(null)}>
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" data-nx-chart
        aria-label={[spec.title, spec.subtitle].filter(Boolean).join(" — ") || "chart"} style={{ fontFamily: FONT, display: "block" }}>
        <defs>
          <pattern id="nx-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="6" height="6" fill={theme.ink} fillOpacity={0.025} />
            <line x1="0" y1="0" x2="0" y2="6" stroke={theme.ink} strokeOpacity={0.08} strokeWidth={1.5} />
          </pattern>
        </defs>
        {/* grid */}
        {ticks.map((t, j) => (
          <g key={t}>
            <line x1={M.left} x2={M.left + PW} y1={y(t)} y2={y(t)} stroke={t === 0 ? theme.axis : theme.grid} strokeWidth={1} />
            <text x={M.left - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={10.5} fill={theme.ink2}
              style={{ fontVariantNumeric: "tabular-nums" }}>{tickLabels[j]}</text>
          </g>
        ))}
        {under}
        {/* hover band / crosshair */}
        {hover !== null && (isBar
          ? <rect x={cx(hover) - band / 2} y={M.top} width={band} height={PH} fill={theme.ink} fillOpacity={0.05} rx={4} />
          : <line x1={cx(hover)} x2={cx(hover)} y1={M.top} y2={M.top + PH} stroke={theme.ink2} strokeOpacity={0.6} strokeWidth={1} />)}
        {bars}
        {lines}
        {barLabels}
        {/* x labels */}
        {spec.x.map((label, i) => (i % labelEvery === 0 || i === n - 1) && (i === n - 1 || n - 1 - i >= labelEvery) ? (
          <text key={i} x={cx(i)} y={M.top + PH + 17} textAnchor="middle" fontSize={10.5}
            fill={hlX === i ? theme.ink : theme.ink2} fontWeight={hlX === i ? 700 : 400}>
            {clampLabel(label, band * labelEvery - 4, 10.5)}
          </text>
        ) : null)}
        {/* hovered points */}
        {hover !== null && isLine && visible.map(({ s, i: si }) => {
          const v = s.data[hover];
          return v === null ? null : (
            <circle key={si} cx={cx(hover)} cy={y(v)} r={4.5} fill={colorOf(si, -1)} stroke={theme.surface} strokeWidth={2} />
          );
        })}
        {/* direct end labels */}
        {endLabels.map((l, j) => (
          <g key={`el${l.si}`} className="nx-fade" style={{ animationDelay: "850ms" }}>
            {Math.abs(placed[j] - l.ey) > 4 && (
              <path d={`M${l.ex + 6},${l.ey} L${l.ex + 12},${placed[j]}`} stroke={theme.ink2} strokeOpacity={0.6} fill="none" />
            )}
            <text x={l.ex + 14} y={placed[j]} dy="0.32em" fontSize={10.5} fill={theme.ink}
              fontWeight={hlS === l.si ? 700 : 500}>{l.text}</text>
          </g>
        ))}
        {over}
        {/* hit targets */}
        {spec.x.map((_, i) => (
          <rect key={`h${i}`} x={cx(i) - band / 2} y={M.top} width={band} height={PH} fill="transparent"
            tabIndex={-1} onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} />
        ))}
      </svg>
      {tip}
    </div>
  );
}

function layout(spec: ChartSpec, theme: ChartTheme, width: number, height: number, hidden: Set<number>) {
  const n = spec.x.length;
  const stacked = spec.type === "stacked";
  const isBar = spec.type === "bar" || stacked;
  const isLine = spec.type === "line" || spec.type === "area";
  const visible = spec.series.map((s, i) => ({ s, i })).filter(({ i }) => !hidden.has(i));
  const values = visible.flatMap(({ s }) => s.data.filter((v): v is number => v !== null));
  const annVals = (spec.annotations ?? []).filter((a) => a.type === "line" && a.value !== undefined).map((a) => a.value!);
  let lo: number;
  let hi: number;
  if (stacked) {
    const sums = spec.x.map((_, i) => visible.reduce(
      (acc, { s }) => {
        const v = s.data[i] ?? 0;
        return v >= 0 ? [acc[0] + v, acc[1]] : [acc[0], acc[1] + v];
      }, [0, 0]));
    lo = Math.min(0, ...sums.map((d) => d[1]), ...annVals);
    hi = Math.max(0, ...sums.map((d) => d[0]), ...annVals);
  } else {
    const all = [...values, ...annVals];
    lo = Math.min(...all);
    hi = Math.max(...all);
    if (!all.length) { lo = 0; hi = 1; }
    const span = hi - lo;
    // Lines may leave out zero when the data sits in a narrow band far from
    // it (a flat-looking trend hides the change); bars and areas never do.
    const narrow = spec.type === "line" && lo > 0 && span < hi * 0.35;
    const narrowNeg = spec.type === "line" && hi < 0 && span < Math.abs(lo) * 0.35;
    if (narrow) lo = Math.max(0, lo - span * 0.25);
    else if (narrowNeg) hi = Math.min(0, hi + span * 0.25);
    else { lo = Math.min(0, lo); hi = Math.max(0, hi); }
  }
  const ticks = niceTicks(lo, hi, height < 240 ? 3 : 4);
  const decimals = dataDecimals(values);
  const maxAbs = Math.max(...ticks.map(Math.abs));
  const compact = maxAbs >= 10000;
  const pct = isPercentUnit(spec.unit);
  const tickDec = tickDecimals(ticks);
  const tickLabels = ticks.map((t) => fmtValue(t, pct ? "%" : undefined, tickDec, compact));

  const hlX = spec.highlight ? spec.x.indexOf(spec.highlight) : -1;
  const hlS = spec.highlight ? spec.series.findIndex((s) => s.name === spec.highlight) : -1;
  const endLabelMode = isLine && visible.length <= 4;
  let right = 14;
  if (endLabelMode) {
    const widths = visible.map(({ s }) => {
      let last: number | null = null;
      for (let i = n - 1; i >= 0; i--) if (s.data[i] !== null) { last = s.data[i]; break; }
      const val = fmtValue(last, pct ? "%" : undefined, decimals);
      return textWidth(visible.length > 1 ? `${s.name}  ${val}` : val, 10.5) + 22;
    });
    right = Math.min(Math.max(...widths, 30), width * 0.32);
  }
  const left = Math.max(...tickLabels.map((t) => textWidth(t, 10.5))) + 14;
  const hasEventTop = (spec.annotations ?? []).some((a) => a.type === "event");
  const M = { top: hasEventTop ? 24 : 18, right, bottom: 26, left };
  const PW = Math.max(width - M.left - M.right, 40);
  const PH = Math.max(height - M.top - M.bottom, 40);
  const band = PW / Math.max(n, 1);
  const inset = isLine ? Math.min(band / 2, 10) : band / 2;
  const cx = isLine && n > 1
    ? (i: number) => M.left + inset + (i * (PW - 2 * inset)) / (n - 1)
    : (i: number) => M.left + band * (i + 0.5);
  const y0 = ticks[0];
  const y1 = ticks[ticks.length - 1];
  const y = (v: number) => M.top + PH - ((v - y0) / (y1 - y0 || 1)) * PH;
  const maxLabel = Math.max(...spec.x.map((l) => Math.min(textWidth(l, 10.5), 110)));
  const labelEvery = Math.max(1, Math.ceil((maxLabel + 8) / Math.max(band, 1)));
  const projIndex = Math.min(...spec.series.map((s, i) => (!hidden.has(i) && s.projected_from ? spec.x.indexOf(s.projected_from) : Infinity)));

  const colorOf = (si: number, i: number) => {
    const base = theme.series[si % theme.series.length];
    if (hlS >= 0) return si === hlS ? base : theme.muted;
    if (hlX >= 0 && i >= 0) return i === hlX ? base : theme.muted;
    return base;
  };
  return {
    M, PW, PH, n, cx, band, y, ticks, tickLabels, decimals, visible, colorOf, isBar, stacked, isLine,
    projIndex: Number.isFinite(projIndex) ? projIndex : -1, labelEvery, hlX, hlS, endLabelMode,
  };
}
