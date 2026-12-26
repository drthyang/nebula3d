// The correlation-length panel of the 3D-ΔPDF page: whether it is open and
// what its fields hold (correlation/fit.ts reads them). They describe the
// sample (its propagation vector, its cell, the resolution it was measured
// with), so they live in this browser only (localStorage) and go when the
// volume is closed.  A typed cell is kept under the file it was typed for
// (cellKey): on another one it would place the vectors wrong and scale every
// length.  The cells have an entry of their own in storage, read again before
// each change, so a second tab writes back none it did not type.

import { create } from "zustand";

import { BLANK_INPUTS, DECAY_FORMS, type CorrelationInputs, type TypedCell } from "../correlation/fit";
import { CENTERINGS } from "../structure/symops";
import { presetNamed } from "./laue";
import { clearsWithVolume, resetsWithVolume } from "./volumeReset";

type Cells = Readonly<Record<string, TypedCell>>;

/** The panel's fields; the cells typed, by the file each was typed for (cellKey). */
export type CorrelationFields = Omit<CorrelationInputs, "lat"> & { cells: Cells };

/**
 * The file a cell is typed for: its data folder (two folders can each hold a
 * "sample"), its volume id, and the lengths it records, null without a unit
 * cell: a file that comes to record its own shows that one.
 */
export const cellKey = (folder: string, volumeId: string, own: TypedCell | null): string => JSON.stringify([folder, volumeId, own]);

/** The browser build's data folder: a constant, so a load forgets what was typed under its name (forgetCells). */
export const IN_BROWSER = "in-browser (Pyodide)";

interface CorrelationState extends CorrelationFields {
  open: boolean;
  setOpen: (open: boolean) => void;
  edit: (patch: Partial<Omit<CorrelationFields, "cells">>) => void;
  /** The lengths typed for a file (cellKey) as they now are, whichever tab they were typed in. */
  cellOf: (key: string) => TypedCell | undefined;
  /** The lengths typed for a file, null to forget them. */
  setCell: (key: string, cell: TypedCell | null) => void;
}

const KEY = "nebula3d.correlation";
export const CELLS_KEY = "nebula3d.correlation.cells";
type Saved = Omit<CorrelationFields, "cells"> & { open: boolean };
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
const EMPTY = { ...BLANK_FIELDS, open: false };

const text = (v: unknown): string => (typeof v === "string" ? v : "");

const isTyped = (cell: unknown): cell is TypedCell =>
  Array.isArray(cell) && cell.length === 3 &&
  cell.every((x) => x === null || (typeof x === "number" && Number.isFinite(x) && x > 0));

/** What storage held, each field checked: an older or edited store gives the blank field. */
export function savedInputs(raw: unknown): Saved {
  const s = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  return {
    open: s.open === true,
    k: text(s.k),
    resolution: text(s.resolution),
    rMax: text(s.rMax),
    centering: CENTERINGS.find((c) => c === s.centering) ?? null,
    symmetry: typeof s.symmetry === "string" ? (presetNamed(s.symmetry)?.[0] ?? null) : null,
    form: DECAY_FORMS.find((f) => f === s.form) ?? BLANK_INPUTS.form,
    isotropic: s.isotropic === true,
  };
}

/** The cells storage held, those that are lengths. */
export const savedCells = (raw: unknown): Cells =>
  raw && typeof raw === "object" ? Object.fromEntries(Object.entries(raw).filter(([, c]) => isTyped(c))) : {};

/** The cells in storage now; undefined without a storage. */
function storedCells(): Cells | undefined {
  try {
    return savedCells(JSON.parse(localStorage.getItem(CELLS_KEY) ?? "null"));
  } catch {
    return undefined;
  }
}

function load(): Saved {
  try {
    const raw = localStorage.getItem(KEY);
    return savedInputs(raw ? JSON.parse(raw) : null);
  } catch {
    return EMPTY;
  }
}

export const useCorrelationStore = create<CorrelationState>((set, get) => ({
  ...load(),
  cells: storedCells() ?? {},
  setOpen: (open) => set({ open }),
  edit: (patch) => set(patch),
  cellOf: (key) => (storedCells() ?? get().cells)[key],
  setCell: (key, cell) => {
    const others = Object.entries(storedCells() ?? get().cells).filter(([k]) => k !== key);
    const cells = Object.fromEntries(cell ? [...others, [key, cell]] : others);
    try {
      localStorage.setItem(CELLS_KEY, JSON.stringify(cells));
    } catch {
      /* storage unavailable */
    }
    set({ cells });
  },
}));

/** A file loaded in the browser build takes its name from the one before it: the cells typed for that one go. */
export function forgetCells(datasetId: string): void {
  const { cells, setCell } = useCorrelationStore.getState();
  for (const key of Object.keys(storedCells() ?? cells)) {
    if (key.startsWith(JSON.stringify([IN_BROWSER, `${datasetId}.`]).slice(0, -2))) setCell(key, null);
  }
}

// A cell typed or cleared in another tab.
if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  window.addEventListener("storage", (e) => {
    if (e.key === CELLS_KEY || e.key === null) useCorrelationStore.setState({ cells: storedCells() ?? {} });
  });
}

useCorrelationStore.subscribe((s) => {
  const snapshot: Saved = {
    open: s.open,
    k: s.k,
    resolution: s.resolution,
    rMax: s.rMax,
    centering: s.centering,
    symmetry: s.symmetry,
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
clearsWithVolume(() => {
  try {
    localStorage.removeItem(CELLS_KEY);
  } catch {
    /* storage unavailable */
  }
});
