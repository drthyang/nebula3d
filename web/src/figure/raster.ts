// The figure's image: the slice's own samples coloured, each a block of k × k
// pixels, in the slice's native grid. The SVG places that grid with an affine
// transform (imageMatrix), so an oblique section is sheared by the program
// that draws it and no sample is moved, merged or left out. k makes the blocks
// large enough that a program which smooths images blurs only their edges.

import type { Slice } from "../api/types";
import { axesTrig } from "../components/oblique";
import type { SliceGeom } from "../components/viewport";
import type { Region } from "./geometry";

/** The samples a figure draws: index ranges of the slice, both ends included. */
export interface Window {
  ix0: number;
  ix1: number;
  iy0: number;
  iy1: number;
}

/** The samples that touch the region, or null when none does. */
export function sampleWindow(h: { x_axis: number[]; y_axis: number[] }, r: Region): Window | null {
  const range = (axis: number[], lo: number, hi: number): [number, number] | null => {
    const n = axis.length;
    const step = n > 1 ? (axis[n - 1] - axis[0]) / (n - 1) : 1;
    // Sample i covers axis[0] + (i − ½)·step … axis[0] + (i + ½)·step: i0 is the sample that holds
    // lo, i1 the one that holds hi (a bound on the edge between two samples takes the inner one)
    const i0 = Math.max(0, Math.floor((lo - axis[0]) / step + 0.5 + 1e-9));
    const i1 = Math.min(n - 1, Math.ceil((hi - axis[0]) / step - 0.5 - 1e-9));
    if (i0 <= i1) return [i0, i1];
    // narrower than a sample: the one it is in, unless it is off the slice
    const i = Math.round(((lo + hi) / 2 - axis[0]) / step);
    return i >= 0 && i < n ? [i, i] : null;
  };
  const x = range(h.x_axis, r.x0, r.x1);
  const y = range(h.y_axis, r.y0, r.y1);
  return x && y ? { ix0: x[0], ix1: x[1], iy0: y[0], iy1: y[1] } : null;
}

/** Pixels per sample along each side: enough for about `target` pixels on the longer one, 1 to 8. */
export function blockSize(w: Window, target: number): number {
  const n = Math.max(w.ix1 - w.ix0, w.iy1 - w.iy0) + 1;
  return Math.max(1, Math.min(8, Math.floor(target / n)));
}

export interface Raster {
  width: number;
  height: number;
  rgba: Uint8ClampedArray;
  window: Window;
  k: number;
}

export interface RasterOptions {
  k: number;
  lut: Uint8ClampedArray;
  /** Value → [0, 1], NaN where there is no data (components/colorScale.ts makeScaler). */
  toT: (v: number) => number;
  /** Between samples: blocks, or the four samples around each pixel blended. */
  smooth: boolean;
  /** The colour where there is no data; null leaves it clear. */
  noData: [number, number, number] | null;
}

/** The image of the window's samples, its top row the highest y. */
export function rasterise(s: Slice, w: Window, { k, lut, toT, smooth, noData }: RasterOptions): Raster {
  const { nx } = s.header;
  const cols = w.ix1 - w.ix0 + 1, rows = w.iy1 - w.iy0 + 1;
  const width = cols * k, height = rows * k;
  const rgba = new Uint8ClampedArray(width * height * 4);
  // Each sample's place in the table once; NaN where there is none.
  const t = new Float32Array(cols * rows);
  for (let j = 0; j < rows; j++) for (let i = 0; i < cols; i++) t[j * cols + i] = toT(s.data[(w.iy0 + j) * nx + w.ix0 + i]);
  const paint = (o: number, v: number) => {
    if (Number.isNaN(v)) {
      if (noData) {
        rgba[o] = noData[0];
        rgba[o + 1] = noData[1];
        rgba[o + 2] = noData[2];
        rgba[o + 3] = 255;
      }
      return;
    }
    const li = Math.min(255, (v * 255 + 0.5) | 0) * 4;
    rgba[o] = lut[li];
    rgba[o + 1] = lut[li + 1];
    rgba[o + 2] = lut[li + 2];
    rgba[o + 3] = 255;
  };
  // Pixel centre → sample coordinate (sample i at i, k pixels wide): u = (px + ½)/k − ½ across,
  // v = rows − (py + ½)/k − ½ up the slice (py counts down from the top row)
  for (let py = 0; py < height; py++) {
    const v = rows - (py + 0.5) / k - 0.5; // sample coordinate, row 0 the lowest
    const j = Math.min(rows - 1, Math.max(0, Math.round(v)));
    for (let px = 0; px < width; px++) {
      const u = (px + 0.5) / k - 0.5;
      const i = Math.min(cols - 1, Math.max(0, Math.round(u)));
      const near = t[j * cols + i];
      paint((py * width + px) * 4, smooth && !Number.isNaN(near) ? blend(t, cols, rows, u, v) : near);
    }
  }
  return { width, height, rgba, window: w, k };
}

/** The four samples around (u, v), weighted by nearness; those without data left out. */
function blend(t: Float32Array, cols: number, rows: number, u: number, v: number): number {
  const i0 = Math.max(0, Math.min(cols - 1, Math.floor(u))), i1 = Math.min(cols - 1, i0 + 1);
  const j0 = Math.max(0, Math.min(rows - 1, Math.floor(v))), j1 = Math.min(rows - 1, j0 + 1);
  const fx = Math.max(0, Math.min(1, u - i0)), fy = Math.max(0, Math.min(1, v - j0));
  let sum = 0, weight = 0;
  const add = (i: number, j: number, w: number) => {
    const x = t[j * cols + i];
    if (w > 0 && !Number.isNaN(x)) {
      sum += x * w;
      weight += w;
    }
  };
  // Bilinear weights, fx = u − i0 and fy = v − j0: (1 − fx or fx)·(1 − fy or fy);
  // the value is Σ w·t / Σ w over the samples that have data
  add(i0, j0, (1 - fx) * (1 - fy));
  add(i1, j0, fx * (1 - fy));
  add(i0, j1, (1 - fx) * fy);
  add(i1, j1, fx * fy);
  return weight > 0 ? sum / weight : NaN;
}

/** An SVG matrix (a b c d e f): image pixels, y down, to the figure. */
export type Matrix = [number, number, number, number, number, number];

/**
 * Where the raster's pixels go: pixel (u, v) covers native coordinates from
 * the window's first sample's edge on, drawn at X = x·sx + y·sy·cos θ,
 * Y = y·sy·sin θ, and from there to the figure (`scale` pt per display unit,
 * `origin` the figure's point of display (0, 0), y down).
 */
export function imageMatrix(
  h: { x_axis: number[]; y_axis: number[] },
  w: Window,
  k: number,
  g: SliceGeom,
  scale: number,
  origin: [number, number],
): Matrix {
  const stepOf = (a: number[]) => (a.length > 1 ? (a[a.length - 1] - a[0]) / (a.length - 1) : 1);
  const dx = stepOf(h.x_axis), dy = stepOf(h.y_axis);
  const { cos, sin } = axesTrig(g.angle);
  // Pixel (u, v), v down → native x = xLeft + u·dx/k, y = yTop − v·dy/k (xLeft, yTop: the
  // window's outer edges); then X, Y as above, and figure x = origin.x + scale·X,
  // y = origin.y − scale·Y. The matrix (a b c d e f) is that map:
  // x = a·u + c·v + e, y = b·u + d·v + f
  const xLeft = h.x_axis[0] + (w.ix0 - 0.5) * dx;
  const yTop = h.y_axis[0] + (w.iy1 + 0.5) * dy;
  return [
    (scale * g.sx * dx) / k,
    0,
    (-scale * g.sy * cos * dy) / k,
    (scale * g.sy * sin * dy) / k,
    origin[0] + scale * (g.sx * xLeft + g.sy * cos * yTop),
    origin[1] - scale * g.sy * sin * yTop,
  ];
}
