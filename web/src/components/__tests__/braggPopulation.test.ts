// The Bragg-profile page's population of peaks: the trend of the widths with
// |Q| against constructed peaks whose widths are known (a level population, a
// known slope, a second broad population), the class a peak gets against that
// trend, and the peak table's order and find box.

import { describe, expect, it } from "vitest";

import type { BraggPeakWidth } from "../../api/types";
import {
  BROAD_FACTOR,
  BROAD_FACTORS,
  defaultPeak,
  firstDir,
  hklStr,
  matchesHkl,
  measuredQ,
  median,
  orderPeaks,
  peakStanding,
  atNode,
  quantile,
  shownWorst,
  threeRealWidths,
  wholeInside,
  trendAt,
  TREND_BINS,
  TREND_MIN_PER_BIN,
  TREND_QUANTILE,
  widthTrend,
  type PeakStanding,
} from "../braggPopulation";

type W3 = [number, number, number];

function peak(over: Partial<BraggPeakWidth> & { q_abs: number }): BraggPeakWidth {
  return {
    index: 0,
    source_node_hkl: null,
    center_hkl: [1, 0, 0],
    intensity: 100,
    local_background: 5,
    significance: 10,
    width_hkl: [0.05, 0.05, 0.05],
    width_q: [0.1, 0.1, 0.1],
    measured_width_hkl: [0.04, 0.04, 0.04],
    measured_width_q: [0.08, 0.08, 0.08],
    resolution_limited: [false, false, false],
    principal_directions_hkl: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
    fit_kind: "profile",
    ...over,
  };
}

/** n peaks evenly over |Q| 1–10 whose width on every axis is w(q). */
function line(n: number, w: (q: number) => number): BraggPeakWidth[] {
  return Array.from({ length: n }, (_, i) => {
    const q = 1 + (9 * i) / (n - 1);
    return peak({ index: i, q_abs: q, measured_width_q: [w(q), w(q), w(q)] });
  });
}

describe("quantile and median", () => {
  it("interpolates between samples", () => {
    expect(quantile([1, 2, 3, 4], 0.5)).toBe(2.5);
    expect(quantile([1, 2, 3, 4, 5], 0.5)).toBe(3);
    expect(quantile([10, 20], 0.25)).toBe(12.5);
    expect(quantile([], 0.5)).toBeNaN();
  });
  it("takes the median of the finite values only", () => {
    expect(median([3, null, 1, NaN, 2, undefined])).toBe(2);
    expect(median([null, NaN])).toBeNull();
  });
});

describe("measuredQ", () => {
  it("is the measured width, null where the peak was not measured", () => {
    expect(measuredQ(peak({ q_abs: 1, measured_width_q: [0.01, 0.02, 0.03] }), 1)).toBe(0.02);
    expect(measuredQ(peak({ q_abs: 1, measured_width_q: null }), 1)).toBeNull();
  });
  it("falls back to the punch radius in a record with no measured widths", () => {
    expect(measuredQ(peak({ q_abs: 1, measured_width_q: undefined, width_q: [0.1, 0.2, 0.3] }), 2)).toBe(0.3);
  });
});

describe("widthTrend", () => {
  // Every |Q| holds five peaks, their widths spread 0.8–1.2 × w(q): the lower
  // quartile of a bin of whole sets is the second of the five, 0.9 × w.
  const SPREAD = [0.8, 0.9, 1.0, 1.1, 1.2];
  const sets = (n: number, w: (q: number) => number, spread = SPREAD): BraggPeakWidth[] =>
    Array.from({ length: n }, (_, i) => {
      const q = 1 + (9 * i) / (n - 1);
      return spread.map((f) => peak({ q_abs: q, measured_width_q: [f * w(q), f * w(q), f * w(q)] }));
    }).flat();

  it("follows the lower quartile of a level population", () => {
    const trend = widthTrend(sets(240, () => 0.1), 0)!;
    expect(trend.bins).toHaveLength(TREND_BINS);
    for (const b of trend.bins) expect(b.w).toBeCloseTo(0.09, 12);
    expect(trend.b).toBeCloseTo(0, 12);
    expect(trend.a).toBeCloseTo(0.09, 12);
    expect(trendAt(trend, 5)).toBeCloseTo(0.09, 12);
    expect(TREND_QUANTILE).toBe(0.25);
  });

  it("recovers the slope of a width that grows with |Q|", () => {
    // w = 0.05 + 0.01·|Q| with no spread: each bin's quartile sits on the line
    // a quarter of the bin's |Q| span below its median |Q|, the same in every
    // bin, so the slope is exact and the line under the truth by 0.01 × that.
    const w = (q: number) => 0.05 + 0.01 * q;
    const trend = widthTrend(sets(600, w, [1]), 0)!;
    expect(trend.b).toBeCloseTo(0.01, 6);
    const under = 0.01 * (9 / TREND_BINS / 4);
    for (const q of [2, 4.37, 5.5, 9]) expect(trendAt(trend, q)).toBeCloseTo(w(q) - under, 4);
  });

  it("stays on the narrow population where a broad one shares every bin", () => {
    // 60 % at 0.1, 40 % at 0.4 at every |Q|: the median of a bin is 0.1 here,
    // but at 50 % it would fall between; the lower quartile does not move
    const two = Array.from({ length: 300 }, (_, i) => {
      const q = 1 + (9 * i) / 299;
      return [0.1, 0.1, 0.1, 0.4, 0.4].map((v) => peak({ q_abs: q, measured_width_q: [v, v, v] }));
    }).flat();
    const trend = widthTrend(two, 0)!;
    expect(trend.a).toBeCloseTo(0.1, 12);
    expect(trend.b).toBeCloseTo(0, 12);
    const half = Array.from({ length: 300 }, (_, i) => {
      const q = 1 + (9 * i) / 299;
      return [0.1, 0.1, 0.4, 0.4].map((v) => peak({ q_abs: q, measured_width_q: [v, v, v] }));
    }).flat();
    expect(trendAt(widthTrend(half, 0), 5)).toBeCloseTo(0.1, 12);
  });

  it("is not moved by a few bins that hold only broad peaks", () => {
    // 600 peaks evenly over |Q| 1–10 make twelve bins of 0.75; |Q| 2.5–4 (the
    // third and fourth) holds 0.4 alone, the rest 0.1
    const peaks = line(600, (q) => (q >= 2.5 && q < 4 ? 0.4 : 0.1));
    const trend = widthTrend(peaks, 0)!;
    expect(trend.bins.filter((b) => b.w > 0.3)).toHaveLength(2);
    expect(trend.b).toBeCloseTo(0, 12);
    expect(trend.a).toBeCloseTo(0.1, 12);
    expect(trendAt(trend, 3.2)).toBeCloseTo(0.1, 12);
  });

  it("is level beyond its first and last bins", () => {
    const trend = widthTrend(line(600, (q) => 0.05 + 0.01 * q), 0)!;
    expect(trendAt(trend, 0)).toBeCloseTo(trend.a + trend.b * trend.qLo, 12);
    expect(trendAt(trend, 99)).toBeCloseTo(trend.a + trend.b * trend.qHi, 12);
    expect(trendAt(trend, 99)).toBeGreaterThan(trendAt(trend, 0)!);
  });

  it("uses one bin per TREND_MIN_PER_BIN peaks, and one bin under that", () => {
    expect(widthTrend(line(5 * TREND_MIN_PER_BIN, () => 0.1), 0)!.bins).toHaveLength(5);
    const few = widthTrend(line(7, () => 0.1), 0)!;
    expect(few.bins).toHaveLength(1);
    expect(few.bins[0].n).toBe(7);
    expect(few.b).toBe(0);
    expect(trendAt(few, 3)).toBeCloseTo(0.1, 12);
  });

  it("leaves out unmeasured peaks and widths at the floor", () => {
    const peaks = line(200, () => 0.1);
    // a floor-limited width and an unmeasured peak in every fourth place
    const mixed = peaks.flatMap((p, i) =>
      i % 4 === 0
        ? [p, peak({ q_abs: p.q_abs, measured_width_q: [0.001, 0.1, 0.1], resolution_limited: [true, false, false] }), peak({ q_abs: p.q_abs, measured_width_q: null, resolution_limited: null })]
        : [p],
    );
    const trend = widthTrend(mixed, 0)!;
    expect(trend.bins.reduce((n, b) => n + b.n, 0)).toBe(200);
    for (const b of trend.bins) expect(b.w).toBeCloseTo(0.1, 12);
  });

  it("falls back to the bins' middle width where its line would reach zero", () => {
    // two bins, 0.02 at |Q| 1 and 0.5 at |Q| 9: the line is positive between
    // them, so it is used; a trend made to cross zero gives the middle width
    const steep = { a: -1, b: 0.1, qLo: 1, qHi: 9, bins: [{ q: 1, w: 0.02, n: 20 }, { q: 9, w: 0.5, n: 20 }] };
    expect(trendAt(steep, 1)).toBeCloseTo(0.26, 12);
    expect(trendAt(steep, 9)).toBeCloseTo(0.26, 12);
  });

  it("is null with no widths, and trendAt is then null", () => {
    const trend = widthTrend([peak({ q_abs: 1, measured_width_q: null })], 0);
    expect(trend).toBeNull();
    expect(trendAt(trend, 1)).toBeNull();
  });
});

describe("peakStanding", () => {
  const trends = [0, 1, 2].map((a) => widthTrend(line(200, () => 0.1), a));

  it("is clean inside the factor × the trend on every axis", () => {
    const s = peakStanding(peak({ q_abs: 5, measured_width_q: [0.1, 0.12, 0.1 * BROAD_FACTOR - 1e-6] }), trends);
    expect(s.cls).toBe("clean");
    expect(s.trend).toEqual([0.1, 0.1, 0.1]);
    expect(s.ratio[1]).toBeCloseTo(1.2, 9);
    expect(s.worstAxis).toBe(2);
  });

  it("is broad when one measured width passes the factor × the trend", () => {
    const s = peakStanding(peak({ q_abs: 5, measured_width_q: [0.1, 0.1 * BROAD_FACTOR + 1e-6, 0.1] }), trends);
    expect(s.cls).toBe("broad");
    expect(s.broad).toEqual([false, true, false]);
    expect(s.worst).toBeCloseTo(BROAD_FACTOR, 4);
    expect(s.worstAxis).toBe(1);
  });

  it("takes the factor it is given", () => {
    const p = peak({ q_abs: 5, measured_width_q: [0.1, 0.25, 0.1] });
    expect(BROAD_FACTORS).toContain(BROAD_FACTOR);
    expect(peakStanding(p, trends, 2).cls).toBe("broad");
    expect(peakStanding(p, trends, 3).cls).toBe("clean");
  });

  it("is resolution-limited with a width at the floor and none broad", () => {
    const s = peakStanding(peak({ q_abs: 5, measured_width_q: [0.1, 0.004, 0.1], resolution_limited: [false, true, false] }), trends);
    expect(s.cls).toBe("res");
  });

  it("is broad, not resolution-limited, when one axis is at the floor and another broad", () => {
    const s = peakStanding(peak({ q_abs: 5, measured_width_q: [0.3, 0.004, 0.1], resolution_limited: [false, true, false] }), trends);
    expect(s.cls).toBe("broad");
    expect(s.broad).toEqual([true, false, false]);
  });

  it("is not measured with no measured width", () => {
    const s = peakStanding(peak({ q_abs: 5, measured_width_q: null, resolution_limited: null }), trends);
    expect(s.cls).toBe("none");
    expect(s.ratio).toEqual([null, null, null]);
    expect(s.worst).toBeNull();
    expect(s.worstAxis).toBe(-1);
  });

  it("has no ratio, and so is never broad, where there is no trend", () => {
    const s = peakStanding(peak({ q_abs: 5, measured_width_q: [9, 9, 9] }), [null, null, null]);
    expect(s.cls).toBe("clean");
    expect(s.ratio).toEqual([null, null, null]);
  });
});

describe("the peak table", () => {
  const w = (a: number, b: number, c: number): W3 => [a, b, c];
  const peaks = [
    peak({ index: 0, q_abs: 3, center_hkl: [2, 0, 1], intensity: 50, significance: 7, measured_width_q: w(0.1, 0.3, 0.1) }),
    peak({ index: 1, q_abs: 1, center_hkl: [-1, 6, 4], intensity: 900, significance: 80, measured_width_q: w(0.2, 0.1, 0.1) }),
    peak({ index: 2, q_abs: 2, center_hkl: [2, 0, -3], intensity: null, significance: null, measured_width_q: null, resolution_limited: null }),
    peak({ index: 3, q_abs: 4, center_hkl: [1.33, 0, 0], intensity: 10, significance: 3, measured_width_q: w(0.05, 0.1, 0.1), found_by: "search" }),
  ];
  const trends = [0, 1, 2].map((a) => widthTrend(line(200, () => 0.1), a));
  const standings: PeakStanding[] = peaks.map((p) => peakStanding(p, trends));
  const all = [0, 1, 2, 3];

  it("writes hkl with integers bare and fractions to two decimals", () => {
    expect(hklStr([2, 0, -3])).toBe("2 0 -3");
    expect(hklStr([1.33, 0.004, -0.5])).toBe("1.33 0 -0.50");
  });

  it("orders by |Q| ascending", () => {
    expect(orderPeaks(peaks, standings, all, { key: "q", dir: 1 })).toEqual([1, 2, 0, 3]);
  });

  it("orders by a width or the ratio, the peaks without one last in both directions", () => {
    expect(orderPeaks(peaks, standings, all, { key: "w0", dir: -1 })).toEqual([1, 0, 3, 2]);
    expect(orderPeaks(peaks, standings, all, { key: "w0", dir: 1 })).toEqual([3, 0, 1, 2]);
    expect(orderPeaks(peaks, standings, all, { key: "ratio", dir: -1 })).toEqual([0, 1, 3, 2]);
    expect(orderPeaks(peaks, standings, all, { key: "significance", dir: -1 })).toEqual([1, 0, 3, 2]);
  });

  it("orders by h, then k, then l", () => {
    expect(orderPeaks(peaks, standings, all, { key: "hkl", dir: 1 })).toEqual([1, 3, 2, 0]);
  });

  it("orders only the peaks listed", () => {
    expect(orderPeaks(peaks, standings, [3, 0], { key: "q", dir: 1 })).toEqual([0, 3]);
  });

  it("puts the peaks with a recorded pass first when ordered by it", () => {
    expect(orderPeaks(peaks, standings, all, { key: "found", dir: 1 })[0]).toBe(3);
  });

  it("sorts positions ascending first and sizes largest first", () => {
    expect(firstDir("q")).toBe(1);
    expect(firstDir("hkl")).toBe(1);
    expect(firstDir("ratio")).toBe(-1);
    expect(firstDir("intensity")).toBe(-1);
  });

  it("finds peaks by the start of their hkl", () => {
    const found = (q: string) => all.filter((i) => matchesHkl(peaks[i], q));
    expect(found("")).toEqual(all);
    expect(found("2")).toEqual([0, 2]);
    expect(found("2 0")).toEqual([0, 2]);
    expect(found("2 0 -")).toEqual([2]);
    expect(found("2, 0, 1")).toEqual([0]);
    expect(found("−1 6 4")).toEqual([1]); // a typographic minus
    expect(found("1")).toEqual([3]); // 1.33 begins with 1; −1 does not
    expect(found("1 ")).toEqual([]); // a whole 1: no peak has h = 1
    expect(found("1.3")).toEqual([3]);
    expect(found("2 0 1 5")).toEqual([]);
  });

  it("opens on the most significant peak", () => {
    expect(defaultPeak(peaks)).toBe(1);
    expect(defaultPeak([])).toBe(-1);
  });

  it("opens on a peak whose width was measured, though another is more significant", () => {
    const top = peak({ index: 9, q_abs: 1, significance: 999, measured_width_q: null, resolution_limited: null });
    expect(defaultPeak([top, ...peaks])).toBe(2); // peaks[1], one place on
    expect(defaultPeak([top])).toBe(0); // none measured: the most significant of all
  });

  // The page's rule for the peak it opens on (braggPopulation.defaultPeak).
  describe("the peak the page opens on", () => {
    const RANGES = [[-4, 4], [-4, 4], [-4, 4]] as const;
    const real: W3 = [0.09, 0.12, 0.17];
    // the most significant: two widths at the half-voxel floor, on the volume's face (the demo's −4 0 −4)
    const sharpOnFace = peak({ index: 0, q_abs: 8.46, center_hkl: [-4, 0, -4], significance: 140, width_hkl: [0.3, 0.35, 0.3], measured_width_q: [0, 0, 0.21], resolution_limited: [true, true, false] });
    // three real widths, but cut by the volume's face
    const realOnFace = peak({ index: 1, q_abs: 8.45, center_hkl: [0, 3.99, 4], significance: 139, width_hkl: [0.35, 0.3, 0.3], measured_width_q: real });
    // inside, one width at the floor
    const floorInside = peak({ index: 2, q_abs: 7.77, center_hkl: [-3, 3, -3], significance: 95, width_hkl: [0.14, 0.14, 0.14], measured_width_q: [0.11, 0.16, 0], resolution_limited: [false, false, true] });
    // inside, three real widths, less significant than all of the above
    const clean = peak({ index: 3, q_abs: 5.2, center_hkl: [2, 2, -2], significance: 60, width_hkl: [0.2, 0.2, 0.2], measured_width_q: real });
    // inside and the most significant of all, with no width
    const none = peak({ index: 4, q_abs: 2.99, center_hkl: [2, 0, 0], significance: 262, measured_width_q: null, measured_width_hkl: null, resolution_limited: null });

    it("is the most significant with three real widths, whole inside the volume", () => {
      expect(defaultPeak([none, sharpOnFace, realOnFace, floorInside, clean], RANGES)).toBe(4);
    });

    it("else the most significant with some width, whole inside the volume", () => {
      expect(defaultPeak([none, sharpOnFace, realOnFace, floorInside], RANGES)).toBe(3);
    });

    it("else the most significant with three real widths, though a face cuts it", () => {
      expect(defaultPeak([none, sharpOnFace, realOnFace], RANGES)).toBe(2);
    });

    it("else the most significant with some width, then the most significant of all", () => {
      expect(defaultPeak([none, sharpOnFace], RANGES)).toBe(1);
      expect(defaultPeak([none], RANGES)).toBe(0);
    });

    it("counts a peak as inside when its punch ellipsoid clears both faces on H, K and L", () => {
      expect(wholeInside(clean, RANGES)).toBe(true);
      expect(wholeInside(peak({ q_abs: 1, center_hkl: [3.7, 0, 0], width_hkl: [0.3, 0.3, 0.3] }), RANGES)).toBe(true);
      expect(wholeInside(peak({ q_abs: 1, center_hkl: [3.71, 0, 0], width_hkl: [0.3, 0.3, 0.3] }), RANGES)).toBe(false);
      expect(wholeInside(peak({ q_abs: 1, center_hkl: [0, 0, -3.9], width_hkl: [0.3, 0.3, 0.3] }), RANGES)).toBe(false);
      expect(wholeInside(peak({ q_abs: 1, center_hkl: [0, 0, 3.9], width_hkl: [0.3, 0.3, 0.3] }), [[-4, 4], [-4, 4], [4, -4]])).toBe(false); // a range given high to low
    });

    it("treats no peak as cut by a face while the volume's ranges are not known", () => {
      expect(wholeInside(realOnFace, null)).toBe(true);
      expect(defaultPeak([none, sharpOnFace, realOnFace, floorInside])).toBe(2);
    });

    it("ranks peak by peak: one with no significance is still eligible, by its intensity", () => {
      // the face peak has a significance; the inside peak only an intensity
      const face = peak({ index: 0, q_abs: 6, center_hkl: [4, 0, 0], significance: 10, width_hkl: [0.3, 0.3, 0.3], measured_width_q: real });
      const inside = peak({ index: 1, q_abs: 1.5, center_hkl: [1, 0, 0], significance: null, intensity: 100, width_hkl: [0.3, 0.3, 0.3], measured_width_q: real });
      expect(defaultPeak([face, inside], RANGES)).toBe(1);
      // among peaks of one group: a significance first, then the most intense of those without
      const a = peak({ index: 2, q_abs: 1, center_hkl: [1, 1, 0], significance: null, intensity: 500, measured_width_q: real });
      const b = peak({ index: 3, q_abs: 1, center_hkl: [1, 1, 1], significance: 3, intensity: 1, measured_width_q: real });
      const c = peak({ index: 4, q_abs: 1, center_hkl: [0, 1, 1], significance: null, intensity: 900, measured_width_q: real });
      expect(defaultPeak([a, b, c], RANGES)).toBe(1);
      expect(defaultPeak([a, c], RANGES)).toBe(1);
    });

    it("keeps the inside-first rule when no peak has a significance or an intensity", () => {
      const bare = (over: Partial<BraggPeakWidth>) => peak({ q_abs: 1, significance: null, intensity: null, width_hkl: [0.3, 0.3, 0.3], measured_width_q: real, ...over });
      // the first peak is on the face: it is not the opening peak though it is first
      expect(defaultPeak([bare({ center_hkl: [4, 0, 0] }), bare({ center_hkl: [1, 0, 0] }), bare({ center_hkl: [2, 0, 0] })], RANGES)).toBe(1);
      expect(defaultPeak([bare({ center_hkl: [4, 0, 0] })], RANGES)).toBe(0);
    });

    it("takes a peak at a lattice node before any search entry elsewhere, whatever their widths", () => {
      // Review round 2: two node peaks, each with one width under the floor, and a weak off-lattice
      // search entry with three real widths, all inside the volume.  The page opens on a Bragg peak.
      const n260 = peak({ index: 0, q_abs: 3, center_hkl: [2, 0, 0], significance: 260, found_by: "integer", source_node_hkl: [2, 0, 0], width_hkl: [0.2, 0.2, 0.2], measured_width_q: [0.02, 0.12, 0.17], resolution_limited: [true, false, false] });
      const n180 = peak({ index: 1, q_abs: 4, center_hkl: [2, 2, 0], significance: 180, found_by: "integer", source_node_hkl: [2, 2, 0], width_hkl: [0.2, 0.2, 0.2], measured_width_q: [0.02, 0.12, 0.17], resolution_limited: [true, false, false] });
      const entry = peak({ index: 2, q_abs: 3.1, center_hkl: [1.9, 0.1, -0.85], significance: 6, found_by: "search", source_node_hkl: null, width_hkl: [0.2, 0.2, 0.2], measured_width_q: real });
      expect(defaultPeak([entry, n180, n260], RANGES)).toBe(2);
      // among the node peaks the groups hold: three real widths inside before the more significant one at the floor
      const nClean = peak({ index: 3, q_abs: 5, center_hkl: [2, 2, 2], significance: 40, found_by: "integer", source_node_hkl: [2, 2, 2], width_hkl: [0.2, 0.2, 0.2], measured_width_q: real });
      expect(defaultPeak([entry, n180, n260, nClean], RANGES)).toBe(3);
      // a node peak with no width still comes before the search entry
      const nNone = peak({ index: 4, q_abs: 3, center_hkl: [0, 2, 0], significance: 50, found_by: "integer", source_node_hkl: [0, 2, 0], measured_width_q: null, measured_width_hkl: null, resolution_limited: null });
      expect(defaultPeak([entry, nNone], RANGES)).toBe(1);
      // no peak at a node: the search entries, by the groups
      expect(defaultPeak([entry], RANGES)).toBe(0);
    });

    it("tells a node peak from a search entry by the record's own fields", () => {
      // a record without ring removal: a 14 σ search entry with three widths, inside, and 140 σ Bragg peaks
      const search = peak({ index: 0, q_abs: 3, center_hkl: [1.9, 0.1, -0.85], significance: 14, found_by: "search", source_node_hkl: null, width_hkl: [0.2, 0.2, 0.2], measured_width_q: real });
      const node = peak({ index: 1, q_abs: 5, center_hkl: [2, 2, -2], significance: 9, found_by: "integer", source_node_hkl: [2, 2, -2], width_hkl: [0.2, 0.2, 0.2], measured_width_q: real });
      const claimed = peak({ index: 2, q_abs: 5, center_hkl: [2, -2, 2], significance: 12, found_by: "search", source_node_hkl: [2, -2, 2], width_hkl: [0.2, 0.2, 0.2], measured_width_q: real });
      expect(atNode(search)).toBe(false);
      expect(atNode(node)).toBe(true);
      expect(atNode(claimed)).toBe(true); // the Bragg peak of a node the search claimed
      expect(defaultPeak([search, node], RANGES)).toBe(1);
      expect(defaultPeak([search, node, claimed], RANGES)).toBe(2);
      // a record that names no node (an older one): by significance alone
      const old = (sig: number) => peak({ q_abs: 1, center_hkl: [1, 1, 1], significance: sig, found_by: undefined, source_node_hkl: null, measured_width_q: real });
      expect(defaultPeak([old(5), old(8)], RANGES)).toBe(1);
    });

    it("needs every width measured, above zero and off the floor to call them three real widths", () => {
      expect(threeRealWidths(clean)).toBe(true);
      expect(threeRealWidths(floorInside)).toBe(false);
      expect(threeRealWidths(none)).toBe(false);
      expect(threeRealWidths(peak({ q_abs: 1, measured_width_q: [0.1, 0, 0.1] }))).toBe(false);
    });
  });

  it("shows and sorts by the largest ratio among the widths that are measurements", () => {
    const p = peak({ q_abs: 1, measured_width_q: [0.001, 0.3, 0.1], resolution_limited: [true, false, false] });
    const s = { cls: "broad", trend: [0.1, 0.1, 0.1], ratio: [0.01, 3, 1], broad: [false, true, false], worst: 3, worstAxis: 1 } as PeakStanding;
    expect(shownWorst(p, s)).toBe(3);
    // every width at the floor: no ratio to show, and the row sorts last
    const floor = peak({ q_abs: 2, measured_width_q: [0, 0, 0], resolution_limited: [true, true, true] });
    const sFloor = { cls: "res", trend: [0.1, 0.1, 0.1], ratio: [0, 0, 0], broad: [false, false, false], worst: 0, worstAxis: 0 } as PeakStanding;
    expect(shownWorst(floor, sFloor)).toBeNull();
    expect(orderPeaks([floor, p], [sFloor, s], [0, 1], { key: "ratio", dir: 1 })).toEqual([1, 0]);
    expect(orderPeaks([floor, p], [sFloor, s], [0, 1], { key: "ratio", dir: -1 })).toEqual([1, 0]);
  });

  it("opens on the most intense where no significance is recorded, else the first", () => {
    const bare = peaks.map((p) => ({ ...p, significance: undefined }));
    expect(defaultPeak(bare)).toBe(1);
    expect(defaultPeak(bare.map((p) => ({ ...p, intensity: null })))).toBe(0);
  });
});
