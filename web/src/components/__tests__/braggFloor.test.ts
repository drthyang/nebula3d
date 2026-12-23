// The half-voxel floor of the Bragg page's widths (components/braggFloor.ts)
// and how a width at it is written: "under <floor>", never a number, with no
// ratio to the trend; a peak with no width reads "too sharp or too weak to
// measure"; "Measured" says what it is; the slices' legend lists what is
// drawn.

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { BraggPeakWidth } from "../../api/types";
import { floorNumber, gridOf, halfVoxelAlong, sphericalFrame, widthFloors, widthText, type Grid } from "../braggFloor";
import { PeakCardBody } from "../BraggPeakCard";
import { PeakWidths } from "../BraggPeakDetails";
import { MEASURED_NOTE, MEASURED_TITLE, peakReading, sliceLegend, widthRows } from "../braggPeakFacts";
import { CLASS_LABEL, MEASURED_N_SIGMA_DEFAULT, peakStanding, type Trend } from "../braggPopulation";
import { AXIS_NOTE } from "../braggResolutionPlot";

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
    const f = widthFloors(peaks, true, CUBIC);
    expect(f.exact).toBe(true);
    expect(f.perPeak[0].map((v) => +v!.toFixed(4))).toEqual([0.0374, 0.0374, 0.0374]);
    expect(f.axis.map((v) => +v!.toFixed(4))).toEqual([0.0374, 0.0374, 0.0374]);
  });

  it("falls back to the estimate when a flag disagrees with the grid, when there is no grid, and off the spherical frame", () => {
    // flagged at 0.05 Å⁻¹, over the grid's 0.0374: the record was not made on this grid
    const odd = [peak({ measured_width_q: [0.05, 0, 0.2063] }), peak({ index: 1, measured_width_q: [0.098, 0.115, 0.175], resolution_limited: [false, false, false] })];
    const f = widthFloors(odd, true, CUBIC);
    expect(f.exact).toBe(false);
    expect(f.axis[0]).toBeCloseTo((0.05 + 0.098) / 2, 9); // midway between the widest flagged and the narrowest not
    expect(f.perPeak[1]).toEqual(f.axis);
    expect(widthFloors([peak()], true, null).exact).toBe(false);
    expect(widthFloors([peak()], false, CUBIC).exact).toBe(false);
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
    expect(peakReading(p, standingOf(p), AXES, 2)).toBe("Under half a voxel along ρ and θ: the grid sets those widths, not the peak.");
    expect(peakReading(p, standingOf(p), AXES, 2, [0.0291, 0.0517, 0.0434])).toBe("Under half a voxel (0.030, 0.052 Å⁻¹) along ρ and θ: the grid sets those widths, not the peak.");
  });
});

describe("a peak with no width", () => {
  const p = peak({ measured_width_q: null, measured_width_hkl: null, resolution_limited: null });

  it("reads too sharp or too weak to measure, on the page only", () => {
    expect(CLASS_LABEL.none).toBe("too sharp or too weak to measure");
    expect(peakReading(p, standingOf(p), AXES, 2)).toBe(
      "Too sharp or too weak to measure: the peak's core is under 3 voxels, or it does not rise above the background. It has no width, so no place against the trend.",
    );
    expect(widthRows(p, standingOf(p), AXES).shown.map((r) => r.missing)).toEqual(["too sharp or too weak to measure", "too sharp or too weak to measure"]);
  });
});

describe("what Measured is", () => {
  it("is labelled a half-width at 2.5 σ, the punch's default multiple", () => {
    expect(MEASURED_N_SIGMA_DEFAULT).toBe(2.5); // PunchParams.integer_fit_radius_n_sigma
    expect(MEASURED_NOTE).toBe("half-width, 2.5 σ");
    const row = widthRows(peak(), standingOf(peak()), AXES).shown[0];
    expect(row.key).toBe("Measured");
    expect(row.note).toBe("half-width, 2.5 σ");
    expect(row.title).toBe(MEASURED_TITLE);
    expect(MEASURED_TITLE).toContain("the record does not hold the run's own");
    // 2.5 σ ÷ (2·√(2 ln 2) σ) = 1.06
    expect(2.5 / (2 * Math.sqrt(2 * Math.log(2)))).toBeCloseTo(1.06, 2);
    expect(MEASURED_TITLE).toContain("1.06 × its FWHM");
  });
});

describe("the plot's panels", () => {
  it("tell θ from φ: toward c* and around c*", () => {
    expect(AXIS_NOTE).toEqual({ ρ: "along Q", θ: "across Q, toward c*", φ: "across Q, around c*" });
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
});
