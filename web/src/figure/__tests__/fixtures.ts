// Slices and inputs the figure's tests share.

import type { Slice } from "../../api/types";
import { COLORMAPS } from "../../colormaps/luts";
import { makeScaler } from "../../components/colorScale";
import { coveredRange, fullRegion, type Region } from "../geometry";
import { layoutFigure, type FigureLayout, type LayoutInput } from "../layout";
import { imageMatrix, sampleWindow } from "../raster";
import { DEFAULT_STYLE, type FigureStyle } from "../style";
import { renderSvg } from "../svg";
import { adjustLut, autoGridColour } from "../colour";
import { roughMeasure } from "../text";

export const axis = (lo: number, hi: number, n: number): number[] => Array.from({ length: n }, (_, i) => lo + ((hi - lo) * i) / (n - 1));

/** A slice whose value is `f(x, y)`. */
export function sliceOf(xs: number[], ys: number[], f: (x: number, y: number) => number = (x, y) => x + 10 * y): Slice {
  const data = new Float32Array(xs.length * ys.length);
  ys.forEach((y, iy) => xs.forEach((x, ix) => (data[iy * xs.length + ix] = f(x, y))));
  return { header: { nx: xs.length, ny: ys.length, x_axis: xs, y_axis: ys, x_label: "H (r.l.u.)", y_label: "K (r.l.u.)", cut_label: "L = 0 r.l.u.", robust_max: 1 }, data };
}

export const SLICE = sliceOf(axis(-4, 4, 41), axis(-3, 3, 31));

export function inputOf(style: Partial<FigureStyle> = {}, over: Partial<LayoutInput> = {}): LayoutInput {
  const levels = { lo: 0, hi: 20 };
  return {
    geom: { sx: 1.2, sy: 1.5, angle: 60 },
    region: fullRegion(SLICE.header),
    style: { ...DEFAULT_STYLE, ...style },
    words: { x: "*H* (r.l.u.)", y: "*K* (r.l.u.)", bar: "Intensity", title: "*L* = 0", panel: "(a)" },
    steps: { x: null, y: null },
    levels,
    scale: "lin",
    toT: makeScaler(levels, "lin", 1),
    measure: roughMeasure,
    frame: { w: 800, h: 600 },
    lattice: [1, 1],
    ...over,
  };
}

/** The SVG of `input`, its image a stand-in with the real matrix. */
export function svgOf(input: LayoutInput, layout: FigureLayout = layoutFigure(input)): string {
  const { style } = input;
  const lut = adjustLut(COLORMAPS[style.mapHkl], { reverse: style.reverse, saturation: style.saturation });
  const region: Region = coveredRange(input.region, input.geom, style.frame);
  const w = sampleWindow(SLICE.header, region);
  return renderSvg({
    layout, style, lut,
    gridColour: style.gridColour ?? autoGridColour(lut, false),
    overSlice: autoGridColour(lut, false),
    description: "a test",
    image: w && { href: "data:image/png;base64,AA==", width: 1, height: 1, matrix: imageMatrix(SLICE.header, w, 1, input.geom, layout.scale, layout.origin) },
  });
}
