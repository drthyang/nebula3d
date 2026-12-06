// How a figure looks and is laid out, as plain data: what the Visual and
// Layout tabs set, kept in this browser and saved by name or to a file
// (saved.ts). It holds nothing of a volume: the stage, the cut, the region and
// the colour limits are the figure's own (state/figureStore.ts).

import type { VolumeKind } from "../api/types";
import { COLORMAPS, DIVERGING_NAME } from "../colormaps/luts";
import type { ScaleKind } from "../components/colorScale";
import type { FrameKind } from "./geometry";
import { journalSize, PARTS, type PartId } from "./journals";

export type GridKind = "none" | "lattice" | "ticks";
export type LineKind = "solid" | "dashed" | "dotted";
export type TickKind = "out" | "in" | "none";
export type BarPlace = "right" | "bottom" | "none";
export type SizeUnit = "cm" | "in";
export type ShapeId = "fit" | "free" | "1:1" | "5:4" | "4:3" | "3:2" | "A" | "16:10" | "16:9" | "2:1";

export interface FigureStyle {
  // Colours
  mapHkl: string;
  mapDpdf: string;
  reverse: boolean;
  saturation: number; // 1: as the map is
  scale: ScaleKind; // reciprocal volumes; a ΔPDF is linear about zero
  smooth: boolean;
  noData: string | null; // "#rrggbb", or null: nothing drawn there
  // Colour bar
  bar: BarPlace;
  barWidth: number; // pt
  barLength: number; // share of the panel's side
  barTicks: boolean; // its numbers
  barName: boolean;
  // Grid
  grid: GridKind;
  gridEvery: number | null; // lattice: every so many r.l.u. or cells; null: by the room there is
  gridLine: LineKind;
  gridWidth: number; // pt
  gridColour: string | null; // null: whichever of white and black stands out
  gridOpacity: number;
  // Axes
  frame: FrameKind;
  trueAngle: boolean;
  frameWidth: number; // pt; 0: no frame
  ticks: TickKind;
  tickTop: boolean; // on the top edge too
  tickRight: boolean; // on the right edge too
  tickColour: string | null; // null: black outside the panel, whichever of black and white stands out inside it
  tickLength: number; // pt
  minorTicks: boolean;
  tickNumbers: boolean;
  axisNames: boolean;
  // Lettering
  fontFamily: string;
  fontWeight: 400 | 500 | 700;
  ptNames: number;
  ptTicks: number;
  ptBar: number;
  ptTitle: number;
  // Bold and italic, for each kind of lettering (bold: 700, whatever the weight above).
  boldNames: boolean;
  italicNames: boolean;
  boldTicks: boolean;
  italicTicks: boolean;
  boldBar: boolean;
  italicBar: boolean;
  boldTitle: boolean;
  italicTitle: boolean;
  boldLetter: boolean;
  italicLetter: boolean;
  cutTitle: boolean; // the cut over the panel when no title is typed
  // Canvas
  canvas: "paper" | "frame";
  unit: SizeUnit;
  width: number;
  height: number; // used where the shape is "free" or a ratio
  shape: ShapeId;
  portrait: boolean;
  margins: [number, number, number, number] | null; // left, right, top, bottom in mm; null: as the lettering needs
  rulers: boolean;
  transparent: boolean;
  dpi: number;
  journal: string; // the template chosen last, "" for none
  part: PartId;
}

export const DEFAULT_STYLE: FigureStyle = {
  mapHkl: "inferno",
  mapDpdf: DIVERGING_NAME,
  reverse: false,
  saturation: 1,
  scale: "lin",
  smooth: false,
  noData: "#d9d9d9",
  bar: "right",
  barWidth: 7,
  barLength: 1,
  barTicks: true,
  barName: true,
  grid: "none",
  gridEvery: null,
  gridLine: "dashed",
  gridWidth: 0.5,
  gridColour: null,
  gridOpacity: 0.7,
  frame: "cell",
  trueAngle: true,
  // The frame, the ticks and the sizes of the lettering are the author's own
  // figures': a thin frame, ticks inward on the bottom, top and left.
  frameWidth: 0.5,
  ticks: "in",
  tickTop: true,
  tickRight: false,
  tickColour: null,
  tickLength: 3.5,
  minorTicks: false,
  tickNumbers: true,
  axisNames: true,
  fontFamily: "Helvetica",
  fontWeight: 400,
  // A journal's template sets its own.
  ptNames: 10,
  ptTicks: 9,
  ptBar: 9,
  ptTitle: 10,
  boldNames: false,
  italicNames: false,
  boldTicks: false,
  italicTicks: false,
  boldBar: false,
  italicBar: false,
  boldTitle: false,
  italicTitle: false,
  boldLetter: true, // as panel letters are set
  italicLetter: false,
  cutTitle: true,
  canvas: "paper",
  unit: "cm",
  width: 8.9,
  height: 6.675,
  shape: "fit",
  portrait: false,
  margins: null,
  rulers: true,
  transparent: false,
  dpi: 300,
  journal: "",
  part: "1",
};

/** Width : height of the canvas, landscape. "fit" takes the height the slice needs, "free" the one typed. */
export const SHAPES: readonly { id: ShapeId; label: string; ratio: number | null }[] = [
  { id: "fit", label: "fit the slice", ratio: null },
  { id: "free", label: "free", ratio: null },
  { id: "1:1", label: "1 : 1", ratio: 1 },
  { id: "5:4", label: "5 : 4", ratio: 5 / 4 },
  { id: "4:3", label: "4 : 3", ratio: 4 / 3 },
  { id: "3:2", label: "3 : 2", ratio: 3 / 2 },
  { id: "A", label: "√2 : 1 (A4 paper)", ratio: Math.SQRT2 },
  { id: "16:10", label: "16 : 10", ratio: 16 / 10 },
  { id: "16:9", label: "16 : 9 (slide)", ratio: 16 / 9 },
  { id: "2:1", label: "2 : 1", ratio: 2 },
];

/** Width over height of a shape as it is held; null where the shape names none. */
export function shapeRatio(shape: ShapeId, portrait: boolean): number | null {
  const r = SHAPES.find((s) => s.id === shape)?.ratio ?? null;
  return r === null ? null : portrait ? 1 / r : r;
}

// Points per unit: 1 in = 72 pt = 2.54 cm = 25.4 mm; a CSS pixel is 1/96 in = 0.75 pt
export const PT_PER: Record<SizeUnit, number> = { cm: 72 / 2.54, in: 72 };
export const PT_PER_MM = 72 / 25.4;
/** Points per CSS pixel, for a figure that takes the frame's own size. */
export const PT_PER_PX = 0.75;

/** The limits of a side of the canvas, per unit. */
export const SIDE: Record<SizeUnit, [number, number]> = { cm: [1, 100], in: [0.4, 40] };

/** A length in the canvas's unit, to 3 decimals. */
export const short = (v: number): number => Number(v.toFixed(3));

/** The canvas changed, with what follows from it: a shape's height from its width, a unit's numbers converted. */
export function withCanvas(style: FigureStyle, change: Partial<Pick<FigureStyle, "unit" | "width" | "height" | "shape" | "portrait">>): FigureStyle {
  const next = { ...style, ...change };
  if (change.unit && change.unit !== style.unit) {
    const k = PT_PER[style.unit] / PT_PER[change.unit];
    next.width = short(style.width * k);
    next.height = short(style.height * k);
  }
  const ratio = shapeRatio(next.shape, next.portrait);
  if (ratio !== null) {
    if (change.height !== undefined && change.width === undefined) next.width = short(next.height * ratio);
    else next.height = short(next.width / ratio);
  } else if (change.portrait !== undefined && change.portrait !== style.portrait && next.shape === "free") {
    [next.width, next.height] = [style.height, style.width];
  }
  return next;
}

/** Whether a canvas on paper can be drawn: each side within its limits, and not a sliver. */
export function canvasOk(style: FigureStyle): boolean {
  const [lo, hi] = SIDE[style.unit];
  const within = (v: number) => Number.isFinite(v) && v >= lo && v <= hi;
  if (style.canvas === "frame") return true;
  if (!within(style.width)) return false;
  return style.shape === "fit" || (within(style.height) && style.height / style.width >= 0.2 && style.height / style.width <= 5);
}

/** The kinds of lettering, each with its size, bold and italic. */
export type Lettering = "Names" | "Ticks" | "Bar" | "Title" | "Letter";

/** How one kind of lettering is set: its weight when bold (the figure's own otherwise), and whether italic. */
export function letteringOf(style: FigureStyle, kind: Lettering): { weight?: number; italic?: boolean } {
  const bold = style[`bold${kind}`], italic = style[`italic${kind}`];
  return { ...(bold ? { weight: 700 } : {}), ...(italic ? { italic: true } : {}) };
}

export const colormapOf = (style: FigureStyle, kind: VolumeKind): string => (kind === "hkl" ? style.mapHkl : style.mapDpdf);

/* ------------------------------------------------- which values each accepts */

const isBool = (v: unknown) => typeof v === "boolean";
const within = (lo: number, hi: number) => (v: unknown) => typeof v === "number" && Number.isFinite(v) && v >= lo && v <= hi;
const oneOf = (...allowed: readonly unknown[]) => (v: unknown) => allowed.includes(v);
const isColour = (v: unknown) => typeof v === "string" && /^#[0-9a-fA-F]{6}$/.test(v);
const orNull = (ok: (v: unknown) => boolean) => (v: unknown) => v === null || ok(v);
const isMap = (v: unknown) => typeof v === "string" && Object.prototype.hasOwnProperty.call(COLORMAPS, v);
const isFont = (v: unknown) => typeof v === "string" && v.length > 0 && v.length <= 80;
const pt = within(1, 400);

/** The limits of the numbers, for the fields as well as for a file read. */
export const LIMITS = {
  saturation: [0, 2],
  barWidth: [2, 60],
  barLength: [0.2, 1],
  gridEvery: [0.01, 1000],
  gridWidth: [0.1, 10],
  gridOpacity: [0.05, 1],
  frameWidth: [0, 10],
  tickLength: [0.5, 30],
  dpi: [30, 2400],
  margin: [0, 200],
} as const satisfies Record<string, readonly [number, number]>;

const VALID: { [K in keyof FigureStyle]: (v: unknown) => boolean } = {
  mapHkl: isMap,
  mapDpdf: isMap,
  reverse: isBool,
  saturation: within(...LIMITS.saturation),
  scale: oneOf("asinh", "lin", "log"),
  smooth: isBool,
  noData: orNull(isColour),
  bar: oneOf("right", "bottom", "none"),
  barWidth: within(...LIMITS.barWidth),
  barLength: within(...LIMITS.barLength),
  barTicks: isBool,
  barName: isBool,
  grid: oneOf("none", "lattice", "ticks"),
  gridEvery: orNull(within(...LIMITS.gridEvery)),
  gridLine: oneOf("solid", "dashed", "dotted"),
  gridWidth: within(...LIMITS.gridWidth),
  gridColour: orNull(isColour),
  gridOpacity: within(...LIMITS.gridOpacity),
  frame: oneOf("cell", "rect"),
  trueAngle: isBool,
  frameWidth: within(...LIMITS.frameWidth),
  ticks: oneOf("out", "in", "none"),
  tickTop: isBool,
  tickRight: isBool,
  tickColour: orNull(isColour),
  tickLength: within(...LIMITS.tickLength),
  minorTicks: isBool,
  tickNumbers: isBool,
  axisNames: isBool,
  fontFamily: isFont,
  fontWeight: oneOf(400, 500, 700),
  ptNames: pt,
  ptTicks: pt,
  ptBar: pt,
  ptTitle: pt,
  boldNames: isBool,
  italicNames: isBool,
  boldTicks: isBool,
  italicTicks: isBool,
  boldBar: isBool,
  italicBar: isBool,
  boldTitle: isBool,
  italicTitle: isBool,
  boldLetter: isBool,
  italicLetter: isBool,
  cutTitle: isBool,
  canvas: oneOf("paper", "frame"),
  unit: oneOf("cm", "in"),
  width: within(0.4, 100),
  height: within(0.4, 100),
  shape: oneOf(...SHAPES.map((s) => s.id)),
  portrait: isBool,
  margins: orNull((v) => Array.isArray(v) && v.length === 4 && v.every(within(...LIMITS.margin))),
  rulers: isBool,
  transparent: isBool,
  dpi: within(...LIMITS.dpi),
  journal: (v) => v === "" || (typeof v === "string" && journalSize(v) !== undefined),
  part: oneOf(...PARTS.map((p) => p.id)),
};

/**
 * `style` with every value of `values` it names and accepts. `skipped` lists
 * what was left out: names this version does not know, and values it does not
 * accept.
 */
export function applyValues(style: FigureStyle, values: Readonly<Record<string, unknown>>): { style: FigureStyle; skipped: string[] } {
  const next: Record<string, unknown> = { ...style };
  const skipped: string[] = [];
  for (const [key, value] of Object.entries(values)) {
    if (Object.prototype.hasOwnProperty.call(VALID, key) && VALID[key as keyof FigureStyle](value)) next[key] = value;
    else skipped.push(key);
  }
  return { style: next as unknown as FigureStyle, skipped };
}
