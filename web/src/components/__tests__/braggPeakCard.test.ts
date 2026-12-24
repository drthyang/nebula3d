// The card a click on a peak opens (components/BraggPeakCard.tsx): what it
// says of one peak.  The record holds no fit-quality number, so no row claims
// one; a field the record does not hold keeps its row.

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { BraggPeakWidth } from "../../api/types";
import { PeakCardBody, PeakCardList } from "../BraggPeakCard";
import { centreText } from "../braggPeakFacts";
import { peakStanding, widthTrend } from "../braggPopulation";

const AXES = [
  { i: 0 as const, label: "ρ", color: "#f1a73a" },
  { i: 1 as const, label: "θ", color: "#74a8ff" },
  { i: 2 as const, label: "φ", color: "#34c98e" },
];
const peak = (over: Partial<BraggPeakWidth> = {}): BraggPeakWidth => ({
  index: 3,
  source_node_hkl: [0, 2, 2],
  center_hkl: [0.004, 1.998, -2.001],
  q_abs: 4.2312,
  intensity: 41.2,
  local_background: 0.31,
  significance: 88.4,
  width_hkl: [0.2, 0.2, 0.2],
  width_q: [0.21, 0.3, 0.3],
  measured_width_hkl: [0.07, 0.07, 0.1],
  measured_width_q: [0.081, 0.12, 0.11],
  resolution_limited: [false, false, false],
  principal_directions_hkl: [],
  fit_kind: "own",
  found_by: "integer",
  ...over,
});
const body = (p: BraggPeakWidth) =>
  renderToStaticMarkup(createElement(PeakCardBody, { item: { at: 0, peak: p, standing: peakStanding(p, AXES.map((a) => widthTrend([p], a.i))) }, axes: AXES, factor: 2 }));
const text = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

describe("the peak card", () => {
  it("says of a Tail-following run's punch row that the guard was off unless a modulation was declared", () => {
    const p = peak();
    const of = (footprint?: string) =>
      renderToStaticMarkup(createElement(PeakCardBody, { item: { at: 0, peak: p, standing: peakStanding(p, AXES.map((a) => widthTrend([p], a.i))), footprint }, axes: AXES, factor: 2 }));
    expect(of("tail")).toContain("This run cut the Tail-following hole: the H guard was off unless a modulation was declared (the record does not hold it).");
    expect(of("tail")).not.toContain("trimmed to ±0.12");
    expect(of()).toContain("trimmed to ±0.12");
    expect(of("profile")).toContain("trimmed to ±0.12");
  });

  it("gives the centre, the facts and the widths under their own names", () => {
    const t = text(body(peak()));
    for (const word of ["Centre (H K L)", "0.004 1.998 −2.001", "|Q|", "4.231 Å⁻¹", "Peak I", "41.2", "Background", "0.31", "Significance", "88.4 σ", "Footprint", "own", "Found by", "node test", "Measured", "Measured ÷ trend", "Punch ellipsoid", "before the H guard"]) {
      expect(t).toContain(word);
    }
  });

  it("has no row called fit quality: the record holds no such number", () => {
    expect(text(body(peak())).toLowerCase()).not.toMatch(/fit quality|χ²|chi|r²|residual/);
  });

  it("keeps its shape for a peak that could not be measured, from an older record", () => {
    const t = text(body(peak({ measured_width_q: null, measured_width_hkl: null, resolution_limited: null, significance: undefined, found_by: null })));
    expect(t).toContain("No width is recorded for this peak, so it has no place against the trend.");
    expect(t.match(/no width recorded/g)?.length).toBe(2); // the Measured and Measured ÷ trend rows
    expect(t).not.toMatch(/not measured|too sharp|too weak/);
    expect(t.match(/not recorded/g)?.length).toBe(2); // Significance and Found by
    expect(t).toContain("Punch ellipsoid");
  });
});

describe("the card of a peak the ellipsoid footprint fitted", () => {
  it("says its hole is the recorded ellipsoid or larger", () => {
    const t = text(body(peak({ fit_kind: "tilted" })));
    expect(t).toContain("Punch ellipsoid");
    expect(t).toContain("as recorded: the hole is this or larger");
    expect(t).not.toContain("before the H guard");
  });
});

describe("a centre's three numbers", () => {
  it("print zero without a sign", () => {
    expect(centreText([-0.0002, 1.998, -2.001])).toBe("0.000  1.998  −2.001");
    expect(centreText([0.0004, -0.0004, -0.0006])).toBe("0.000  0.000  −0.001");
  });
});

describe("the list of peaks a click could not tell apart", () => {
  it("tells two peaks at one node apart: each row gives its exact centre and |Q|", () => {
    const a = peak({ center_hkl: [0.004, 1.998, -2.001], q_abs: 4.2312 });
    const b = peak({ index: 4, center_hkl: [0.021, 2.012, -1.97], q_abs: 4.2051 });
    const st = (p: BraggPeakWidth) => peakStanding(p, AXES.map((x) => widthTrend([p], x.i)));
    const t = text(renderToStaticMarkup(createElement(PeakCardList, { items: [{ at: 0, peak: a, standing: st(a) }, { at: 1, peak: b, standing: st(b) }], onPick: () => {} })));
    expect(t).toContain("0.004 1.998 −2.001");
    expect(t).toContain("0.021 2.012 −1.970");
    expect(t).toContain("4.231 Å⁻¹");
    expect(t).toContain("4.205 Å⁻¹");
  });
});
