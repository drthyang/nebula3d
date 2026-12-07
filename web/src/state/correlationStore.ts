// The correlation-length panel of the 3D-ΔPDF page: whether it is open and
// what its fields hold (correlation/fit.ts reads them). They describe the
// sample (its propagation vector, its cell, the resolution it was measured
// with), so they live in this browser only (localStorage) and go when the
// volume is closed.

import { create } from "zustand";

import { BLANK_INPUTS, DECAY_FORMS, type CorrelationInputs } from "../correlation/fit";
import { CENTERINGS } from "../structure/symops";
import { presetNamed } from "./laue";
import { resetsWithVolume } from "./volumeReset";

interface CorrelationState extends CorrelationInputs {
  open: boolean;
  setOpen: (open: boolean) => void;
  edit: (patch: Partial<CorrelationInputs>) => void;
}

const KEY = "nebula3d.correlation";
type Saved = CorrelationInputs & { open: boolean };
const EMPTY: Saved = { ...BLANK_INPUTS, open: false };

const text = (v: unknown): string => (typeof v === "string" ? v : "");

/** What storage held, each field checked: an older or edited store gives the blank field. */
export function savedInputs(raw: unknown): Saved {
  const s = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const lat = s.lat;
  const lengths =
    Array.isArray(lat) && lat.length === 3 && lat.every((x) => typeof x === "number" && Number.isFinite(x) && x > 0);
  return {
    open: s.open === true,
    k: text(s.k),
    resolution: text(s.resolution),
    rMax: text(s.rMax),
    centering: CENTERINGS.find((c) => c === s.centering) ?? null,
    symmetry: typeof s.symmetry === "string" ? (presetNamed(s.symmetry)?.[0] ?? null) : null,
    lat: lengths ? (lat as [number, number, number]) : null,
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
}));

useCorrelationStore.subscribe((s) => {
  const snapshot: Saved = {
    open: s.open,
    k: s.k,
    resolution: s.resolution,
    rMax: s.rMax,
    centering: s.centering,
    symmetry: s.symmetry,
    lat: s.lat,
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
