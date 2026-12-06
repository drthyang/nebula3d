// Where everything of a figure goes on its canvas, in points: the panel, its
// ticks and numbers, the names, the colour bar, the title and the panel's
// letter. Pure: the SVG (svg.ts) draws what this says, and the page reads the
// same mapping to turn a pointer into a place on the slice.

import type { Levels, ScaleKind } from "../components/colorScale";
import { gridSegments } from "../components/oblique";
import type { SliceGeom } from "../components/viewport";
import {
  axisDirections, boundsOf, coveredRange, frameCorners, xRangeOn, xTicksOn, yTicksOn,
  type Box, type Point, type Region,
} from "./geometry";
import { letteringOf, PT_PER, PT_PER_MM, PT_PER_PX, shapeRatio, type FigureStyle, type Lettering } from "./style";
import { lineWidth, tickText, type Measure } from "./text";
import { axisStep, barScale, minorStep, multiples, type BarTick } from "./ticks";

/** The words of a figure, marked up (text.ts); "" leaves that one out. */
export interface FigureWords {
  x: string;
  y: string;
  bar: string;
  title: string;
  panel: string;
}

/** Tick steps of the figure's axes, in the slice's units; null: by the room there is. */
export interface TickSteps {
  x: number | null;
  y: number | null;
}

export interface LayoutInput {
  geom: SliceGeom;
  region: Region;
  style: FigureStyle;
  words: FigureWords;
  steps: TickSteps;
  levels: Levels;
  scale: ScaleKind;
  toT: (v: number) => number;
  measure: Measure;
  /** The size of the frame on the page, CSS px, for a canvas that takes it. */
  frame: { w: number; h: number };
  /** The lattice's spacing along the two axes, in native units (1 r.l.u., or the cell's edge in Å); null where not known. */
  lattice: [number | null, number | null];
}

export interface Tick {
  value: number;
  label: string;
  at: Point; // on the panel's edge
  major: boolean;
}

export interface Placed {
  text: string;
  x: number;
  y: number; // baseline
  pt: number;
  anchor: "start" | "middle" | "end";
  rotate: number; // degrees, about (x, y)
  weight?: number; // the figure's own when absent
  italic?: boolean;
}

export type Line = [number, number, number, number];

export interface FigureLayout {
  width: number;
  height: number;
  /** pt per display unit. */
  scale: number;
  /** The figure's point of display (0, 0). */
  origin: Point;
  /** The panel's corners: bottom left, bottom right, top right, top left. */
  corners: [Point, Point, Point, Point];
  xTicks: Tick[];
  yTicks: Tick[];
  /** The top and the right edge's, where they are asked for: never numbered. */
  topTicks: Tick[];
  rightTicks: Tick[];
  /** Unit vectors (y down) from the bottom and the left edge to the outside, for the ticks; the top and right edges' are their opposites. */
  outX: Point;
  outY: Point;
  /** Grid lines, to be clipped by the panel. */
  grid: Line[];
  texts: Placed[];
  bar: { x: number; y: number; w: number; h: number; vertical: boolean; ticks: (BarTick & { at: Point })[] } | null;
  /** The canvas leaves no room for the panel. */
  cramped: boolean;
}

/** The gap between neighbouring things, pt. */
const GAP = 2;
/** The margin round everything, pt. */
const PAD = 3;
/** The smallest panel drawn, pt. */
const MIN_PANEL = 12;
/** The tallest a figure that fits its slice grows, as a multiple of its width. */
export const TALLEST = 2.5;

const middle = (pt: number) => 0.35 * pt; // from a line's middle to its baseline

/** A colour bar's numbers and name: its size and what is written. */
function barOf(input: LayoutInput, length: number, vertical: boolean) {
  const { style, levels, scale, toT, measure, words } = input;
  const widest = style.ptBar * 4;
  const spec = style.barTicks ? barScale(toT, levels, scale, length, vertical ? style.ptBar * 1.6 : widest) : { ticks: [], exponent: 0 };
  // The power of ten is part of the numbers: it stays where the name is left out.
  const name = [style.barName ? words.bar : "", spec.exponent !== 0 ? `(×10^{${spec.exponent}})` : ""].filter(Boolean).join(" ");
  const numbers = Math.max(0, ...spec.ticks.map((t) => lineWidth(t.label, style.ptBar, measure, style.boldBar)));
  return { ...spec, name, numbers };
}

/** The step of the lattice's lines, in native units: the one asked for, or the smallest of 1, 2, 5, 10 with room. */
function latticeStep(unit: number | null, every: number | null, ptPerNative: number): number | null {
  if (!unit || !(unit > 0)) return null;
  if (every !== null) return unit * every;
  return unit * ([1, 2, 5, 10, 20, 50].find((s) => s * unit * ptPerNative >= 14) ?? 100);
}

export function layoutFigure(input: LayoutInput): FigureLayout {
  const { geom, region, style, words, steps, measure } = input;
  const display = frameCorners(region, geom, style.frame);
  const box = boundsOf(display);
  const bw = box.x1 - box.x0, bh = box.y1 - box.y0;

  const paper = style.canvas === "paper";
  const width = paper ? style.width * PT_PER[style.unit] : Math.max(60, input.frame.w * PT_PER_PX);
  const ratio = shapeRatio(style.shape, style.portrait);
  const fit = paper && style.shape === "fit";
  const fixed = paper ? (ratio !== null ? width / ratio : style.height * PT_PER[style.unit]) : Math.max(60, input.frame.h * PT_PER_PX);

  const [bx0, bx1] = xRangeOn("bottom", region, geom, style.frame);
  const out = style.ticks === "out" ? style.tickLength : 0;
  const numbers = style.tickNumbers && style.ticks !== "none";
  const vertical = style.bar !== "bottom";

  // The numbers' widths set the margins, the margins the panel's scale, and
  // the scale the steps of the numbers: three rounds settle them.
  let scale = width / bw;
  let height = fixed;
  let m = { left: 0, right: 0, top: 0, bottom: 0 };
  let xStep = 1, yStep = 1;
  let xNums = 0, yNums = 0;
  let bar = barOf(input, 100, vertical);
  for (let round = 0; round < 3; round++) {
    const sample = style.ptTicks * 2.4;
    xStep = steps.x ?? axisStep(bx1 - bx0, (display[1][0] - display[0][0]) * scale, sample * 1.5);
    yStep = steps.y ?? axisStep(region.y1 - region.y0, bh * scale, sample);
    const widest = (vals: number[], step: number) => Math.max(0, ...vals.map((v) => measure(tickText(v, step), style.ptTicks, style.boldTicks)));
    xNums = numbers ? widest(multiples(bx0, bx1, xStep), xStep) : 0;
    yNums = numbers ? widest(multiples(region.y0, region.y1, yStep), yStep) : 0;
    const side = (vertical ? bh : bw) * scale * style.barLength;
    bar = barOf(input, side, vertical);
    const nameLine = (s: string, pt: number) => (s ? pt * 1.25 + GAP : 0);
    const barBlock = style.bar === "none" ? 0
      : GAP * 3 + style.barWidth + (bar.ticks.length ? GAP + (vertical ? bar.numbers : style.ptBar) : 0) + nameLine(bar.name, style.ptBar);
    const head = Math.max(nameLine(words.title, style.ptTitle), nameLine(words.panel, style.ptTitle));
    const auto = {
      left: PAD + out + (numbers ? GAP + yNums : 0) + (style.axisNames ? nameLine(words.y, style.ptNames) : 0),
      right: PAD + (style.tickRight ? out : 0) + Math.max(numbers ? xNums / 2 : 0, vertical ? barBlock : 0),
      top: PAD + (style.tickTop ? out : 0) + Math.max(head, numbers ? style.ptTicks * 0.4 : 0),
      bottom: PAD + out + (numbers ? GAP + style.ptTicks : 0) + (style.axisNames ? nameLine(words.x, style.ptNames) : 0) + (vertical ? 0 : barBlock),
    };
    const set = style.margins;
    m = set ? { left: set[0] * PT_PER_MM, right: set[1] * PT_PER_MM, top: set[2] * PT_PER_MM, bottom: set[3] * PT_PER_MM } : auto;
    const roomW = Math.max(MIN_PANEL, width - m.left - m.right);
    if (fit) {
      // The height at which the panel fills the width in its true shape: (roomW/bw)·bh + margins
      const want = (roomW / bw) * bh + m.top + m.bottom;
      height = Math.min(want, width * TALLEST);
    }
    const roomH = Math.max(MIN_PANEL, height - m.top - m.bottom);
    // pt per display unit: the largest at which the bw × bh box (display units) fits the room
    scale = Math.min(roomW / bw, roomH / bh);
  }

  // The panel in the middle of the room left to it.
  const px0 = m.left + (Math.max(MIN_PANEL, width - m.left - m.right) - bw * scale) / 2;
  const py0 = m.top + (Math.max(MIN_PANEL, height - m.top - m.bottom) - bh * scale) / 2;
  // Display (X, Y), y up → figure (pt), y down: x = origin.x + X·scale, y = origin.y − Y·scale;
  // origin puts the box's left (X = box.x0) at px0 and its top (Y = box.y1) at py0
  const origin: Point = [px0 - box.x0 * scale, py0 + box.y1 * scale];
  const place = ([X, Y]: Point): Point => [origin[0] + X * scale, origin[1] - Y * scale];
  const corners = display.map(place) as FigureLayout["corners"];

  // Ticks, from the steps settled above; the small ones between them.
  const tickSet = (lo: number, hi: number, step: number, at: (vals: number[]) => { value: number; at: Point }[]): Tick[] => {
    if (style.ticks === "none") return [];
    const major = at(multiples(lo, hi, step)).map((t) => ({ value: t.value, label: tickText(t.value, step), at: place(t.at), major: true }));
    if (!style.minorTicks) return major;
    const sub = minorStep(step);
    const isMajor = (v: number) => Math.abs(v / step - Math.round(v / step)) < 1e-6;
    const minor = at(multiples(lo, hi, sub).filter((v) => !isMajor(v))).map((t) => ({ value: t.value, label: "", at: place(t.at), major: false }));
    return [...major, ...minor];
  };
  const xTicks = tickSet(bx0, bx1, xStep, (v) => xTicksOn("bottom", v, region, geom, style.frame));
  const yTicks = tickSet(region.y0, region.y1, yStep, (v) => yTicksOn("left", v, region, geom, style.frame));
  const [tx0, tx1] = xRangeOn("top", region, geom, style.frame);
  const topTicks = style.tickTop ? tickSet(tx0, tx1, xStep, (v) => xTicksOn("top", v, region, geom, style.frame)) : [];
  const rightTicks = style.tickRight ? tickSet(region.y0, region.y1, yStep, (v) => yTicksOn("right", v, region, geom, style.frame)) : [];

  // On an oblique cell the ticks continue the grid's lines, so they point along the other axis.
  const dir = axisDirections(geom);
  const outX: Point = style.frame === "cell" ? [-dir.y[0], dir.y[1]] : [0, 1];
  const outY: Point = [-1, 0];

  // Grid lines: the lattice's, or through the labelled ticks.
  const grid: Line[] = [];
  if (style.grid !== "none") {
    const covered = coveredRange(region, geom, style.frame);
    const rect: Box = boundsOf(display);
    // pt per native unit across the lattice's lines: sx·scale between lines of constant x,
    // measured along the bottom edge; sy·sin θ·scale between lines of constant y, up the page
    const gx = style.grid === "ticks" ? xStep : latticeStep(input.lattice[0], style.gridEvery, geom.sx * scale);
    const gy = style.grid === "ticks" ? yStep : latticeStep(input.lattice[1], style.gridEvery, geom.sy * scale * dir.y[1]);
    // A step far too fine for the region draws nothing (gridSegments' own limit, and the ticks').
    const okX = gx !== null && (covered.x1 - covered.x0) / gx <= 400, okY = gy !== null && (covered.y1 - covered.y0) / gy <= 400;
    for (const [X1, Y1, X2, Y2] of gridSegments(rect, okX ? gx * geom.sx : null, okY ? gy * geom.sy : null, geom.angle)) {
      const a = place([X1, Y1]), b = place([X2, Y2]);
      grid.push([a[0], a[1], b[0], b[1]]);
    }
  }

  const texts: (Placed & { kind: Lettering })[] = [];
  const [bl, br, , tl] = corners;
  const panel = boundsOf(corners);
  // Numbers.
  if (numbers) {
    for (const t of xTicks) {
      if (t.major) texts.push({ text: t.label, x: t.at[0] + outX[0] * out, y: bl[1] + outX[1] * out + GAP + style.ptTicks * 0.75, pt: style.ptTicks, anchor: "middle", rotate: 0, kind: "Ticks" });
    }
    for (const t of yTicks) {
      if (t.major) texts.push({ text: t.label, x: t.at[0] - out - GAP, y: t.at[1] + middle(style.ptTicks), pt: style.ptTicks, anchor: "end", rotate: 0, kind: "Ticks" });
    }
  }
  // Names of the axes: under the bottom edge's middle, and along the left one.
  const under = bl[1] + out + (numbers ? GAP + style.ptTicks : 0);
  if (style.axisNames && words.x) {
    texts.push({ text: words.x, x: (bl[0] + br[0]) / 2 + outX[0] * out, y: under + GAP + style.ptNames * 0.9, pt: style.ptNames, anchor: "middle", rotate: 0, kind: "Names" });
  }
  if (style.axisNames && words.y) {
    const lean = Math.atan2(bl[1] - tl[1], tl[0] - bl[0]); // the left edge's direction, from +x
    const sin = Math.max(0.2, Math.sin(lean));
    // Past the numbers: beside a slanted edge a number's corner reaches further out than its middle.
    const corner = numbers ? Math.abs(Math.cos(lean) / sin) * style.ptTicks * 0.5 : 0;
    const away = out + (numbers ? GAP + yNums + corner : 0) + GAP + (style.ptNames * 0.5) / sin;
    const deg = (lean * 180) / Math.PI;
    const turn = deg > 90 + 1e-6 ? 180 - deg : -deg; // never upside down
    const mx = (bl[0] + tl[0]) / 2 - away, my = (bl[1] + tl[1]) / 2;
    // the baseline stands off the line's middle, across the text
    const a = (turn * Math.PI) / 180;
    texts.push({ text: words.y, x: mx - Math.sin(a) * middle(style.ptNames), y: my + Math.cos(a) * middle(style.ptNames), pt: style.ptNames, anchor: "middle", rotate: turn, kind: "Names" });
  }
  // Title over the panel, its letter at the left.
  const outTop = style.tickTop ? out : 0, outRight = style.tickRight ? out : 0;
  const headY = panel.y0 - outTop - GAP - style.ptTitle * 0.25;
  if (words.title) texts.push({ text: words.title, x: (panel.x0 + panel.x1) / 2, y: headY, pt: style.ptTitle, anchor: "middle", rotate: 0, kind: "Title" });
  if (words.panel) texts.push({ text: words.panel, x: PAD, y: headY, pt: style.ptTitle, anchor: "start", rotate: 0, kind: "Letter" });

  // The colour bar.
  let barOut: FigureLayout["bar"] = null;
  if (style.bar !== "none") {
    const panelW = panel.x1 - panel.x0, panelH = panel.y1 - panel.y0;
    const len = Math.max(4, (vertical ? panelH : panelW) * style.barLength);
    if (vertical) {
      const x = panel.x1 + outRight + GAP * 3, y = panel.y0 + (panelH - len) / 2;
      const ticks = bar.ticks.map((t) => ({ ...t, at: [x + style.barWidth, y + len * (1 - t.t)] as Point }));
      barOut = { x, y, w: style.barWidth, h: len, vertical, ticks };
      for (const t of ticks) texts.push({ text: t.label, x: t.at[0] + GAP, y: t.at[1] + middle(style.ptBar), pt: style.ptBar, anchor: "start", rotate: 0, kind: "Bar" });
      if (bar.name) {
        const nx = x + style.barWidth + (ticks.length ? GAP + bar.numbers : 0) + GAP + style.ptBar * 0.95;
        texts.push({ text: bar.name, x: nx, y: y + len / 2, pt: style.ptBar, anchor: "middle", rotate: -90, kind: "Bar" });
      }
    } else {
      const x = panel.x0 + (panelW - len) / 2;
      const y = under + (style.axisNames && words.x ? GAP + style.ptNames * 1.25 : 0) + GAP * 3;
      const ticks = bar.ticks.map((t) => ({ ...t, at: [x + len * t.t, y + style.barWidth] as Point }));
      barOut = { x, y, w: len, h: style.barWidth, vertical, ticks };
      for (const t of ticks) texts.push({ text: t.label, x: t.at[0], y: t.at[1] + GAP + style.ptBar * 0.75, pt: style.ptBar, anchor: "middle", rotate: 0, kind: "Bar" });
      if (bar.name) {
        const ny = y + style.barWidth + (ticks.length ? GAP + style.ptBar : 0) + GAP + style.ptBar * 0.9;
        texts.push({ text: bar.name, x: x + len / 2, y: ny, pt: style.ptBar, anchor: "middle", rotate: 0, kind: "Bar" });
      }
    }
  }

  // Each line of lettering in the look of its kind.
  for (const t of texts) Object.assign(t, letteringOf(style, t.kind));

  return {
    width, height, scale, origin, corners, xTicks, yTicks, topTicks, rightTicks, outX, outY, grid, texts, bar: barOut,
    cramped: width - m.left - m.right < MIN_PANEL || height - m.top - m.bottom < MIN_PANEL,
  };
}

// X = (x − origin.x)/scale, Y = (origin.y − y)/scale: the inverse of layoutFigure's `place`
/** A point of the figure (pt) → display units of the section. */
export const toDisplayPoint = (l: Pick<FigureLayout, "origin" | "scale">, x: number, y: number): Point => [(x - l.origin[0]) / l.scale, (l.origin[1] - y) / l.scale];

/** Whether a point of the figure (pt) is inside the panel. */
export function insidePanel(l: Pick<FigureLayout, "corners">, x: number, y: number): boolean {
  const c = l.corners;
  let sign = 0;
  for (let i = 0; i < 4; i++) {
    const [ax, ay] = c[i], [bx, by] = c[(i + 1) % 4];
    // s = sign of the z component of (b − a) × (p − a), p = (x, y): the side of edge a → b
    // that p is on; inside the (convex) panel p is on the same side of all four edges
    const s = Math.sign((bx - ax) * (y - ay) - (by - ay) * (x - ax));
    if (s === 0) continue;
    if (sign === 0) sign = s;
    else if (s !== sign) return false;
  }
  return true;
}
