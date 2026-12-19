// What the Bragg page keeps in sight for a peak and what it folds away
// (components/braggPeakFacts.ts, BraggPeakDetails.tsx): |Q|, peak intensity and
// significance, the measured widths and measured ÷ trend stay; background,
// footprint, found by, the punch ellipsoid and the trend go behind "More"; the run's
// figures go behind "Run details".  A missing field keeps its row.

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { BraggPeakWidth } from "../../api/types";
import { peakStanding, widthTrend } from "../braggPopulation";
import { NOT_MEASURED, NOT_RECORDED, peakFacts, PUNCH_LEGEND, PUNCH_LEGEND_TITLE, widthRows } from "../braggPeakFacts";
import { PeakMore, PeakWidths, RunDetails } from "../BraggPeakDetails";
import { ubTurnText } from "../ubTurn";

const AXES = [
  { i: 0 as const, label: "ρ", color: "#f1a73a" },
  { i: 1 as const, label: "θ", color: "#74a8ff" },
  { i: 2 as const, label: "φ", color: "#34c98e" },
];

const peak = (over: Partial<BraggPeakWidth> = {}): BraggPeakWidth => ({
  index: 7,
  source_node_hkl: [2, 2, 2],
  center_hkl: [2, 2, 2],
  q_abs: 3.8641,
  intensity: 69.3,
  local_background: 0.4,
  significance: 123.8,
  width_hkl: [0.3, 0.3, 0.33],
  width_q: [0.337, 0.514, 0.514],
  measured_width_hkl: [0.07, 0.07, 0.11],
  measured_width_q: [0.083, 0.165, 0.117],
  resolution_limited: [false, false, false],
  principal_directions_hkl: [],
  fit_kind: "profile",
  found_by: "integer",
  ...over,
});
const standingOf = (p: BraggPeakWidth) => peakStanding(p, AXES.map((a) => widthTrend([p], a.i)));

describe("a peak's facts", () => {
  it("keeps |Q|, peak intensity and significance in sight, in that order", () => {
    expect(peakFacts(peak()).shown).toEqual([
      { key: "|Q|", value: "3.864 Å⁻¹" },
      { key: "Peak I", value: "69.3" },
      { key: "Significance", value: "124 σ" },
    ]);
  });

  it("folds background, footprint and found by behind More", () => {
    expect(peakFacts(peak()).more).toEqual([
      { key: "Background", value: "0.4" },
      { key: "Footprint", value: "profile" },
      { key: "Found by", value: "node test" },
    ]);
    expect(peakFacts(peak({ found_by: "search" })).more[2].value).toBe("search");
  });

  it("keeps the row of a field the record does not hold, and says so", () => {
    const old = peakFacts(peak({ significance: undefined, found_by: null, intensity: null, local_background: null, fit_kind: "" }));
    expect(old.shown.map((f) => f.key)).toEqual(["|Q|", "Peak I", "Significance"]);
    expect(old.shown[1]).toEqual({ key: "Peak I", value: NOT_RECORDED, missing: true });
    expect(old.shown[2]).toEqual({ key: "Significance", value: NOT_RECORDED, missing: true });
    expect(old.more).toEqual([
      { key: "Background", value: NOT_RECORDED, missing: true },
      { key: "Footprint", value: NOT_RECORDED, missing: true },
      { key: "Found by", value: NOT_RECORDED, missing: true },
    ]);
  });
});

describe("a peak's width rows", () => {
  it("keeps measured and measured ÷ trend in sight, the punch ellipsoid and the trend behind More", () => {
    const p = peak();
    const rows = widthRows(p, standingOf(p), AXES);
    expect(rows.shown.map((r) => r.key)).toEqual(["Measured", "Measured ÷ trend"]);
    expect(rows.more.map((r) => r.key)).toEqual(["Punch ellipsoid", "Trend at this |Q|"]);
    expect(rows.shown[0].cells?.map((c) => c.text)).toEqual(["0.083", "0.165", "0.117"]);
    expect(rows.more[0].cells?.map((c) => c.text)).toEqual(["0.337", "0.514", "0.514"]);
  });

  it("keeps the rows of a peak whose width could not be measured: not measured", () => {
    const p = peak({ measured_width_q: null, measured_width_hkl: null, resolution_limited: null });
    const rows = widthRows(p, standingOf(p), AXES);
    expect(rows.shown).toMatchObject([
      { key: "Measured", missing: NOT_MEASURED },
      { key: "Measured ÷ trend", missing: NOT_MEASURED },
    ]);
    expect(rows.shown.every((r) => r.cells === undefined)).toBe(true);
    // the punch still cut its hole
    expect(rows.more[0].cells?.map((c) => c.text)).toEqual(["0.337", "0.514", "0.514"]);
  });

  it("says what the punch row is: the ellipsoid as recorded, before the integer-H guard trims the hole", () => {
    const p = peak();
    const row = widthRows(p, standingOf(p), AXES).more[0];
    expect(row.note).toBe("before the H guard");
    expect(row.title).toBe(
      "The punch ellipsoid's half-width along each axis, pad and floor included, as recorded: before the integer-H guard. " +
        "Along H the hole of a peak on a node is trimmed to ±0.12 r.l.u. about the node (the guard's default; a run can set another value or switch it off, and the record does not hold it).",
    );
    expect(row.title).not.toMatch(/half-width of the hole/);
  });

  it("names the ellipse drawn on the slices the same way: never the hole as cut", () => {
    expect(PUNCH_LEGEND).toBe("punch ellipsoid, before the H guard");
    expect(PUNCH_LEGEND_TITLE).toBe(
      "The punch ellipsoid's section by this plane, as recorded: before the integer-H guard. " +
        "Along H the hole of a peak on a node is trimmed to ±0.12 r.l.u. about the node (the guard's default; a run can set another value or switch it off, and the record does not hold it).",
    );
  });

  it("marks a width at the half-voxel floor", () => {
    const p = peak({ resolution_limited: [true, false, false] });
    expect(widthRows(p, standingOf(p), AXES).shown[0].cells?.map((c) => c.tone)).toEqual(["res", undefined, undefined]);
  });
});

describe("the two disclosures", () => {
  const p = peak();
  const more = (open?: boolean) => renderToStaticMarkup(createElement(PeakMore, { peak: p, standing: standingOf(p), axes: AXES, defaultOpen: open }));
  const run = (open?: boolean) =>
    renderToStaticMarkup(createElement(RunDetails, { items: [["Source", "demo.nxs"], ["Grid", "201 × 201 × 151"]], defaultOpen: open }));

  it("are closed at first and open on their summary: More", () => {
    expect(more()).toMatch(/^<details class="bragg-fold bragg-more"><summary>More<\/summary>/);
    expect(more(true)).toMatch(/^<details class="bragg-fold bragg-more" open=""><summary>More<\/summary>/);
    for (const word of ["Background", "Footprint", "Found by", "Punch ellipsoid", "before the H guard", "Trend at this |Q|"]) expect(more()).toContain(word);
    expect(more()).not.toContain("Measured ÷ trend");
  });

  it("are closed at first and open on their summary: Run details", () => {
    expect(run()).toMatch(/^<details class="bragg-fold bragg-run"><summary>Run details<\/summary>/);
    expect(run(true)).toContain('open=""');
    expect(run()).toContain("demo.nxs");
    expect(run()).toContain("201 × 201 × 151");
  });

  it("leave the measured rows outside More", () => {
    const html = renderToStaticMarkup(createElement(PeakWidths, { peak: p, standing: standingOf(p), axes: AXES }));
    expect(html).toContain("Measured ÷ trend");
    expect(html).not.toContain("Punch ellipsoid");
    expect(html).not.toContain("<details");
  });

  it("say not measured across the row of a peak with no measured width", () => {
    const q = peak({ measured_width_q: null, measured_width_hkl: null });
    const html = renderToStaticMarkup(createElement(PeakWidths, { peak: q, standing: standingOf(q), axes: AXES }));
    expect(html.match(/not measured/g)?.length).toBe(2);
  });
});

describe("where the UB turn's line goes", () => {
  const base = { status: "active", angle_deg: 0.501, sigma_deg: 0.002, axis_uvw: [0, 0, 1], n_peaks: 40, r2: 0.9, p_value: 0.001, max_shift: 0.05, voxel_q: 0.04 } as unknown as Parameters<typeof ubTurnText>[0];
  const at = (over: object) => ubTurnText({ ...base!, ...over } as typeof base)!.found;

  it("stays under the summary when a turn was found", () => {
    expect(at({})).toBe(true);
    expect(at({ status: "unresolved", angle_deg: 0.02, sigma_deg: 0.004 })).toBe(true);
  });

  it("goes to Run details when none was", () => {
    expect(at({ status: "not_significant" })).toBe(false);
    expect(at({ status: "not_explained", r2: 0.04 })).toBe(false);
    expect(at({ status: "symmetrised", angle_deg: null })).toBe(false);
    expect(at({ status: "too_few_peaks", n_peaks: 3 })).toBe(false);
  });
});
