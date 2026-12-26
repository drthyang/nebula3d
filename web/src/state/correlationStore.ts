// The correlation-length panel of the 3D-ΔPDF page: whether it is open and
// what its fields hold (correlation/fit.ts reads them). They describe the
// sample (its propagation vector, its cell, the resolution it was measured
// with), so they live in this browser only (localStorage) and go when the
// volume is closed.  The typed cell is not saved: on another file it would place
// the vectors wrong and scale every length, so it lasts while its file is open.

import { create } from "zustand";

import { BLANK_INPUTS, DECAY_FORMS, type CorrelationInputs, type TypedCell } from "../correlation/fit";
import { CENTERINGS } from "../structure/symops";
import { useDatasetStore } from "./datasetStore";
import { presetNamed } from "./laue";
import { resetsWithVolume } from "./volumeReset";

type Fields = Omit<CorrelationInputs, "lat">;

interface CorrelationState extends Fields {
  open: boolean;
  /** The lengths typed, and the file they were typed for (volume id and time written). */
  typed: { file: string; cell: TypedCell } | null;
  setOpen: (open: boolean) => void;
  edit: (patch: Partial<Fields & Pick<CorrelationState, "typed">>) => void;
}

const KEY = "nebula3d.correlation";
type Saved = Fields & { open: boolean };

const text = (v: unknown): string => (typeof v === "string" ? v : "");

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

function load(): Saved {
  try {
    const raw = localStorage.getItem(KEY);
    return savedInputs(raw ? JSON.parse(raw) : null);
  } catch {
    return savedInputs(null);
  }
}

export const useCorrelationStore = create<CorrelationState>((set) => ({
  ...load(),
  typed: null,
  setOpen: (open) => set({ open }),
  edit: (patch) => set(patch),
}));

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
resetsWithVolume(useCorrelationStore, { fresh: () => ({ ...savedInputs(null), typed: null }) });

// Another volume or data folder, or a file loaded over the one of its name: the
// typed cell goes, on whichever page it is picked.
useDatasetStore.subscribe(() => useCorrelationStore.setState({ typed: null }));
