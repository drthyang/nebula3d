// The |Q| band helpers (state/pdfBand.ts): the Q–R page opens at the band the
// run's ΔPDF records, and its contours are drawn at that band's own edges, not
// at the slider's rounded-up span. Synthetic numbers only.

import { describe, expect, it } from "vitest";

import { bandOnSpan, dataQEdges, pdfQBandPatch, runQBand } from "../pdfBand";

const SPAN = 11; // ceil of Q_DATA_MAX, as the page takes it
const Q_DATA_MAX = 10.3646;

describe("runQBand: the band a run records", () => {
  it("is the record's, to the digit (not snapped to the slider's 0.05 step)", () => {
    expect(runQBand([1.25, 4.6])).toEqual({ min: 1.25, max: 4.6 });
    expect(runQBand([0.83, 7.77])).toEqual({ min: 0.83, max: 7.77 });
    expect(runQBand([0, 6])).toEqual({ min: 0, max: 6 });
  });

  it("is null (the full range) without a band, or with one that does not read", () => {
    for (const none of [null, undefined, [], [4], [1, 2, 3], [5, 5], [6, 2], [null, 4], [1, null], [-2, 0]]) expect(runQBand(none)).toBeNull();
  });

  it("starts at 0 when the record's edge is below it", () => {
    expect(runQBand([-1, 5])).toEqual({ min: 0, max: 5 });
  });
});

describe("bandOnSpan: the slider's values", () => {
  it("is the applied band, or the whole span for none", () => {
    expect(bandOnSpan({ min: 1.25, max: 4.6 }, SPAN)).toEqual({ min: 1.25, max: 4.6 });
    expect(bandOnSpan(null, SPAN)).toEqual({ min: 0, max: SPAN });
  });

  it("keeps a band past the data on the slider's scale", () => {
    expect(bandOnSpan({ min: 1, max: 15 }, SPAN)).toEqual({ min: 1, max: SPAN });
  });
});

describe("dataQEdges: where the contours are", () => {
  it("is the band's own edges inside the data", () => {
    expect(dataQEdges({ min: 1.25, max: 4.6 }, Q_DATA_MAX)).toEqual([1.25, 4.6]);
  });

  it("ends at the data's |Q| max for the full range, not at the rounded-up span", () => {
    expect(dataQEdges(bandOnSpan(null, SPAN), Q_DATA_MAX)).toEqual([0, Q_DATA_MAX]);
    expect(dataQEdges(bandOnSpan(runQBand([1, 15]), SPAN), Q_DATA_MAX)).toEqual([1, Q_DATA_MAX]);
  });

  it("is the draft's until the data's |Q| max is known", () => {
    expect(dataQEdges({ min: 0, max: 0 }, undefined)).toEqual([0, 0]);
  });
});

it("a band set on Configure comes back as it was written", () => {
  const f = pdfQBandPatch(1.234, 4.567, SPAN);
  const recorded = [Number(f.pdfQMin), Number(f.pdfQMax)]; // what the run sends and records
  expect(dataQEdges(bandOnSpan(runQBand(recorded), SPAN), Q_DATA_MAX)).toEqual([1.23, 4.57]);
});
