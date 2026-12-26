// The regions the NEBULA Pilot has marked in the slice views (Linear THY-44):
// each a box, an ellipsoid or a few points in a volume's coordinates
// (components/regionMark.ts), on the stage output it was found in, with a
// short label, the tool steps it rests on, and where the console was moved to
// show it (state/marks.ts plans and shows a mark; the slice views draw them,
// components/RegionMarks.tsx; the Pilot panel lists them, MarksList.tsx).
//
// In a module-scoped store, so marks outlive the page and the panel; kept in
// sessionStorage like the conversation (chatStore.ts), so a reload keeps
// them, and saved in a session file (state/session.ts). What either brings
// back is read mark by mark and checked (readMarks): a file can hold anything.

import { create } from "zustand";

import { resetsWithVolume } from "./volumeReset";
import { NO_CELL_LENGTH_UNIT, pageLength } from "../components/lengthUnit";
import { regionProblem, type Frame, type MarkRegion, type Vec3 } from "../components/regionMark";
import type { Bounds, Viewport } from "../components/viewport";
import type { FixedAxis } from "./viewerStore";

/** Where a mark is drawn: the raw volume or a cleanup stage's output (reciprocal space), or the 3D-ΔPDF. */
export const MARK_WHERE = ["raw", "rings", "punch", "backfill", "flatten", "pdf"] as const;
export type MarkWhere = (typeof MARK_WHERE)[number];

/** The stage output each `where` is drawn on, as the dataset lists it. */
export const WHERE_OUTPUT: Record<MarkWhere, string> = {
  raw: "raw",
  rings: "ringremoved",
  punch: "braggpunched",
  backfill: "backfilled",
  flatten: "flattened",
  pdf: "delta_pdf",
};

/** The reciprocal-space outputs in the cleanup page's order, by the `where` that names each. */
export const CLEANUP_WHERE: readonly MarkWhere[] = ["raw", "rings", "punch", "backfill", "flatten"];

export const isReciprocal = (where: MarkWhere): boolean => where !== "pdf";

/** Each `where` by its view's own name (ReciprocalViewer's STAGE_LABELS, and the ΔPDF page's). */
export const WHERE_LABEL: Record<MarkWhere, string> = {
  raw: "Raw",
  rings: "Ring-removed",
  punch: "Bragg-punched",
  backfill: "Backfilled",
  flatten: "Background-corrected",
  pdf: "3D-ΔPDF",
};

const sig3 = (x: number) => String(Number(x.toPrecision(3)) + 0);
const vecText = (v: readonly number[]) => `(${v.map(sig3).join(", ")})`;

/** A region in words, for the user (the Pilot panel's list); `unit`, a mark's own (Mark.unit). */
export function regionText(region: MarkRegion, where: MarkWhere, unitOf?: Mark["unit"]): string {
  const unit = isReciprocal(where) ? "r.l.u." : unitOf ? `in units of ${unitOf}` : "Å";
  if (region.shape === "points") return `${region.points.length} point${region.points.length === 1 ? "" : "s"}: ${region.points.map(vecText).join(" ")} ${unit}`;
  return `${region.shape === "box" ? "Box" : "Ellipsoid"} at ${vecText(region.center)} ${unit}, half-widths ${vecText(region.half)}`;
}

export const DPDF_MARK_PLANES = ["xy", "xz", "yz"] as const;
export type DpdfMarkPlane = (typeof DPDF_MARK_PLANES)[number];

/**
 * Where the console goes to show a mark: the page, its cuts, and how each
 * view it is drawn on frames it (regionMark.ts Frame: framed against the
 * view as it is when the mark is shown).
 */
export type MarkView =
  | { page: "cleanup"; axis: FixedAxis; value: number; frame: Frame } // the plane cut along `axis` at `value` r.l.u.
  | { page: "dpdf"; index: Vec3; frames: Partial<Record<DpdfMarkPlane, Frame>> }; // the x, y, z cut indices

export interface Mark {
  id: string; // "M1", "M2", … in the order they were made
  datasetId: string;
  where: MarkWhere;
  region: MarkRegion; // as the volume holds it (clipped)
  unit?: typeof NO_CELL_LENGTH_UNIT; // on a ΔPDF without a unit cell; absent: r.l.u., or Å on the ΔPDF
  label: string;
  evidence: string[]; // the tool steps it rests on, as cited
  created: string; // ISO time
  view: MarkView;
  hidden?: true; // hidden by the user
}

/** A label's longest length; a longer one is cut short with an ellipsis. */
export const MAX_LABEL = 48;

/** A label as a mark keeps it: one line, trimmed, at most MAX_LABEL characters. */
export function shortLabel(text: string): string {
  const one = text.replace(/\s+/g, " ").trim();
  return one.length <= MAX_LABEL ? one : `${one.slice(0, MAX_LABEL - 1).trimEnd()}…`;
}

// ---------------------------------------------------------------- reading

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const isStr = (v: unknown): v is string => typeof v === "string";
const vec3 = (v: unknown): Vec3 | null => (Array.isArray(v) && v.length === 3 && v.every(isNum) ? ([v[0], v[1], v[2]] as Vec3) : null);
const viewport = (v: unknown): Viewport | null =>
  isObj(v) && isNum(v.cx) && isNum(v.cy) && isNum(v.half) && v.half > 0 ? { cx: v.cx, cy: v.cy, half: v.half } : null;
const bounds = (v: unknown): Bounds | null =>
  isObj(v) && isNum(v.x0) && isNum(v.x1) && isNum(v.y0) && isNum(v.y1) && v.x0 <= v.x1 && v.y0 <= v.y1 ? { x0: v.x0, x1: v.x1, y0: v.y0, y1: v.y1 } : null;
function frame(v: unknown): Frame | null {
  if (!isObj(v)) return null;
  const target = bounds(v.target), data = bounds(v.data), fit = viewport(v.fit);
  if (!target || !data || !fit || !isNum(v.minHalf) || !isNum(v.maxHalf) || !(v.minHalf > 0) || !(v.maxHalf >= v.minHalf)) return null;
  return { target, fit, data, minHalf: v.minHalf, maxHalf: v.maxHalf };
}

function readRegion(v: unknown): MarkRegion | null {
  if (!isObj(v)) return null;
  let region: MarkRegion | null = null;
  if (v.shape === "points" && Array.isArray(v.points)) {
    const points = v.points.map(vec3);
    if (points.every((p): p is Vec3 => p !== null)) region = { shape: "points", points };
  } else if (v.shape === "box" || v.shape === "ellipsoid") {
    const center = vec3(v.center), half = vec3(v.half);
    if (center && half) region = { shape: v.shape, center, half };
  }
  return region && !regionProblem(region) ? region : null;
}

function readView(v: unknown): MarkView | null {
  if (!isObj(v)) return null;
  if (v.page === "cleanup") {
    const f = frame(v.frame);
    if (!(v.axis === "H" || v.axis === "K" || v.axis === "L") || !isNum(v.value) || !f) return null;
    return { page: "cleanup", axis: v.axis, value: v.value, frame: f };
  }
  if (v.page === "dpdf") {
    const index = vec3(v.index);
    if (!index || !index.every((i) => Number.isInteger(i) && i >= 0)) return null;
    const frames: Partial<Record<DpdfMarkPlane, Frame>> = {};
    if (isObj(v.frames)) {
      for (const p of DPDF_MARK_PLANES) {
        const f = frame(v.frames[p]);
        if (f) frames[p] = f;
      }
    }
    return { page: "dpdf", index, frames };
  }
  return null;
}

/** One mark read from a file or storage, rebuilt from the keys it has; null when any part is not of its type. */
export function readMark(v: unknown): Mark | null {
  if (!isObj(v) || !isStr(v.id) || !/^M\d+$/.test(v.id) || !isStr(v.datasetId) || !isStr(v.label)) return null;
  if (!isStr(v.where) || !(MARK_WHERE as readonly string[]).includes(v.where)) return null;
  const region = readRegion(v.region);
  const view = readView(v.view);
  if (!region || !view || (view.page === "dpdf") !== (v.where === "pdf")) return null;
  return {
    id: v.id,
    datasetId: v.datasetId,
    where: v.where as MarkWhere,
    region,
    ...(v.where === "pdf" && v.unit === NO_CELL_LENGTH_UNIT ? { unit: NO_CELL_LENGTH_UNIT } : {}),
    label: shortLabel(v.label),
    evidence: Array.isArray(v.evidence) ? v.evidence.filter(isStr) : [],
    created: isStr(v.created) ? v.created : "",
    view,
    ...(v.hidden === true ? { hidden: true as const } : {}),
  };
}

/** The well-formed marks of a list, each id once (the first). */
export function readMarks(v: unknown): Mark[] {
  if (!Array.isArray(v)) return [];
  const seen = new Set<string>();
  return v.flatMap((x) => {
    const m = readMark(x);
    if (!m || seen.has(m.id)) return [];
    seen.add(m.id);
    return [m];
  });
}

const numberOf = (id: string): number => Number(id.slice(1));

// ---------------------------------------------------------------- the store

/** A layout change for a page to apply once it is mounted (and clear): the cleanup page's primary view, a mark's stage. */
export interface LayoutRequest {
  page: "cleanup";
  primary: string;
}

interface MarkState {
  marks: Mark[];
  showAll: boolean; // the panel's Hide all / Show all; a hidden mark stays hidden either way
  next: number; // the next mark's number: never reused in a session, so "M2" in the transcript names one mark
  layoutRequest: LayoutRequest | null;
  // The mark shown last (showMark), numbered so that showing the same mark
  // again is a new request: the dock scrolls its outlined view into sight.
  revealed: { id: string; seq: number } | null;
  add: (mark: Omit<Mark, "id">) => Mark;
  toggle: (id: string) => void;
  reveal: (id: string) => void; // shown again, the marks with it, and its view brought into sight
  remove: (id: string) => void;
  clear: (datasetId: string) => void;
  // Every mark, on every dataset, gone with the conversation that made them
  // (the chat's Clear, llm/session.ts clearConversation), and the marks shown
  // again for the next one's. The numbers go on: "M1" never names two marks
  // in a session.
  clearAll: () => void;
  setShowAll: (show: boolean) => void;
  setLayoutRequest: (r: LayoutRequest | null) => void;
  // Replace the marks with a saved session's (state/session.ts): only its
  // well-formed ones, numbered on after them.
  restore: (saved: unknown) => void;
}

const MARKS_KEY = "nebula3d.marks.v1";

// No marks: the state without any saved, and after Close.
const NO_MARKS = { marks: [] as Mark[], next: 1, showAll: true };

function load(): { marks: Mark[]; next: number; showAll: boolean } {
  try {
    const saved: unknown = JSON.parse(sessionStorage.getItem(MARKS_KEY) ?? "null");
    if (!isObj(saved)) return { ...NO_MARKS };
    const marks = readMarks(saved.marks);
    const top = marks.reduce((n, m) => Math.max(n, numberOf(m.id)), 0);
    return {
      marks,
      next: Math.max(top + 1, Number.isInteger(saved.next) ? (saved.next as number) : 1),
      showAll: saved.showAll !== false,
    };
  } catch {
    return { ...NO_MARKS }; // no storage (private mode, tests)
  }
}

const loaded = load();

export const useMarkStore = create<MarkState>((set, get) => ({
  marks: loaded.marks,
  showAll: loaded.showAll,
  next: loaded.next,
  layoutRequest: null,
  revealed: null,
  add: (fields) => {
    const mark: Mark = { ...fields, id: `M${get().next}` };
    set((s) => ({ marks: [...s.marks, mark], next: s.next + 1 }));
    return mark;
  },
  toggle: (id) => set((s) => ({ marks: s.marks.map((m) => (m.id !== id ? m : m.hidden ? withoutHidden(m) : { ...m, hidden: true })) })),
  reveal: (id) =>
    set((s) => ({
      showAll: true,
      marks: s.marks.map((m) => (m.id === id && m.hidden ? withoutHidden(m) : m)),
      revealed: { id, seq: (s.revealed?.seq ?? 0) + 1 },
    })),
  remove: (id) => set((s) => ({ marks: s.marks.filter((m) => m.id !== id) })),
  clear: (datasetId) => set((s) => ({ marks: s.marks.filter((m) => m.datasetId !== datasetId) })),
  clearAll: () => set({ marks: [], showAll: true, revealed: null, layoutRequest: null }),
  setShowAll: (showAll) => set({ showAll }),
  setLayoutRequest: (layoutRequest) => set({ layoutRequest }),
  restore: (saved) => {
    const marks = readMarks(saved);
    const top = marks.reduce((n, m) => Math.max(n, numberOf(m.id)), 0);
    set((s) => ({ marks, next: Math.max(s.next, top + 1), showAll: true }));
  },
}));

function withoutHidden(m: Mark): Mark {
  const { hidden, ...rest } = m;
  void hidden;
  return rest;
}

/** The marks drawn for a dataset now: its marks, less the hidden ones, none while Hide all is on. */
export const visibleMarks = (s: Pick<MarkState, "marks" | "showAll">, datasetId: string | undefined): Mark[] =>
  s.showAll && datasetId ? s.marks.filter((m) => m.datasetId === datasetId && !m.hidden) : [];

/**
 * ΔPDF marks as a file without a unit cell places them: one made when such a
 * file's axes were still given in Å (2π to each a, b, c; it records no unit) is
 * brought to units of a, b, c. With a cell, the marks as they are.
 */
export const marksInFileUnits = (marks: readonly Mark[], noCell: boolean): readonly Mark[] =>
  noCell ? marks.map((m) => (m.where !== "pdf" || m.unit ? m : { ...m, region: scaled(m.region), view: scaledView(m.view), unit: NO_CELL_LENGTH_UNIT })) : marks;

function scaled(region: MarkRegion): MarkRegion {
  const to = (v: Vec3) => v.map((x) => pageLength(x, true)) as Vec3;
  return region.shape === "points" ? { shape: "points", points: region.points.map(to) } : { ...region, center: to(region.center), half: to(region.half) };
}

/** A view's zooms, in the same units as the region (its cuts are indices). */
function scaledView(view: MarkView): MarkView {
  if (view.page !== "dpdf") return view;
  const to = <T extends object>(o: T) => Object.fromEntries(Object.entries(o).map(([k, x]) => [k, pageLength(x as number, true)])) as T;
  const frame = (f: Frame): Frame => ({ target: to(f.target), fit: to(f.fit), data: to(f.data), ...to({ minHalf: f.minHalf, maxHalf: f.maxHalf }) });
  return { ...view, frames: Object.fromEntries(Object.entries(view.frames).map(([plane, f]) => [plane, frame(f)])) };
}

useMarkStore.subscribe((s, prev) => {
  if (s.marks === prev.marks && s.next === prev.next && s.showAll === prev.showAll) return;
  try {
    sessionStorage.setItem(MARKS_KEY, JSON.stringify({ marks: s.marks, next: s.next, showAll: s.showAll }));
  } catch {
    // Full or blocked: the marks just do not survive a reload.
  }
});

// Closing the volume clears the regions marked on it (overlays), here and in
// storage.
resetsWithVolume(useMarkStore, { fresh: () => ({ ...NO_MARKS }) });
