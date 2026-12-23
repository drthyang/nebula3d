// The Bragg-profile page's population of peaks: each peak's width per axis,
// the trend of the widths with |Q|, where a peak stands against that trend, and the peak table's order and
// find box.
//
// Widths: `width_q` is the punch radius (pad and floor included); the
// `measured_width_q` beside it is the data's own width on the same scale
// (pipeline.py: n_sigma × the measured σ, pad-free), null where the peak could
// not be measured and absent from records written before it was kept.
//
// The names here are the page's own.  NEBULA Pilot reads the record through
// its bragg_peaks tool and keeps that tool's words ("not measured",
// "resolution-limited"); nothing bragg_peaks imports reads this file's text
// (llm/__tests__/braggPeaksUnchanged.test.ts).

import type { BraggPeakWidth } from "../api/types";

// ---- width accessors ----

/** The punch radius along axis `a` (Å⁻¹). */
export const fittedQ = (p: BraggPeakWidth, a: number): number => p.width_q[a];

/** The measured width along axis `a` (Å⁻¹): null where not measured; the punch radius in a record with no measured widths. */
export const measuredQ = (p: BraggPeakWidth, a: number): number | null => {
  const m = p.measured_width_q;
  if (m === undefined) return finite(p.width_q[a]);
  return m === null ? null : finite(m[a]);
};

/** The measured width along hkl axis `a` (r.l.u.), null where absent. */
export const measuredHkl = (p: BraggPeakWidth, a: number): number | null => {
  const m = p.measured_width_hkl;
  if (m === undefined || m === null) return null;
  return m[a];
};

/** Is the measured width along axis `a` under the half-voxel pad? */
export const resLimited = (p: BraggPeakWidth, a: number): boolean => Boolean(p.resolution_limited?.[a]);

/**
 * The multiple of the core's σ the record gives as a measured width
 * (PunchParams.integer_fit_radius_n_sigma, default 2.5).  The console has no
 * control for it, but a run made another way can set another, and the record
 * does not hold the run's own: the page calls 2.5 the default wherever it
 * shows it.
 */
export const MEASURED_N_SIGMA_DEFAULT = 2.5;

/** Could the peak's width be measured at all? */
export const measurable = (p: BraggPeakWidth): boolean => p.measured_width_q !== null;

/**
 * The half-voxel pad floor along one axis, which the record does not hold,
 * estimated from its resolution-limited flags: midway between the widest
 * measured width flagged and the narrowest not flagged.  Null when no width
 * is flagged, and when none is unflagged: a flagged width is under the floor
 * by an unknown margin (often it is 0), so it is never given as the floor.
 *
 * Each flag is paired with the width on the axis it was set on.  The flags
 * are per width axis of the record (nebula3d.pipeline
 * bragg_profile_from_records): H, K, L in a record on the reciprocal axes,
 * whose Å⁻¹ widths are along the same axes; ρ, θ, φ in a `spherical` record,
 * where they say nothing of a width along H, K or L, so that record gives no
 * H, K, L estimate.
 */
export function floorEstimate(peaks: readonly BraggPeakWidth[], axis: number, frame: "q" | "hkl", spherical: boolean): number | null {
  const hkl = frame === "hkl";
  if (hkl && spherical) return null;
  let flaggedMax = -Infinity;
  let cleanMin = Infinity;
  for (const p of peaks) {
    const w = hkl ? measuredHkl(p, axis) : measuredQ(p, axis);
    if (w == null || !Number.isFinite(w)) continue;
    if (resLimited(p, axis)) flaggedMax = Math.max(flaggedMax, w);
    else cleanMin = Math.min(cleanMin, w);
  }
  if (flaggedMax > -Infinity && cleanMin < Infinity && cleanMin > flaggedMax) return (flaggedMax + cleanMin) / 2;
  return null;
}

const finite = (v: number | null | undefined): number | null => (v != null && Number.isFinite(v) ? v : null);

// ---- small statistics ----

/** Quantile `f` (0–1) of ascending `sorted`, linear between samples; NaN when empty. */
export function quantile(sorted: readonly number[], f: number): number {
  const n = sorted.length;
  if (!n) return NaN;
  // position f·(n − 1) between samples ⌊pos⌋ and ⌈pos⌉
  const pos = Math.min(1, Math.max(0, f)) * (n - 1);
  const lo = Math.floor(pos);
  const hi = Math.min(n - 1, lo + 1);
  return sorted[lo] + (pos - lo) * (sorted[hi] - sorted[lo]);
}

/** Median of the finite values, null when there are none. */
export function median(xs: readonly (number | null | undefined)[]): number | null {
  const v = xs.filter((x): x is number => x != null && Number.isFinite(x)).sort((a, b) => a - b);
  return v.length ? quantile(v, 0.5) : null;
}

// ---- the trend of the widths with |Q| ----

/**
 * The trend of one axis's widths with |Q|: the straight line
 * width = a + b·|Q| through the narrower widths, level beyond the first and
 * last |Q| bin it was fitted to.  Null when no peak has a width on the axis.
 */
export interface Trend {
  a: number; // Å⁻¹
  b: number; // Å⁻¹ per Å⁻¹
  qLo: number; // the first bin's |Q|: the trend is level below it
  qHi: number; // the last bin's |Q|: level above it
  bins: { q: number; w: number; n: number }[]; // each bin's median |Q| and TREND_QUANTILE width
}

/** At most this many |Q| bins, each with at least TREND_MIN_PER_BIN peaks (one bin under that). */
export const TREND_BINS = 12;
export const TREND_MIN_PER_BIN = 20;
/**
 * The trend follows this quantile of the widths in each |Q| bin, not the
 * median: a sample can hold a second, broader population of peaks (a width
 * that depends on the direction of Q, diffuse intensity under some nodes),
 * and where that population is near half of a bin its median falls on
 * neither.  The lower quartile stays on the narrow one.
 */
export const TREND_QUANTILE = 0.25;

/**
 * The trend of the widths along `axis`: TREND_QUANTILE of the widths in bins
 * of equal count along |Q|, and through those the Theil–Sen line (slope: the
 * median of the slopes between every two bins; intercept: the median of
 * w − slope·|Q|), which a few bins that hold only broad peaks do not move.
 * Only widths that were measured and are not at the half-voxel floor count.
 */
export function widthTrend(peaks: readonly BraggPeakWidth[], axis: number): Trend | null {
  const pts: [number, number][] = [];
  for (const p of peaks) {
    const w = measuredQ(p, axis);
    if (w == null || !(w > 0) || !Number.isFinite(p.q_abs) || resLimited(p, axis)) continue;
    pts.push([p.q_abs, w]);
  }
  pts.sort((a, b) => a[0] - b[0]);
  const n = pts.length;
  if (!n) return null;
  const count = Math.max(1, Math.min(TREND_BINS, Math.floor(n / TREND_MIN_PER_BIN)));
  const bins: Trend["bins"] = [];
  for (let k = 0; k < count; k++) {
    const part = pts.slice(Math.round((k * n) / count), Math.round(((k + 1) * n) / count));
    if (!part.length) continue;
    const ws = part.map((x) => x[1]).sort((x, y) => x - y);
    bins.push({ q: quantile(part.map((x) => x[0]), 0.5), w: quantile(ws, TREND_QUANTILE), n: part.length });
  }
  const slopes: number[] = [];
  for (let i = 0; i < bins.length; i++) {
    for (let j = i + 1; j < bins.length; j++) {
      if (bins[j].q > bins[i].q) slopes.push((bins[j].w - bins[i].w) / (bins[j].q - bins[i].q));
    }
  }
  const b = median(slopes) ?? 0;
  const a = median(bins.map((x) => x.w - b * x.q)) ?? 0;
  return { a, b, qLo: bins[0].q, qHi: bins[bins.length - 1].q, bins };
}

/** A trend's width at `q`; null with no trend. */
export function trendAt(trend: Trend | null | undefined, q: number): number | null {
  if (!trend || !Number.isFinite(q)) return null;
  const v = trend.a + trend.b * Math.min(trend.qHi, Math.max(trend.qLo, q));
  // a line that reaches zero inside its own range (a steep slope over few bins): the bins' middle width
  return v > 0 ? v : median(trend.bins.map((x) => x.w));
}

// ---- where a peak stands against the trend ----

/**
 * A peak's class, one per peak: "none" (no width measured); else "broad" (a
 * measured width over `factor` × the trend at its |Q|); else "res" (a width
 * at the half-voxel floor); else "clean".
 */
export type PeakClass = "none" | "broad" | "res" | "clean";
export const PEAK_CLASSES: PeakClass[] = ["clean", "res", "broad", "none"];
export const CLASS_LABEL: Record<PeakClass, string> = {
  clean: "as the trend",
  res: "resolution-limited",
  broad: "broader than trend",
  // The record holds no width and not the reason (nebula3d.analysis.bragg
  // BraggRemover._core_moments returns none when the core has under 3
  // voxels, when the peak voxel has no excess over the background, and when
  // the core's cut does not clear the noise of the fit window, which a
  // strong, broad peak that fills the window fails too).  The page states no
  // cause for a peak; the usual ones are behind the classes' "?".
  none: "no width recorded",
};

/** The multiples of the trend the page offers as "broader than trend", and the one it opens with. */
export const BROAD_FACTORS = [1.5, 2, 3] as const;
export const BROAD_FACTOR = 2;

export interface PeakStanding {
  cls: PeakClass;
  trend: (number | null)[]; // the trend at the peak's |Q|, per axis
  ratio: (number | null)[]; // measured ÷ trend, per axis
  broad: boolean[]; // per axis: over `factor` × the trend, and not at the floor
  worst: number | null; // the largest ratio over the axes
  worstAxis: number; // its axis, −1 with no ratio
}

/**
 * The ratio the table shows and sorts by: the largest measured ÷ trend over
 * the axes whose width is a measurement.  A width at the half-voxel floor is
 * set by the grid, so its ratio is not shown; null when no axis is left.
 */
export function shownWorst(p: BraggPeakWidth, s: PeakStanding): number | null {
  let worst: number | null = null;
  s.ratio.forEach((r, a) => {
    if (r != null && !resLimited(p, a) && (worst == null || r > worst)) worst = r;
  });
  return worst;
}

export function peakStanding(p: BraggPeakWidth, trends: readonly (Trend | null)[], factor: number = BROAD_FACTOR): PeakStanding {
  const trend = trends.map((t) => trendAt(t, p.q_abs));
  const ratio = trend.map((t, a) => {
    const w = measuredQ(p, a);
    return w != null && t != null && t > 0 ? w / t : null;
  });
  const broad = ratio.map((r, a) => r != null && r > factor && !resLimited(p, a));
  let worst: number | null = null, worstAxis = -1;
  ratio.forEach((r, a) => {
    if (r != null && (worst == null || r > worst)) { worst = r; worstAxis = a; }
  });
  const none = !measurable(p) || trends.every((_, a) => measuredQ(p, a) == null);
  const cls: PeakClass = none ? "none" : broad.some(Boolean) ? "broad" : trends.some((_, a) => resLimited(p, a)) ? "res" : "clean";
  return { cls, trend, ratio, broad, worst, worstAxis };
}

// ---- the peak table: text, order, find ----

/** An hkl index as the page writes it: an integer within 0.05, else two decimals. */
export const hklNumber = (x: number): string => (Math.abs(x - Math.round(x)) < 0.05 ? String(Math.round(x)) : x.toFixed(2));

export function hklStr(c: readonly number[]): string {
  return c.map(hklNumber).join(" ");
}

/** Is `b` the peak a Pilot check listed at `a`? (bragg_peaks gives hkl to 4 significant figures.) */
export const sameHkl = (a: readonly number[], b: readonly number[]): boolean => a.every((x, i) => Math.abs(x - b[i]) <= 1e-3 * Math.max(1, Math.abs(x)));

export type SortKey = "hkl" | "q" | "intensity" | "significance" | "w0" | "w1" | "w2" | "ratio" | "found";
export interface Sort {
  key: SortKey;
  dir: 1 | -1; // 1 ascending
}

/** The direction a column sorts in when first clicked: position ascending, sizes largest first. */
export const firstDir = (key: SortKey): 1 | -1 => (key === "hkl" || key === "q" || key === "found" ? 1 : -1);

function sortNumber(p: BraggPeakWidth, s: PeakStanding, key: SortKey): number | null {
  switch (key) {
    case "q": return finite(p.q_abs);
    case "intensity": return finite(p.intensity);
    case "significance": return finite(p.significance);
    case "w0": return measuredQ(p, 0);
    case "w1": return measuredQ(p, 1);
    case "w2": return measuredQ(p, 2);
    case "ratio": return shownWorst(p, s);
    default: return null;
  }
}

/**
 * `listed` (indices into `peaks`) in the table's order.  A peak with no value
 * in the sorted column goes last in either direction; ties keep |Q| order.
 */
export function orderPeaks(
  peaks: readonly BraggPeakWidth[],
  standings: readonly PeakStanding[],
  listed: readonly number[],
  sort: Sort,
): number[] {
  const byQ = (a: number, b: number) => peaks[a].q_abs - peaks[b].q_abs || a - b;
  const out = [...listed];
  if (sort.key === "hkl") {
    out.sort((a, b) => {
      const x = peaks[a].center_hkl, y = peaks[b].center_hkl;
      return sort.dir * (x[0] - y[0] || x[1] - y[1] || x[2] - y[2]) || a - b;
    });
    return out;
  }
  if (sort.key === "found") {
    const name = (i: number) => peaks[i].found_by ?? "";
    out.sort((a, b) => (!name(a) !== !name(b) ? (name(a) ? -1 : 1) : sort.dir * name(a).localeCompare(name(b)) || byQ(a, b)));
    return out;
  }
  const v = (i: number) => sortNumber(peaks[i], standings[i], sort.key);
  out.sort((a, b) => {
    const x = v(a), y = v(b);
    if (x == null || y == null) return x == null && y == null ? byQ(a, b) : x == null ? 1 : -1;
    return sort.dir * (x - y) || byQ(a, b);
  });
  return out;
}

/**
 * Does the peak's hkl, as the table writes it, begin with what was typed?
 * "2 0" finds every 2 0 l; the number still being typed may be partial ("1"
 * finds 1, 10, 1.33); a number followed by a space is whole.
 */
export function matchesHkl(p: BraggPeakWidth, query: string): boolean {
  const text = query.replace(/[−–]/g, "-");
  const tokens = text.split(/[\s,]+/).filter(Boolean);
  if (!tokens.length) return true;
  if (tokens.length > 3) return false;
  const whole = /[\s,]$/.test(text);
  const own = p.center_hkl.map(hklNumber);
  return tokens.every((t, i) => (i < tokens.length - 1 || whole ? own[i] === t : own[i].startsWith(t)));
}

/** Were all three widths measured, each above zero and none at the half-voxel floor? */
export const threeRealWidths = (p: BraggPeakWidth): boolean =>
  p.measured_width_q != null &&
  [0, 1, 2].every((a) => {
    const w = measuredQ(p, a);
    return w != null && w > 0 && !resLimited(p, a);
  });

/**
 * Is the peak whole inside the volume: on H, K and L, its centre at least
 * its recorded punch half-width from both faces?  True when the volume's
 * ranges are not known.
 */
export function wholeInside(p: BraggPeakWidth, ranges: readonly (readonly number[])[] | null | undefined): boolean {
  if (!ranges) return true;
  return [0, 1, 2].every((a) => {
    const lo = Math.min(ranges[a][0], ranges[a][1]), hi = Math.max(ranges[a][0], ranges[a][1]);
    const half = Math.abs(p.width_hkl?.[a] ?? 0);
    return Number.isFinite(half) && p.center_hkl[a] - half >= lo && p.center_hkl[a] + half <= hi;
  });
}

/** Is the peak at a lattice node, by the record's own fields: found by the node test, or the Bragg peak of a node the search claimed? */
export const atNode = (p: BraggPeakWidth): boolean => p.found_by === "integer" || p.source_node_hkl != null;

/**
 * The peak a profile opens on: one that shows the page at work.
 *
 * Peaks at lattice nodes come first: a search entry elsewhere is tried only
 * when the record has no peak at a node (the page is about the Bragg peaks,
 * and a weak off-lattice entry with tidy widths is not one).  Among the
 * peaks so chosen, the first of these groups that is not empty gives the
 * peak:
 *
 *   1. three real widths, whole inside the volume: every width measured,
 *      above zero and none at the half-voxel floor, and the peak with its
 *      recorded punch ellipsoid clear of the volume's faces on H, K and L;
 *   2. some measured width, whole inside the volume (a peak cut by a face
 *      opens with part of each slice blank, and its widths are of what is
 *      left of it);
 *   3. three real widths;
 *   4. some measured width;
 *   5. any peak.
 *
 * Within a group, peak by peak: the most significant; a peak with no
 * significance comes after those that have one, the most intense first; one
 * with neither comes last, in the record's order.  −1 for no peaks.
 * `ranges` are the volume's H, K and L ranges; without them no peak counts
 * as cut by a face.
 */
export function defaultPeak(peaks: readonly BraggPeakWidth[], ranges?: readonly (readonly number[])[] | null): number {
  // larger is better, compared entry by entry: has a significance, has an intensity, the figure itself
  const rank = (p: BraggPeakWidth): [number, number, number] => {
    const sig = finite(p.significance), int = finite(p.intensity);
    return [sig != null ? 1 : 0, sig == null && int != null ? 1 : 0, sig ?? int ?? 0];
  };
  const better = (a: readonly number[], b: readonly number[]): boolean => {
    for (let k = 0; k < a.length; k++) if (a[k] !== b[k]) return a[k] > b[k];
    return false; // a tie keeps the earlier peak
  };
  const top = (among: (p: BraggPeakWidth) => boolean): number => {
    let best = -1, bestRank: number[] = [];
    peaks.forEach((p, i) => {
      if (!among(p)) return;
      const r = rank(p);
      if (best < 0 || better(r, bestRank)) { best = i; bestRank = r; }
    });
    return best;
  };
  const someWidth = (p: BraggPeakWidth) => [0, 1, 2].some((a) => measuredQ(p, a) != null);
  const inside = (p: BraggPeakWidth) => wholeInside(p, ranges);
  const groups: ((p: BraggPeakWidth) => boolean)[] = [
    (p) => threeRealWidths(p) && inside(p),
    (p) => someWidth(p) && inside(p),
    threeRealWidths,
    someWidth,
    () => true,
  ];
  for (const node of [true, false]) {
    for (const among of groups) {
      const at = top((p) => atNode(p) === node && among(p));
      if (at >= 0) return at;
    }
  }
  return -1;
}
