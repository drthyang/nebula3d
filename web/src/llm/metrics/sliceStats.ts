// Shared, pure statistics over a 2D slice (the binary-envelope `Slice`: a
// row-major Float32Array with NaN for masked voxels, plus physical x/y axes).
// These are the primitives every per-stage metric is built from, kept separate
// so they are trivially unit-testable without any of the domain logic.

import type { Slice } from "../../api/types";

// A minimal slice shape so metric code and tests need not build a full Slice.
export interface GridSlice {
  header: {
    nx: number;
    ny: number;
    x_axis: number[];
    y_axis: number[];
    robust_max?: number;
    axes_angle?: number; // real-space sections: angle between x and y axes (deg)
  };
  data: Float32Array | number[];
}

export const asGrid = (slice: Slice): GridSlice => slice;

const finiteOnly = (data: Float32Array | number[]): number[] => {
  const out: number[] = [];
  for (let i = 0; i < data.length; i++) {
    const v = data[i];
    if (Number.isFinite(v)) out.push(v);
  }
  return out;
};

export const roundSig = (value: number, digits = 3): number =>
  Number.isFinite(value) && value !== 0 ? Number(value.toPrecision(digits)) : value;

export const mean = (values: number[]): number =>
  values.length ? values.reduce((s, v) => s + v, 0) / values.length : 0;

// Population standard deviation: σ = √(Σ (vᵢ − v̄)² / N), divided by N (not N − 1); 0 for N < 2.
export const std = (values: number[]): number => {
  if (values.length < 2) return 0;
  const m = mean(values);
  return Math.sqrt(values.reduce((s, v) => s + (v - m) * (v - m), 0) / values.length);
};

const ascending = (a: number, b: number): number => a - b;

// Below this many values the comparator sort is as fast as a typed array's.
const TYPED_SORT_MIN = 16;

/**
 * `[...values].sort((a, b) => a - b)`, element for element and bit for bit
 * (Object.is), sorted as a Float64Array where that order is the same.
 *
 * Without a NaN, `a - b` orders numbers consistently (±Infinity included: a
 * difference of NaN reads as equal, and only an infinity against itself gives
 * one), so the comparator sort has one result up to the order of the values
 * that compare equal: the same number, bit for bit, or −0 and +0. Its sort is
 * stable, so the zeros keep the order they came in; a typed array's sort puts
 * every −0 before every +0, so the zeros are written back in the order they
 * came in. With a NaN (or anything not a number) the comparator is not
 * consistent and the order is the engine's own: those are sorted as before.
 */
export const sortedCopy = (values: number[]): ArrayLike<number> => {
  const n = values.length;
  if (n < TYPED_SORT_MIN) return [...values].sort(ascending);
  const sorted = new Float64Array(n);
  let negativeZero = false;
  for (let i = 0; i < n; i++) {
    const v = values[i];
    if (typeof v !== "number" || v !== v) return [...values].sort(ascending);
    if (v === 0 && 1 / v < 0) negativeZero = true;
    sorted[i] = v;
  }
  sorted.sort();
  if (negativeZero) {
    let at = 0;
    while (sorted[at] < 0) at++;
    for (let i = 0; i < n; i++) if (values[i] === 0) sorted[at++] = values[i];
  }
  return sorted;
};

/** The percentile of values already sorted (sortedCopy), for several of one data. */
export const percentileOfSorted = (sorted: ArrayLike<number>, p: number): number => {
  if (!sorted.length) return 0;
  // Linear interpolation between order statistics: idx = p·(N − 1), clamped to [0, N − 1];
  // value = s[⌊idx⌋] + (s[⌈idx⌉] − s[⌊idx⌋])·(idx − ⌊idx⌋).
  const idx = Math.max(0, Math.min(sorted.length - 1, p * (sorted.length - 1)));
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  return lo === hi ? sorted[lo] : sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo);
};

// Percentile via linear interpolation on the sorted copy (p in [0, 1]).
export const percentile = (values: number[], p: number): number =>
  values.length ? percentileOfSorted(sortedCopy(values), p) : 0;

export const median = (values: number[]): number => percentile(values, 0.5);

export interface RobustStats {
  n: number;
  median: number;
  // Robust sigma from the median absolute deviation (×1.4826 → gaussian-σ).
  sigma: number;
  mad: number;
  p01: number;
  p99: number;
  max: number;
  min: number;
  negativeFraction: number;
}

// Robust summary of a slice's finite voxels — the basis for every "how bright is
// a feature versus the background" judgment downstream.
export const robustStats = (data: Float32Array | number[]): RobustStats | null => {
  const values = finiteOnly(data);
  if (!values.length) return null;
  // One sort for the median and the two percentiles below.
  const sorted = sortedCopy(values);
  const med = percentileOfSorted(sorted, 0.5);
  // MAD = median |vᵢ − median(v)|; the σ returned is 1.4826 · MAD (a Gaussian's σ).
  const mad = median(values.map((v) => Math.abs(v - med)));
  let negatives = 0;
  let max = -Infinity;
  let min = Infinity;
  for (const v of values) {
    if (v < 0) negatives += 1;
    if (v > max) max = v;
    if (v < min) min = v;
  }
  return {
    n: values.length,
    median: med,
    sigma: mad * 1.4826,
    mad,
    p01: percentileOfSorted(sorted, 0.01),
    p99: percentileOfSorted(sorted, 0.99),
    max,
    min,
    negativeFraction: negatives / values.length,
  };
};

// The radius of the in-plane point (x, y), in the slice's own axis units.  For a
// reciprocal cut it is |Q| under the reciprocal metric (see qRadius in
// context/pipelineContext.ts); the default treats the axes as orthogonal.
export type RadiusFn = (x: number, y: number) => number;
export const planarRadius: RadiusFn = (x, y) => Math.hypot(x, y);

// The azimuth (radians, −π…π) of the in-plane point (x, y) about the centre of the cut's
// shells.  For a reciprocal cut it is the angle of Q in the plane, from the first axis (see
// qAzimuth in context/pipelineContext.ts); the default, atan2(y, x) of the axis values, is that
// angle where the two axes are at right angles and of one length.
export type AzimuthFn = (x: number, y: number) => number;
export const planarAzimuth: AzimuthFn = (x, y) => Math.atan2(y, x);

// Azimuthally-averaged radial profile I(r) over `nbins` shells of `radius`.
// Powder rings (Al, sample-environment) are azimuthally-uniform bumps in this
// profile, so its shape before vs after ring removal is the direct evidence of
// how well they were subtracted.  The shells are only round when `radius` is
// the true |Q|: on a hexagonal H–K plane the r.l.u. axes meet at 60°, and an
// orthogonal radius smears every ring across several shells.
//
// `stat: "median"` takes each shell's median instead of its mean.  Before the
// Bragg punch a few bright peak voxels dominate a shell's mean, so the mean
// profile is mostly Bragg peaks; the median ignores them (they fill a small
// share of the shell) but still follows a ring, which covers the whole shell.
export interface RadialProfile {
  r: number[]; // shell-centre radius
  intensity: number[]; // azimuthal mean (or median) intensity in the shell (NaN if empty)
  counts: number[];
}

export const radialProfile = (
  grid: GridSlice,
  nbins = 64,
  radius: RadiusFn = planarRadius,
  stat: "mean" | "median" = "mean",
): RadialProfile => {
  const { nx, ny, x_axis, y_axis } = grid.header;
  const data = grid.data;
  let rMax = 0;
  for (let iy = 0; iy < ny; iy++) {
    for (let ix = 0; ix < nx; ix++) {
      const r = radius(x_axis[ix] ?? 0, y_axis[iy] ?? 0);
      if (r > rMax) rMax = r;
    }
  }
  const sums = new Array(nbins).fill(0);
  const counts = new Array(nbins).fill(0);
  const rSums = new Array(nbins).fill(0);
  const shells: number[][] | null = stat === "median" ? Array.from({ length: nbins }, () => []) : null;
  // Shell index b = ⌊r · nbins / rMax⌋, with rMax the largest radius on the grid (r = rMax goes
  // to the last shell).
  const binScale = rMax > 0 ? nbins / rMax : 0;
  for (let iy = 0; iy < ny; iy++) {
    const row = iy * nx;
    for (let ix = 0; ix < nx; ix++) {
      const v = data[row + ix];
      if (!Number.isFinite(v)) continue;
      const r = radius(x_axis[ix] ?? 0, y_axis[iy] ?? 0);
      let b = Math.floor(r * binScale);
      if (b >= nbins) b = nbins - 1;
      sums[b] += v;
      rSums[b] += r;
      counts[b] += 1;
      shells?.[b].push(v);
    }
  }
  const intensity = shells
    ? shells.map((s) => (s.length ? median(s) : NaN))
    : sums.map((s, i) => (counts[i] ? s / counts[i] : NaN));
  // Shell radius: the mean r of its finite voxels; an empty shell's centre (i + ½)·rMax / nbins.
  const r = rSums.map((s, i) => (counts[i] ? s / counts[i] : ((i + 0.5) * rMax) / nbins));
  return { r, intensity, counts };
};

// The low floor of each radial shell: the `p` percentile of its finite voxels,
// NaN for a shell with fewer than `minCount`.  The flatten stage fits its
// pedestal to such floors, so they are what a good flatten brings to zero.
// Shells span 0 … the largest radius on the grid, so two slices on the same
// grid share their shells.
export const radialFloors = (
  grid: GridSlice,
  nbins = 32,
  radius: RadiusFn = planarRadius,
  p = 0.25,
  minCount = 20,
): number[] => radialFloorShells(grid, nbins, radius, p, minCount).floors;

/** The radial floors with each shell's centre radius, its measured (finite)
 * voxels and all its voxels on the grid. */
export const radialFloorShells = (
  grid: GridSlice,
  nbins = 32,
  radius: RadiusFn = planarRadius,
  p = 0.25,
  minCount = 20,
): { floors: number[]; centres: number[]; counts: number[]; totals: number[] } => {
  const { nx, ny, x_axis, y_axis } = grid.header;
  const radii = new Float64Array(nx * ny);
  let rMax = 0;
  for (let iy = 0; iy < ny; iy++) {
    for (let ix = 0; ix < nx; ix++) {
      const r = radius(x_axis[ix] ?? 0, y_axis[iy] ?? 0);
      radii[iy * nx + ix] = r;
      if (r > rMax) rMax = r;
    }
  }
  const shells: number[][] = Array.from({ length: nbins }, () => []);
  const totals = new Array<number>(nbins).fill(0);
  // Shell b = min(nbins − 1, ⌊r · nbins / rMax⌋); its centre is (b + ½)·rMax / nbins.
  const binScale = rMax > 0 ? nbins / rMax : 0;
  for (let i = 0; i < nx * ny; i++) {
    const b = Math.min(nbins - 1, Math.floor(radii[i] * binScale));
    totals[b] += 1;
    const v = grid.data[i];
    if (!Number.isFinite(v)) continue;
    shells[b].push(v);
  }
  return {
    floors: shells.map((s) => (s.length >= minCount ? percentile(s, p) : NaN)),
    centres: shells.map((_s, i) => ((i + 0.5) * rMax) / nbins),
    counts: shells.map((s) => s.length),
    totals,
  };
};

// A smooth radial baseline: rolling median of the profile over a ±`half`-bin
// window.  Ring peaks ride above this baseline; subtracting it isolates them.
export const rollingBaseline = (values: number[], half = 4): number[] =>
  values.map((_v, i) => {
    const window: number[] = [];
    for (let j = Math.max(0, i - half); j <= Math.min(values.length - 1, i + half); j++) {
      if (Number.isFinite(values[j])) window.push(values[j]);
    }
    return window.length ? median(window) : NaN;
  });

// Map a (col, row) grid index to its physical (x, y) coordinate.
export const pixelCoord = (grid: GridSlice, ix: number, iy: number): [number, number] => [
  grid.header.x_axis[ix] ?? 0,
  grid.header.y_axis[iy] ?? 0,
];
