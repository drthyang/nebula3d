// The square viewport every slice view draws: centre (cx, cy) and half-width
// `half` in display units — Å⁻¹ for reciprocal slices, Å for real-space ones —
// so zoom and pan mean the same thing in every view.
//
// Display coordinates follow oblique.ts: slice coordinates (x, y) are scaled to
// physical units (h = x·sx, v = y·sy; sx = 2π/a for an r.l.u. axis, 1 for Å)
// and drawn with the vertical axis at θ (the slice's axes_angle) from the
// horizontal one:  X = h + v·cos θ,  Y = v·sin θ.

import { axesTrig, gridSegments, type Segment } from "./oblique";

export interface Viewport {
  cx: number;
  cy: number;
  half: number;
}

export interface SliceGeom {
  sx: number; // slice x unit → display unit
  sy: number;
  angle: number; // degrees between the displayed axes (90 for a right angle)
}

export interface AxisExtent {
  x_axis: number[];
  y_axis: number[];
}

export function displayToSlice(X: number, Y: number, g: SliceGeom): [number, number] {
  const { cos, sin } = axesTrig(g.angle);
  // v = Y / sin θ, h = X − v·cos θ (display units), then slice units x = h/sx, y = v/sy
  const v = Y / sin;
  const h = X - v * cos;
  return [h / g.sx, v / g.sy];
}

export function sliceToDisplay(x: number, y: number, g: SliceGeom): [number, number] {
  const { cos, sin } = axesTrig(g.angle);
  const h = x * g.sx, v = y * g.sy;
  return [h + v * cos, v * sin];
}

/** A rectangle in display units. */
export interface Bounds {
  x0: number;
  x1: number;
  y0: number;
  y1: number;
}

/** The display rectangle a slice covers (its corners' bounding box, for an oblique section too). */
export function extentBounds(ax: AxisExtent, g: SliceGeom): Bounds {
  const xs = ax.x_axis, ys = ax.y_axis;
  const corners = [
    sliceToDisplay(xs[0], ys[0], g),
    sliceToDisplay(xs[xs.length - 1], ys[0], g),
    sliceToDisplay(xs[0], ys[ys.length - 1], g),
    sliceToDisplay(xs[xs.length - 1], ys[ys.length - 1], g),
  ];
  const X = corners.map((c) => c[0]), Y = corners.map((c) => c[1]);
  return { x0: Math.min(...X), x1: Math.max(...X), y0: Math.min(...Y), y1: Math.max(...Y) };
}

/** The viewport that shows the whole slice. */
export function fitViewport(ax: AxisExtent, g: SliceGeom): Viewport {
  const { x0, x1, y0, y1 } = extentBounds(ax, g);
  return { cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, half: Math.max(x1 - x0, y1 - y0) / 2 || 1 };
}

/** The display rectangle a `w`×`h`-px view of `v` shows. */
export function visibleBounds(v: Viewport, w: number, h: number): Bounds {
  const { hx, hy } = viewExtent(v, w, h);
  return { x0: v.cx - hx, x1: v.cx + hx, y0: v.cy - hy, y1: v.cy + hy };
}

/**
 * The lines of integer h, k, l over the display rectangle `b` of an r.l.u.
 * slice: x = n and y = m in slice units, drawn as the canvas and the ticks draw
 * the slice (one r.l.u. is `sx` / `sy` display units, the vertical axis at the
 * slice's angle), so they stay on the data while it is zoomed and panned.
 */
export function hklGridSegments(b: Bounds, g: SliceGeom): Segment[] {
  return gridSegments(b, g.sx, g.sy, g.angle);
}

/** The square a viewport's `half` spans about its centre. */
export const viewportBounds = (v: Viewport): Bounds => ({ x0: v.cx - v.half, x1: v.cx + v.half, y0: v.cy - v.half, y1: v.cy + v.half });

/**
 * Keep the view's centre on the data (`b`), as a map keeps its centre on the
 * world: however far it is panned, the data stays on screen. A viewport whose
 * centre is inside `b` is returned as it is, so a zoom about a point on the
 * data keeps that point exactly where it was.
 */
export function clampToBounds(v: Viewport, b: Bounds): Viewport {
  const cx = Math.min(b.x1, Math.max(b.x0, v.cx));
  const cy = Math.min(b.y1, Math.max(b.y0, v.cy));
  return cx === v.cx && cy === v.cy ? v : { ...v, cx, cy };
}

/** Keep `half` between a few voxels and a little past the whole slice. */
export function clampHalf(half: number, fullHalf: number, voxel: number): number {
  const lo = Math.max(voxel * 3, fullHalf / 400);
  return Math.min(fullHalf * 1.25, Math.max(lo, half));
}

/**
 * The half-widths a view can zoom to: clampHalf over the data's extent, and
 * out to at least `widest` (e.g. the widest window a page used to offer).
 */
export function zoomLimit(fullHalf: number, voxel: number, widest = 0): (half: number) => number {
  const reach = Math.max(fullHalf, widest / 1.25);
  return (half) => clampHalf(half, reach, voxel);
}

/**
 * Half-extents of a `w`×`h`-px view: `half` spans the shorter side, and the
 * longer side shows more of the slice (as the NeXus Viewer's views do).
 */
export function viewExtent(v: Viewport, w: number, h: number): { hx: number; hy: number } {
  const m = Math.min(w, h) || 1;
  return { hx: (v.half * w) / m, hy: (v.half * h) / m };
}

/** Display point under a pixel of a `w`×`h`-px view (square when `h` is omitted). */
export function pixelToDisplay(v: Viewport, px: number, py: number, w: number, h = w): [number, number] {
  const s = (2 * v.half) / (Math.min(w, h) || 1);
  // s = 2·half / min(w, h) display units per px;
  // X = cx + (px − w/2)·s,  Y = cy − (py − h/2)·s  (pixel y points down, display Y up)
  return [v.cx + (px - w / 2) * s, v.cy - (py - h / 2) * s];
}

export function displayToPixel(v: Viewport, X: number, Y: number, w: number, h = w): [number, number] {
  const s = (Math.min(w, h) || 1) / (2 * v.half);
  // s = min(w, h) / (2·half) px per display unit;  px = w/2 + (X − cx)·s,  py = h/2 − (Y − cy)·s
  return [w / 2 + (X - v.cx) * s, h / 2 - (Y - v.cy) * s];
}

/**
 * The zoom factor of one wheel event (< 1 zooms in): its vertical delta read
 * in pixels whatever the device reports (a line as 40 px, the usual reading,
 * e.g. normalize-wheel's; a page as the view's height), e^(Δ/100 px), at most
 * 2× either way. One mouse notch (100 px in Chrome, 3 lines in Firefox) is
 * then one map level, a factor 2, and a trackpad's or a pinch's small steps
 * zoom smoothly, as they did.
 */
export function wheelZoomFactor(deltaY: number, deltaMode: number, viewHeight: number): number {
  const px = deltaMode === 1 ? deltaY * 40 : deltaMode === 2 ? deltaY * viewHeight : deltaY;
  return Math.min(2, Math.max(0.5, Math.exp(px * 0.01)));
}

/** Zoom by `k` (< 1 zooms in) keeping the display point (X, Y) fixed. */
export function zoomAbout(v: Viewport, X: number, Y: number, k: number, limit: (h: number) => number): Viewport {
  const half = limit(v.half * k);
  // centre′ = P − (P − centre)·r with r = half′/half: the point P = (X, Y) keeps its pixel
  const r = half / v.half;
  return { cx: X - (X - v.cx) * r, cy: Y - (Y - v.cy) * r, half };
}

/** The viewport that fits a dragged box in a `w`×`h`-px view (one scale on both axes). */
export function boxViewport(
  a: [number, number],
  b: [number, number],
  limit: (h: number) => number,
  w = 1,
  h = 1,
): Viewport {
  const m = Math.min(w, h) || 1;
  return {
    cx: (a[0] + b[0]) / 2,
    cy: (a[1] + b[1]) / 2,
    half: limit(Math.max((Math.abs(a[0] - b[0]) * m) / w, (Math.abs(a[1] - b[1]) * m) / h) / 2),
  };
}

/** Pan by a pixel drag of (dx, dy) in a `w`×`h`-px view. */
export function panBy(v: Viewport, dx: number, dy: number, w: number, h = w): Viewport {
  const s = (2 * v.half) / (Math.min(w, h) || 1);
  // a drag of (dx, dy) px moves the centre by (−dx·s, +dy·s), s = 2·half / min(w, h) per px
  return { ...v, cx: v.cx - dx * s, cy: v.cy + dy * s };
}

/** Nearest sample (ix, iy) of a slice at a display point, or null outside it. */
export function sampleIndex(ax: AxisExtent, X: number, Y: number, g: SliceGeom): [number, number] | null {
  const [x, y] = displayToSlice(X, Y, g);
  const ix = nearest(ax.x_axis, x), iy = nearest(ax.y_axis, y);
  return ix < 0 || iy < 0 ? null : [ix, iy];
}

function nearest(axis: number[], v: number): number {
  const n = axis.length;
  if (n === 0) return -1;
  if (n === 1) return Math.abs(v - axis[0]) < 1e-9 ? 0 : -1;
  const step = (axis[n - 1] - axis[0]) / (n - 1);
  const t = (v - axis[0]) / step;
  if (t < -0.5 || t > n - 0.5) return -1;
  return Math.max(0, Math.min(n - 1, Math.round(t)));
}

/** A tick on a view's edge: its value (slice units), its series' step, and its pixel along the edge. */
export interface FrameTick {
  value: number;
  step: number;
  px: number;
}

/**
 * The ticks along the bottom edge of a `w`×`h`-px view of `v` for the slice's x
 * coordinate (`px` the pixel column), or along its left edge for y (`px` the
 * pixel row, counted down): every multiple of a 1-2-5 step near `target` ticks
 * over the edge. A tick stands where the line of its coordinate meets the edge,
 * so it reads what the cursor reads there. On an oblique section (θ ≠ 90°) the
 * lines of constant x are slanted: with X = x·sx + y·sy·cos θ and Y = y·sy·sin θ,
 * the line x = t meets the bottom edge Y = cy − hy at X = t·sx + (cy − hy)·cot θ,
 * and the line y = t is the height Y = t·sy·sin θ.
 */
export function axisTicks(axis: "x" | "y", v: Viewport, w: number, h: number, g: SliceGeom, target: number): FrameTick[] {
  const { hx, hy } = viewExtent(v, w, h);
  const { cos, sin } = axesTrig(g.angle);
  // s: display units per tick unit along the edge; shift: where the line of coordinate 0
  // meets it. At a right angle (cos θ = 0, sin θ = 1) these are the axis's own scale and 0.
  const s = axis === "x" ? g.sx : g.sy * sin;
  const shift = axis === "x" ? ((v.cy - hy) / sin) * cos : 0;
  const c = axis === "x" ? v.cx : v.cy;
  const half = axis === "x" ? hx : hy;
  const lo = (c - half - shift) / s;
  const hi = (c + half - shift) / s;
  const step = niceStep(hi - lo, target);
  const out: FrameTick[] = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi + step * 1e-6; t += step) {
    // tick value t (axis units) → display t·s + shift → fraction of the view
    // f = (t·s + shift − (c − half)) / (2·half);  pixel X = f·w, or Y = (1 − f)·h (pixel y points down)
    const f = (t * s + shift - (c - half)) / (2 * half);
    out.push({ value: t, step, px: axis === "x" ? f * w : (1 - f) * h });
  }
  return out;
}

/** A tick step near `span / target` from the 1-2-5 series. */
export function niceStep(span: number, target = 5): number {
  if (!(span > 0)) return 1;
  const raw = span / target;
  // raw = m·p with p = 10^⌊log₁₀ raw⌋ and 1 ≤ m < 10; m is rounded to 1, 2, 5 or 10
  const p = Math.pow(10, Math.floor(Math.log10(raw)));
  const m = raw / p;
  return (m < 1.5 ? 1 : m < 3.5 ? 2 : m < 7.5 ? 5 : 10) * p;
}
