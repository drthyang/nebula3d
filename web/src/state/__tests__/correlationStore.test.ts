// The correlation-length panel's fields (state/correlationStore.ts): blank to
// start, kept across a reload, checked when read back, and cleared when the
// volume is closed.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { BLANK_FIELDS, savedInputs, useCorrelationStore } from "../correlationStore";
import { resetVolumeState } from "../volumeReset";

beforeEach(() => resetVolumeState());
afterEach(() => vi.unstubAllGlobals());

function fakeStorage(): Map<string, string> {
  const kept = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (k: string) => kept.get(k) ?? null,
    setItem: (k: string, v: string) => void kept.set(k, v),
    removeItem: (k: string) => void kept.delete(k),
  });
  return kept;
}

const fields = () => {
  const { open, k, resolution, rMax, centering, symmetry, cells, form, isotropic } = useCorrelationStore.getState();
  return { open, k, resolution, rMax, centering, symmetry, cells, form, isotropic };
};

describe("the panel's fields", () => {
  it("start blank, with the panel closed", () => {
    expect(fields()).toEqual({ ...BLANK_FIELDS, open: false });
  });

  it("are written to storage as they change", () => {
    const kept = fakeStorage();
    useCorrelationStore.getState().edit({ k: "1/3 0 0", form: "oz" });
    useCorrelationStore.getState().setCell("v1", [4, 5, 6.3]);
    useCorrelationStore.getState().setOpen(true);
    expect(savedInputs(JSON.parse(kept.get("nebula3d.correlation")!))).toEqual({
      ...BLANK_FIELDS, open: true, k: "1/3 0 0", cells: { v1: [4, 5, 6.3] }, form: "oz",
    });
  });

  it("go when the volume is closed, in storage too", () => {
    const kept = fakeStorage();
    useCorrelationStore.getState().edit({ k: "1/2 0 0", resolution: "0.05", isotropic: true });
    useCorrelationStore.getState().setCell("v1", [4, 5, 6]);
    useCorrelationStore.getState().setOpen(true);
    resetVolumeState();
    expect(fields()).toEqual({ ...BLANK_FIELDS, open: false });
    expect(savedInputs(JSON.parse(kept.get("nebula3d.correlation")!))).toEqual({ ...BLANK_FIELDS, open: false });
  });
});

describe("a typed cell", () => {
  it("belongs to its volume, and clearing one leaves the other", () => {
    const { setCell } = useCorrelationStore.getState();
    setCell("v1", [4, 5, 6]);
    setCell("v2", [8, null, null]);
    expect(fields().cells).toEqual({ v1: [4, 5, 6], v2: [8, null, null] });
    setCell("v2", null);
    expect(fields().cells).toEqual({ v1: [4, 5, 6] });
  });
});

describe("what storage held", () => {
  it("is taken field by field, a bad one as its blank", () => {
    expect(savedInputs(null)).toEqual({ ...BLANK_FIELDS, open: false });
    expect(savedInputs("nonsense")).toEqual({ ...BLANK_FIELDS, open: false });
    expect(
      savedInputs({ open: "yes", k: 3, resolution: "0.05", rMax: "40", centering: "Q", symmetry: "p6mm", cells: { v1: [5, 0, 7], v2: "5", v3: [5, 6], v4: [null, 6, 7] }, form: "gaussian", isotropic: 1 }),
    ).toEqual({ ...BLANK_FIELDS, open: false, resolution: "0.05", rMax: "40", cells: { v4: [null, 6, 7] } });
    // an earlier version's cell does not say which volume it was typed for
    expect(savedInputs({ centering: "F", symmetry: "MMM", lat: [5, 6, 7], form: "oz", isotropic: true, open: true })).toEqual({
      ...BLANK_FIELDS, open: true, centering: "F", symmetry: "mmm", form: "oz", isotropic: true,
    });
  });
});
