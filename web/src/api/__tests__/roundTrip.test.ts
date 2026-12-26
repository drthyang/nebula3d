// Which datasets the Q–R page offers. roundTripListings.json holds the dataset
// listings of real runs that write no backfilled or flattened volume, named by
// the volume their ΔPDF was made from; tests/test_consistency_trims_raw_input.py
// makes those runs and holds the file to them.

import { describe, expect, it } from "vitest";

import { hasRoundTripInput } from "../roundTrip";
import type { StageStatus } from "../types";
import listings from "./roundTripListings.json";

const runs = listings as Record<string, StageStatus[]>;
const without = (stages: StageStatus[], name: string) =>
  stages.map((s) => (s.name === name ? { ...s, exists: false } : s));
const withStage = (stages: StageStatus[], name: string) =>
  stages.map((s) => (s.name === name ? { ...s, exists: true } : s));

describe("the datasets the Q–R page offers", () => {
  it.each(Object.keys(runs))("offers a run whose ΔPDF was made from the %s volume", (source) => {
    expect(hasRoundTripInput(runs[source])).toBe(true);
  });

  it.each(Object.keys(runs))("does not offer it once its %s volume is gone", (source) => {
    expect(hasRoundTripInput(without(runs[source], source))).toBe(false);
  });

  it("offers a backfilled or flattened volume whatever the ΔPDF, or without one", () => {
    for (const name of ["backfilled", "flattened"]) {
      expect(hasRoundTripInput(withStage(without(runs.raw, "raw"), name))).toBe(true);
      expect(hasRoundTripInput(withStage(without(runs.raw, "delta_pdf"), name))).toBe(true);
    }
  });

  it("does not offer a dataset with nothing run, or a ΔPDF that names no input", () => {
    expect(hasRoundTripInput(without(runs.raw, "delta_pdf"))).toBe(false);
    for (const source of [null, undefined]) {
      expect(hasRoundTripInput(runs.raw.map((s) => ({ ...s, source })))).toBe(false);
    }
  });
});
