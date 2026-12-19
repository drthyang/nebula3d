// The Bragg-profile page's population of peaks: each peak's width per axis,
// the trend of the widths with |Q| (the resolution function as the data give
// it), where a peak stands against that trend, and the peak table's order and
// find box.
//
// Widths: `width_q` is the punch radius (pad and floor included); the
// `measured_width_q` beside it is the data's own width on the same scale
// (pipeline.py: n_sigma × the measured σ, pad-free), null where the peak could
// not be measured and absent from records written before it was kept.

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

/** Could the peak's width be measured at all? */
export const measurable = (p: BraggPeakWidth): boolean => p.measured_width_q !== null;

/**
 * The half-voxel pad floor along one axis, which the record does not hold,
 * estimated from its resolution-limited flags: midway between the widest
 * measured width flagged and the narrowest not flagged (the widest flagged
 * alone when none is unflagged; null when none is flagged).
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
  if (flaggedMax > -Infinity && cleanMin < Infinity) return (flaggedMax + cleanMin) / 2;
  if (flaggedMax > -Infinity) return flaggedMax;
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
  none: "not measured",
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
    case "ratio": return s.worst;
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

/**
 * The peak a profile opens on: the most significant of those whose width was
 * measured (by intensity where no significance is recorded); of all the peaks
 * when none was measured; the first peak when none has either figure; −1 for
 * no peaks.
 */
export function defaultPeak(peaks: readonly BraggPeakWidth[]): number {
  const anySig = peaks.some((p) => finite(p.significance) != null);
  const top = (among: (p: BraggPeakWidth) => boolean): number => {
    let best = -1, bestV = -Infinity;
    peaks.forEach((p, i) => {
      const v = among(p) ? finite(anySig ? p.significance : p.intensity) : null;
      if (v != null && v > bestV) { bestV = v; best = i; }
    });
    return best;
  };
  const measured = top((p) => [0, 1, 2].some((a) => measuredQ(p, a) != null));
  if (measured >= 0) return measured;
  const any = top(() => true);
  return any < 0 && peaks.length ? 0 : any;
}
