// The geometry of a figure's section, against Cartesian vectors built apart
// from it: a* = 2π (b × c) / V, …, from the direct cell.

import { describe, expect, it } from "vitest";

import { displayToSlice, sliceToDisplay } from "../../components/viewport";
import {
  boxRegion, clampRegion, coveredRange, frameCorners, fullRegion, isOblique, panRegion, planeSpec, PLANES, realGeom,
  reciprocalGeom, swapGeom, swapSlice, withinHalf, xRangeOn, xTicksOn, yTicksOn, zoomFactor, zoomRegion, type FrameKind, type Region,
} from "../geometry";
import { axis, sliceOf } from "./fixtures";

type V3 = [number, number, number];
const cross = (p: V3, q: V3): V3 => [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]];
const dot = (p: V3, q: V3) => p[0] * q[0] + p[1] * q[1] + p[2] * q[2];
const rad = (d: number) => (d * Math.PI) / 180;

function reciprocal(a: number, b: number, c: number, al: number, be: number, ga: number): [V3, V3, V3] {
  const av: V3 = [a, 0, 0];
  const bv: V3 = [b * Math.cos(rad(ga)), b * Math.sin(rad(ga)), 0];
  const cx = c * Math.cos(rad(be));
  const cy = (c * (Math.cos(rad(al)) - Math.cos(rad(be)) * Math.cos(rad(ga)))) / Math.sin(rad(ga));
  const cv: V3 = [cx, cy, Math.sqrt(c * c - cx * cx - cy * cy)];
  const k = (2 * Math.PI) / dot(av, cross(bv, cv));
  const s = (v: V3): V3 => [v[0] * k, v[1] * k, v[2] * k];
  return [s(cross(bv, cv)), s(cross(cv, av)), s(cross(av, bv))];
}

const CELLS: [string, [number, number, number, number, number, number]][] = [
  ["cubic", [4.2, 4.2, 4.2, 90, 90, 90]],
  ["hexagonal", [6, 6, 9, 90, 90, 120]],
  ["monoclinic", [6, 7, 8, 90, 110, 90]],
  ["triclinic", [5.1, 6.3, 7.2, 82, 97, 109]],
];

describe("reciprocalGeom", () => {
  for (const [name, cell] of CELLS) {
    for (const plane of PLANES.hkl) {
      it(`${name}, ${plane.label}: distances on paper are distances in Q`, () => {
        const rv = reciprocal(...cell);
        const ub = [0, 1, 2].map((r) => [rv[0][r], rv[1][r], rv[2][r]]); // columns a*, b*, c*
        const [a, b, c, alpha, beta, gamma] = cell;
        for (const g of [reciprocalGeom(null, ub, plane, true), reciprocalGeom({ a, b, c, alpha, beta, gamma }, null, plane, true)]) {
          for (const [x, y] of [[1, 0], [0, 1], [2, 1], [-1, 3], [0.5, -2]]) {
            const q = [0, 1, 2].map((i) => x * rv[plane.h][i] + y * rv[plane.v][i]) as V3;
            const [X, Y] = sliceToDisplay(x, y, g);
            expect(Math.hypot(X, Y)).toBeCloseTo(Math.sqrt(dot(q, q)), 8);
          }
        }
      });
    }
  }

  it("a hexagonal H–K plane: 60° between the axes, |a*| = 4π / (√3 a)", () => {
    const g = reciprocalGeom({ a: 6, b: 6, c: 9, alpha: 90, beta: 90, gamma: 120 }, null, planeSpec("hkl", "hk0"), true);
    expect(g.angle).toBeCloseTo(60, 9);
    expect(g.sx).toBeCloseTo((4 * Math.PI) / (Math.sqrt(3) * 6), 9);
    expect(g.sy).toBeCloseTo(g.sx, 12);
  });

  it("right angles when asked, exactly 90° for a right-angled cell, and r.l.u. where no cell is known", () => {
    const hex = { a: 6, b: 6, c: 9, alpha: 90, beta: 90, gamma: 120 };
    expect(reciprocalGeom(hex, null, planeSpec("hkl", "hk0"), false).angle).toBe(90);
    expect(reciprocalGeom(hex, null, planeSpec("hkl", "h0l"), true).angle).toBe(90);
    expect(isOblique(reciprocalGeom({ a: 4, b: 5, c: 6 }, null, planeSpec("hkl", "0kl"), true))).toBe(false);
    expect(reciprocalGeom({}, undefined, planeSpec("hkl", "hk0"), true)).toEqual({ sx: 1, sy: 1, angle: 90 });
  });
});

it("realGeom takes the section's own angle", () => {
  const s = sliceOf(axis(-5, 5, 11), axis(-5, 5, 11));
  expect(realGeom(s, true).angle).toBe(90);
  const oblique = { ...s, header: { ...s.header, axes_angle: 120 } };
  expect(realGeom(oblique, true).angle).toBe(120);
  expect(realGeom(oblique, false).angle).toBe(90);
});

it("swapSlice exchanges the axes and keeps every value at its place", () => {
  const s = sliceOf(axis(-2, 2, 5), axis(-1, 1, 3), (x, y) => 100 * x + y);
  const t = swapSlice(s);
  expect([t.header.nx, t.header.ny, t.header.x_label]).toEqual([3, 5, "K (r.l.u.)"]);
  t.header.y_axis.forEach((x, iy) => t.header.x_axis.forEach((y, ix) => expect(t.data[iy * 3 + ix]).toBeCloseTo(100 * x + y, 4)));
  expect(swapSlice(t)).toEqual(s);
  expect(swapGeom({ sx: 1, sy: 2, angle: 60 })).toEqual({ sx: 2, sy: 1, angle: 60 });
});

const GEOMS = [{ sx: 1.2, sy: 1.5, angle: 90 }, { sx: 1.2, sy: 1.5, angle: 60 }, { sx: 1, sy: 1, angle: 120 }];
const FRAMES: FrameKind[] = ["cell", "rect"];
const R: Region = { x0: -3, x1: 4, y0: -2, y1: 1 };

describe.each(GEOMS)("a frame at $angle°", (g) => {
  it("cell: its corners are the region's own", () => {
    const want = [[-3, -2], [4, -2], [4, 1], [-3, 1]];
    frameCorners(R, g, "cell").forEach(([X, Y], i) => {
      const [x, y] = displayToSlice(X, Y, g);
      expect(x).toBeCloseTo(want[i][0], 9);
      expect(y).toBeCloseTo(want[i][1], 9);
    });
  });

  it("rect: upright, as high as y0–y1, as wide as x0–x1 along its middle", () => {
    const [bl, br, tr, tl] = frameCorners(R, g, "rect");
    expect(bl[0]).toBe(tl[0]);
    expect(br[1]).toBe(bl[1]);
    expect(displayToSlice(0, tr[1], g)[1]).toBeCloseTo(1, 9);
    const mid = (bl[1] + tl[1]) / 2;
    expect(displayToSlice(bl[0], mid, g)[0]).toBeCloseTo(-3, 9);
    expect(displayToSlice(br[0], mid, g)[0]).toBeCloseTo(4, 9);
  });

  it.each(FRAMES)("%s: a tick stands where its line of constant value meets the edge", (frame) => {
    const [bl, br, tr, tl] = frameCorners(R, g, frame);
    for (const [edge, p, q] of [["bottom", bl, br], ["top", tl, tr]] as const) {
      const [b0, b1] = xRangeOn(edge, R, g, frame);
      const all = Array.from({ length: 21 }, (_, i) => i - 10);
      const xs = xTicksOn(edge, all, R, g, frame);
      expect(xs.map((t) => t.value)).toEqual(all.filter((v) => v >= b0 - 1e-9 && v <= b1 + 1e-9));
      for (const t of xs) {
        expect(displayToSlice(...t.at, g)[0]).toBeCloseTo(t.value, 9);
        expect(t.at[1]).toBeCloseTo(p[1], 9);
        expect(t.at[0]).toBeGreaterThanOrEqual(p[0] - 1e-9);
        expect(t.at[0]).toBeLessThanOrEqual(q[0] + 1e-9);
      }
    }
    for (const [edge, p, q] of [["left", bl, tl], ["right", br, tr]] as const) {
      const ys = yTicksOn(edge, [-3, -2, -1, 0, 1, 2], R, g, frame);
      expect(ys.map((t) => t.value)).toEqual([-2, -1, 0, 1]);
      for (const t of ys) {
        expect(displayToSlice(...t.at, g)[1]).toBeCloseTo(t.value, 9);
        const f = (t.at[1] - p[1]) / (q[1] - p[1]);
        expect(t.at[0]).toBeCloseTo(p[0] + f * (q[0] - p[0]), 9); // on the edge
      }
    }
  });

  it.each(FRAMES)("%s: a box dragged over the whole frame shows what it showed", (frame) => {
    const c = frameCorners(R, g, frame);
    const back = boxRegion(c[0], c[2], g, frame);
    for (const k of ["x0", "x1", "y0", "y1"] as const) expect(back[k]).toBeCloseTo(R[k], 9);
  });

  it("panning moves the data with the pointer; zooming keeps the point under it", () => {
    const at: [number, number] = [0.7, -0.4];
    const from = sliceToDisplay(...at, g);
    const moved = panRegion(R, 0.5, -0.3, g);
    // the point at the pointer is still as far from the frame's corner as the pointer is
    const c0 = frameCorners(R, g, "cell")[0], c1 = frameCorners(moved, g, "cell")[0];
    expect(from[0] + 0.5 - c0[0]).toBeCloseTo(from[0] - c1[0], 9);
    expect(from[1] - 0.3 - c0[1]).toBeCloseTo(from[1] - c1[1], 9);
    const z = zoomRegion(R, ...at, 0.5);
    expect((at[0] - z.x0) / (z.x1 - z.x0)).toBeCloseTo((at[0] - R.x0) / (R.x1 - R.x0), 12);
    expect(zoomFactor(z, R)).toBeCloseTo(2, 12);
  });

  it.each(FRAMES)("%s: the covered range holds every corner", (frame) => {
    const cover = coveredRange(R, g, frame);
    for (const p of frameCorners(R, g, frame)) {
      const [x, y] = displayToSlice(...p, g);
      expect(x).toBeGreaterThanOrEqual(cover.x0 - 1e-9);
      expect(x).toBeLessThanOrEqual(cover.x1 + 1e-9);
      expect(y).toBeGreaterThanOrEqual(cover.y0 - 1e-9);
      expect(y).toBeLessThanOrEqual(cover.y1 + 1e-9);
    }
  });
});

describe("regions", () => {
  const h = { x_axis: axis(-4, 4, 81), y_axis: axis(0, 6, 61) };
  it("the whole slice, and a ΔPDF's ± window inside it", () => {
    expect(fullRegion(h)).toEqual({ x0: -4, x1: 4, y0: 0, y1: 6 });
    expect(withinHalf(fullRegion(h), 2)).toEqual({ x0: -2, x1: 2, y0: 0, y1: 2 });
    expect(withinHalf(fullRegion(h), 40)).toEqual(fullRegion(h));
    expect(withinHalf({ x0: 50, x1: 60, y0: 0, y1: 1 }, 40)).toEqual({ x0: 50, x1: 60, y0: 0, y1: 1 }); // none of it within
  });
  it("is kept on the slice, no smaller than a few samples and no larger than a little past it", () => {
    const far = clampRegion({ x0: 96, x1: 104, y0: 1, y1: 2 }, h);
    expect((far.x0 + far.x1) / 2).toBeCloseTo(4, 9);
    const tiny = clampRegion({ x0: 1, x1: 1.0001, y0: 1, y1: 1.0001 }, h);
    expect(tiny.x1 - tiny.x0).toBeCloseTo(0.4, 9);
    const huge = clampRegion({ x0: -100, x1: 100, y0: -100, y1: 100 }, h);
    expect(huge.x1 - huge.x0).toBeCloseTo(10, 9);
  });
});
