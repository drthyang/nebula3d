import { describe, expect, it } from "vitest";

import { displayToSlice } from "../../components/viewport";
import { boundsOf } from "../geometry";
import { insidePanel, layoutFigure, TALLEST, toDisplayPoint, type Placed } from "../layout";
import { PT_PER_MM } from "../style";
import { lineWidth, roughMeasure } from "../text";
import { inputOf } from "./fixtures";

/** The corners of a line of text on the canvas, by the measure the layout used. */
function textBox(t: Placed): { x0: number; x1: number; y0: number; y1: number } {
  const w = lineWidth(t.text, t.pt, roughMeasure);
  const left = t.anchor === "start" ? 0 : t.anchor === "middle" ? -w / 2 : -w;
  const a = (t.rotate * Math.PI) / 180;
  const at = (dx: number, dy: number): [number, number] => [t.x + dx * Math.cos(a) - dy * Math.sin(a), t.y + dx * Math.sin(a) + dy * Math.cos(a)];
  return boundsOf([at(left, 0), at(left + w, 0), at(left, -t.pt * 0.72), at(left + w, -t.pt * 0.72)]);
}

const ANGLES = [60, 90, 120];

describe.each(ANGLES)("at %s°", (angle) => {
  for (const frame of ["cell", "rect"] as const) {
    for (const bar of ["right", "bottom", "none"] as const) {
      it(`${frame}, bar ${bar}: the panel, the bar and every word stay on the canvas`, () => {
        const l = layoutFigure(inputOf({ frame, bar }, { geom: { sx: 1.2, sy: 1.5, angle } }));
        const inside = (b: { x0: number; x1: number; y0: number; y1: number }) => {
          expect(b.x0).toBeGreaterThanOrEqual(-0.01);
          expect(b.y0).toBeGreaterThanOrEqual(-0.01);
          expect(b.x1).toBeLessThanOrEqual(l.width + 0.01);
          expect(b.y1).toBeLessThanOrEqual(l.height + 0.01);
        };
        inside(boundsOf(l.corners));
        if (l.bar) inside({ x0: l.bar.x, x1: l.bar.x + l.bar.w, y0: l.bar.y, y1: l.bar.y + l.bar.h });
        l.texts.forEach((t) => inside(textBox(t)));
        expect(l.cramped).toBe(false);
      });
    }
  }

  it("the axes' names do not lie over the numbers", () => {
    const l = layoutFigure(inputOf({ frame: "cell" }, { geom: { sx: 1.2, sy: 1.5, angle } }));
    const name = l.texts.find((t) => t.text.startsWith("*K*"))!;
    // Across the slanted edge: the name's line is further out than every number's far corner.
    const [bl, , , tl] = l.corners;
    const ux = tl[0] - bl[0], uy = tl[1] - bl[1];
    const out = (x: number, y: number) => ((x - bl[0]) * uy - (y - bl[1]) * ux) / Math.hypot(ux, uy); // + to the left
    const numbers = l.texts.filter((t) => t.anchor === "end").map(textBox);
    const farthest = Math.max(...numbers.flatMap((b) => [out(b.x0, b.y0), out(b.x0, b.y1)]));
    const a = (name.rotate * Math.PI) / 180;
    const base = out(name.x, name.y), cap = out(name.x + Math.sin(a) * name.pt * 0.72, name.y - Math.cos(a) * name.pt * 0.72);
    expect(Math.min(base, cap)).toBeGreaterThan(farthest - 0.6);
    expect(Math.abs(name.rotate)).toBeLessThanOrEqual(90); // never upside down
  });
});

describe("the canvas", () => {
  it("is exactly the width on paper, whatever the unit", () => {
    expect(layoutFigure(inputOf({ width: 8.9, unit: "cm" })).width).toBeCloseTo((8.9 / 2.54) * 72, 9);
    expect(layoutFigure(inputOf({ width: 3.375, unit: "in" })).width).toBeCloseTo(243, 9);
  });
  it("fits the slice: the panel as wide as there is room, no taller than it needs", () => {
    const l = layoutFigure(inputOf({ shape: "fit", margins: [10, 12, 5, 8] }));
    const b = boundsOf(l.corners);
    expect(b.x0).toBeCloseTo(10 * PT_PER_MM, 6);
    expect(l.width - b.x1).toBeCloseTo(12 * PT_PER_MM, 6);
    expect(b.y0).toBeCloseTo(5 * PT_PER_MM, 6);
    expect(l.height - b.y1).toBeCloseTo(8 * PT_PER_MM, 6);
  });
  it("has a limit to its height for a very tall slice, the whole of it still on it", () => {
    const l = layoutFigure(inputOf({ shape: "fit" }, { region: { x0: -0.1, x1: 0.1, y0: -3, y1: 3 }, geom: { sx: 1, sy: 1, angle: 90 } }));
    expect(l.height).toBeCloseTo(l.width * TALLEST, 6);
    expect(boundsOf(l.corners).y1).toBeLessThanOrEqual(l.height);
  });
  it("keeps a chosen shape, held either way", () => {
    const land = layoutFigure(inputOf({ shape: "4:3" })), port = layoutFigure(inputOf({ shape: "4:3", portrait: true }));
    expect(land.width / land.height).toBeCloseTo(4 / 3, 9);
    expect(port.width / port.height).toBeCloseTo(3 / 4, 9);
  });
  it("takes the frame's size, 4 CSS px to 3 pt", () => {
    const l = layoutFigure(inputOf({ canvas: "frame" }, { frame: { w: 800, h: 600 } }));
    expect([l.width, l.height]).toEqual([600, 450]);
  });
  it("says when nothing is left for the slice", () => {
    expect(layoutFigure(inputOf({ width: 1, ptNames: 40, ptTicks: 40, ptBar: 40 })).cramped).toBe(true);
  });
});

it("both axes have one scale: a unit of length is as long across as up", () => {
  const input = inputOf({ frame: "cell" }, { geom: { sx: 1.2, sy: 1.5, angle: 90 } });
  const l = layoutFigure(input);
  const [bl, br, , tl] = l.corners;
  expect((br[0] - bl[0]) / (8 * 1.2)).toBeCloseTo(l.scale, 9);
  expect((bl[1] - tl[1]) / (6 * 1.5)).toBeCloseTo(l.scale, 9);
});

it("text is exactly the size set", () => {
  const l = layoutFigure(inputOf({ ptNames: 9, ptTicks: 6, ptBar: 5.5, ptTitle: 11 }));
  const sizes = (f: (t: Placed) => boolean) => [...new Set(l.texts.filter(f).map((t) => t.pt))];
  expect(sizes((t) => /r\.l\.u\./.test(t.text))).toEqual([9]);
  expect(sizes((t) => t.text === "*L* = 0" || t.text === "(a)")).toEqual([11]);
  expect(sizes((t) => t.text === "Intensity")).toEqual([5.5]);
});

it("the colour bar's power of ten stays when its name is left out", () => {
  const levels = { lo: 0, hi: 4e6 };
  const names = (barName: boolean) => layoutFigure(inputOf({ barName }, { levels, toT: (v) => v / 4e6 })).texts.map((t) => t.text).filter((t) => t.includes("10^"));
  expect(names(true)).toEqual(["Intensity (×10^{6})"]);
  expect(names(false)).toEqual(["(×10^{6})"]);
});

it("the grid's lines pass through the lattice's points, at the axes' angle", () => {
  const input = inputOf({ grid: "lattice", gridEvery: 2 });
  const l = layoutFigure(input);
  expect(l.grid.length).toBeGreaterThan(4);
  for (const [x1, y1, x2, y2] of l.grid) {
    const p = displayToSlice(...toDisplayPoint(l, x1, y1), input.geom), q = displayToSlice(...toDisplayPoint(l, x2, y2), input.geom);
    const along = Math.abs(p[0] - q[0]) < 1e-6 ? p[0] : p[1];
    expect(Math.abs(p[0] - q[0]) < 1e-6 || Math.abs(p[1] - q[1]) < 1e-6).toBe(true);
    expect(Math.abs(along / 2 - Math.round(along / 2))).toBeLessThan(1e-6);
  }
});

it("a grid through the ticks meets every labelled one", () => {
  const input = inputOf({ grid: "ticks", frame: "rect" });
  const l = layoutFigure(input);
  const xs = l.grid.map(([x1, y1, x2, y2]) => [displayToSlice(...toDisplayPoint(l, x1, y1), input.geom)[0], displayToSlice(...toDisplayPoint(l, x2, y2), input.geom)[0]]).filter(([p, q]) => Math.abs(p - q) < 1e-6).map(([p]) => p);
  for (const t of l.xTicks.filter((t) => t.major)) expect(xs.some((x) => Math.abs(x - t.value) < 1e-6)).toBe(true);
});

it("a typed step far too fine draws no forest of lines or ticks", () => {
  const l = layoutFigure(inputOf({ grid: "lattice", gridEvery: 0.01 }, { steps: { x: 1e-4, y: 1e-4 } }));
  expect(l.grid).toEqual([]);
  expect(l.xTicks).toEqual([]);
});

it("without a lattice there is no lattice to draw", () => {
  expect(layoutFigure(inputOf({ grid: "lattice" }, { lattice: [null, null] })).grid).toEqual([]);
});

it("insidePanel follows the slanted edges", () => {
  const l = layoutFigure(inputOf({ frame: "cell" }));
  const [bl, br, tr, tl] = l.corners;
  const at = (f: number, g: number): [number, number] => [bl[0] + f * (br[0] - bl[0]) + g * (tl[0] - bl[0]), bl[1] + g * (tl[1] - bl[1])];
  expect(insidePanel(l, ...at(0.5, 0.5))).toBe(true);
  expect(insidePanel(l, ...at(0.02, 0.98))).toBe(true);
  expect(insidePanel(l, bl[0], tl[1])).toBe(false); // the bounding box's corner, outside the slanted edge
  expect(insidePanel(l, tr[0] + 5, tr[1])).toBe(false);
});
