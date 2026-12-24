// Geometry of the Bragg-profile page's plot of widths against |Q| (BraggResolution.tsx):
// one panel per width axis, stacked on a shared |Q| axis, each with the
// widths' histogram in its right margin.  Pure, so the canvas, the pointer
// and the DOM marks over the canvas (selection, Pilot's rings) agree on where
// a peak is.

import { quantile } from "./braggPopulation";
import type { Extents } from "./braggFloor";

/** Margins and gaps (CSS px): tick labels left, the histogram right, the |Q| axis under the last panel. */
export const PLOT = { left: 60, right: 76, top: 4, bottom: 34, gap: 10, histGap: 9, histPad: 5 } as const;

/** A log panel shows at most this many decades under its top; a narrower width sits on the bottom edge. */
export const LOG_DECADES = 3;

/** The histogram's margin: narrower on a plot under 380 px wide (a phone), where the panels need the room. */
export const rightMargin = (w: number): number => (w < 380 ? 50 : PLOT.right);

/** A panel's height for a plot `w` px wide: 0.4 of the width, 170–240 px. */
export const panelHeight = (w: number): number => Math.round(Math.min(240, Math.max(170, w * 0.4)));

export interface Panel {
  y0: number; // top (px)
  h: number;
  lo: number; // the width at the bottom edge
  hi: number; // the width at the top edge
}
export interface PlotGeom {
  w: number;
  h: number;
  left: number; // the panels' x range (px)
  right: number;
  qMax: number; // |Q| at `right`; 0 is at `left`
  log: boolean;
  panels: Panel[];
}

/**
 * The width range a panel shows.  `keep` is a width that must stay in view
 * (the highest line drawn over the dots).  Linear: from 0 to a little above
 * the bulk (1.3 × the 98.5th percentile), so a few very wide peaks do not
 * flatten the rest (they are drawn at the top edge, isClipped).  Log: up to
 * the widest, and down to the narrowest or LOG_DECADES under the top,
 * whichever is higher (a width measured as almost nothing would otherwise
 * squeeze the rest into the top of the panel).
 */
export function widthDomain(values: readonly number[], keep: number, floor: number | null, log: boolean): [number, number] {
  const v = values.filter((x) => Number.isFinite(x) && x > 0).sort((a, b) => a - b);
  if (log) {
    const lo = Math.min(v.length ? v[0] : Infinity, floor != null && floor > 0 ? floor : Infinity);
    const hi = Math.max(v.length ? v[v.length - 1] : 0, keep);
    if (!(Number.isFinite(lo) && hi > lo)) return [0.001, 1];
    const top = hi * 1.25;
    return [Math.max(lo * 0.7, top / 10 ** LOG_DECADES), top];
  }
  const hi = Math.max(v.length ? quantile(v, 0.985) * 1.3 : 0, keep * 1.15, floor != null ? floor * 3 : 0);
  return [0, hi > 0 ? hi : 1];
}

/** The plot's layout for a canvas `w` px wide: `domains[a]` is panel a's width range. */
export function plotGeometry(w: number, qMax: number, domains: readonly [number, number][], log: boolean): PlotGeom {
  const ph = panelHeight(w);
  const panels = domains.map(([lo, hi], a) => ({ y0: PLOT.top + a * (ph + PLOT.gap), h: ph, lo, hi }));
  const n = panels.length;
  return {
    w,
    h: PLOT.top + n * ph + Math.max(0, n - 1) * PLOT.gap + PLOT.bottom,
    left: PLOT.left,
    right: Math.max(PLOT.left + 1, w - rightMargin(w)),
    qMax: qMax > 0 ? qMax : 1,
    log,
    panels,
  };
}

/** The x pixel of |Q| = q. */
export const xOf = (g: PlotGeom, q: number): number => g.left + (q / g.qMax) * (g.right - g.left);

/** How far up panel `a` a width sits, 0 (bottom) to 1 (top), unclamped. */
function rise(g: PlotGeom, a: number, width: number): number {
  const { lo, hi } = g.panels[a];
  // log: ln(w / lo) / ln(hi / lo); linear: (w − lo) / (hi − lo)
  if (g.log) return width > 0 ? Math.log(width / lo) / Math.log(hi / lo) : -Infinity;
  return (width - lo) / (hi - lo);
}

/** The y pixel of a width in panel `a`, held inside the panel. */
export function yOf(g: PlotGeom, a: number, width: number): number {
  const p = g.panels[a];
  return p.y0 + p.h - Math.min(1, Math.max(0, rise(g, a, width))) * p.h;
}

/** Is the width above the top of panel `a` (drawn at the edge, not where it is)? */
export const isClipped = (g: PlotGeom, a: number, width: number): boolean => rise(g, a, width) > 1;

const NICE = [1, 2, 5, 10];

/** At most `max` round ticks from lo up to hi (linear). */
export function linTicks(lo: number, hi: number, max = 4): number[] {
  if (!(hi > lo)) return [];
  const raw = (hi - lo) / max;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = mag * (NICE.find((n) => n * mag >= raw) ?? 10);
  const out: number[] = [];
  for (let i = Math.ceil(lo / step - 1e-9); i * step <= hi + step * 1e-9; i++) out.push(+(i * step).toPrecision(12));
  return out;
}

/** 1 and 3 times each power of ten inside (lo, hi) (log). */
export function logTicks(lo: number, hi: number): number[] {
  if (!(lo > 0 && hi > lo)) return [];
  const out: number[] = [];
  for (let k = Math.floor(Math.log10(lo)); k <= Math.ceil(Math.log10(hi)); k++) {
    for (const m of [1, 3]) {
      const v = +(m * 10 ** k).toPrecision(12);
      if (v >= lo && v <= hi) out.push(v);
    }
  }
  return out;
}

/** A width tick as text: enough decimals to tell the ticks apart. */
export function tickText(v: number, ticks: readonly number[]): string {
  const small = Math.min(...ticks.filter((t) => t > 0), Infinity);
  const d = !Number.isFinite(small) ? 2 : small < 0.00995 ? 3 : small < 0.0995 ? 2 : small < 0.995 ? 1 : 0;
  const step = ticks.length > 1 ? Math.abs(ticks[1] - ticks[0]) : small;
  const need = step < 0.00995 ? 3 : step < 0.0995 ? 2 : step < 0.995 ? 1 : 0;
  return v.toFixed(Math.max(d, need));
}

/** Counts of the widths in `bins` equal slices of panel `a`'s height, bottom first. */
export function panelHistogram(g: PlotGeom, a: number, values: readonly number[], bins: number): number[] {
  const out = new Array<number>(bins).fill(0);
  for (const v of values) {
    const f = rise(g, a, v);
    if (f >= 0 && f <= 1) out[Math.min(bins - 1, Math.floor(f * bins))] += 1;
  }
  return out;
}

/** The index of the point nearest (x, y) within `reach` px, −1 when none is. */
export function nearestPoint(xs: ArrayLike<number>, ys: ArrayLike<number>, x: number, y: number, reach: number): number {
  let best = -1, bestD = reach * reach;
  for (let i = 0; i < xs.length; i++) {
    const d = (xs[i] - x) ** 2 + (ys[i] - y) ** 2;
    if (d <= bestD) { bestD = d; best = i; }
  }
  return best;
}

/**
 * The plot's legend: an entry for each mark drawn in at least one panel, and
 * no other.  The class marks (dot, ring, red dot) are the summary row's
 * chips; these are the plot's own lines and margins.
 */
export interface PlotDrawn {
  trend: boolean; // a trend line of some length (and the "broader" line, a multiple of it): trendDrawn
  floor: boolean; // the half-voxel floor's line, inside a panel's range
  rug: boolean; // a tick on the |Q| axis: a peak with no width on that panel's axis
  histogram: boolean; // a bar in some panel's right margin (histogramDrawn)
}
export type PlotLegendKey = "trend" | "over" | "floor" | "rug" | "histogram";
export function plotLegend(drawn: PlotDrawn): PlotLegendKey[] {
  const keys: PlotLegendKey[] = [];
  if (drawn.trend) keys.push("trend", "over");
  if (drawn.floor) keys.push("floor");
  if (drawn.rug) keys.push("rug");
  if (drawn.histogram) keys.push("histogram");
  return keys;
}

/** Is the floor's line drawn in panel `a` (BraggResolution's canvas draws it by this)? */
export const floorDrawn = (g: PlotGeom, a: number, floor: number | null | undefined): boolean =>
  floor != null && floor > 0 && floor >= g.panels[a].lo && !isClipped(g, a, floor);

// What an axis measures, where its name says (the spherical punch frame,
// nebula3d.analysis.footprint.spherical_frame): ρ̂ along Q; φ̂ = ĉ* × ρ̂, the
// tangent of the circle about c* (perpendicular to both c* and Q); θ̂ = φ̂ × ρ̂,
// in the plane of Q and c*.  For a peak on c* itself the two are any pair
// across Q.
// h, k, l: legacy grid figures. a*, b*, c*: recorded full extents.
const SPHERICAL_NOTE: Record<string, string> = {
  ρ: "along Q",
  θ: "across Q, toward c*",
  φ: "across Q, around c*",
};
const FULL_EXTENT_NOTE: Record<string, string> = {
  "a*": "full extent along a*",
  "b*": "full extent along b*",
  "c*": "full extent along c*",
};
const GRID_NOTE: Record<string, string> = {
  h: "extent along a*",
  k: "extent along b*",
  l: "extent along c*",
};

/** Reciprocal labels alone cannot tell old Cartesian figures from new extents. */
export function axisNote(label: string, extents: Extents): string | undefined {
  return (extents === "extent" ? FULL_EXTENT_NOTE : extents === true ? GRID_NOTE : SPHERICAL_NOTE)[label];
}

/**
 * The three width axes' colours, the axes' alone on the Bragg page: pale
 * green, yellow, olive.  Chosen by search over sRGB so that each is at least
 * 10 ΔE00 (CIEDE2000) from the other two and from every other mark on the
 * page, under normal vision and under simulated protanopia, deuteranopia and
 * tritanopia (Machado, Oliveira and Fernandes 2009, severity 1): the least
 * distance is 11.8.  __tests__/braggColours.test.ts holds the method, the
 * other marks and the check.  Every axis is also named by its letter
 * wherever its colour is used.
 */
export const BRAGG_AXIS_COLORS = ["#c3ffb4", "#fff000", "#5a9600"] as const;

/**
 * Is a trend's line drawn?  It runs from the first peak's |Q| to the last's
 * (BraggResolution's canvas), so with one peak, or every peak at one |Q|, it
 * has no length and nothing shows.
 */
export const trendDrawn = (trend: unknown, qRange: readonly [number, number]): boolean => trend != null && qRange[1] > qRange[0];

/** Is a bar drawn in panel `a`'s right margin: does a width fall inside the panel's range? */
export const histogramDrawn = (g: PlotGeom, a: number, values: readonly number[], bins: number): boolean =>
  panelHistogram(g, a, values, bins).some((n) => n > 0);
