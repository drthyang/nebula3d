// The half-voxel floor of the Bragg page's widths (components/braggFloor.ts)
// and how a width at it is written: "under <floor>", never a number, with no
// ratio to the trend; a peak with no width reads "no width recorded";
// "Measured" says what it is; the slices' legend lists what is drawn; a
// record on the reciprocal axes is shown as extents along h, k and l.

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { BraggPeakWidth } from "../../api/types";
import { braggWidths } from "../../pages/braggWidths";
import { floorNumber, floorVaries, gridOf, halfVoxelAlong, recordWidths, showsExtents, sphericalFrame, widthFloors, widthText, type Grid } from "../braggFloor";
import { PeakCardBody } from "../BraggPeakCard";
import { PeakMore, PeakWidths } from "../BraggPeakDetails";
import { EXTENT_NOTE, floorText, MEASURED_NOTE, MEASURED_TITLE, peakReading, sliceLegend, slicesDrawn, widthRows } from "../braggPeakFacts";
import { CLASS_LABEL, floorEstimate, MEASURED_N_SIGMA_DEFAULT, peakStanding, type Trend } from "../braggPopulation";
import { axisNote } from "../braggResolutionPlot";

const AXES = [
  { i: 0 as const, label: "ρ", color: "#f1a73a" },
  { i: 1 as const, label: "θ", color: "#74a8ff" },
  { i: 2 as const, label: "φ", color: "#34c98e" },
];

const peak = (over: Partial<BraggPeakWidth> = {}): BraggPeakWidth => ({
  index: 0,
  source_node_hkl: null,
  center_hkl: [-4, 0, -4],
  q_abs: 8.4626,
  intensity: 35.5,
  local_background: 0.3,
  significance: 140,
  width_hkl: [0.303, 0.348, 0.303],
  width_q: [0.372, 0.52, 0.52],
  measured_width_hkl: [0, 0.0975, 0],
  measured_width_q: [0.0000142, 0, 0.2063],
  resolution_limited: [true, true, false],
  principal_directions_hkl: [],
  fit_kind: "profile",
  found_by: "integer",
  ...over,
});

describe("the page's record-kind choices", () => {
  const grid: Grid = { ub: [[1, .5, 0], [0, Math.sqrt(3) / 2, 0], [0, 0, 1]], steps: [.1, .2, .3] };
  const p = peak({ center_hkl: [1, 0, 0], measured_width_hkl: [.07, .07, .06], measured_width_q: [.06, .06, .06], resolution_limited: [true, true, true] });
  const clean = peak({ index: 1, measured_width_hkl: [.2, .2, .2], measured_width_q: [.2, .2, .2], resolution_limited: [false, false, false] });
  const profile = { width_labels: ["a*", "b*", "c*"], width_q_kind: "extent" as const, peaks: [p] };
  const labels = (v: ReturnType<typeof braggWidths>) => v.axes.map((a) => a.label);
  const notes = (v: ReturnType<typeof braggWidths>) => v.axes.map((a) => axisNote(a.label, v.extents));

  it("keeps new recorded widths and labels with or without metadata", () => {
    for (const g of [grid, gridOf(undefined)]) {
      const v = braggWidths(profile, g, false);
      expect(v.peaks[0]).toBe(p);
      expect(labels(v)).toEqual(["a*", "b*", "c*"]);
      expect(v.extents).toBe("extent");
      expect(notes(v)).toEqual(["full extent along a*", "full extent along b*", "full extent along c*"]);
    }
  });

  it("uses projected Q floors for new records", () => {
    const v = braggWidths(profile, grid, false);
    expect(v.floors.exact).toBe(true);
    [Math.sqrt(.02) / 2, Math.sqrt(.0425) / 2, .15].forEach((f, a) => expect(v.floors.perPeak[0][a]).toBeCloseTo(f, 12));
  });

  it("draws no extent note over legacy Cartesian figures while metadata loads or lacks a grid", () => {
    const missingUb = { shape: [9, 9, 9], h_range: [-.4, .4], k_range: [-.8, .8], l_range: [-1.2, 1.2] };
    for (const kind of [undefined, null]) {
      for (const g of [gridOf(undefined), gridOf(missingUb)]) {
        const v = braggWidths({ ...profile, width_q_kind: kind }, g, false);
        expect(labels(v)).toEqual(["a*", "b*", "c*"]);
        expect(v.extents).toBe(false);
        expect(notes(v)).toEqual([undefined, undefined, undefined]);
        expect(v.peaks[0].measured_width_q).toEqual(p.measured_width_q);
      }
    }
  });

  it("keeps legacy grid figures, notes and slice estimates, and spherical notes", () => {
    const legacy = { ...profile, width_q_kind: undefined, peaks: [{ ...p, resolution_limited: [false, true, true] as [boolean, boolean, boolean] }] };
    const v = braggWidths(legacy, grid, false);
    expect(labels(v)).toEqual(["h", "k", "l"]);
    expect(notes(v)).toEqual(["extent along a*", "extent along b*", "extent along c*"]);
    expect(v.peaks[0].measured_width_q).toEqual(p.measured_width_hkl);
    expect(v.peaks[0].width_q).toEqual(p.width_hkl);
    expect(v.floors.exact).toBe(true);
    expect(v.floors.perPeak[0]).toEqual([.05, .1, .15]);
    expect(v.sliceFloor.hkl).toEqual([.05, .1, .15]);
    for (const g of [grid, null]) {
      const odd = braggWidths({ ...profile, width_q_kind: undefined, peaks: [p, clean] }, g, false);
      expect(odd.sliceFloor.hkl).toEqual([.135, .135, .13]);
      expect(odd.sliceFloor.label).toBe("half-voxel floor (estimate)");
      const spherical = braggWidths({ ...legacy, width_labels: ["ρ", "θ", "φ"] }, g, false);
      expect(labels(spherical)).toEqual(["ρ", "θ", "φ"]);
      expect(notes(spherical)).toEqual(["along Q", "across Q, toward c*", "across Q, around c*"]);
      expect(spherical.sliceFloor.hkl).toEqual([null, null, null]);
    }
  });

  it("draws half-step slice outlines for new records regardless of projected flags", () => {
    for (const flags of [[true, true, true], [false, false, false]] as [boolean, boolean, boolean][]) {
      const v = braggWidths({ ...profile, peaks: [{ ...p, resolution_limited: flags }] }, grid, false);
      expect(v.floors.exact).toBe(flags[0]);
      expect(v.sliceFloor.hkl).toEqual([.05, .1, .15]);
      expect(v.sliceFloor.label).toBe("half-voxel floor");
      expect(v.sliceFloor.title).toBe("Half a grid step along H, K and L, drawn as an ellipse about the peak. The resolution-limited flags use the projected Q extents, not this outline.");
      expect(sliceLegend(slicesDrawn([{ shown: true, measured: true, floor: v.sliceFloor.hkl.every((f) => f != null), q: false, swept: false }]))).toContain("floor");
    }
  });

  it("never estimates a new record's slice outline from projected flags without a grid", () => {
    const v = braggWidths({ ...profile, peaks: [p, clean] }, null, false);
    expect(floorEstimate([p, clean], 0, "hkl", false)).toBe(.135); // would draw a false outline
    expect(v.sliceFloor.hkl).toEqual([null, null, null]);
    expect(sliceLegend(slicesDrawn([{ shown: true, measured: true, floor: v.sliceFloor.hkl.every((f) => f != null), q: false, swept: false }]))).not.toContain("floor");
  });

  it("draws no slice outline for a spherical record whose flags agree with the grid", () => {
    const v = braggWidths({ width_labels: ["ρ", "θ", "φ"], peaks: [peak()] }, CUBIC, false);
    expect(v.floors.exact).toBe(true); // its floors are along ρ, θ, φ: they say nothing of H, K, L
    expect(v.sliceFloor.hkl).toEqual([null, null, null]);
  });

  it("estimates an older record's slice outline from the peaks kept by the integer filter", () => {
    const legacy = { ...profile, width_q_kind: undefined };
    const dropped = { ...clean, index: 2, center_hkl: [.3, 0, 0] as [number, number, number], measured_width_hkl: [.1, .1, .1] as [number, number, number] };
    const all = braggWidths({ ...legacy, peaks: [p, clean, dropped] }, null, false).sliceFloor.hkl;
    const kept = braggWidths({ ...legacy, peaks: [p, clean, dropped] }, null, true).sliceFloor.hkl;
    expect(kept).toEqual([.135, .135, .13]);
    expect(all).not.toEqual(kept);
  });

  it("computes floors from the peaks kept by the integer filter", () => {
    const fractional = { ...p, index: 1, center_hkl: [.3, 0, 0] as [number, number, number], resolution_limited: [false, false, false] as [boolean, boolean, boolean] };
    const all = { ...profile, peaks: [p, fractional] };
    const v = braggWidths(all, grid, true);
    expect(v.rawPeaks).toEqual(all.peaks);
    expect(v.peaks).toEqual([p]);
    expect(v.floors.exact).toBe(true);
    expect(braggWidths(all, grid, false).floors.exact).toBe(false);
  });
});

// A level trend at 0.129 Å⁻¹ on every axis.
const TREND: Trend = { a: 0.129, b: 0, qLo: 0, qHi: 20, bins: [{ q: 5, w: 0.129, n: 20 }] };
const standingOf = (p: BraggPeakWidth) => peakStanding(p, [TREND, TREND, TREND]);
const text = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");

// The demo's grid: a cubic cell of 4.2 Å (|a*| = 2π/4.2 = 1.49600 Å⁻¹), 161 points over −4…4 (0.05 r.l.u. a voxel).
const CUBIC: Grid = { ub: [[1.4959965017094252, 0, 0], [0, 1.4959965017094252, 0], [0, 0, 1.4959965017094252]], steps: [0.05, 0.05, 0.05] };
// A hexagonal cell (a = 4.5 Å, c = 6 Å; a* and b* at 60°) on a grid with a different step on each axis.
const HEX: Grid = { ub: [[1.6122661015415272, 0.8061330507707636, 0], [0, 1.3962634015954638, 0], [0, 0, 1.0471975511965976]], steps: [0.04, 0.05, 0.1] };

describe("the half-voxel floor from the volume's grid", () => {
  it("is ½ · step · |a*| in every direction on a cubic grid: 0.0374 Å⁻¹ on the demo", () => {
    // ½ × 0.05 r.l.u. × 1.49600 Å⁻¹ = 0.03740 Å⁻¹
    for (const hkl of [[-4, 0, -4], [1, 2, 3], [0, 0, 2]]) {
      for (const u of sphericalFrame(CUBIC.ub, hkl)!) expect(halfVoxelAlong(CUBIC, u)).toBeCloseTo(0.0374, 6);
    }
  });

  it("follows the punch's frame on an oblique, unequal grid (figures from nebula3d's own spherical_frame)", () => {
    // [ρ, θ, φ] floors computed in Python with nebula3d.analysis.footprint.spherical_frame and
    // ½·√(Σⱼ (û·vⱼ)²) as in nebula3d.pipeline.bragg_profile_from_records
    const known: [number[], number[]][] = [
      [[1, 0, 2], [0.047534, 0.043909, 0.034907]],
      [[-2, 1, 0.5], [0.029094, 0.05172, 0.043412]],
      [[0, 0, 3], [0.05236, 0.038025, 0.034907]], // on c*: φ̂ is built from a*
      [[1.5, -0.5, -1], [0.036432, 0.048996, 0.040963]],
    ];
    for (const [hkl, floors] of known) {
      const frame = sphericalFrame(HEX.ub, hkl)!;
      frame.forEach((u, a) => expect(halfVoxelAlong(HEX, u)).toBeCloseTo(floors[a], 6));
    }
    expect(sphericalFrame(HEX.ub, [0, 0, 0])).toBeNull();
  });

  it("reads the grid from a volume's meta, and has none without a UB", () => {
    const meta = { shape: [161, 161, 161], h_range: [-4, 4], k_range: [-4, 4], l_range: [4, -4], ub_matrix: CUBIC.ub as number[][] };
    expect(gridOf(meta)!.steps.map((s) => +s.toFixed(12))).toEqual([0.05, 0.05, 0.05]);
    expect(gridOf({ ...meta, ub_matrix: undefined })).toBeNull();
    expect(gridOf(undefined)).toBeNull();
  });

  it("is exact for a spherical record whose flags it agrees with, per peak", () => {
    const peaks = [peak(), peak({ index: 1, measured_width_q: [0.098, 0.115, 0.175], resolution_limited: [false, false, false] })];
    const f = widthFloors(peaks, true, CUBIC, undefined);
    expect(f.exact).toBe(true);
    expect(f.perPeak[0].map((v) => +v!.toFixed(4))).toEqual([0.0374, 0.0374, 0.0374]);
    expect(f.range.map((r) => r!.map((v) => +v.toFixed(4)))).toEqual([[0.0374, 0.0374], [0.0374, 0.0374], [0.0374, 0.0374]]);
  });

  it("falls back to the estimate when a flag disagrees with the grid, when there is no grid, and off the spherical frame", () => {
    // flagged at 0.05 Å⁻¹, over the grid's 0.0374: the record was not made on this grid
    const odd = [peak({ measured_width_q: [0.05, 0, 0.2063] }), peak({ index: 1, measured_width_q: [0.098, 0.115, 0.175], resolution_limited: [false, false, false] })];
    const f = widthFloors(odd, true, CUBIC, undefined);
    expect(f.exact).toBe(false);
    expect(f.range[0]![0]).toBeCloseTo((0.05 + 0.098) / 2, 9); // midway between the widest flagged and the narrowest not
    expect(f.perPeak[1].map((v, a) => v === (f.range[a]?.[0] ?? null))).toEqual([true, true, true]);
    expect(widthFloors([peak()], true, null, undefined).exact).toBe(false);
  });
});

describe("a width as the page prints it", () => {
  it("prints a measurement to three decimals", () => {
    expect(widthText(0.2063, false, 0.0374)).toBe("0.206");
    expect(widthText(null, false, 0.0374)).toBe("—");
  });

  it("never prints a width at the floor as a number: under the floor, rounded up", () => {
    expect(widthText(0, true, 0.0374)).toBe("under 0.038");
    expect(widthText(0.0000142, true, 0.0374)).toBe("under 0.038");
    expect(widthText(0.0373, true, 0.0374)).toBe("under 0.038"); // "under 0.037" would be false of it
    expect(widthText(0.01, true, 0.04)).toBe("under 0.040");
    expect(floorNumber(0.037)).toBe("0.037");
  });

  it("never prints a bound under the floor itself, nor 0.000", () => {
    // a width under a floor a hair over 0.037 is not under 0.037
    expect(0.03700000025 < 0.0370000005).toBe(true);
    expect(widthText(0.03700000025, true, 0.0370000005)).toBe("under 0.038");
    expect(floorNumber(0.0370000005)).toBe("0.038");
    expect(floorNumber(1e-10)).toBe("0.001");
    expect(widthText(0, true, 1e-10)).toBe("under 0.001");
    // every printed bound is at or above its floor, and within a thousandth of it
    for (const f of [1e-10, 0.0009, 0.001, 0.0010001, 0.0291, 0.037, 0.0374, 0.0399999, 0.04, 0.05, 0.1, 0.123456, 1.2345]) {
      expect(Number(floorNumber(f))).toBeGreaterThanOrEqual(f);
      expect(Number(floorNumber(f)) - f).toBeLessThan(0.001 + 1e-12);
    }
    for (const w of [0, 0.0000142, 0.0373]) expect(widthText(w, true, 0.0374)).not.toMatch(/^[\d.]+$/);
  });

  it("has a form as wide as a number for the peak table", () => {
    expect(widthText(0, true, 0.0374, true)).toBe("<0.038");
    expect(widthText(0.05, true, 0.04, true)).toBe("floor");
    expect(widthText(0.2063, false, 0.0374, true)).toBe("0.206");
  });

  it("says at the floor, with no figure, when the floor is not known or the width is not under it", () => {
    expect(widthText(0, true, null)).toBe("at the floor");
    expect(widthText(0.05, true, 0.04)).toBe("at the floor"); // an estimate the width is not under
  });
});

describe("the selected peak's widths", () => {
  const p = peak();
  const floors = [0.0374, 0.0374, 0.0374];
  const rows = widthRows(p, standingOf(p), AXES, floors).shown;

  it("reads under the floor on the axes at the floor, and the number on the other", () => {
    expect(rows[0].cells!.map((c) => c.text)).toEqual(["under 0.038", "under 0.038", "0.206"]);
    expect(rows[0].cells!.map((c) => c.tone)).toEqual(["res", "res", undefined]);
  });

  it("gives no ratio to the trend for a width at the floor", () => {
    // 0.2063 ÷ 0.129 = 1.60
    expect(rows[1].cells!.map((c) => c.text)).toEqual(["—", "—", "1.60×"]);
  });

  it("prints neither 0.000 nor 0.00× anywhere in the panel or the card", () => {
    const panel = text(renderToStaticMarkup(createElement(PeakWidths, { peak: p, standing: standingOf(p), axes: AXES, floors })));
    // (off K = 0, so the card's centre line holds no 0.000 of its own)
    const q = peak({ center_hkl: [-4, 0.25, -4] });
    const card = text(renderToStaticMarkup(createElement(PeakCardBody, { item: { at: 0, peak: q, standing: standingOf(q), floors }, axes: AXES, factor: 2 })));
    for (const t of [panel, card]) {
      expect(t).not.toMatch(/0\.000|0\.00×/);
      expect(t).toContain("under 0.038");
    }
  });

  it("still reads at the floor, not 0.000, with no floor to name", () => {
    const bare = widthRows(p, standingOf(p), AXES).shown;
    expect(bare[0].cells!.map((c) => c.text)).toEqual(["at the floor", "at the floor", "0.206"]);
    expect(bare[1].cells!.map((c) => c.text)).toEqual(["—", "—", "1.60×"]);
  });

  it("says in one sentence what the floor is, with its figure", () => {
    expect(peakReading(p, standingOf(p), AXES, 2, floors)).toBe("Under half a voxel (0.038 Å⁻¹) along ρ and θ: the grid sets those widths, not the peak.");
    expect(peakReading(p, standingOf(p), AXES, 2)).toBe("At the half-voxel floor along ρ and θ: the grid sets those widths, not the peak.");
    expect(peakReading(p, standingOf(p), AXES, 2, [0.0291, 0.0517, 0.0434])).toBe("Under half a voxel (0.030, 0.052 Å⁻¹) along ρ and θ: the grid sets those widths, not the peak.");
  });
});

describe("a peak with no width", () => {
  const p = peak({ measured_width_q: null, measured_width_hkl: null, resolution_limited: null });

  it("reads no width recorded, on the page only, and states no cause", () => {
    expect(CLASS_LABEL.none).toBe("no width recorded");
    expect(peakReading(p, standingOf(p), AXES, 2)).toBe("No width is recorded for this peak, so it has no place against the trend.");
    expect(widthRows(p, standingOf(p), AXES).shown.map((r) => r.missing)).toEqual(["no width recorded", "no width recorded"]);
  });
});

describe("what Measured is", () => {
  it("is labelled a half-width at 2.5 σ, as the punch's default: the record does not hold the run's multiple", () => {
    expect(MEASURED_N_SIGMA_DEFAULT).toBe(2.5); // PunchParams.integer_fit_radius_n_sigma
    expect(MEASURED_NOTE).toBe("half-width, 2.5 σ (default)");
    const row = widthRows(peak(), standingOf(peak()), AXES).shown[0];
    expect(row.key).toBe("Measured");
    expect(row.note).toBe("half-width, 2.5 σ (default)");
    expect(row.title).toBe(MEASURED_TITLE);
    expect(MEASURED_TITLE).toContain("a run can set another, and the record does not hold the run's own");
    // 2.5 σ ÷ (2·√(2 ln 2) σ) = 1.06
    expect(2.5 / (2 * Math.sqrt(2 * Math.log(2)))).toBeCloseTo(1.06, 2);
    expect(MEASURED_TITLE).toContain("1.06 × its FWHM");
  });
});

describe("the plot's panels", () => {
  it("tell θ from φ: toward c* and around c*", () => {
    expect(["ρ", "θ", "φ"].map((label) => axisNote(label, false))).toEqual(["along Q", "across Q, toward c*", "across Q, around c*"]);
    // φ̂ has no component along c*; θ̂ lies in the plane of Q and c*
    const [rho, theta, phi] = sphericalFrame(CUBIC.ub, [1, 2, 3])!;
    expect(phi[2]).toBeCloseTo(0, 12);
    const n = [rho[1] * 1 - rho[2] * 0, rho[2] * 0 - rho[0] * 1, 0]; // ρ̂ × ĉ*: the normal of that plane
    expect(theta[0] * n[0] + theta[1] * n[1] + theta[2] * n[2]).toBeCloseTo(0, 12);
    expect(Math.abs(theta[2])).toBeGreaterThan(0.1);
  });
});

describe("the slices' legend", () => {
  it("lists the punch ellipsoid and only what else is drawn", () => {
    expect(sliceLegend({ measured: false, floor: false, q: false, swept: false })).toEqual(["punch"]);
    expect(sliceLegend({ measured: true, floor: false, q: true, swept: false })).toEqual(["punch", "measured", "q"]);
    expect(sliceLegend({ measured: true, floor: true, q: true, swept: true })).toEqual(["punch", "measured", "floor", "q", "swept"]);
  });

  it("lists nothing while no slice is drawn: loading, or failed", () => {
    expect(sliceLegend(null)).toEqual([]);
  });
});

// ---------------------------------------------------------------------------
// Review round 1
// ---------------------------------------------------------------------------

describe("a record on the reciprocal axes (a*, b*, c*)", () => {
  // As the record gives it for the demo cut on the q frame: a peak with one zero r.l.u. width
  // loses its finite Å⁻¹ widths too (they read 0), so the page takes them from the r.l.u. widths.
  const lost = peak({ center_hkl: [2, 0, 0], measured_width_hkl: [0, 0.0975, 0.06], measured_width_q: [0, 0, 0], resolution_limited: [true, false, false] });
  const whole = peak({ index: 1, center_hkl: [2, 2, 0], measured_width_hkl: [0.07, 0.08, 0.11], measured_width_q: [0.1047, 0.1197, 0.1646], resolution_limited: [false, false, false] });

  it("has its Å⁻¹ widths from the r.l.u. widths × the axis's reciprocal length, not from the record's lost ones", () => {
    const [p, q] = recordWidths([lost, whole], false, CUBIC, undefined);
    // 0.0975 r.l.u. × 1.49600 Å⁻¹ = 0.14586; 0.06 × 1.49600 = 0.08976
    expect(p.measured_width_q!.map((v) => +v.toFixed(5))).toEqual([0, 0.14586, 0.08976]);
    expect(q.measured_width_q!.map((v) => +v.toFixed(4))).toEqual([0.1047, 0.1197, 0.1646]);
    // an oblique cell: along a* the length is |UB's first column|, 1.61227 Å⁻¹
    expect(recordWidths([whole], false, HEX, undefined)[0].measured_width_q![0]).toBeCloseTo(0.07 * 1.6122661015415272, 12);
    // a spherical record is taken as it is
    expect(recordWidths([lost], true, CUBIC, undefined)[0]).toBe(lost);
  });

  it("has the half-step floor from the grid: 0.0374 Å⁻¹ on the demo, 0.050 for steps of 0.1 on an identity UB", () => {
    const shown = recordWidths([lost, whole], false, CUBIC, undefined);
    const f = widthFloors(shown, false, CUBIC, undefined);
    expect(f.exact).toBe(true);
    expect(f.perPeak[0].map((v) => +v!.toFixed(4))).toEqual([0.0374, 0.0374, 0.0374]);
    const unit: Grid = { ub: [[1, 0, 0], [0, 1, 0], [0, 0, 1]], steps: [0.1, 0.1, 0.1] };
    const one = recordWidths([peak({ measured_width_hkl: [0, 0.2, 0.3], measured_width_q: [0, 0, 0], resolution_limited: [true, false, false] })], false, unit, undefined);
    const g = widthFloors(one, false, unit, undefined);
    expect(g.exact).toBe(true);
    expect(widthRows(one[0], standingOf(one[0]), AXES, g.perPeak[0]).shown[0].cells!.map((c) => c.text)).toEqual(["under 0.050", "0.200", "0.300"]);
  });

  it("never prints 0.000, as a width or as the floor, on the page's rows, its sentence or the run's floor line", () => {
    const shown = recordWidths([lost, whole], false, CUBIC, undefined);
    const f = widthFloors(shown, false, CUBIC, undefined);
    const rows = widthRows(shown[0], standingOf(shown[0]), AXES, f.perPeak[0]).shown;
    expect(rows[0].cells!.map((c) => c.text)).toEqual(["under 0.038", "0.146", "0.090"]);
    expect(peakReading(shown[0], standingOf(shown[0]), AXES, 2, f.perPeak[0], f.exact)).toBe("Under half a voxel (0.038 Å⁻¹) along ρ: the grid sets that width, not the peak.");
    expect(floorText(AXES, f.range)).toBe("ρ 0.038, θ 0.038, φ 0.038 Å⁻¹");
  });

  it("without the grid: no measured width is given as the floor, and a lost width is no figure", () => {
    const shown = recordWidths([lost, whole], false, null, undefined);
    // the record's 0 beside an r.l.u. width of 0.0975: lost, so "—"; the flagged 0 stays a width at the floor
    expect(shown[0].measured_width_q!.map((v) => (Number.isNaN(v) ? "lost" : v))).toEqual([0, "lost", "lost"]);
    const f = widthFloors(shown, false, null, undefined);
    expect(f.exact).toBe(false);
    const cells = widthRows(shown[0], standingOf(shown[0]), AXES, f.perPeak[0]).shown[0].cells!.map((c) => c.text);
    expect(cells[1]).toBe("—");
    expect(cells.join(" ")).not.toMatch(/0\.000/);
    // every peak flagged, none unflagged: no floor can be read off the flags, and the widest flagged width is not it
    const all = [peak({ measured_width_q: [0, 0, 0], resolution_limited: [true, true, true] })];
    expect(floorEstimate(all, 0, "q", true)).toBeNull();
    expect(floorText(AXES, widthFloors(all, true, null, undefined).range)).toBe("—");
    expect(peakReading(all[0], standingOf(all[0]), AXES, 2, widthFloors(all, true, null, undefined).perPeak[0], false)).toBe(
      "At the half-voxel floor along ρ, θ and φ: the grid sets those widths, not the peak.",
    );
  });
});

describe("the sentence and the row say the same of a width at the floor", () => {
  it("names no figure the width is not under, and calls an estimate an estimate", () => {
    // a spherical record with no UB in the meta: estimates of 0.079 (ρ) and 0.075 (φ); this peak's ρ width is 0.0922, flagged
    const p = peak({ center_hkl: [-2, -3, 2], measured_width_q: [0.0922, 0.2, 0.03], resolution_limited: [true, false, true] });
    const floors = [0.079, 0.06, 0.075];
    expect(widthRows(p, standingOf(p), AXES, floors).shown[0].cells!.map((c) => c.text)).toEqual(["at the floor", "0.200", "under 0.075"]);
    expect(peakReading(p, standingOf(p), AXES, 2, floors, false)).toBe("At the half-voxel floor along ρ and φ: the grid sets those widths, not the peak.");
    // every flagged width under its estimate: the figures, as estimates
    const q = peak({ measured_width_q: [0.05, 0.2, 0.03], resolution_limited: [true, false, true] });
    expect(peakReading(q, standingOf(q), AXES, 2, floors, false)).toBe("Under half a voxel (about 0.079, 0.075 Å⁻¹, an estimate) along ρ and φ: the grid sets those widths, not the peak.");
  });
});

describe("the floor on a grid whose voxels are not equally long", () => {
  // hexagonal, steps 0.1 / 0.075 / 0.08: each peak is flagged at 0.95 × its own floor along ρ
  const grid: Grid = { ub: HEX.ub, steps: [0.1, 0.075, 0.08] };
  const hkls = [[3, 0, 0], [0, 3, 0], [0, 0, 3], [1, 1, 0], [2, -1, 1], [-1, 2, 3], [1, 0, 2], [3, -3, 1]];
  const peaks = hkls.map((hkl, i) => {
    const own = sphericalFrame(grid.ub, hkl)!.map((u) => halfVoxelAlong(grid, u));
    return peak({ index: i, center_hkl: hkl as [number, number, number], measured_width_q: [0.95 * own[0], 2 * own[1], 2 * own[2]], resolution_limited: [true, false, false] });
  });
  const f = widthFloors(peaks, true, grid, undefined);

  it("is a range over the peaks, not one line: every flagged width is under the highest, and under its own", () => {
    expect(f.exact).toBe(true);
    const [lo, hi] = f.range[0]!;
    expect(hi / lo).toBeGreaterThan(1.5);
    expect(floorVaries(f.range[0])).toBe(true);
    const flagged = peaks.map((p) => p.measured_width_q![0]);
    // one line at the median would leave flagged widths above it: the reviewer's rings over the line
    const sorted = f.perPeak.map((v) => v[0]!).sort((a, b) => a - b);
    const median = (sorted[3] + sorted[4]) / 2;
    expect(flagged.filter((w) => w > median).length).toBeGreaterThan(0);
    expect(flagged.every((w) => w < hi)).toBe(true);
    expect(flagged.every((w, i) => w < f.perPeak[i][0]!)).toBe(true);
    expect(floorText(AXES, f.range)).toMatch(/^ρ 0\.\d{3}–0\.\d{3}, /);
  });

  it("is one figure on the demo's cubic grid", () => {
    expect(floorVaries([0.0374, 0.0374])).toBe(false);
    expect(floorVaries(null)).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// Review round 2
// ---------------------------------------------------------------------------

describe("a record on the reciprocal axes of an oblique cell: extents along h, k, l", () => {
  const HKL_AXES = [
    { i: 0 as const, label: "h", color: "#c3ffb4" },
    { i: 1 as const, label: "k", color: "#fff000" },
    { i: 2 as const, label: "l", color: "#5a9600" },
  ];
  // a* and b* at 60°, each of length 1 Å⁻¹; c* at right angles, length 1
  const OBLIQUE: Grid = { ub: [[1, 0.5, 0], [0, Math.sqrt(3) / 2, 0], [0, 0, 1]], steps: [0.05, 0.05, 0.05] };
  // the measured ellipsoid and the punch ellipsoid are the same, [0.1, 0.2, 0.3] r.l.u.; the record's
  // own Å⁻¹ figures are along Cartesian axes (0.141, 0.173, 0.300 for the punch ellipsoid)
  const same = peak({ center_hkl: [1, 1, 0], width_hkl: [0.1, 0.2, 0.3], width_q: [0.1414, 0.1732, 0.3], measured_width_hkl: [0.1, 0.2, 0.3], measured_width_q: [0.1414, 0.1732, 0.3], resolution_limited: [false, false, false] });

  it("gives identical rows for identical ellipsoids: both are the r.l.u. half-width × the axis's length", () => {
    const [p] = recordWidths([same], false, OBLIQUE, undefined);
    const rows = widthRows(p, standingOf(p), HKL_AXES);
    const measured = rows.shown[0].cells!.map((c) => c.text);
    const punch = rows.more[0].cells!.map((c) => c.text);
    expect(measured).toEqual(["0.100", "0.200", "0.300"]);
    expect(punch).toEqual(measured);
  });

  it("is headed as extents along h, k and l, with what that means behind a ?", () => {
    expect(showsExtents(false, OBLIQUE, undefined)).toBe(true);
    expect(showsExtents(true, OBLIQUE, undefined)).toBe(false); // a spherical record holds the covariance's widths
    expect(showsExtents(false, null, undefined)).toBe(false); // no grid: the record's own figures, under its own names
    const [p] = recordWidths([same], false, HEX, undefined);
    const shown = text(renderToStaticMarkup(createElement(PeakWidths, { peak: p, standing: standingOf(p), axes: HKL_AXES, extents: true })));
    const more = text(renderToStaticMarkup(createElement(PeakMore, { peak: p, standing: standingOf(p), axes: HKL_AXES, extents: true, defaultOpen: true })));
    for (const t of [shown, more]) {
      expect(t).toContain("extent along, Å⁻¹");
      expect(t).toContain("They are extents along the reciprocal axes, not widths along orthogonal directions.");
      expect(t).toMatch(/ h k l /);
      expect(t).not.toContain(" a* b* c* ");
    }
    expect(EXTENT_NOTE).toContain("no covariance");
    expect(["h", "k", "l"].map((label) => axisNote(label, true))).toEqual(["extent along a*", "extent along b*", "extent along c*"]);
    // on the hexagonal cell: 0.1 r.l.u. × |a*| = 0.1 × 1.61227 Å⁻¹
    expect(p.measured_width_q![0]).toBeCloseTo(0.161227, 6);
    expect(p.width_q[0]).toBeCloseTo(0.161227, 6);
    // a spherical record's table has no such heading
    const sph = text(renderToStaticMarkup(createElement(PeakWidths, { peak: same, standing: standingOf(same), axes: AXES })));
    expect(sph).not.toContain("extent");
  });

  it("changes nothing on right-angled reciprocal axes", () => {
    // cubic: the record's Cartesian figures are the extents already
    const rec = peak({ width_hkl: [0.1, 0.2, 0.3], width_q: [0.1 * 1.4959965017094252, 0.2 * 1.4959965017094252, 0.3 * 1.4959965017094252], measured_width_hkl: [0.07, 0.08, 0.11], measured_width_q: [0.07 * 1.4959965017094252, 0.08 * 1.4959965017094252, 0.11 * 1.4959965017094252], resolution_limited: [false, false, false] });
    const [p] = recordWidths([rec], false, CUBIC, undefined);
    p.width_q.forEach((v, a) => expect(v).toBeCloseTo(rec.width_q[a], 12));
    p.measured_width_q!.forEach((v, a) => expect(v).toBeCloseTo(rec.measured_width_q![a], 12));
  });
});

describe("the slices' legend lists only what the slices in sight draw", () => {
  const tile = (over: Partial<Parameters<typeof slicesDrawn>[0][number]>) => ({ shown: true, measured: false, floor: false, q: false, swept: false, ...over });

  it("drops a slice that failed, though an earlier load is still held", () => {
    // all three failed on a refetch: the tiles read "slice failed", and the legend lists nothing
    expect(sliceLegend(slicesDrawn([tile({ shown: false, measured: true, q: true }), tile({ shown: false, measured: true, q: true }), tile({ shown: false, q: true })]))).toEqual([]);
    // one is left
    expect(sliceLegend(slicesDrawn([tile({ shown: false, measured: true, q: true }), tile({ shown: false, measured: true }), tile({ q: true })]))).toEqual(["punch", "q"]);
  });

  it("drops what only a hidden slice draws: the one-view layout on HK, for the peak 0 0 1 with widths 0, 0.1, 0.1", () => {
    // HK shows no measured ellipse (its H width is 0) and no arrow along Q (Q is along L); HL and KL would
    expect(sliceLegend(slicesDrawn([tile({}), tile({ shown: false, q: true }), tile({ shown: false, measured: true, q: true })]))).toEqual(["punch"]);
    expect(sliceLegend(slicesDrawn([tile({}), tile({ q: true }), tile({ measured: true, q: true })]))).toEqual(["punch", "measured", "q"]);
  });
});

describe("recorded reciprocal full extents", () => {
  const grid: Grid = { ub: [[1, .5, 0], [0, Math.sqrt(3) / 2, 0], [0, 0, 1]], steps: [.1, .2, .3] };
  const p = peak({ measured_width_hkl: [.06 * 2 / Math.sqrt(3), .06 * 2 / Math.sqrt(3), .06], measured_width_q: [.06, .06, .06], width_q: [.16, .144222, .05], resolution_limited: [true, true, true] });
  it("keeps the record's own measured and punch extents, even without a grid", () => {
    for (const g of [grid, null]) {
      expect(recordWidths([p], false, g, "extent")[0]).toBe(p);
      expect(showsExtents(false, g, "extent")).toBe("extent");
    }
  });
  it("checks Q flags against half a voxel projected from all three grid steps", () => {
    const floors = widthFloors([p], false, grid, "extent");
    expect(floors.exact).toBe(true);
    [Math.sqrt(.02) / 2, Math.sqrt(.0425) / 2, .15].forEach((f, a) => expect(floors.perPeak[0][a]).toBeCloseTo(f, 12));
    expect(widthFloors([{ ...p, resolution_limited: [false, true, true] }], false, grid, "extent").exact).toBe(false);
    // Legacy flags were on r.l.u.: a* is not limited under that old rule.
    const legacy = { ...p, resolution_limited: [false, true, true] as [boolean, boolean, boolean] };
    const old = recordWidths([legacy], false, grid, undefined)[0];
    expect(old.measured_width_q).toEqual(legacy.measured_width_hkl);
    expect(old.width_q).toEqual(legacy.width_hkl);
    expect(widthFloors([old], false, grid, undefined).perPeak[0]).toEqual([.05, .1, .15]);
    expect(widthFloors([old], false, grid, undefined).exact).toBe(true);
  });
  it("heads and explains full extents along a*, b*, c* for the new record", () => {
    const axes = AXES.map((a, i) => ({ ...a, label: ["a*", "b*", "c*"][i] }));
    const shown = text(renderToStaticMarkup(createElement(PeakWidths, { peak: p, standing: standingOf(p), axes, extents: "extent" })));
    expect(shown).toContain("full extent along, Å⁻¹");
    expect(shown).toContain("The full extent of the peak along a*, b*, c*");
    expect(shown).toContain("including its tilt");
    expect(shown).not.toContain("no covariance");
    expect(axisNote("a*", "extent")).toBe("full extent along a*");
    expect(shown).toContain("a half-width from the peak's centre");
  });
});
