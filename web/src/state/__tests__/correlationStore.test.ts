// The correlation-length panel's fields (state/correlationStore.ts): blank to
// start, kept across a reload, checked when read back, and cleared when the
// volume is closed.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { BLANK_INPUTS } from "../../correlation/fit";
import { savedInputs, useCorrelationStore } from "../correlationStore";
import { useDatasetStore } from "../datasetStore";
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

/** Every field but the cell, which is not saved. */
const BLANK = Object.fromEntries(Object.entries(BLANK_INPUTS).filter(([k]) => k !== "lat"));

const fields = () => {
  const { open, k, resolution, rMax, centering, symmetry, typed, form, isotropic } = useCorrelationStore.getState();
  return { open, k, resolution, rMax, centering, symmetry, typed, form, isotropic };
};

describe("the panel's fields", () => {
  it("start blank, with the panel closed", () => {
    expect(fields()).toEqual({ ...BLANK, open: false, typed: null });
  });

  it("are written to storage as they change", () => {
    const kept = fakeStorage();
    useCorrelationStore.getState().edit({ k: "1/3 0 0", form: "oz" });
    useCorrelationStore.getState().setOpen(true);
    expect(savedInputs(JSON.parse(kept.get("nebula3d.correlation")!))).toEqual({
      ...BLANK, open: true, k: "1/3 0 0", form: "oz",
    });
  });

  it("go when the volume is closed, in storage too", () => {
    const kept = fakeStorage();
    useCorrelationStore.getState().edit({ k: "1/2 0 0", resolution: "0.05", isotropic: true });
    useCorrelationStore.getState().setOpen(true);
    resetVolumeState();
    expect(fields()).toEqual({ ...BLANK, open: false, typed: null });
    expect(savedInputs(JSON.parse(kept.get("nebula3d.correlation")!))).toEqual({ ...BLANK, open: false });
  });
});

describe("a typed cell", () => {
  const typed = { file: "v1", cell: [4.25, 5, null] };
  const type = () => useCorrelationStore.getState().edit({ typed });
  const { setDataset, resetDataset } = useDatasetStore.getState();

  it("lasts while its volume is open, whatever else changes in the panel", () => {
    setDataset("v1");
    type();
    useCorrelationStore.getState().edit({ k: "1/2 0 0" });
    useCorrelationStore.getState().setOpen(false);
    expect(fields().typed).toEqual(typed);
  });

  it.each([
    ["another volume, and back", () => (setDataset("v2"), setDataset("v1"))],
    ["a file loaded over the one of its name", () => setDataset("v1")],
    ["another data folder", resetDataset],
    ["closing the volume", resetVolumeState],
  ])("goes with %s", (_, happen) => {
    setDataset("v1");
    type();
    happen();
    expect(fields().typed).toBeNull();
  });

  /** A tab: the stores loaded afresh. */
  async function tab() {
    vi.resetModules();
    return (await import("../correlationStore")).useCorrelationStore;
  }

  it("is not saved: nothing of it in storage, none after a reload or in another tab", async () => {
    const kept = fakeStorage();
    const first = await tab();
    first.getState().edit({ typed, k: "1/2 0 0" });
    expect([...kept.values()].join()).not.toMatch(/4\.25|typed|lat/);
    const again = await tab();
    expect([again.getState().k, again.getState().typed]).toEqual(["1/2 0 0", null]);
    again.getState().edit({ typed: { file: "v2", cell: [7, 7, 7] } });
    expect(first.getState().typed).toEqual(typed);
  });

  it("an earlier version stored is not read, and dropped at the first change", async () => {
    const kept = fakeStorage();
    kept.set("nebula3d.correlation", JSON.stringify({ k: "1/2 0 0", lat: [4, 5, 6] }));
    const store = await tab();
    expect([store.getState().k, store.getState().typed]).toEqual(["1/2 0 0", null]);
    expect("lat" in store.getState()).toBe(false);
    store.getState().setOpen(true);
    expect(kept.get("nebula3d.correlation")).not.toContain("lat");
  });

  it("does not depend on storage: full, or off", async () => {
    const refuse = () => { throw new Error("storage"); };
    for (const getItem of [() => null, refuse]) {
      vi.stubGlobal("localStorage", { getItem, setItem: refuse, removeItem: refuse });
      const store = await tab();
      store.getState().edit({ typed });
      expect(store.getState().typed).toEqual(typed);
    }
  });
});

describe("what storage held", () => {
  it("is taken field by field, a bad one as its blank", () => {
    expect(savedInputs(null)).toEqual({ ...BLANK, open: false });
    expect(savedInputs("nonsense")).toEqual({ ...BLANK, open: false });
    expect(
      savedInputs({ open: "yes", k: 3, resolution: "0.05", rMax: "40", centering: "Q", symmetry: "p6mm", form: "gaussian", isotropic: 1 }),
    ).toEqual({ ...BLANK, open: false, resolution: "0.05", rMax: "40" });
    // an earlier version's cell is not read
    expect(savedInputs({ centering: "F", symmetry: "MMM", lat: [5, 6, 7], form: "oz", isotropic: true, open: true })).toEqual({
      ...BLANK, open: true, centering: "F", symmetry: "mmm", form: "oz", isotropic: true,
    });
  });
});
