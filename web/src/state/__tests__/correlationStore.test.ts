// The correlation-length panel's fields (state/correlationStore.ts): blank to
// start, kept across a reload, checked when read back, and cleared when the
// volume is closed.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { BLANK_INPUTS } from "../../correlation/fit";
import { savedInputs, useCorrelationStore } from "../correlationStore";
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
  const { open, k, resolution, rMax, centering, symmetry, lat, form, isotropic } = useCorrelationStore.getState();
  return { open, k, resolution, rMax, centering, symmetry, lat, form, isotropic };
};

describe("the panel's fields", () => {
  it("start blank, with the panel closed", () => {
    expect(fields()).toEqual({ ...BLANK_INPUTS, open: false });
  });

  it("are written to storage as they change", () => {
    const kept = fakeStorage();
    useCorrelationStore.getState().edit({ k: "1/3 0 0", lat: [4, 5, 6.3], form: "oz" });
    useCorrelationStore.getState().setOpen(true);
    expect(savedInputs(JSON.parse(kept.get("nebula3d.correlation")!))).toEqual({
      ...BLANK_INPUTS, open: true, k: "1/3 0 0", lat: [4, 5, 6.3], form: "oz",
    });
  });

  it("go when the volume is closed, in storage too", () => {
    const kept = fakeStorage();
    useCorrelationStore.getState().edit({ k: "1/2 0 0", resolution: "0.05", isotropic: true });
    useCorrelationStore.getState().setOpen(true);
    resetVolumeState();
    expect(fields()).toEqual({ ...BLANK_INPUTS, open: false });
    expect(savedInputs(JSON.parse(kept.get("nebula3d.correlation")!))).toEqual({ ...BLANK_INPUTS, open: false });
  });
});

describe("what storage held", () => {
  it("is taken field by field, a bad one as its blank", () => {
    expect(savedInputs(null)).toEqual({ ...BLANK_INPUTS, open: false });
    expect(savedInputs("nonsense")).toEqual({ ...BLANK_INPUTS, open: false });
    expect(
      savedInputs({ open: "yes", k: 3, resolution: "0.05", rMax: "40", centering: "Q", symmetry: "p6mm", lat: [5, 0, 7], form: "gaussian", isotropic: 1 }),
    ).toEqual({ ...BLANK_INPUTS, open: false, resolution: "0.05", rMax: "40" });
    expect(savedInputs({ centering: "F", symmetry: "MMM", lat: [5, 6, 7], form: "oz", isotropic: true, open: true })).toEqual({
      ...BLANK_INPUTS, open: true, centering: "F", symmetry: "mmm", lat: [5, 6, 7], form: "oz", isotropic: true,
    });
  });
});
