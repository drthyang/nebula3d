import { describe, expect, it } from "vitest";

import type { Lattice } from "../../api/types";
import { latticeLabel } from "../oblique";
import { type PunchGeom, qEllipseForPlane } from "../punchGeometry";
import { metricFromUb, reciprocalMetric } from "../reciprocal";
import {
  axisCaption,
  axisName,
  axisNameWithUnit,
  axisUnit,
  cutText,
  drawnLattice,
  latticeMissing,
  NO_CELL_NOTICE,
  NO_CELL_RADIUS,
  NO_CELL_TIP,
  openingHalf,
  openingView,
  pdfHasNoCell,
  positionText,
  radiusBandText,
  radiusSpan,
  viewFrameAxes,
  viewKey,
  viewSizeText,
} from "../lengthUnit";

const NONE: Lattice = { a: null, b: null, c: null, alpha: null, beta: null, gamma: null };
const CELL: Lattice = { a: 4, b: 5, c: 6, alpha: 90, beta: 90, gamma: 120 };

describe("which files have no cell", () => {
  it("a ΔPDF says it by the unit of its axes", () => {
    expect(pdfHasNoCell({ length_unit: "a, b, c" })).toBe(true);
    expect(pdfHasNoCell({ length_unit: "Å" })).toBe(false);
    expect(pdfHasNoCell({})).toBe(false);
    expect(pdfHasNoCell(undefined)).toBe(false);
  });
  it("a volume says it by a cell without lengths; one not loaded yet says nothing", () => {
    expect(latticeMissing(NONE)).toBe(true);
    expect(latticeMissing(CELL)).toBe(false);
    expect(latticeMissing(undefined)).toBe(false);
  });
});

describe("units and names per axis", () => {
  it("without a cell each axis has its own unit", () => {
    expect((["x", "y", "z"] as const).map((a) => axisUnit(a, true))).toEqual(["a", "b", "c"]);
    expect((["x", "y", "z"] as const).map((a) => axisNameWithUnit(a, true))).toEqual(["x (a)", "y (b)", "z (c)"]);
  });
  it("with a cell the names and the unit are as they were", () => {
    expect((["x", "y", "z"] as const).map((a) => axisUnit(a, false))).toEqual(["Å", "Å", "Å"]);
    expect((["x", "y", "z"] as const).map((a) => axisName(a, false))).toEqual(["x_H", "y_K", "z_L"]);
  });
});

describe("positions and cuts", () => {
  const at = [["x", 2], ["y", 1], ["z", 0]] as [("x" | "y" | "z"), number][];
  it("each number has its own unit without a cell", () => {
    expect(positionText(at, true)).toBe("x = 2.00 a, y = 1.00 b, z = 0.00 c");
    expect(cutText("z", 2, true)).toBe("z = 2.00 c");
    expect(axisCaption("z", 2, true)).toBe("fixed z · 2.00 c");
  });
  it("in Å they read as before", () => {
    expect(positionText(at, false)).toBe("x_H 2.00 · y_K 1.00 · z_L 0.00 Å");
    expect(axisCaption("z", 2, false)).toBe("fixed z · 2.00 Å");
  });
});

describe("the view", () => {
  it("opens on the picture of ±40 Å with an axis of 2π per cell: ±6.4", () => {
    // 40 / 6.283185 = 6.366198, by hand
    expect(openingHalf(true)).toBeCloseTo(6.366198, 5);
    expect(openingHalf(false)).toBe(40);
    expect(openingView(true)).toEqual({ cx: 0, cy: 0, half: openingHalf(true) });
  });
  it("says its size per axis", () => {
    expect(viewSizeText(6.366, "a", "b")).toBe("±6.4 a, ±6.4 b");
    expect(viewSizeText(40, "Å", "Å")).toBe("±40.0 Å");
  });
  it("keeps a zoom in a, b, c apart from one in Å", () => {
    expect(viewKey("xy", false)).toBe("xy");
    expect(viewKey("xy", true)).not.toBe("xy");
    expect(viewKey("xy", true)).not.toBe(viewKey("xz", true));
  });
  it("labels both axes with their own unit", () => {
    expect(viewFrameAxes("x", "y", true)).toMatchObject({ xLabel: "x", unit: "a", yLabel: "y (b)", fovUnit: "a", fovUnitY: "b" });
    expect(viewFrameAxes("x", "z", false)).toEqual({ xLabel: "x_H", yLabel: "z_L", unit: "Å", fovUnit: "Å" });
  });
});

describe("the radius band", () => {
  it("covers the data in steps of 0.1 without a cell, 1 Å with one", () => {
    expect([radiusSpan(6.33, true), radiusSpan(6.33, false)]).toEqual([6.4, 7]);
    expect(radiusBandText({ min: 0, max: 6.4 }, true)).toBe("0.0 … 6.4 a");
    expect(radiusBandText({ min: 0, max: 40 }, false)).toBe("0 … 40 Å");
    expect(NO_CELL_RADIUS).toBe("Radius, taking a = b = c");
  });
});

describe("what is written", () => {
  it("the notice and its tooltip", () => {
    expect(NO_CELL_NOTICE).toBe("No unit cell in this file: distances are in units of a, b, c, not Å.");
    expect(NO_CELL_TIP).toBe(
      "NEBULA3D reads a UB matrix equal to the identity as no cell. A real cubic cell with a = 2π = 6.28319 Å and no rotation gives the same matrix: if that is yours, one unit is 6.28319 Å. The page draws a, b and c equally long.",
    );
  });
  it("the Lattice line", () => {
    expect(latticeLabel(NONE)).toBe("none in this file");
    expect(latticeLabel(CELL)).toBe("a=4.00  b=5.00  c=6.00 Å · α=90.00  β=90.00  γ=120.00°");
  });
});

describe("drawing reciprocal space without a cell", () => {
  it("keeps h, k, l as they are: scale 1, the metric of the identity UB", () => {
    const l = drawnLattice(NONE)!;
    expect([l.a, l.b, l.c].map((x) => (2 * Math.PI) / x!)).toEqual([1, 1, 1]);
    const fromUb = metricFromUb([[1, 0, 0], [0, 1, 0], [0, 0, 1]])!;
    const G = reciprocalMetric(l)!;
    for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) expect(G[i][j]).toBeCloseTo(fromUb[i][j], 12);
  });
  it("the punch keeps its picture: a sphere of 0.3 in |Q| is a circle of 0.3 on every plane", () => {
    const sphere = { r0: 0.3, r1: 0.3, r2: 0.3, margin: 0, directBeamRadiiQ: [0, 0, 0], directBeamMargin: 0, spherical: false } as unknown as PunchGeom;
    for (const plane of ["hk", "hl", "kl"] as const) {
      const e = qEllipseForPlane(plane, sphere, drawnLattice(NONE), [[1, 0, 0], [0, 1, 0], [0, 0, 1]])!;
      expect([e.rx, e.ry]).toEqual([expect.closeTo(0.3, 12), expect.closeTo(0.3, 12)]);
    }
  });
  it("leaves a cell alone, the very same object, and nothing as nothing", () => {
    expect(drawnLattice(CELL)).toBe(CELL);
    // one object for every render, so nothing drawn from it is worked out again
    expect(drawnLattice(NONE)).toBe(drawnLattice({ ...NONE }));
    expect(drawnLattice(undefined)).toBeUndefined();
  });
});
