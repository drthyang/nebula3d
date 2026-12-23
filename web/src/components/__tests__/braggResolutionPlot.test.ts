// The resolution plot's geometry: where a peak's |Q| and width fall on the
// canvas, which the drawing, the pointer and the marks over the canvas share.

import { describe, expect, it } from "vitest";

import type { BraggPeakWidth } from "../../api/types";
import { widthTrend } from "../braggPopulation";

import {
  isClipped,
  linTicks,
  LOG_DECADES,
  logTicks,
  nearestPoint,
  panelHeight,
  panelHistogram,
  PLOT,
  plotGeometry,
  rightMargin,
  tickText,
  widthDomain,
  xOf,
  yOf,
  floorDrawn,
  histogramDrawn,
  plotLegend,
  trendDrawn,
} from "../braggResolutionPlot";

describe("plotGeometry", () => {
  const g = plotGeometry(600, 10, [[0, 0.2], [0, 0.4], [0, 1]], false);

  it("stacks a panel per axis over the shared |Q| axis", () => {
    const ph = panelHeight(600);
    expect(g.panels.map((p) => p.y0)).toEqual([PLOT.top, PLOT.top + ph + PLOT.gap, PLOT.top + 2 * (ph + PLOT.gap)]);
    expect(g.h).toBe(PLOT.top + 3 * ph + 2 * PLOT.gap + PLOT.bottom);
    expect([g.left, g.right]).toEqual([PLOT.left, 600 - PLOT.right]);
  });

  it("makes a panel 0.4 of the plot's width, between 170 and 240 px, and the histogram narrow on a phone", () => {
    expect(panelHeight(300)).toBe(170);
    expect(panelHeight(500)).toBe(200);
    expect(panelHeight(2000)).toBe(240);
    // The plot's width on the demo at 1440 × 900 and at 1280 × 800.
    expect(panelHeight(517)).toBe(207);
    expect(panelHeight(447)).toBe(179);
    expect(rightMargin(300)).toBeLessThan(rightMargin(600));
  });

  it("maps |Q| linearly from 0 at the left edge", () => {
    expect(xOf(g, 0)).toBe(g.left);
    expect(xOf(g, 10)).toBe(g.right);
    expect(xOf(g, 5)).toBe((g.left + g.right) / 2);
  });

  it("maps a width to its panel, bottom to top", () => {
    const p = g.panels[1];
    expect(yOf(g, 1, 0)).toBe(p.y0 + p.h);
    expect(yOf(g, 1, 0.4)).toBe(p.y0);
    expect(yOf(g, 1, 0.1)).toBe(p.y0 + 0.75 * p.h);
  });

  it("holds a width above the panel at its top edge, and says so", () => {
    expect(yOf(g, 0, 0.9)).toBe(g.panels[0].y0);
    expect(isClipped(g, 0, 0.9)).toBe(true);
    expect(isClipped(g, 0, 0.2)).toBe(false);
  });

  it("maps a width by its logarithm on a log plot", () => {
    const lg = plotGeometry(600, 10, [[0.001, 1]], true);
    const p = lg.panels[0];
    expect(yOf(lg, 0, 0.001)).toBeCloseTo(p.y0 + p.h, 9);
    expect(yOf(lg, 0, 1)).toBeCloseTo(p.y0, 9);
    // 0.01 is a third of the way up three decades; a tenth of 0.001 sits on the bottom edge
    expect(yOf(lg, 0, 0.01)).toBeCloseTo(p.y0 + (2 / 3) * p.h, 9);
    expect(yOf(lg, 0, 0.0001)).toBe(p.y0 + p.h);
    expect(yOf(lg, 0, 0)).toBe(p.y0 + p.h);
  });
});

describe("widthDomain", () => {
  const values = Array.from({ length: 200 }, (_, i) => 0.05 + i * 0.0005); // 0.05 … 0.1495

  it("on a linear plot runs from 0 to a little above the bulk, leaving a rare wide peak out", () => {
    const [lo, hi] = widthDomain([...values, 5], 0, null, false);
    expect(lo).toBe(0);
    expect(hi).toBeGreaterThan(0.1495);
    expect(hi).toBeLessThan(0.25);
  });

  it("keeps a line that must stay in view, and three floors", () => {
    expect(widthDomain(values, 0.6, null, false)[1]).toBeCloseTo(0.69, 9);
    expect(widthDomain([0.001, 0.002], 0, 0.02, false)[1]).toBeCloseTo(0.06, 9);
  });

  it("on a log plot spans the widths and the floor", () => {
    const [lo, hi] = widthDomain(values, 0, 0.02, true);
    expect(lo).toBeCloseTo(0.014, 9);
    expect(hi).toBeCloseTo(0.1495 * 1.25, 9);
  });

  it("on a log plot shows no more than LOG_DECADES under its top", () => {
    const [lo, hi] = widthDomain([1e-9, ...values], 0, null, true);
    expect(hi / lo).toBeCloseTo(10 ** LOG_DECADES, 6);
  });

  it("has a range with no widths at all", () => {
    expect(widthDomain([], 0, null, false)).toEqual([0, 1]);
    expect(widthDomain([], 0, null, true)).toEqual([0.001, 1]);
  });
});

describe("ticks", () => {
  it("gives round linear ticks, at most the number asked", () => {
    expect(linTicks(0, 0.2)).toEqual([0, 0.05, 0.1, 0.15, 0.2]);
    expect(linTicks(0, 0.63)).toEqual([0, 0.2, 0.4, 0.6]);
    expect(linTicks(0, 11.4, 6)).toEqual([0, 2, 4, 6, 8, 10]);
    expect(linTicks(1, 1)).toEqual([]);
  });

  it("gives 1 and 3 times each power of ten on a log axis", () => {
    expect(logTicks(0.0007, 0.5)).toEqual([0.001, 0.003, 0.01, 0.03, 0.1, 0.3]);
    expect(logTicks(0, 1)).toEqual([]);
  });

  it("writes ticks with the decimals that tell them apart", () => {
    const lin = [0, 0.05, 0.1, 0.15];
    expect(lin.map((t) => tickText(t, lin))).toEqual(["0.00", "0.05", "0.10", "0.15"]);
    const log = [0.001, 0.003, 0.01, 0.03, 0.1];
    expect(log.map((t) => tickText(t, log))).toEqual(["0.001", "0.003", "0.010", "0.030", "0.100"]);
    expect(tickText(0.4, [0, 0.2, 0.4])).toBe("0.4");
  });
});

describe("panelHistogram", () => {
  const g = plotGeometry(600, 10, [[0, 1]], false);

  it("counts the widths in equal slices of the panel's height, bottom first", () => {
    expect(panelHistogram(g, 0, [0.05, 0.15, 0.16, 0.95, 1], 10)).toEqual([1, 2, 0, 0, 0, 0, 0, 0, 0, 2]);
  });

  it("leaves out a width outside the panel", () => {
    expect(panelHistogram(g, 0, [-0.1, 1.5, 0.5], 2)).toEqual([0, 1]);
  });
});

describe("nearestPoint", () => {
  const xs = [10, 20, 30], ys = [10, 10, 40];

  it("finds the point nearest the pointer within reach", () => {
    expect(nearestPoint(xs, ys, 21, 12, 9)).toBe(1);
    expect(nearestPoint(xs, ys, 29, 36, 9)).toBe(2);
  });

  it("finds none beyond reach", () => {
    expect(nearestPoint(xs, ys, 60, 60, 9)).toBe(-1);
    expect(nearestPoint([], [], 0, 0, 9)).toBe(-1);
  });
});

describe("the plot's legend", () => {
  it("lists what is drawn and nothing else", () => {
    expect(plotLegend({ trend: true, floor: true, rug: true, histogram: true })).toEqual(["trend", "over", "floor", "rug", "histogram"]);
    // no trend: neither it nor its multiple is drawn
    expect(plotLegend({ trend: false, floor: true, rug: false, histogram: true })).toEqual(["floor", "histogram"]);
    // every peak has a width on every axis: no ticks on the |Q| axis
    expect(plotLegend({ trend: true, floor: false, rug: false, histogram: true })).toEqual(["trend", "over", "histogram"]);
    expect(plotLegend({ trend: false, floor: false, rug: true, histogram: false })).toEqual(["rug"]);
  });

  it("counts the floor's line as drawn only inside the panel's range", () => {
    const lin = plotGeometry(600, 10, [[0, 0.3]], false);
    expect(floorDrawn(lin, 0, 0.037)).toBe(true);
    expect(floorDrawn(lin, 0, 0.5)).toBe(false); // above the panel
    expect(floorDrawn(lin, 0, null)).toBe(false);
    expect(floorDrawn(lin, 0, 0)).toBe(false);
    const log = plotGeometry(600, 10, [[0.05, 1]], true);
    expect(floorDrawn(log, 0, 0.037)).toBe(false); // under a log panel's foot
  });
});

describe("a trend's line", () => {
  // Review round 1: with one peak the canvas draws no line (it runs from the first |Q| to the last), so the legend lists none.
  it("is drawn only where the peaks span some |Q|", () => {
    const one = widthTrend([{ q_abs: 3, measured_width_q: [0.1, 0.1, 0.1], resolution_limited: [false, false, false] } as unknown as BraggPeakWidth], 0);
    expect(one).not.toBeNull(); // a trend exists
    expect(trendDrawn(one, [3, 3])).toBe(false); // and has no length
    expect(plotLegend({ trend: trendDrawn(one, [3, 3]), floor: false, rug: false, histogram: true })).toEqual(["histogram"]);
    expect(trendDrawn(one, [1, 3])).toBe(true);
    expect(trendDrawn(null, [1, 3])).toBe(false);
  });
});

describe("the histogram's legend entry", () => {
  // Review round 2: one peak, every width 1e-9 Å⁻¹ and flagged, floors 0.04, log scale: the widths
  // lie under the panel's foot, no bar is drawn, and the legend lists none.
  it("is listed only where a bar is drawn", () => {
    const values = [1e-9];
    const log = plotGeometry(600, 10, [widthDomain(values, 0, 0.04, true)], true);
    expect(values.length).toBeGreaterThan(0); // the old test of "drawn"
    expect(panelHistogram(log, 0, values, 24).every((n) => n === 0)).toBe(true);
    expect(histogramDrawn(log, 0, values, 24)).toBe(false);
    expect(plotLegend({ trend: false, floor: true, rug: false, histogram: histogramDrawn(log, 0, values, 24) })).toEqual(["floor"]);
    const lin = plotGeometry(600, 10, [widthDomain([0.1, 0.12], 0, 0.04, false)], false);
    expect(histogramDrawn(lin, 0, [0.1, 0.12], 24)).toBe(true);
  });
});
