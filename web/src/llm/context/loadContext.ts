// Fetches what a PipelineContext is built from — one reciprocal cut through
// every cleanup stage, one ΔPDF section, and the run's saved records — and folds
// it in.  Every fetch is independent and failure-tolerant: a missing stage just
// omits its metrics.  The opening context uses the default cuts (a model
// without tools reads its metrics; one with tools, only the dataset's summary
// beside them: THY-63 C1); the assistant's tools ask for any other.  What the punch's search left alone comes from the
// run itself, its punch record read as labels on the cut, never from the form:
// the leftovers' marks are the run's.

import {
  fetchBraggProfile,
  fetchConsistencyCheck,
  fetchDpdfMeta,
  fetchMeta,
  fetchProtectedLabels,
} from "../../api/client";
import { readDpdfSlices, readSlices } from "../../api/sliceBatch";
import type { Dataset, DeltaPdfMeta, FlattenSettings, ProtectedLabels, Slice, VolumeMeta } from "../../api/types";
import { gridValue, snapIndex, type Axis, type Vec3, type VolumeGrid } from "../../components/regionMark";
import { tunedDataset } from "../../state/datasetSettings";
import { settingsOf } from "../../state/pipelineStore";
import { buildPipelineContext, type PipelineContext, type StageSlices } from "./pipelineContext";
import { datasetName } from "../../api/datasetName";

/** Use the recorded cell for punch outputs and the source dataset's form for raw data. */
export const punchCell = (dataset: string, recorded?: number[] | null): Vec3 => {
  if (recorded) return [recorded[0], recorded[1], recorded[2]];
  const s = settingsOf(tunedDataset(dataset));
  return [s.punchSupercellH, s.punchSupercellK, s.punchSupercellL].map((v) => Number(v) || 1) as Vec3;
};

export interface Cut {
  plane: string;
  value: number;
}

// The L=0 plane through the origin, where rings, punched peaks and diffuse are
// all most visible, and the z=0 real-space plane through the origin.
export const DEFAULT_RECIP_CUT: Cut = { plane: "hk0", value: 0 };
export const DEFAULT_DPDF_CUT: Cut = { plane: "xy", value: 0 };

export const RECIP_FIXED: Record<string, Axis> = { hk0: 2, h0l: 1, "0kl": 0 };

export const rangesOf = (meta: VolumeMeta | DeltaPdfMeta): VolumeGrid["ranges"] =>
  "x_range" in meta ? [meta.x_range, meta.y_range, meta.z_range] : [meta.h_range, meta.k_range, meta.l_range];

export function cutRead(meta: VolumeMeta | DeltaPdfMeta, fixed: Axis, requested: number, ...slices: (Slice | null | undefined)[]) {
  const grid = { ranges: rangesOf(meta), shape: meta.shape };
  const value = slices.find((s) => s?.header.cut_value != null)?.header.cut_value ?? requested;
  return gridValue(grid, fixed, snapIndex(grid, fixed, value));
}

// The reciprocal-space stage volumes, in pipeline order.
export const RECIP_STAGES = ["raw", "ringremoved", "braggpunched", "backfilled", "flattened"] as const;
export type RecipStage = (typeof RECIP_STAGES)[number];

export const safe = async <T>(p: Promise<T>): Promise<T | null> => {
  try {
    return await p;
  } catch {
    return null;
  }
};

export const stageVolumeId = (dataset: Dataset, name: string): string | undefined =>
  dataset.stages.find((s) => s.name === name && s.exists)?.volume_id;

/** Whether a run has written any of the dataset's stage outputs (its raw volume aside): a dataset listing no stages has none. */
export const ranOn = (dataset: Dataset): boolean => Array.isArray(dataset.stages) && dataset.stages.some((s) => s.exists && s.name !== "raw");

export const hklVolumeId = (dataset: Dataset): string | undefined =>
  stageVolumeId(dataset, "raw") ?? dataset.stages.find((s) => s.kind === "hkl" && s.exists)?.volume_id;

export const dpdfVolumeId = (dataset: Dataset): string | undefined =>
  dataset.stages.find((s) => s.kind === "delta_pdf" && s.exists)?.volume_id;

/**
 * The meta that declares the point group the data at `stage`'s output were
 * symmetrised with: that output's own, or for "delta_pdf" the output it was
 * made from (its recorded source). A stage output declares the symmetry its
 * data carry when the run applied one (the symmetry average's, and every
 * stage after it). Else the raw volume's: a NeXus Viewer export declares its
 * own, and outputs written before stages declared it declare none. null when
 * none is read.
 */
export async function declaringMeta(dataset: Dataset, stage: string): Promise<VolumeMeta | null> {
  const name = stage === "delta_pdf" ? dataset.stages.find((s) => s.name === "delta_pdf")?.source : stage;
  const id = name && name !== "raw" ? stageVolumeId(dataset, name) : undefined;
  const own = id ? await safe(fetchMeta(id)) : null;
  if (own?.symmetry_ops?.length) return own;
  const rawId = stageVolumeId(dataset, "raw") ?? hklVolumeId(dataset);
  return (rawId ? await safe(fetchMeta(rawId)) : null) ?? own;
}

// The short name the assistant uses; with `all`, two datasets at one
// temperature are told apart (see api/datasetName).
export const datasetLabel = (dataset: Dataset, all: readonly Dataset[] = []): string => datasetName(dataset, all);

// The context plus the raw fetched slices/metadata, so the UI can also render a
// slice image for the vision path without re-fetching.
export interface AssistantContext {
  context: PipelineContext;
  slices: StageSlices;
  lattice: { a: number | null; b: number | null; c: number | null } | null;
  // What the leftover scan read beside the slices: the run's protected
  // positions on the cut (as recorded), and the punch cell, so another scan of
  // the cut (the backfilled one's, tune/evaluate.ts) classes peaks alike.
  scan?: { protectedLabels: ProtectedLabels | null; supercell: [number, number, number] };
}

/** What the flatten recorded in its output, as a caller read it: `settings` null when the file records none, undefined when unknown. */
export interface FlattenRecord {
  settings: FlattenSettings | null | undefined;
}

/**
 * The slices several cuts read, asked for volume by volume: each stage's
 * volume once for all the reciprocal cuts, and the ΔPDF once for all its
 * sections (api/sliceBatch.ts). A slice that could not be read is null, as
 * `safe(fetchSlice(…))` gave it.
 */
export interface CutSlices {
  recip: (name: RecipStage, cut: Cut) => Promise<Slice | null>;
  dpdf: (cut: Cut) => Promise<Slice | null>;
}

const sameCut = (a: Cut, b: Cut): boolean => a.plane === b.plane && Object.is(a.value, b.value);

/**
 * Ask now for `recips` on every reciprocal stage `dataset` lists and for
 * `dpdfs` on its ΔPDF, one volume at a time. A cut asked of the result that
 * was not among them is read then, alone.
 */
export function readCuts(dataset: Dataset, recips: readonly Cut[], dpdfs: readonly Cut[]): CutSlices {
  const together = (id: string | undefined, cuts: readonly Cut[], read: typeof readSlices): Promise<Slice | null>[] =>
    id && cuts.length ? read(id, cuts.map(({ plane, value }) => ({ plane, value }))).map(safe) : [];
  const stages = new Map(RECIP_STAGES.map((name) => [name, together(stageVolumeId(dataset, name), recips, readSlices)]));
  const dpdfId = dpdfVolumeId(dataset);
  const sections = together(dpdfId, dpdfs, readDpdfSlices);
  const alone = (id: string | undefined, cut: Cut, read: typeof readSlices): Promise<Slice | null> =>
    id ? safe(read(id, [{ plane: cut.plane, value: cut.value }])[0]) : Promise.resolve(null);
  return {
    recip: (name, cut) => {
      const i = recips.findIndex((c) => sameCut(c, cut));
      return stages.get(name)?.[i] ?? alone(stageVolumeId(dataset, name), cut, readSlices);
    },
    dpdf: (cut) => sections[dpdfs.findIndex((c) => sameCut(c, cut))] ?? alone(dpdfId, cut, readDpdfSlices),
  };
}

export interface LoadOptions {
  recip?: Cut | null; // null skips the reciprocal stages
  dpdf?: Cut | null; // null skips the ΔPDF section
  records?: boolean; // the fitted Bragg profile and the back-FFT check (default true)
  // Every leftover peak the punch's scan finds, not only the strongest few the
  // model reads: the punch's evaluation counts them by their marks (tune/evaluate.ts).
  allLeftovers?: boolean;
  // What the flatten recorded, when the caller read it once for several cuts
  // (tune/evaluate.ts); without it, read here from the flattened stage's meta.
  flattenRecord?: FlattenRecord;
  // The cuts' slices, when the caller asked for several cuts' together
  // (readCuts; tune/evaluate.ts); without it, this cut's are asked for here.
  slices?: CutSlices;
  // The ΔPDF's metadata, when the caller has them (null: they could not be
  // read); without it, read here.
  dpdfMeta?: DeltaPdfMeta | null;
}

/**
 * What the flatten recorded in the flattened stage's file (VolumeMeta.flatten_settings),
 * the run's own fit range and floor percentile among them: null when it records
 * none, undefined when there is no flattened stage or its meta does not say.
 */
export async function readFlattenRecord(dataset: Dataset): Promise<FlattenRecord> {
  const id = stageVolumeId(dataset, "flattened");
  const meta = id ? await safe(fetchMeta(id)) : null;
  return { settings: meta?.flatten_settings };
}

export async function loadPipelineContext(
  dataset: Dataset,
  { recip = DEFAULT_RECIP_CUT, dpdf = DEFAULT_DPDF_CUT, records = true, allLeftovers = false, flattenRecord, slices: asked, dpdfMeta: known }: LoadOptions = {},
): Promise<AssistantContext> {
  const hklVolId = hklVolumeId(dataset);
  const dpdfVolId = dpdfVolumeId(dataset);

  const hklMeta = hklVolId ? await safe(fetchMeta(hklVolId)) : null;
  // The flatten's record, for its floors over the run's own range (plan 4.11):
  // only where the cut reaches the flattened stage.
  const flatten = flattenRecord ?? (recip && stageVolumeId(dataset, "flattened") ? await readFlattenRecord(dataset) : { settings: undefined });
  const dpdfMeta = known !== undefined ? known : dpdfVolId ? await safe(fetchDpdfMeta(dpdfVolId)) : null;

  // One volume at a time (readCuts): this cut's slices, or the caller's.
  const source = asked ?? readCuts(dataset, recip ? [recip] : [], dpdf ? [dpdf] : []);
  const getRecip = (name: RecipStage) => (recip && stageVolumeId(dataset, name) ? source.recip(name, recip) : Promise.resolve(null));

  const [raw, ringremoved, braggpunched, backfilled, flattened, dpdfSlice, braggProfile, consistencyCheck, protectedLabels] =
    await Promise.all([
      getRecip("raw"),
      getRecip("ringremoved"),
      getRecip("braggpunched"),
      getRecip("backfilled"),
      getRecip("flattened"),
      dpdfVolId && dpdf ? source.dpdf(dpdf) : Promise.resolve(null),
      records ? safe(fetchBraggProfile(dataset.id)) : Promise.resolve(null),
      // The run's own back-FFT check, not the consistency viewer's recompute:
      // it is a file read, and it describes the ΔPDF the context reports on.
      records && dpdfVolId ? safe(fetchConsistencyCheck(dataset.id)) : Promise.resolve(null),
      // What the run's search left alone, on the punched cut's own grid.
      recip && stageVolumeId(dataset, "braggpunched") ? safe(fetchProtectedLabels(dataset.id, recip.plane, recip.value)) : Promise.resolve(null),
    ]);

  const slices: StageSlices = { raw, ringremoved, braggpunched, backfilled, flattened, dpdf: dpdfSlice };

  const supercell = punchCell(dataset.id, protectedLabels?.header.cell);
  const { plane, value } = recip ?? DEFAULT_RECIP_CUT;
  const context = buildPipelineContext({
    datasetLabel: datasetLabel(dataset),
    plane,
    cutValue: recip && hklMeta?.h_range ? cutRead(hklMeta, RECIP_FIXED[plane], value, ...RECIP_STAGES.map((name) => slices[name])) : value,
    hklMeta,
    dpdfMeta,
    braggProfile,
    consistency: consistencyCheck?.metrics ?? null,
    slices,
    supercell,
    protectedLabels,
    ...(allLeftovers ? { leftoverTopK: Infinity } : {}),
    flattenSettings: flatten.settings,
    stages: dataset.stages,
  });

  return {
    context,
    slices,
    lattice: hklMeta?.lattice ?? dpdfMeta?.lattice ?? null,
    scan: { protectedLabels: protectedLabels?.header.recorded !== false ? protectedLabels : null, supercell },
  };
}
