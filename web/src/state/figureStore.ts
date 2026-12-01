// The Figure page's state (web/src/figure/). Two parts, kept apart:
//
//   style — how a figure looks and is laid out (figure/style.ts): a preference,
//           remembered in this browser and saved by name;
//   the figure itself — which volume, which cut, the region shown, the colour
//           limits and the words on it: the volume's, gone when it closes.
//
// What belongs to one dataset is keyed by it (figureKey), so switching the
// dataset in the sidebar and back finds each figure as it was left. The words
// typed on a figure and its tick steps are keyed by its plane too: a name or a
// title typed for one figure never stands on another's data or axes.

import { create } from "zustand";

import type { VolumeKind } from "../api/types";
import type { Levels } from "../components/colorScale";
import type { PlaneId, Region } from "../figure/geometry";
import type { TickSteps } from "../figure/layout";
import { keepStyle, openingStyle } from "../figure/saved";
import type { FigureStyle } from "../figure/style";
import { resetsWithVolume } from "./volumeReset";

export type FigureTab = "info" | "slice" | "visual" | "layout";

/** What a figure's owner typed; null: the automatic words, "": none. */
export interface TypedWords {
  x: string | null;
  y: string | null;
  bar: string | null;
  title: string | null;
  panel: string;
}

export const NO_WORDS: TypedWords = { x: null, y: null, bar: null, title: null, panel: "" };
export const NO_STEPS: TickSteps = { x: null, y: null };

/** The key of what belongs to one dataset's figure of one kind and plane (or of one stage). */
export const figureKey = (datasetId: string, ...parts: string[]): string => [datasetId, ...parts].join("|");

interface FigureState {
  tab: FigureTab;
  style: FigureStyle;
  help: boolean; // the controls listed under the figure
  stage: string | null; // the volume: a stage's name; null: the last there is
  plane: Record<VolumeKind, PlaneId>;
  swap: boolean; // the two in-plane axes exchanged
  interp: boolean; // reciprocal volumes: a cut between two grid planes, interpolated
  cuts: Record<string, number>; // per dataset, kind and plane
  regions: Record<string, Region>; // per dataset, kind, plane and swap; absent: the fitted one
  levels: Record<string, Levels>; // per dataset and stage; absent: Auto
  words: Record<string, TypedWords>; // as the regions; absent: the automatic ones
  steps: Record<string, TickSteps>; // as the regions; absent: by the room there is
  setTab: (t: FigureTab) => void;
  setHelp: (b: boolean) => void;
  setStyle: (change: Partial<FigureStyle> | ((s: FigureStyle) => FigureStyle)) => void;
  setStage: (s: string) => void;
  setPlane: (kind: VolumeKind, p: PlaneId) => void;
  setSwap: (b: boolean) => void;
  setInterp: (b: boolean) => void;
  setCut: (key: string, v: number) => void;
  setRegion: (key: string, r: Region | null) => void;
  setLevels: (key: string, l: Levels | null) => void;
  setWords: (key: string, change: Partial<TypedWords>) => void;
  setSteps: (key: string, change: Partial<TickSteps>) => void;
}

const without = <T,>(all: Record<string, T>, key: string, value: T | null): Record<string, T> => {
  const next = { ...all };
  if (value === null) delete next[key];
  else next[key] = value;
  return next;
};

export const useFigureStore = create<FigureState>((set) => ({
  tab: "slice",
  style: openingStyle(),
  help: true,
  stage: null,
  plane: { hkl: "hk0", delta_pdf: "xy" },
  swap: false,
  interp: false,
  cuts: {},
  regions: {},
  levels: {},
  words: {},
  steps: {},
  setTab: (tab) => set({ tab }),
  setHelp: (help) => set({ help }),
  setStyle: (change) =>
    set((s) => {
      const style = typeof change === "function" ? change(s.style) : { ...s.style, ...change };
      keepStyle(style);
      return { style };
    }),
  setStage: (stage) => set({ stage }),
  setPlane: (kind, p) => set((s) => ({ plane: { ...s.plane, [kind]: p } })),
  setSwap: (swap) => set({ swap }),
  setInterp: (interp) => set({ interp }),
  setCut: (key, v) => set((s) => ({ cuts: { ...s.cuts, [key]: v } })),
  setRegion: (key, r) => set((s) => ({ regions: without(s.regions, key, r) })),
  setLevels: (key, l) => set((s) => ({ levels: without(s.levels, key, l) })),
  setWords: (key, change) => set((s) => ({ words: { ...s.words, [key]: { ...(s.words[key] ?? NO_WORDS), ...change } } })),
  setSteps: (key, change) => set((s) => ({ steps: { ...s.steps, [key]: { ...(s.steps[key] ?? NO_STEPS), ...change } } })),
}));

// Closing the volume: the figure goes, its look and layout stay.
resetsWithVolume(useFigureStore, { keep: ["style", "tab", "help"] });
