// The Bragg-profile page's three selected-peak tiles (a*·b*, a*·c*, b*·c*) as
// one linked view, on the shared ViewFrame (THY-38).
//
// The tiles display r.l.u. at one scale on both axes (sx = sy = 1, a right
// angle), centred on the peak.  Their one view is a point in hkl, kept as an
// offset from the peak centre, and a half-width: a tile on axes (xa, ya) shows
// (centre + offset)[xa], [ya] at its centre, so zooming or panning one tile
// moves the other two through the same point, and every tile zooms by the
// same factor.  The fit view (reset) is 8× the peak's widest fitted width,
// clamped to 0.25–1.2 r.l.u., so the peak opens with its surroundings in view;
// the colour range is still sampled in the tighter window about the peak alone
// (peakColourHalf), so a neighbouring node cannot dim it.
//
// The fit ellipses are r.l.u. shapes about the peak centre, drawn with the
// same pixel mapping as the raster (viewport.ts), so they stay registered to
// the data at any zoom and pan.

import type { BraggPeakWidth } from "../api/types";
import { displayToPixel, type Bounds, type SliceGeom, type Viewport } from "./viewport";

export type Hkl = [number, number, number];
export type AxisIndex = 0 | 1 | 2;

/** One tile's displayed axes: indices into (h, k, l). */
export interface TileAxes {
  xa: AxisIndex;
  ya: AxisIndex;
}

/** The tiles' display geometry: r.l.u. on both axes, one scale, a right angle. */
export const RLU_GEOM: SliceGeom = { sx: 1, sy: 1, angle: 90 };

export interface Ellipse {
  rx: number; // semi-axis along `angle` (r.l.u.); tile x when no angle
  ry: number; // semi-axis perpendicular to `angle` (r.l.u.); tile y when no angle
  angle?: number; // rotation in degrees (SVG space, y down); omit for axis-aligned
}

const widestWidth = (widthHkl: readonly number[]) => Math.max(...widthHkl.map(Math.abs).filter(Number.isFinite), 0.02);

/** Half-width (r.l.u.) of the window a peak's tiles open at: 8× its widest fitted width, 0.25–1.2. */
export function peakFitHalf(widthHkl: readonly number[]): number {
  return Math.min(1.2, Math.max(0.25, widestWidth(widthHkl) * 8));
}

/** Half-width (r.l.u.) of the window the colour range is sampled in: 3.5× the widest fitted width, 0.08–0.6. */
export function peakColourHalf(widthHkl: readonly number[]): number {
  return Math.min(0.6, Math.max(0.08, widestWidth(widthHkl) * 3.5));
}

/** Zooming out reaches 10× the fit window (the old Zoom slider stopped at ×0.1, 2^−3.3). */
export const PEAK_ZOOM_OUT = 10;

/**
 * The half-widths the tiles can zoom to: out to PEAK_ZOOM_OUT × the fit
 * window; in to a few voxels (2 voxels or a thirty-second of the fit window),
 * and at least to an eighth of it.
 */
export function peakHalfLimit(fitHalf: number, voxel: number): (half: number) => number {
  const lo = Math.min(fitHalf / 8, Math.max(2 * voxel, fitHalf / 32));
  const hi = fitHalf * PEAK_ZOOM_OUT;
  return (half) => Math.min(hi, Math.max(lo, half));
}

/** One tile's viewport in the linked view: centre + offset on its axes, the shared half-width. */
export function tileViewport(centre: Hkl, offset: Hkl, half: number, t: TileAxes): Viewport {
  return { cx: centre[t.xa] + offset[t.xa], cy: centre[t.ya] + offset[t.ya], half };
}

/** The linked view after one tile moved to `v`: its two axes' offsets and the half-width; the third axis keeps its offset. */
export function linkFromTile(centre: Hkl, offset: Hkl, t: TileAxes, v: Viewport): { offset: Hkl; half: number } {
  const next: Hkl = [...offset];
  next[t.xa] = v.cx - centre[t.xa];
  next[t.ya] = v.cy - centre[t.ya];
  return { offset: next, half: v.half };
}

/** The hkl point under the pointer in a tile: its two axes from the pointer, the third the peak's (the tile's plane). */
export function cursorFromTile(centre: Hkl, t: TileAxes, p: [number, number]): Hkl {
  const q: Hkl = [...centre];
  q[t.xa] = p[0];
  q[t.ya] = p[1];
  return q;
}

/** A point in hkl on a tile's axes (the shared crosshair). */
export function tileCursor(q: Hkl, t: TileAxes): [number, number] {
  return [q[t.xa], q[t.ya]];
}

/** The display rectangle of a tile's data: the volume's ranges on its two axes. */
export function tileBounds(ranges: readonly (readonly [number, number])[], t: TileAxes): Bounds {
  const [x0, x1] = ranges[t.xa], [y0, y1] = ranges[t.ya];
  return { x0: Math.min(x0, x1), x1: Math.max(x0, x1), y0: Math.min(y0, y1), y1: Math.max(y0, y1) };
}

/**
 * An r.l.u. ellipse about `c` in a `w`×`h`-px view of `v`: its centre and
 * semi-axes in px (both axes share one scale, so the SVG angle carries over).
 */
export function ellipseInView(
  e: Ellipse,
  c: [number, number],
  v: Viewport,
  w: number,
  h: number,
): { cx: number; cy: number; rx: number; ry: number; angle: number } {
  const [cx, cy] = displayToPixel(v, c[0], c[1], w, h);
  const s = (Math.min(w, h) || 1) / (2 * v.half);
  return { cx, cy, rx: e.rx * s, ry: e.ry * s, angle: e.angle ?? 0 };
}

/**
 * Accurate fitted ellipse on a slice plane from the principal-axis ellipsoid.
 * The slice passes through the peak centre, so the cross-section is the 2×2
 * block of the precision matrix M = Σ (1/rᵢ²) vᵢ vᵢᵀ restricted to the in-plane
 * axes (ix, iy); its eigen-decomposition gives the (possibly tilted) ellipse.
 * Returns r.l.u. semi-axes (rx along `angle`, ry perpendicular) + SVG-space angle.
 */
export function fittedEllipse(peak: BraggPeakWidth, ix: number, iy: number): Ellipse {
  const dirs = peak.principal_directions_hkl;
  const rs = peak.principal_width_hkl;
  if (dirs && dirs.length === 3 && rs && rs.length === 3) {
    let a = 0, b = 0, c = 0;
    for (let i = 0; i < 3; i++) {
      const w = Math.abs(rs[i]);
      if (!(w > 0) || !dirs[i]) continue;
      const inv = 1 / (w * w);
      const vx = dirs[i][ix], vy = dirs[i][iy];
      a += inv * vx * vx; b += inv * vx * vy; c += inv * vy * vy;
    }
    // [[a, b], [b, c]] is M's block on (ix, iy), with eigenvalues
    // λ₁,₂ = (a + c)/2 ± √(((a − c)/2)² + b²).  The semi-axes are 1/√λ: rx (from λ₁, the larger)
    // is the shorter one and lies along λ₁'s eigenvector, which is both
    // (b, λ₁ − a) and (λ₁ − c, b).  The one used is the one whose own
    // component, λ₁ − a = (c − a)/2 + d or λ₁ − c = (a − c)/2 + d, is a sum of
    // two non-negative terms: the other is a difference that rounding decides
    // when b is zero or near it (an ellipsoid along H, K and L), and its sign
    // then turned the drawn ellipse by 90°.
    const half = (a + c) / 2;
    const d = Math.sqrt(((a - c) / 2) ** 2 + b * b);
    const l1 = half + d, l2 = half - d;
    if (l1 > 0 && l2 > 0) {
      const [vx, vy] = a >= c ? [(a - c) / 2 + d, b] : [b, (c - a) / 2 + d];
      // SVG y points down, so negate the y-component of the eigenvector.
      // (a circle, a = c and b = 0, has no direction: angle 0.)
      const angle = vx === 0 && vy === 0 ? 0 : (Math.atan2(-vy, vx) * 180) / Math.PI;
      return { rx: 1 / Math.sqrt(l1), ry: 1 / Math.sqrt(l2), angle };
    }
  }
  return { rx: Math.abs(peak.width_hkl[ix]), ry: Math.abs(peak.width_hkl[iy]) };
}

// ---------------------------------------------------------------------------
// The tiles' one colour scale (the shared DisplayBar): Auto from the fit
// windows about the peak, not the views, so the colours hold still while the
// tiles zoom and pan; vmax at the 99th percentile, the rule each tile used on
// its own before.  The limits the user sets are kept relative to that Auto, so
// Brightness carries from peak to peak as the old slider did.
// ---------------------------------------------------------------------------

/** Where Bragg's Auto puts vmax. */
export const BRAGG_AUTO_PERCENTILE = 0.99;
/** Samples per side of a fit window, for Auto and the colour bar's histogram. */
export const FIT_WINDOW_SAMPLES = 70;

/**
 * Nearest sample index along an axis, or -1 outside its range (so a zoomed-out
 * window renders "no data" there instead of smearing the edge voxel).
 * Ascending or descending axes.
 */
export function nearestIndex(axis: readonly number[], v: number): number {
  const n = axis.length;
  if (n < 2) return 0;
  const lo = Math.min(axis[0], axis[n - 1]);
  const hi = Math.max(axis[0], axis[n - 1]);
  if (v < lo || v > hi) return -1;
  const t = ((v - axis[0]) / (axis[n - 1] - axis[0])) * (n - 1);
  return Math.max(0, Math.min(n - 1, Math.round(t)));
}

/** A slice's values on an n×n grid over the square window ±half about (cx, cy), outside the data left out. */
export function fitWindowSamples(
  slice: { header: { nx: number; x_axis: number[]; y_axis: number[] }; data: ArrayLike<number> },
  cx: number,
  cy: number,
  half: number,
  n = FIT_WINDOW_SAMPLES,
): Float32Array {
  const { nx, x_axis: xs, y_axis: ys } = slice.header;
  const ixs: number[] = [];
  // sample i is the centre of its cell of the window: x = cx − half + (i + ½)·(2·half / n)
  for (let i = 0; i < n; i++) ixs.push(nearestIndex(xs, cx - half + ((i + 0.5) / n) * 2 * half));
  const out: number[] = [];
  for (let j = 0; j < n; j++) {
    const iy = nearestIndex(ys, cy - half + ((j + 0.5) / n) * 2 * half);
    if (iy < 0) continue;
    for (const ix of ixs) if (ix >= 0) out.push(slice.data[iy * nx + ix]);
  }
  return Float32Array.from(out);
}

/** Colour limits as fractions of Auto's vmax (what the Bragg page keeps). */
export function relativeLevels(l: { lo: number; hi: number }, autoHi: number): { lo: number; hi: number } {
  const a = autoHi > 0 ? autoHi : 1;
  return { lo: l.lo / a, hi: l.hi / a };
}

/** Relative limits back to data units on a peak whose Auto vmax is `autoHi`. */
export function absoluteLevels(r: { lo: number; hi: number }, autoHi: number): { lo: number; hi: number } {
  const a = autoHi > 0 ? autoHi : 1;
  return { lo: r.lo * a, hi: r.hi * a };
}
