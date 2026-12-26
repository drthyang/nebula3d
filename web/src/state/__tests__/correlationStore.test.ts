// The correlation-length panel's fields (state/correlationStore.ts): blank to
// start, kept across a reload, checked when read back, and cleared when the
// volume is closed.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { BLANK_FIELDS, CELLS_KEY, savedCells, savedInputs, useCorrelationStore } from "../correlationStore";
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

/** What storage holds for the fields; the cells have an entry of their own. */
const BLANK_SAVED = Object.fromEntries(Object.entries(BLANK_FIELDS).filter(([k]) => k !== "cells"));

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
      ...BLANK_SAVED, open: true, k: "1/3 0 0", form: "oz",
    });
    expect(JSON.parse(kept.get(CELLS_KEY)!)).toEqual({ v1: [4, 5, 6.3] });
  });

  it("go when the volume is closed, in storage too", () => {
    const kept = fakeStorage();
    useCorrelationStore.getState().edit({ k: "1/2 0 0", resolution: "0.05", isotropic: true });
    useCorrelationStore.getState().setCell("v1", [4, 5, 6]);
    useCorrelationStore.getState().setOpen(true);
    resetVolumeState();
    expect(fields()).toEqual({ ...BLANK_FIELDS, open: false });
    expect(savedInputs(JSON.parse(kept.get("nebula3d.correlation")!))).toEqual({ ...BLANK_SAVED, open: false });
    expect(kept.has(CELLS_KEY)).toBe(false);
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

describe("two tabs with one storage", () => {
  /** A tab: the store loaded afresh, and the listener it adds for the other tabs' changes. */
  async function tab() {
    let hear: (e: { key: string | null }) => void = () => {};
    vi.stubGlobal("window", { addEventListener: (type: string, on: typeof hear) => void (type === "storage" && (hear = on)) });
    vi.resetModules();
    const { useCorrelationStore: store } = await import("../correlationStore");
    return { store, hear: () => hear({ key: CELLS_KEY }) };
  }
  const kept = (storage: Map<string, string>) => JSON.parse(storage.get(CELLS_KEY) ?? "{}");

  it("a stale one writes back no older cell and brings no cleared one back", async () => {
    const storage = fakeStorage();
    const first = await tab();
    first.store.getState().setCell("v1", [4, 5, 6]);
    first.store.getState().setCell("v2", [7, 7, 7]);
    const stale = await tab();
    expect(stale.store.getState().cells).toEqual({ v1: [4, 5, 6], v2: [7, 7, 7] });

    first.store.getState().setCell("v1", [8, 5, 6]);
    first.store.getState().setCell("v2", null);
    stale.store.getState().edit({ k: "1/2 0 0" });
    stale.store.getState().setOpen(true);
    expect(kept(storage)).toEqual({ v1: [8, 5, 6] });
    expect(stale.store.getState().cellOf("v1")).toEqual([8, 5, 6]); // what the next length is put into
    expect(stale.store.getState().cellOf("v2")).toBeUndefined();
    stale.store.getState().setCell("v3", [9, 9, 9]);
    expect(kept(storage)).toEqual({ v1: [8, 5, 6], v3: [9, 9, 9] });
    expect(stale.store.getState().cells).toEqual(kept(storage));
  });

  it("each shows what the other typed or cleared", async () => {
    fakeStorage();
    const first = await tab();
    const other = await tab();
    first.store.getState().setCell("v1", [4, 5, 6]);
    other.hear();
    expect(other.store.getState().cells).toEqual({ v1: [4, 5, 6] });
    first.store.getState().setCell("v1", null);
    other.hear();
    expect(other.store.getState().cells).toEqual({});
  });
});

describe("what storage held", () => {
  it("is taken field by field, a bad one as its blank", () => {
    expect(savedInputs(null)).toEqual({ ...BLANK_SAVED, open: false });
    expect(savedInputs("nonsense")).toEqual({ ...BLANK_SAVED, open: false });
    expect(
      savedInputs({ open: "yes", k: 3, resolution: "0.05", rMax: "40", centering: "Q", symmetry: "p6mm", form: "gaussian", isotropic: 1 }),
    ).toEqual({ ...BLANK_SAVED, open: false, resolution: "0.05", rMax: "40" });
    expect(savedCells({ v1: [5, 0, 7], v2: "5", v3: [5, 6], v4: [null, 6, 7] })).toEqual({ v4: [null, 6, 7] });
    expect(savedCells("nonsense")).toEqual({});
    // an earlier version's cell does not say which volume it was typed for
    expect(savedInputs({ centering: "F", symmetry: "MMM", lat: [5, 6, 7], form: "oz", isotropic: true, open: true })).toEqual({
      ...BLANK_SAVED, open: true, centering: "F", symmetry: "mmm", form: "oz", isotropic: true,
    });
  });
});
