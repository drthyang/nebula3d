// Shared view state for the reciprocal-space views (zustand).  The cleanup page
// and the Q–R page both read it, so their plane, cut, colour scale and zoom
// stay in step.

import { create } from "zustand";

import { resetsWithVolume } from "./volumeReset";
import type { ScaleKind } from "../components/colorScale";
import type { Viewport } from "../components/viewport";

export type FixedAxis = "H" | "K" | "L";
export type RealAxis = "X" | "Y" | "Z";

// Which fixed axis maps to which Mantid plane alias (cut perpendicular to it).
export const AXIS_TO_PLANE: Record<FixedAxis, string> = {
  H: "0kl",
  K: "h0l",
  L: "hk0",
};

export const REAL_AXIS_TO_PLANE: Record<RealAxis, string> = {
  X: "yz",
  Y: "zx",
  Z: "xy",
};

export const AXIS_INDEX: Record<FixedAxis, 0 | 1 | 2> = { H: 0, K: 1, L: 2 };
export const REAL_AXIS_INDEX: Record<RealAxis, 0 | 1 | 2> = { X: 0, Y: 1, Z: 2 };

// The real-space axis along the same direction as a reciprocal one (a* ∥ x, …),
// so a Q plane and an R plane with these fixed axes have the same orientation.
export const Q_TO_R_AXIS: Record<FixedAxis, RealAxis> = { H: "X", K: "Y", L: "Z" };
export const R_TO_Q_AXIS: Record<RealAxis, FixedAxis> = { X: "H", Y: "K", Z: "L" };

/** Colour limits the user set, tagged with the dataset they were set on. */
export interface ManualLevels {
  lo: number;
  hi: number;
  dataset: string;
}

/** A cut another part of the console asked the cleanup page to open. */
export interface CutFocus {
  axis: FixedAxis;
  value: number; // r.l.u. along the fixed axis
}

interface ViewerState {
  fixedAxis: FixedAxis;
  cutIndex: number; // index along the fixed axis
  // Applied (and cleared) by the cleanup page once its axis metadata is in,
  // in place of centring the cut — the assistant's "show in viewer".
  focus: CutFocus | null;
  // Applied (and cleared) by the Bragg page: select the fitted peak nearest
  // this HKL — the assistant pointing at a peak.
  peakFocus: [number, number, number] | null;
  scale: ScaleKind;
  levels: ManualLevels | null; // null → Auto
  scaleRef: string; // cleanup: the stage that sets the shared scale, or "panel"
  // cleanup: the stage output a shown mark rests on, whose view takes its own
  // Auto scale (where what the mark marks stands out); the other views keep the
  // shared scale, which the mark's would saturate (a punch residual's 0–0.24
  // on the raw views). Cleared when the user picks the scale.
  markScale: string | null;
  views: Record<string, Viewport>; // per plane, in Å⁻¹; absent → the whole slice
  colormap: string;
  divColormap: string;
  // The Bragg page's peak tiles keep their own scale and limits: a window about
  // one peak spans other values than a whole slice.  The limits are fractions
  // of the selected peak's Auto vmax (components/braggView.ts); null → Auto.
  // The scale opens on asinh (the NeXus Viewer's default): on a linear scale
  // Auto's vmax, well under the peak, leaves a saturated dot on black.
  braggScale: ScaleKind;
  braggLevels: { lo: number; hi: number } | null;
  setFixedAxis: (a: FixedAxis) => void;
  setCutIndex: (i: number) => void;
  setFocus: (f: CutFocus | null) => void;
  setPeakFocus: (hkl: [number, number, number] | null) => void;
  setScale: (s: ScaleKind) => void;
  setLevels: (l: ManualLevels | null) => void;
  setScaleRef: (r: string) => void;
  setMarkScale: (stage: string | null) => void;
  setView: (plane: string, v: Viewport | null) => void;
  setColormap: (c: string) => void;
  setDivColormap: (c: string) => void;
  setBraggScale: (s: ScaleKind) => void;
  setBraggLevels: (l: { lo: number; hi: number } | null) => void;
}

export const useViewerStore = create<ViewerState>((set) => ({
  fixedAxis: "H",
  cutIndex: 0,
  focus: null,
  peakFocus: null,
  scale: "lin",
  levels: null,
  scaleRef: "flattened",
  markScale: null,
  views: {},
  colormap: "inferno",
  divColormap: "RdBu_r",
  braggScale: "asinh",
  braggLevels: null,
  setFixedAxis: (fixedAxis) => set({ fixedAxis }),
  setCutIndex: (cutIndex) => set({ cutIndex }),
  setFocus: (focus) => set({ focus }),
  setPeakFocus: (peakFocus) => set({ peakFocus }),
  setScale: (scale) => set({ scale }),
  setLevels: (levels) => set({ levels }),
  setScaleRef: (scaleRef) => set({ scaleRef, markScale: null }),
  setMarkScale: (markScale) => set({ markScale }),
  setView: (plane, v) =>
    set((s) => {
      const views = { ...s.views };
      if (v) views[plane] = v;
      else delete views[plane];
      return { views };
    }),
  setColormap: (colormap) => set({ colormap }),
  setDivColormap: (divColormap) => set({ divColormap }),
  setBraggScale: (braggScale) => set({ braggScale }),
  setBraggLevels: (braggLevels) => set({ braggLevels }),
}));

// Closing the volume: the cuts, views and colour limits go; the colour maps
// and scale kinds are preferences, and stay.
resetsWithVolume(useViewerStore, { keep: ["colormap", "divColormap", "scale", "braggScale"] });
