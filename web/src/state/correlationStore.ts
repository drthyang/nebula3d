// The correlation-length panel of the 3D-ΔPDF page: whether it is open and
// what its fields hold (correlation/fit.ts reads them). They describe the
// sample (its propagation vector, its cell, the resolution it was measured
// with), so they live in this browser only (localStorage) and go when the
// volume is closed.  A typed cell is kept under the volume it was typed for:
// on another one it would place the vectors wrong and scale every length.

import { create } from "zustand";

import { BLANK_INPUTS, DECAY_FORMS, type CorrelationInputs, type TypedCell } from "../correlation/fit";
import { CENTERINGS } from "../structure/symops";
import { presetNamed } from "./laue";
import { resetsWithVolume } from "./volumeReset";

/** The panel's fields; the cells typed, by the ΔPDF's volume id. */
export type CorrelationFields = Omit<CorrelationInputs, "lat"> & { cells: Readonly<Record<string, TypedCell>> };

interface CorrelationState extends CorrelationFields {
  open: boolean;
  setOpen: (open: boolean) => void;
  edit: (patch: Partial<Omit<CorrelationFields, "cells">>) => void;
  /** The lengths typed for a volume, null to forget them. */
  setCell: (volumeId: string, cell: TypedCell | null) => void;
}

const KEY = "nebula3d.correlation";
type Saved = CorrelationFields & { open: boolean };
export const BLANK_FIELDS: CorrelationFields = {
  k: "",
  resolution: "",
  rMax: "",
  centering: null,
  symmetry: null,
  cells: {},
  form: BLANK_INPUTS.form,
  isotropic: false,
};
const EMPTY: Saved = { ...BLANK_FIELDS, open: false };

const text = (v: unknown): string => (typeof v === "string" ? v : "");

const isTyped = (cell: unknown): cell is TypedCell =>
  Array.isArray(cell) && cell.length === 3 &&
  cell.every((x) => x === null || (typeof x === "number" && Number.isFinite(x) && x > 0));

/** What storage held, each field checked: an older or edited store gives the blank field. */
export function savedInputs(raw: unknown): Saved {
  const s = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const cells = s.cells && typeof s.cells === "object" ? Object.entries(s.cells).filter(([, c]) => isTyped(c)) : [];
  return {
    open: s.open === true,
    k: text(s.k),
    resolution: text(s.resolution),
    rMax: text(s.rMax),
    centering: CENTERINGS.find((c) => c === s.centering) ?? null,
    symmetry: typeof s.symmetry === "string" ? (presetNamed(s.symmetry)?.[0] ?? null) : null,
    cells: Object.fromEntries(cells),
    form: DECAY_FORMS.find((f) => f === s.form) ?? BLANK_INPUTS.form,
    isotropic: s.isotropic === true,
  };
}

function load(): Saved {
  try {
    const raw = localStorage.getItem(KEY);
    return savedInputs(raw ? JSON.parse(raw) : null);
  } catch {
    return EMPTY;
  }
}

export const useCorrelationStore = create<CorrelationState>((set) => ({
  ...load(),
  setOpen: (open) => set({ open }),
  edit: (patch) => set(patch),
  setCell: (volumeId, cell) =>
    set((s) => {
      const others = Object.entries(s.cells).filter(([id]) => id !== volumeId);
      return { cells: Object.fromEntries(cell ? [...others, [volumeId, cell]] : others) };
    }),
}));

useCorrelationStore.subscribe((s) => {
  const snapshot: Saved = {
    open: s.open,
    k: s.k,
    resolution: s.resolution,
    rMax: s.rMax,
    centering: s.centering,
    symmetry: s.symmetry,
    cells: s.cells,
    form: s.form,
    isotropic: s.isotropic,
  };
  try {
    localStorage.setItem(KEY, JSON.stringify(snapshot));
  } catch {
    /* storage unavailable */
  }
});

// Closing the volume clears the panel's fields (the sample's), here and in storage.
resetsWithVolume(useCorrelationStore, { fresh: () => EMPTY });
