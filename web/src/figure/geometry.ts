// The geometry of a figure's section: how a slice's native coordinates (r.l.u.
// or Å) are drawn on paper, and the region of it a figure shows.
//
// A section's two axes are drawn at the angle they really make: for a ΔPDF
// section the one its header gives (γ, β or α), for a reciprocal one the angle
// between the reciprocal axes, from the same metric |Q| is computed with
// (components/reciprocal.ts). Lengths are true too: one r.l.u. along H is |a*|.
// The viewer pages draw reciprocal slices on right-angled axes instead; a
// figure can be asked for that (`trueAngle` off).
//
// A region is four native numbers, x0–x1 along the horizontal axis and y0–y1
// along the other, whatever the frame:
//   cell — the parallelogram those ranges span (a rectangle at 90°);
//   rect — an upright rectangle, as high as y0–y1 and as wide as x0–x1 read
//          along the line through the middle of the y range.

import type { Lattice, Slice, VolumeKind } from "../api/types";
import { axisUnit } from "../components/lengthUnit";
import { axesTrig } from "../components/oblique";
import { metricFromUb, reciprocalMetric } from "../components/reciprocal";
import { displayToSlice, sliceToDisplay, type SliceGeom } from "../components/viewport";

export type PlaneId = "hk0" | "h0l" | "0kl" | "xy" | "xz" | "yz";
export type FrameKind = "cell" | "rect";
export type Point = [number, number];

/** A cut plane: its in-plane axes (horizontal, vertical) and the axis it is cut along, as indices. */
export interface PlaneSpec {
  id: PlaneId;
  h: 0 | 1 | 2;
  v: 0 | 1 | 2;
  cut: 0 | 1 | 2;
  label: string;
}

export const PLANES: Record<VolumeKind, readonly PlaneSpec[]> = {
  hkl: [
    { id: "0kl", h: 1, v: 2, cut: 0, label: "K–L" },
    { id: "h0l", h: 0, v: 2, cut: 1, label: "H–L" },
    { id: "hk0", h: 0, v: 1, cut: 2, label: "H–K" },
  ],
  delta_pdf: [
    { id: "yz", h: 1, v: 2, cut: 0, label: "y–z" },
    { id: "xz", h: 0, v: 2, cut: 1, label: "x–z" },
    { id: "xy", h: 0, v: 1, cut: 2, label: "x–y" },
  ],
};

/** Names of the axes, plain and as figure lettering (text.ts). */
export const AXIS_NAME: Record<VolumeKind, readonly [string, string, string]> = {
  hkl: ["H", "K", "L"],
  delta_pdf: ["x", "y", "z"],
};
const AXIS_LETTERING: Record<VolumeKind, readonly [string, string, string]> = {
  hkl: ["*H*", "*K*", "*L*"],
  delta_pdf: ["*x*_{H}", "*y*_{K}", "*z*_{L}"],
};
const UNIT: Record<VolumeKind, string> = { hkl: "r.l.u.", delta_pdf: "Å" };

/** The three axes as figure lettering; without a cell a ΔPDF's are plain x, y, z. */
export const axisLettering = (kind: VolumeKind, noCell = false): readonly [string, string, string] =>
  noCell && kind === "delta_pdf" ? ["*x*", "*y*", "*z*"] : AXIS_LETTERING[kind];

/** The three axes' units: one for all, or a, b, c for a ΔPDF without a cell (components/lengthUnit.ts). */
export const axisUnits = (kind: VolumeKind, noCell = false): readonly [string, string, string] =>
  noCell && kind === "delta_pdf" ? [axisUnit("x", true), axisUnit("y", true), axisUnit("z", true)] : [UNIT[kind], UNIT[kind], UNIT[kind]];

export function planeSpec(kind: VolumeKind, id: PlaneId | undefined): PlaneSpec {
  return PLANES[kind].find((p) => p.id === id) ?? PLANES[kind][2];
}

/** The smallest angle (°) from a right one that is drawn as not right. */
const RIGHT = 0.005;

const DEG = Math.PI / 180;

/**
 * How a reciprocal plane's axes are drawn: one r.l.u. along each as its length
 * in Å⁻¹, and the angle between them. Without `trueAngle`, or where the cell
 * is not known, right-angled axes.
 */
export function reciprocalGeom(
  lattice: Partial<Lattice> | null | undefined,
  ub: number[][] | null | undefined,
  plane: PlaneSpec,
  trueAngle: boolean,
): SliceGeom {
  const G = metricFromUb(ub) ?? reciprocalMetric(lattice);
  if (!G) return { sx: 1, sy: 1, angle: 90 };
  // G = G*, G*ᵢⱼ = a*ᵢ·a*ⱼ (Å⁻², 2π included, as reciprocal.ts). With h, v the plane's axes:
  // sx = √G*(h,h) and sy = √G*(v,v), the lengths of its two reciprocal axes (Å⁻¹ per r.l.u.);
  // cos(angle) = G*(h,v) / (sx·sy), the angle between them (deg)
  const sx = Math.sqrt(G[plane.h][plane.h]);
  const sy = Math.sqrt(G[plane.v][plane.v]);
  const cos = Math.max(-1, Math.min(1, G[plane.h][plane.v] / (sx * sy)));
  const angle = Math.acos(cos) / DEG;
  return { sx, sy, angle: !trueAngle || Math.abs(angle - 90) < RIGHT ? 90 : angle };
}

/** How a ΔPDF section's axes are drawn: both in Å, at the header's angle. */
export function realGeom(slice: Slice, trueAngle: boolean): SliceGeom {
  const angle = slice.header.axes_angle ?? 90;
  return { sx: 1, sy: 1, angle: !trueAngle || Math.abs(angle - 90) < RIGHT ? 90 : angle };
}

export const isOblique = (g: SliceGeom): boolean => g.angle !== 90;

/** The slice with its two axes exchanged (its geometry's sx and sy go with them: swapGeom). */
export function swapSlice(s: Slice): Slice {
  const { nx, ny } = s.header;
  const data = new Float32Array(s.data.length);
  for (let iy = 0; iy < ny; iy++) for (let ix = 0; ix < nx; ix++) data[ix * ny + iy] = s.data[iy * nx + ix];
  return {
    header: { ...s.header, nx: ny, ny: nx, x_axis: s.header.y_axis, y_axis: s.header.x_axis, x_label: s.header.y_label, y_label: s.header.x_label },
    data,
  };
}

export const swapGeom = (g: SliceGeom): SliceGeom => ({ sx: g.sy, sy: g.sx, angle: g.angle });
export const swapPlane = (p: PlaneSpec): PlaneSpec => ({ ...p, h: p.v, v: p.h });

/** What a figure shows of the slice, in its native coordinates. */
export interface Region {
  x0: number;
  x1: number;
  y0: number;
  y1: number;
}

/** The whole slice: the first sample to the last, on both axes. */
export function fullRegion(h: { x_axis: number[]; y_axis: number[] }): Region {
  return { x0: h.x_axis[0], x1: h.x_axis[h.x_axis.length - 1], y0: h.y_axis[0], y1: h.y_axis[h.y_axis.length - 1] };
}

/** `r` cut to ±`half` about the origin, where the slice reaches that far. */
export function withinHalf(r: Region, half: number): Region {
  const lo = (a: number) => Math.max(a, -half);
  const hi = (a: number) => Math.min(a, half);
  const out = { x0: lo(r.x0), x1: hi(r.x1), y0: lo(r.y0), y1: hi(r.y1) };
  return out.x1 > out.x0 && out.y1 > out.y0 ? out : r;
}

/** The frame's corners in display units: bottom left, bottom right, top right, top left. */
export function frameCorners(r: Region, g: SliceGeom, frame: FrameKind): [Point, Point, Point, Point] {
  if (frame === "cell") {
    return [sliceToDisplay(r.x0, r.y0, g), sliceToDisplay(r.x1, r.y0, g), sliceToDisplay(r.x1, r.y1, g), sliceToDisplay(r.x0, r.y1, g)];
  }
  const mid = (r.y0 + r.y1) / 2;
  const [X0] = sliceToDisplay(r.x0, mid, g);
  const [X1] = sliceToDisplay(r.x1, mid, g);
  const [, Y0] = sliceToDisplay(0, r.y0, g);
  const [, Y1] = sliceToDisplay(0, r.y1, g);
  return [[X0, Y0], [X1, Y0], [X1, Y1], [X0, Y1]];
}

export interface Box {
  x0: number;
  x1: number;
  y0: number;
  y1: number;
}

export function boundsOf(points: readonly Point[]): Box {
  const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]);
  return { x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) };
}

/** Pan by a display-unit shift of what is shown (the data moves by +dX, +dY). */
export function panRegion(r: Region, dX: number, dY: number, g: SliceGeom): Region {
  const [dx, dy] = displayToSlice(dX, dY, g);
  return { x0: r.x0 - dx, x1: r.x1 - dx, y0: r.y0 - dy, y1: r.y1 - dy };
}

/** Zoom by `k` (< 1 zooms in) keeping the native point (x, y) where it is. */
export function zoomRegion(r: Region, x: number, y: number, k: number): Region {
  return { x0: x + (r.x0 - x) * k, x1: x + (r.x1 - x) * k, y0: y + (r.y0 - y) * k, y1: y + (r.y1 - y) * k };
}

/** The region a box dragged between two display points shows. */
export function boxRegion(a: Point, b: Point, g: SliceGeom, frame: FrameKind): Region {
  if (frame === "cell") {
    const p = displayToSlice(a[0], a[1], g), q = displayToSlice(b[0], b[1], g);
    return { x0: Math.min(p[0], q[0]), x1: Math.max(p[0], q[0]), y0: Math.min(p[1], q[1]), y1: Math.max(p[1], q[1]) };
  }
  const X0 = Math.min(a[0], b[0]), X1 = Math.max(a[0], b[0]);
  const Y0 = Math.min(a[1], b[1]), Y1 = Math.max(a[1], b[1]);
  const mid = (Y0 + Y1) / 2;
  return { x0: displayToSlice(X0, mid, g)[0], x1: displayToSlice(X1, mid, g)[0], y0: displayToSlice(0, Y0, g)[1], y1: displayToSlice(0, Y1, g)[1] };
}

/** Keep the region's middle on the slice, and its size between a few samples and a little past the whole slice. */
export function clampRegion(r: Region, h: { x_axis: number[]; y_axis: number[] }): Region {
  const full = fullRegion(h);
  const stepX = (full.x1 - full.x0) / Math.max(1, h.x_axis.length - 1);
  const stepY = (full.y1 - full.y0) / Math.max(1, h.y_axis.length - 1);
  const axis = (a0: number, a1: number, f0: number, f1: number, step: number): [number, number] => {
    const span = Math.min((f1 - f0) * 1.25, Math.max(4 * step, a1 - a0));
    const mid = Math.min(f1, Math.max(f0, (a0 + a1) / 2));
    return [mid - span / 2, mid + span / 2];
  };
  const [x0, x1] = axis(r.x0, r.x1, full.x0, full.x1, stepX);
  const [y0, y1] = axis(r.y0, r.y1, full.y0, full.y1, stepY);
  return { x0, x1, y0, y1 };
}

/** How far the region is zoomed in on `fit` (1 = fitted), by its shorter side's ratio. */
export function zoomFactor(r: Region, fit: Region): number {
  return Math.min((fit.x1 - fit.x0) / (r.x1 - r.x0), (fit.y1 - fit.y0) / (r.y1 - r.y0));
}

/** Where a frame edge at a constant native y (`rect`) or the x0 side crosses a line of constant x or y. */
export interface EdgeTick {
  value: number;
  at: Point; // display units
}

/** The ends of one of the frame's edges, the lower or the left one first. */
function edgeOf(edge: "bottom" | "top" | "left" | "right", r: Region, g: SliceGeom, frame: FrameKind): [Point, Point] {
  const [bl, br, tr, tl] = frameCorners(r, g, frame);
  return edge === "bottom" ? [bl, br] : edge === "top" ? [tl, tr] : edge === "left" ? [bl, tl] : [br, tr];
}

/**
 * The points at which the lines of constant x (given values) meet the bottom
 * or the top edge of the frame. On a `rect` frame of an oblique section those
 * lines are slanted, so the point is where the line of that x crosses the edge:
 * ticks and grid lines always meet, and the top edge's are not the bottom's.
 */
export function xTicksOn(edge: "bottom" | "top", values: readonly number[], r: Region, g: SliceGeom, frame: FrameKind): EdgeTick[] {
  const [p, q] = edgeOf(edge, r, g, frame);
  // y = the edge's native y; the line x = value meets it at X = value·sx + y·sy·cos θ
  const y = displayToSlice(p[0], p[1], g)[1];
  const eps = (q[0] - p[0]) * 1e-9;
  return values
    .map((value) => ({ value, at: [sliceToDisplay(value, y, g)[0], p[1]] as Point }))
    .filter((t) => t.at[0] >= p[0] - eps && t.at[0] <= q[0] + eps);
}

/** The points at which the lines of constant y meet the left or the right edge of the frame. */
export function yTicksOn(edge: "left" | "right", values: readonly number[], r: Region, g: SliceGeom, frame: FrameKind): EdgeTick[] {
  const [p, q] = edgeOf(edge, r, g, frame);
  return values.flatMap((value) => {
    // Y = value·sy·sin θ; f = (Y − p.Y)/(q.Y − p.Y) is how far along the edge p → q that height is,
    // and the tick stands at p + f·(q − p)
    const Y = sliceToDisplay(0, value, g)[1];
    const f = (Y - p[1]) / (q[1] - p[1]);
    if (f < -1e-9 || f > 1 + 1e-9) return [];
    return [{ value, at: [p[0] + f * (q[0] - p[0]), Y] as Point }];
  });
}

/** The range of native x along the bottom or the top edge of the frame. */
export function xRangeOn(edge: "bottom" | "top", r: Region, g: SliceGeom, frame: FrameKind): [number, number] {
  const [p, q] = edgeOf(edge, r, g, frame);
  return [displayToSlice(p[0], p[1], g)[0], displayToSlice(q[0], q[1], g)[0]];
}

/** The unit vector, in display units, along the horizontal (x) and the other (y) axis. */
export function axisDirections(g: SliceGeom): { x: Point; y: Point } {
  const { cos, sin } = axesTrig(g.angle);
  return { x: [1, 0], y: [cos, sin] };
}

/** The native ranges that cover the frame (for the samples to draw and the lines to rule). */
export function coveredRange(r: Region, g: SliceGeom, frame: FrameKind): Region {
  const pts = frameCorners(r, g, frame).map(([X, Y]) => displayToSlice(X, Y, g) as Point);
  return boundsOf(pts);
}
