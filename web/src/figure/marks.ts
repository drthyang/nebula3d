// What the SVG and the PDF both draw from a layout beyond its own lines: the
// tick marks, the colour bar's, the width of their lines, the ticks' colour and
// the grid's dashes. Kept in one place, so the two files cannot draw them apart.

import type { FigureLayout, Line, Tick } from "./layout";
import type { FigureStyle } from "./style";

/** The colour of the frame, the colour bar's edge and the lettering. */
export const INK = "#000000";

/** The width of the frame, the ticks and the colour bar's edge, pt. */
export const lineWidth = (style: FigureStyle): number => style.frameWidth || 0.5;

/** Every tick mark: the bottom edge's, the left's, then the top's and the right's. */
export function tickMarks(layout: FigureLayout, style: FigureStyle): Line[] {
  const inward = style.ticks === "in" ? -1 : 1;
  const mark = (t: Tick, [dx, dy]: readonly [number, number]): Line => {
    const len = style.tickLength * (t.major ? 1 : 0.6) * inward;
    return [t.at[0], t.at[1], t.at[0] + dx * len, t.at[1] + dy * len];
  };
  const opposite = ([dx, dy]: readonly [number, number]): [number, number] => [-dx, -dy];
  return [
    ...layout.xTicks.map((t) => mark(t, layout.outX)),
    ...layout.yTicks.map((t) => mark(t, layout.outY)),
    ...layout.topTicks.map((t) => mark(t, opposite(layout.outX))),
    ...layout.rightTicks.map((t) => mark(t, opposite(layout.outY))),
  ];
}

/** The colour bar's tick marks, into the bar from its numbered side. */
export function barMarks(bar: NonNullable<FigureLayout["bar"]>, style: FigureStyle): Line[] {
  const len = style.barWidth * 0.25;
  return bar.ticks.map(({ at }) => (bar.vertical ? [at[0], at[1], at[0] - len, at[1]] : [at[0], at[1], at[0], at[1] - len]));
}

/** The ticks' colour: the one chosen, else the one that stands out on the slice for inward ticks, else black. */
export const tickColour = (style: FigureStyle, onSlice: boolean, overSlice: string): string =>
  style.tickColour ?? (style.ticks === "in" && onSlice ? overSlice : INK);

/** The grid's dashes and gaps, pt, and whether a dash ends round (a dot); null for a solid line. */
export function gridDashes(style: FigureStyle): { dash: [number, number]; round: boolean } | null {
  const w = style.gridWidth;
  if (style.gridLine === "dashed") return { dash: [w * 5, w * 3], round: false };
  if (style.gridLine === "dotted") return { dash: [0, w * 2.5], round: true };
  return null;
}
