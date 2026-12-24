// What the Bragg page keeps in sight for a peak and what it folds away
// (components/braggPeakFacts.ts, BraggPeakDetails.tsx): |Q|, peak intensity and
// significance, the measured widths and measured ÷ trend stay; background,
// footprint, found by, the punch ellipsoid and the trend go behind "More"; the run's
// figures go behind "Run details".  A missing field keeps its row.

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { BraggPeakWidth } from "../../api/types";
import { floorEstimate, peakStanding, widthTrend } from "../braggPopulation";
import { floorText, NOT_MEASURED, NOT_RECORDED, peakFacts, punchWording, widthRows } from "../braggPeakFacts";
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
const GUARD =
  "Along H, and along H's symmetry images when a symmetry is declared, the hole of a peak on a node is trimmed to ±0.12 r.l.u. about the node (the guard's default; a run can set another value or switch it off, and the record does not hold it).";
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
        "Along H, and along H's symmetry images when a symmetry is declared, the hole of a peak on a node is trimmed to ±0.12 r.l.u. about the node (the guard's default; a run can set another value or switch it off, and the record does not hold it).",
    );
    expect(row.title).not.toMatch(/half-width of the hole/);
  });

  // A run that cut the Tail-following hole (the record's punch_footprint
  // "tail"; owner, D-159 B): the guard was off unless a modulation was
  // declared, so the page no longer says the hole was trimmed to ±0.12.
  const TAIL_NOTE = "This run cut the Tail-following hole: the H guard was off unless a modulation was declared (the record does not hold it).";
  // A peak of such a run that fell back to the ellipsoid: no Tail-following hole was cut there.
  const TAIL_FALLBACK_NOTE =
    "In this Tail-following run this peak's hole was cut from the ellipsoid, and the H guard was off unless a modulation was declared (the record does not hold it).";
  const TRIMMED = /trimmed to ±0\.12 r\.l\.u\./;

  it("says of a Tail-following run that the H guard was off unless a modulation was declared", () => {
    const p = peak({ fit_kind: "profile" });
    const row = widthRows(p, standingOf(p), AXES, null, "tail").more[0];
    expect(row.title).toBe(`The punch ellipsoid's half-width along each axis, pad and floor included, as recorded: before any integer-H guard. ${TAIL_NOTE}`);
    expect(row.note).toBe("before any H guard");
    // The legend and its tooltip too.
    const profile = punchWording("profile", "tail");
    expect(profile.legend).toBe("punch ellipsoid, before any H guard");
    expect(profile.legendTitle).toBe(`The punch ellipsoid's section by this plane, as recorded: before any integer-H guard. ${TAIL_NOTE}`);
  });

  it("says of a Tail-following run's peak that fell back to the ellipsoid neither that the guard trimmed its hole nor that the hole is Tail-following", () => {
    const enlarged =
      "For this peak the hole as cut is this ellipsoid enlarged by the intensity scaling, the φ-tail and the margin, as far as the run set them (none of them can shrink it, and the record holds none of them). ";
    for (const kind of ["tilted", "spherical", "axis_aligned"]) {
      const w = punchWording(kind, "tail");
      expect(w.rowTitle).toBe(`The punch ellipsoid's half-width along each axis, as recorded. ${enlarged}${TAIL_FALLBACK_NOTE}`);
      expect(w.legendTitle).toBe(`The punch ellipsoid's section by this plane, as recorded. ${enlarged}${TAIL_FALLBACK_NOTE}`);
    }
    // Whatever the kind, no word of a Tail-following run's peak says the guard trimmed the hole or was there to.
    for (const kind of ["own", "profile", "tilted", "spherical", "axis_aligned", "moment"]) {
      expect(Object.values(punchWording(kind, "tail")).join(" ")).not.toMatch(/trimmed|before the (integer-)?H guard/);
    }
  });

  it("keeps the guard's sentence for every other footprint, and for a record that names none", () => {
    for (const footprint of ["own", "profile", "ellipsoid", null, undefined]) {
      for (const kind of ["own", "profile", "tilted"]) {
        const w = punchWording(kind, footprint);
        expect(w).toEqual(punchWording(kind));
        expect(w.rowTitle).toMatch(TRIMMED);
        expect(w.rowTitle).not.toContain("Tail-following");
      }
    }
    // A kind the page does not know claims neither, whatever the footprint.
    expect(punchWording("moment", "tail")).toEqual(punchWording("moment"));
  });

  it("names the ellipse drawn on the slices the same way: never the hole as cut", () => {
    const w = punchWording("own");
    expect(w.legend).toBe("punch ellipsoid, before the H guard");
    expect(w.legendTitle).toBe("The punch ellipsoid's section by this plane, as recorded: before the integer-H guard. " + GUARD);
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

  it("More says of a Tail-following run's punch row that the guard was off unless a modulation was declared", () => {
    const of = (footprint?: string) => renderToStaticMarkup(createElement(PeakMore, { peak: p, standing: standingOf(p), axes: AXES, footprint }));
    expect(of("tail")).toContain("This run cut the Tail-following hole: the H guard was off unless a modulation was declared (the record does not hold it).");
    expect(of("tail")).not.toContain("trimmed to ±0.12");
    for (const footprint of [undefined, "own", "profile"]) {
      expect(of(footprint)).toContain("trimmed to ±0.12");
      expect(of(footprint)).not.toContain("Tail-following");
    }
  });

  // The Bragg page is not rendered in a test: its source, as text, must hand
  // the record's footprint to each place that words the punch ellipsoid.
  it("the Bragg page hands the record's footprint to the row, the legend and the card", () => {
    const PAGE = Object.values(import.meta.glob<string>("../../pages/BraggProfileViewer.tsx", { query: "?raw", import: "default", eager: true }))[0];
    expect(PAGE).toContain("footprint={profile?.punch_footprint}");
    expect(PAGE).toContain("punchWording(peak.fit_kind, footprint)");
    expect(PAGE).toMatch(/<PeakMore [^>]*footprint=\{footprint\}/);
    expect(PAGE).toMatch(/floorsExact, extents, footprint \}\)\)\}/);
    expect(PAGE).not.toMatch(/punchWording\([^,)]*\)/);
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

  it("say no width recorded across the row of a peak with none, in the page's words", () => {
    const q = peak({ measured_width_q: null, measured_width_hkl: null });
    const html = renderToStaticMarkup(createElement(PeakWidths, { peak: q, standing: standingOf(q), axes: AXES }));
    expect(NOT_MEASURED).toBe("no width recorded");
    expect(html.match(/no width recorded/g)?.length).toBe(2);
    expect(html).not.toMatch(/too sharp|too weak/); // no cause is stated for a peak
    expect(html).not.toMatch(/not measured/);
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

describe("the floor estimated from the record's resolution-limited flags", () => {
  // Widths per axis and their flags: the estimate is midway between the widest flagged and the narrowest not flagged.
  const rec = (hkl: [number, number, number], q: [number, number, number], flags: [boolean, boolean, boolean]) =>
    peak({ measured_width_hkl: hkl, measured_width_q: q, resolution_limited: flags });

  it("pairs each flag with the width on its own axis, in the frame the flags were set in", () => {
    // A record on the reciprocal axes: the flags are H, K, L's, and a*, b*, c*'s widths are the same axes.
    const peaks = [rec([0.01, 0.05, 0.05], [0.02, 0.09, 0.09], [true, false, false]), rec([0.03, 0.06, 0.07], [0.05, 0.1, 0.12], [false, false, false])];
    expect(floorEstimate(peaks, 0, "q", false)).toBeCloseTo(0.035, 12);
    expect(floorEstimate(peaks, 0, "hkl", false)).toBeCloseTo(0.02, 12);
    expect(floorEstimate(peaks, 1, "hkl", false)).toBeNull(); // nothing flagged along K
  });

  it("gives no H, K, L floor from a spherical record: its flags are ρ, θ and φ's", () => {
    // ρ is flagged on the first peak.  Its H width (0.2, the widest of all) has nothing to do with that flag.
    const peaks = [rec([0.2, 0.05, 0.05], [0.02, 0.09, 0.09], [true, false, false]), rec([0.03, 0.06, 0.07], [0.05, 0.1, 0.12], [false, false, false])];
    for (const axis of [0, 1, 2]) expect(floorEstimate(peaks, axis, "hkl", true)).toBeNull();
    // along ρ itself the estimate stands
    expect(floorEstimate(peaks, 0, "q", true)).toBeCloseTo(0.035, 12);
  });
});

describe("what the recorded punch ellipsoid is to the hole as cut, by the peak's fit kind", () => {
  // nebula3d.analysis.bragg BraggRemover._final_punch: a learned footprint ("own", "profile") is punched as
  // recorded; a covariance fit ("tilted", the ellipsoid footprint) and the base ellipsoid of a peak with no fit
  // ("spherical", "axis_aligned") are enlarged by the intensity scaling, the φ-tail and the margin first.
  const ENLARGED =
    "For this peak the hole as cut is this ellipsoid enlarged by the intensity scaling, the φ-tail and the margin, as far as the run set them (none of them can shrink it, and the record holds none of them), and then trimmed by the integer-H guard. ";

  it("is the hole before the H guard for a learned footprint: own, profile", () => {
    for (const kind of ["own", "profile"]) {
      const w = punchWording(kind);
      expect(w.relation).toBe("recorded");
      expect(w.note).toBe("before the H guard");
      expect(w.legend).toBe("punch ellipsoid, before the H guard");
      expect(w.rowTitle).toBe("The punch ellipsoid's half-width along each axis, pad and floor included, as recorded: before the integer-H guard. " + GUARD);
    }
  });

  // The scaling's factor is clipped to [1, max_radius_scale], and the φ-tail and the margin are clamped at 0:
  // the hole is never smaller than the recorded ellipsoid, and equal to it only when all three are off.
  it("is never larger than the hole for the ellipsoid footprint's fitted peaks and for peaks with no fit", () => {
    for (const kind of ["tilted", "spherical", "axis_aligned"]) {
      const w = punchWording(kind);
      expect(w.relation).toBe("enlarged");
      expect(w.note).toBe("as recorded: the hole is this or larger");
      expect(w.legend).toBe("punch ellipsoid, as recorded: the hole is this or larger");
      expect(w.rowTitle).toBe("The punch ellipsoid's half-width along each axis, as recorded. " + ENLARGED + GUARD);
      expect(w.legendTitle).toBe("The punch ellipsoid's section by this plane, as recorded. " + ENLARGED + GUARD);
      expect(w.note).not.toMatch(/before the H guard/);
    }
  });

  it("claims neither for a fit kind it does not know (an older record)", () => {
    for (const kind of ["moment", "", "something_new"]) {
      const w = punchWording(kind);
      expect(w.relation).toBe("unknown");
      expect(w.note).toBe("as recorded");
      expect(w.legend).toBe("punch ellipsoid, as recorded");
      expect(w.rowTitle).toContain("does not say how the hole was cut from it");
      expect(w.rowTitle).not.toMatch(/before the integer-H guard|enlarged/);
    }
  });

  it("words each peak's row by its own fit kind", () => {
    const row = (kind: string) => {
      const p = peak({ fit_kind: kind });
      return widthRows(p, standingOf(p), AXES).more[0];
    };
    expect(row("own").note).toBe("before the H guard");
    expect(row("tilted").note).toBe("as recorded: the hole is this or larger");
    expect(row("spherical").title).toContain("enlarged by the intensity scaling, the φ-tail and the margin, as far as the run set them (none of them can shrink it");
    expect(row("tilted").note).not.toMatch(/is cut larger/); // equal when the scaling, the tail and the margin are all off
    expect(row("tilted").key).toBe("Punch ellipsoid");
  });
});

describe("the floor's line under Run details", () => {
  it("gives each axis its estimate, and — for an axis that has none", () => {
    expect(floorText(AXES, [[0.018, 0.018], null, null])).toBe("ρ 0.018, θ —, φ — Å⁻¹");
    // rounded up, as "under <floor>" prints it: a width under 0.0314 is under 0.032
    expect(floorText(AXES, [[0.018, 0.018], [0.02, 0.02], [0.0314, 0.0314]])).toBe("ρ 0.018, θ 0.020, φ 0.032 Å⁻¹");
  });

  it("gives the lowest and the highest where the floor differs from peak to peak", () => {
    expect(floorText(AXES, [[0.0391, 0.0998], [0.05, 0.0502], null])).toBe("ρ 0.040–0.100, θ 0.051, φ — Å⁻¹");
  });

  it("is one — when no axis has an estimate", () => {
    expect(floorText(AXES, [null, null, null])).toBe("—");
  });
});
