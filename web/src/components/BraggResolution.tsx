// The Bragg-profile page's plot of peak width against |Q|: each peak's
// measured width, one panel per width axis on a shared |Q| axis.  It is a
// scatter of what was measured, sample broadening included, not an
// instrument's resolution function.  Each panel carries the widths' trend (a
// line through the narrower widths, braggPopulation.ts), the multiple of it
// above which a width counts as broader, the half-voxel floor, and the
// widths' histogram in its right margin.  A dot's colour and shape are the
// peak's standing on that axis: as the trend (the axis colour), under the
// floor (a grey ring, at the panel's foot when the width is zero), over that
// multiple of the trend (red); a peak with no width on the axis is a tick on
// the |Q| axis.  The axis colours mean the axes and nothing else.  The
// legend lists what is drawn and no more (braggResolutionPlot.plotLegend).
//
// The dots are drawn on a canvas (a profile holds thousands of peaks); what
// changes with the pointer or the selection is DOM over it, placed with the
// same geometry (braggResolutionPlot.ts).

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import type { BraggPeakWidth } from "../api/types";
import { useGlow } from "../llm/highlight";
import type { ClassId } from "../llm/examine/overlays";
import { floorVaries, widthText, type Extents } from "./braggFloor";
import { FLOOR_ESTIMATE_TITLE, FLOOR_TITLE, MEASURED_NOTE } from "./braggPeakFacts";
import {
  BROAD_FACTORS,
  CLASS_LABEL,
  hklStr,
  measuredQ,
  resLimited,
  sameHkl,
  shownWorst,
  trendAt,
  type PeakStanding,
  type Trend,
} from "./braggPopulation";
import {
  axisNote,
  floorDrawn,
  histogramDrawn,
  isClipped,
  linTicks,
  logTicks,
  nearestPoint,
  panelHistogram,
  PLOT,
  plotGeometry,
  plotLegend,
  trendDrawn,
  tickText,
  widthDomain,
  xOf,
  yOf,
  type PlotGeom,
} from "./braggResolutionPlot";
import { Segmented } from "./ui";

/** A width axis of the profile: its index, name (ρ, θ, φ or a*, b*, c*) and colour. */
export interface WidthAxis {
  i: 0 | 1 | 2;
  label: string;
  color: string;
}

/** A peak a Pilot check listed, ringed on the plot (the Highlights). */
export interface ScatterMark {
  hkl: number[];
  cls: ClassId;
  color: string;
  dash: "solid" | "dashed" | "dotted";
  label?: string;
}

const INK = {
  well: "#0d1014",
  grid: "#1a212b",
  frame: "#2a323d",
  tick: "#56627a",
  title: "#8b94a3",
  trend: "#e8ebf0",
  floor: "#6c7686",
  res: "#cdd4df", // neutral: no class takes an axis's colour
  broad: "#ef6a6a",
  rug: "#8b94a3",
} as const;
const MONO = '500 10px ui-monospace, "SF Mono", Menlo, Consolas, monospace';
const HIST_BINS = 24;
const REACH = 9; // px: how near the pointer picks a dot

// A dot's kind on its axis.
const CLEAN = 0, RES = 1, BROAD = 2, RUG = 3;

interface Points {
  x: Float32Array;
  y: Float32Array;
  peak: Int32Array;
  axis: Uint8Array;
  kind: Uint8Array;
  high: Uint8Array; // 1: above the panel's top, drawn at the edge
  n: number;
}

interface Props {
  peaks: BraggPeakWidth[];
  axes: WidthAxis[];
  extents: Extents;
  trends: (Trend | null)[];
  standings: PeakStanding[];
  factor: number; // a width over this multiple of the trend is "broader than trend"
  onFactor: (f: number) => void;
  floors: ([number, number] | null)[]; // the half-voxel floor per axis (Å⁻¹): its lowest and highest over the peaks; null when not known
  floorsExact?: boolean; // from the volume's grid (braggFloor.ts); else an estimate from the record's flags
  peakFloors?: (number | null)[][]; // per peak, per axis: the floor its width was tested against
  shown: ReadonlySet<number> | null; // the peaks the table lists (null: all); the rest are dimmed
  selected: number; // index into peaks, −1 for none
  onSelect: (i: number) => void;
  marks?: ScatterMark[];
}

export function BraggResolution({ peaks, axes, extents, trends, standings, factor, onFactor, floors, floorsExact = false, peakFloors, shown, selected, onSelect, marks = [] }: Props) {
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [w, setW] = useState(0);
  const [log, setLog] = useState(false);
  const [hover, setHover] = useState<{ peak: number; x: number; y: number } | null>(null);
  const glow = useGlow("bragg", "punch");

  useLayoutEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const read = () => setW(Math.round(el.clientWidth));
    read();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // The widths per axis, the plot's layout, and where every dot is.
  const values = useMemo(
    () => axes.map((ax) => peaks.map((p) => measuredQ(p, ax.i)).filter((v): v is number => v != null && v > 0)),
    [peaks, axes],
  );
  const qRange = useMemo<[number, number]>(() => {
    const qs = peaks.map((p) => p.q_abs).filter(Number.isFinite);
    return qs.length ? [Math.min(...qs), Math.max(...qs)] : [0, 1];
  }, [peaks]);
  const geom = useMemo<PlotGeom | null>(() => {
    if (!(w > PLOT.left + PLOT.right + 40)) return null;
    // the "broader" line at its highest stays in view
    const top = (a: number) => factor * Math.max(trendAt(trends[a], qRange[0]) ?? 0, trendAt(trends[a], qRange[1]) ?? 0);
    // (the floor's lowest sets a log panel's foot, its highest stays in view)
    return plotGeometry(w, qRange[1] * 1.04, axes.map((_, a) => widthDomain(values[a], Math.max(top(a), floors[a]?.[1] ?? 0), floors[a]?.[0] ?? null, log)), log);
  }, [w, qRange, axes, values, trends, factor, floors, log]);

  const points = useMemo<Points | null>(() => {
    if (!geom) return null;
    const cap = peaks.length * axes.length;
    const pt: Points = { x: new Float32Array(cap), y: new Float32Array(cap), peak: new Int32Array(cap), axis: new Uint8Array(cap), kind: new Uint8Array(cap), high: new Uint8Array(cap), n: 0 };
    peaks.forEach((p, i) => {
      if (!Number.isFinite(p.q_abs)) return;
      const x = xOf(geom, p.q_abs);
      axes.forEach((ax, a) => {
        const width = measuredQ(p, ax.i);
        const k = pt.n++;
        pt.x[k] = x;
        pt.peak[k] = i;
        pt.axis[k] = a;
        const foot = geom.panels[a].y0 + geom.panels[a].h - 4;
        // no width on this axis: a tick on the |Q| axis
        if (width == null || (!(width > 0) && !resLimited(p, ax.i))) {
          pt.kind[k] = RUG;
          pt.y[k] = foot;
          return;
        }
        pt.kind[k] = resLimited(p, ax.i) ? RES : standings[i]?.broad[ax.i] ? BROAD : CLEAN;
        pt.high[k] = isClipped(geom, a, width) ? 1 : 0;
        // a width under the floor, zero included: a ring, kept whole inside the panel
        pt.y[k] = pt.high[k] ? geom.panels[a].y0 + 6 : Math.min(foot, yOf(geom, a, width));
      });
    });
    return pt;
  }, [geom, peaks, axes, standings]);

  useEffect(() => {
    const cv = canvas.current;
    if (!cv || !geom || !points) return;
    const ctx = cv.getContext("2d");
    if (!ctx) return;
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(geom.w * dpr);
    cv.height = Math.round(geom.h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, geom.w, geom.h);
    draw(ctx, geom, points, { axes, extents, trends, factor, floors, values, shown, qRange });
  }, [geom, points, axes, extents, trends, factor, floors, values, shown, qRange]);

  const pick = (e: { clientX: number; clientY: number }) => {
    const cv = canvas.current;
    if (!cv || !points) return null;
    const r = cv.getBoundingClientRect();
    // the canvas may be shown at a scale (the console's zoom): pointer px to canvas px
    const sx = r.width ? cv.clientWidth / r.width : 1;
    const sy = r.height ? cv.clientHeight / r.height : 1;
    const k = nearestPoint(points.x.subarray(0, points.n), points.y.subarray(0, points.n), (e.clientX - r.left) * sx, (e.clientY - r.top) * sy, REACH);
    return k < 0 ? null : { peak: points.peak[k], x: points.x[k], y: points.y[k] };
  };

  // What the canvas draws, for the legend: it lists that and no more.
  const legendKeys = useMemo(() => {
    if (!geom || !points) return [];
    let rug = false;
    for (let k = 0; k < points.n && !rug; k++) rug = points.kind[k] === RUG;
    return plotLegend({
      trend: trends.some((t) => trendDrawn(t, qRange)),
      floor: axes.some((_, a) => floorDrawn(geom, a, floors[a]?.[0]) || floorDrawn(geom, a, floors[a]?.[1])),
      rug,
      histogram: values.some((v, a) => histogramDrawn(geom, a, v, HIST_BINS)),
    });
  }, [geom, points, trends, axes, floors, values, qRange]);
  const floorsVary = floors.some(floorVaries);
  const legendEntry = {
    trend: <span key="trend" className="bragg-leg" title="A straight line through the 25th percentile of the widths in each bin of |Q|: a quarter of a bin's widths are narrower, so it follows the narrower peaks"><i className="bragg-leg-trend" />trend</span>,
    over: <span key="over" className="bragg-leg" title="A width above this line counts as broader than trend"><i className="bragg-leg-over" />{factor}× the trend</span>,
    floor: <span key="floor" className="bragg-leg" title={floorsExact ? FLOOR_TITLE : FLOOR_ESTIMATE_TITLE}><i className="bragg-leg-floor" />{!floorsExact ? "half-voxel floor (estimate)" : floorsVary ? "half-voxel floor: lowest and highest over the peaks" : "half-voxel floor"}</span>,
    rug: <span key="rug" className="bragg-leg" title="A tick on the |Q| axis: a peak at that |Q| with no width on this panel's axis"><i className="bragg-leg-rug" />tick: no width</span>,
    histogram: <span key="histogram" className="bragg-leg" title="The bars at the right of each panel: how many peaks have each width, on the panel's own width axis. The longest bar is the most common width."><i className="bragg-leg-hist" />bars: peaks at each width</span>,
  };

  const sel = selected >= 0 ? peaks[selected] : undefined;
  const tip = hover && peaks[hover.peak] ? { p: peaks[hover.peak], s: standings[hover.peak] } : null;

  return (
    <div className={`bragg-panel bragg-scatter${glow ? " ai-glow" : ""}`}>
      <div className="bragg-panel-head">
        <span className="bragg-eyebrow">Peak width against |Q|</span>
        <span className="bragg-res-tools">
          <span className="bragg-res-tool">
            broader: over
            <Segmented
              options={BROAD_FACTORS.map((f) => `${f}×`)}
              value={`${factor}×`}
              label="A width over this multiple of the trend counts as broader than trend"
              onChange={(v) => onFactor(parseFloat(v))}
            />
          </span>
          <Segmented options={["lin", "log"]} value={log ? "log" : "lin"} label="Width axis scale" onChange={(v) => setLog(v === "log")} />
        </span>
      </div>
      <div className="bragg-legend">
        {/* the class marks (dot, ring, red dot) are the summary row's chips, with the same symbols */}
        {legendKeys.map((k) => legendEntry[k])}
      </div>
      <div
        ref={wrap}
        className="bragg-res"
        style={geom ? { height: geom.h } : undefined}
        onPointerMove={(e) => setHover(pick(e))}
        onPointerLeave={() => setHover(null)}
        onClick={(e) => {
          const hit = pick(e);
          if (hit) onSelect(hit.peak);
        }}
      >
        <canvas
          ref={canvas}
          className="bragg-res-canvas"
          role="img"
          aria-label={`Measured width (${MEASURED_NOTE}) of ${peaks.length} Bragg peaks against |Q|, one panel for each of ${axes.map((a) => a.label).join(", ")}. The peak table below lists the same peaks.`}
        />
        {geom && sel && Number.isFinite(sel.q_abs) && (
          <>
            <i className="bragg-res-guide" style={{ left: xOf(geom, sel.q_abs), top: PLOT.top, height: geom.h - PLOT.top - PLOT.bottom }} />
            {axes.map((ax, a) => {
              const width = measuredQ(sel, ax.i);
              if (width == null || (!(width > 0) && !resLimited(sel, ax.i))) return null;
              const y = isClipped(geom, a, width) ? geom.panels[a].y0 + 6 : Math.min(geom.panels[a].y0 + geom.panels[a].h - 4, yOf(geom, a, width));
              return <i key={ax.i} className="bragg-res-sel" style={{ left: xOf(geom, sel.q_abs), top: y }} />;
            })}
          </>
        )}
        {geom &&
          marks.map((m, mi) => {
            // The listed peak's dots, one per axis, ringed; its name over the highest.
            const p = peaks.find((x) => sameHkl(m.hkl, x.center_hkl));
            if (!p || !Number.isFinite(p.q_abs)) return null;
            const ys = axes.flatMap((ax, a) => {
              const width = measuredQ(p, ax.i);
              return width != null && width > 0 ? [isClipped(geom, a, width) ? geom.panels[a].y0 + 6 : yOf(geom, a, width)] : [];
            });
            const x = xOf(geom, p.q_abs);
            return (
              <span key={`m${mi}`} data-hl={m.cls}>
                {ys.map((y, k) => (
                  <span key={k} className="bragg-hl-ring" style={{ left: x, top: y, borderColor: m.color, borderStyle: m.dash }} />
                ))}
                {m.label && ys.length > 0 && (
                  <span className="bragg-hl-label" style={{ left: x, top: Math.min(...ys), color: m.color }}>
                    {m.label}
                  </span>
                )}
              </span>
            );
          })}
        {geom && hover && tip && (
          <div
            className={`bragg-res-tip${hover.x > geom.w * 0.6 ? " bragg-res-tip--left" : ""}${hover.y > geom.h * 0.7 ? " bragg-res-tip--up" : ""}`}
            style={{ left: hover.x, top: hover.y }}
          >
            <b>{hklStr(tip.p.center_hkl)}</b> · |Q| {tip.p.q_abs.toFixed(2)} Å⁻¹
            <br />
            {axes.map((ax) => {
              const width = measuredQ(tip.p, ax.i);
              return (
                <span key={ax.i} className="bragg-res-tip-w">
                  <span style={{ color: ax.color }}>{ax.label}</span> {widthText(width, resLimited(tip.p, ax.i), peakFloors?.[hover.peak]?.[ax.i])}
                </span>
              );
            })}
            <br />
            {tip.s && shownWorst(tip.p, tip.s) != null && `${shownWorst(tip.p, tip.s)!.toFixed(1)}× trend · `}
            {tip.s ? CLASS_LABEL[tip.s.cls] : ""}
          </div>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Canvas
// ---------------------------------------------------------------------------
function draw(
  ctx: CanvasRenderingContext2D,
  g: PlotGeom,
  pt: Points,
  d: Pick<Props, "axes" | "extents" | "trends" | "factor" | "floors" | "shown"> & { values: number[][]; qRange: [number, number] },
) {
  const on = (peak: number) => !d.shown || d.shown.has(peak);
  const qStep = linTicks(0, g.qMax, 6);
  ctx.lineJoin = "round";

  d.axes.forEach((ax, a) => {
    const p = g.panels[a];
    const bottom = p.y0 + p.h;
    ctx.fillStyle = INK.well;
    ctx.fillRect(g.left, p.y0, g.right - g.left, p.h);

    // grid and width ticks
    const ticks = (g.log ? logTicks(p.lo, p.hi) : linTicks(p.lo, p.hi)).filter((t) => g.log || t < p.hi * 0.97);
    ctx.strokeStyle = INK.grid;
    ctx.lineWidth = 1;
    ctx.fillStyle = INK.tick;
    ctx.font = MONO;
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (const t of ticks) {
      const y = Math.round(yOf(g, a, t)) + 0.5;
      line(ctx, g.left, y, g.right, y);
      ctx.fillText(tickText(t, ticks), g.left - 7, y);
    }
    for (const q of qStep) {
      if (!(q > 0)) continue;
      const x = Math.round(xOf(g, q)) + 0.5;
      if (x < g.right) line(ctx, x, p.y0, x, bottom);
    }

    ctx.save();
    ctx.beginPath();
    ctx.rect(g.left, p.y0, g.right - g.left, p.h);
    ctx.clip();

    // the trend from the first peak to the last: a line between its first and
    // last bins, level beyond them (as trendAt reads it)
    const tr = d.trends[a];
    const along = trendDrawn(tr, d.qRange) && tr ? [d.qRange[0], tr.qLo, tr.qHi, d.qRange[1]].filter((q, k, all) => q >= d.qRange[0] && q <= d.qRange[1] && all.indexOf(q) === k).sort((x, y) => x - y) : [];
    const trace = (times: number) => {
      ctx.beginPath();
      along.forEach((q, k) => ctx[k ? "lineTo" : "moveTo"](xOf(g, q), yOf(g, a, times * (trendAt(tr, q) ?? 0))));
    };
    // the half-voxel floor: one line, or its lowest and highest over the
    // peaks (with the span between them shaded) where it differs by direction
    const floor = d.floors[a];
    if (floor) {
      const [lo, hi] = floor;
      if (floorVaries(floor) && floorDrawn(g, a, hi)) {
        ctx.fillStyle = "rgba(108, 118, 134, 0.14)";
        ctx.fillRect(g.left, yOf(g, a, hi), g.right - g.left, yOf(g, a, Math.max(lo, p.lo)) - yOf(g, a, hi));
      }
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = INK.floor;
      ctx.lineWidth = 1.2;
      for (const f of floorVaries(floor) ? [lo, hi] : [hi]) {
        if (!floorDrawn(g, a, f)) continue;
        const y = Math.round(yOf(g, a, f)) + 0.5;
        line(ctx, g.left, y, g.right, y);
      }
      ctx.setLineDash([]);
    }

    // the dots: the dimmed first, then by kind so the rarer kinds stay on top
    const dot = (k: number, lit: boolean) => {
      const x = pt.x[k], y = pt.y[k];
      ctx.globalAlpha = lit ? 1 : 0.13;
      switch (pt.kind[k]) {
        case RUG:
          ctx.strokeStyle = INK.rug;
          ctx.lineWidth = 1.3;
          line(ctx, x, bottom, x, bottom - 7);
          break;
        case RES:
          ctx.strokeStyle = INK.res;
          ctx.lineWidth = 1.5;
          ctx.beginPath();
          ctx.arc(x, y, 3.4, 0, 2 * Math.PI);
          ctx.stroke();
          break;
        case BROAD:
          ctx.fillStyle = INK.broad;
          ctx.strokeStyle = INK.well;
          ctx.lineWidth = 1;
          ctx.beginPath();
          if (pt.high[k]) {
            ctx.moveTo(x, p.y0 + 2);
            ctx.lineTo(x - 4, p.y0 + 9);
            ctx.lineTo(x + 4, p.y0 + 9);
            ctx.closePath();
          } else ctx.arc(x, y, 3.6, 0, 2 * Math.PI);
          ctx.fill();
          ctx.stroke();
          break;
        default:
          // semi-transparent, so overlapping dots read as density
          ctx.fillStyle = `${ax.color}8c`;
          ctx.beginPath();
          ctx.arc(x, y, 2.5, 0, 2 * Math.PI);
          ctx.fill();
      }
    };
    for (const lit of [false, true]) {
      for (const kind of [CLEAN, RUG, RES, BROAD]) {
        for (let k = 0; k < pt.n; k++) {
          if (pt.axis[k] === a && pt.kind[k] === kind && on(pt.peak[k]) === lit) dot(k, lit);
        }
      }
    }
    ctx.globalAlpha = 1;

    // over the dots, so they read through a dense cloud: the trend, and the
    // multiple of it above which a width is "broader than trend"
    if (along.length) {
      trace(d.factor);
      ctx.setLineDash([5, 4]);
      ctx.strokeStyle = INK.well;
      ctx.lineWidth = 3;
      ctx.stroke();
      ctx.strokeStyle = INK.broad;
      ctx.lineWidth = 1.2;
      ctx.stroke();
      ctx.setLineDash([]);
      trace(1);
      ctx.strokeStyle = INK.well;
      ctx.lineWidth = 3.4;
      ctx.stroke();
      ctx.strokeStyle = INK.trend;
      ctx.lineWidth = 1.6;
      ctx.stroke();
    }
    ctx.restore();

    // the widths' histogram, on the panel's own width axis
    const counts = panelHistogram(g, a, d.values[a] ?? [], HIST_BINS);
    const most = Math.max(1, ...counts);
    const hx = g.right + PLOT.histGap;
    const hw = Math.max(1, g.w - PLOT.histPad - hx);
    const bh = p.h / HIST_BINS;
    ctx.fillStyle = `${ax.color}b3`;
    counts.forEach((c, b) => {
      if (c) ctx.fillRect(hx, bottom - (b + 1) * bh + 0.5, Math.max(1, (c / most) * hw), Math.max(1, bh - 1));
    });
    ctx.strokeStyle = INK.frame;
    ctx.lineWidth = 1;
    line(ctx, hx - 0.5, p.y0, hx - 0.5, bottom);

    // the axis's name
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    ctx.font = "700 12px system-ui, sans-serif";
    ctx.fillStyle = ax.color;
    ctx.fillText(ax.label, g.left + 8, p.y0 + 7);
    const note = axisNote(ax.label, d.extents);
    if (note) {
      const dx = ctx.measureText(ax.label).width;
      ctx.font = "500 10.5px system-ui, sans-serif";
      ctx.fillStyle = INK.title;
      ctx.fillText(note, g.left + 14 + dx, p.y0 + 8);
    }
  });

  // the shared |Q| axis and the two titles
  const last = g.panels[g.panels.length - 1];
  if (!last) return;
  const base = last.y0 + last.h;
  ctx.font = MONO;
  ctx.fillStyle = INK.tick;
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  for (const q of qStep) if (xOf(g, q) <= g.right) ctx.fillText(String(q), xOf(g, q), base + 6);
  ctx.textAlign = "left";
  ctx.fillText("peaks", g.right + PLOT.histGap, base + 6);
  ctx.font = "500 11px system-ui, sans-serif";
  ctx.fillStyle = INK.title;
  ctx.textAlign = "center";
  ctx.fillText("|Q|  (Å⁻¹)", (g.left + g.right) / 2, base + 19);
  ctx.save();
  ctx.translate(9, PLOT.top + (base - PLOT.top) / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.textBaseline = "middle";
  ctx.fillText(`measured width: ${MEASURED_NOTE}  (Å⁻¹)`, 0, 0);
  ctx.restore();
}

function line(ctx: CanvasRenderingContext2D, x0: number, y0: number, x1: number, y1: number) {
  ctx.beginPath();
  ctx.moveTo(x0, y0);
  ctx.lineTo(x1, y1);
  ctx.stroke();
}
