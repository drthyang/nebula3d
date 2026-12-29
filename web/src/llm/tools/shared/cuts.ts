// The cuts the tools measure and show: the reciprocal planes and the ΔPDF's
// real-space sections, the axis each is cut along and its label, the data's
// ranges a cut must sit in, and the figure a cut is drawn in (a ViewTarget,
// openView.ts). measureRecip and measureDpdf take the metrics at one cut, for
// measure_reciprocal_cut, measure_dpdf_cut and compare_datasets.

import { fetchDpdfMeta, fetchMeta } from "../../../api/client";
import { parseDataError } from "../../../api/dataError";
import type { Dataset, DeltaPdfMeta, VolumeMeta } from "../../../api/types";
import { axisUnit, pdfHasNoCell } from "../../../components/lengthUnit";
import { gridOf, HKL, RECIP_FIXED, snapIndex, type Vec3 } from "../../../components/regionMark";
import { cutRead, dpdfVolumeId, hklVolumeId, loadPipelineContext, safe } from "../../context/loadContext";
import { roundSig } from "../../metrics/sliceStats";
import type { AgentStep } from "../../agent";
import type { ViewTarget } from "../openView";
import { ToolArgError } from "../types";

export const RECIP_PLANES = ["hk0", "h0l", "0kl"] as const;
export const DPDF_PLANES = ["xy", "xz", "yz"] as const;
// The fixed (cut) axis of each plane, as an H/K/L or x/y/z index.
export { HKL, RECIP_FIXED };
export const DPDF_FIXED: Record<string, 0 | 1 | 2> = { xy: 2, xz: 1, yz: 0 };
export const XYZ = ["x", "y", "z"] as const;

/** On a volume without a unit cell, beside positions and cuts in units of a, b, c. */
export const NO_CELL_FACT = "This volume records no unit cell: ΔPDF positions and cuts are in units of a, b, c, not Å.";
/** That fact, as a result's field, where the ΔPDF records no cell (absent with one). */
export const noCellFact = (noCell: boolean): { no_cell?: string } => (noCell ? { no_cell: NO_CELL_FACT } : {});

/** Whether a ΔPDF's axes are in units of a, b, c; null when its metadata could not be read, and its unit is not known. */
export const noCellOf = (meta: DeltaPdfMeta | null): boolean | null => meta && pdfHasNoCell(meta);

/** A cut's name with its unit (`noCell` as noCellOf gives it: null names none). */
export const planeLabel = (plane: string, value: number, noCell: boolean | null = false): string => {
  const v = roundSig(value, 4);
  if (plane in RECIP_FIXED) {
    const fixed = RECIP_FIXED[plane];
    const inPlane = HKL.filter((_a, i) => i !== fixed).join("–");
    return `${inPlane} plane at ${HKL[fixed]} = ${v}`;
  }
  const fixed = DPDF_FIXED[plane] ?? 2;
  const inPlane = XYZ.filter((_a, i) => i !== fixed).join("–");
  return `ΔPDF ${inPlane} section at ${XYZ[fixed]} = ${v}${noCell === null ? "" : ` ${axisUnit(XYZ[fixed], noCell)}`}`;
};

export const recipRange = (meta: VolumeMeta, axis: number) => gridOf(meta).ranges[axis];

/** Principal cuts within the volume. Without metadata, try all three. */
export const principalCuts = (meta: VolumeMeta | null) =>
  RECIP_PLANES.filter((plane) => {
    if (!meta) return true;
    const [lo, hi] = recipRange(meta, RECIP_FIXED[plane]);
    return lo <= 0 && hi >= 0;
  }).map((plane) => ({ plane, value: 0 }));

export const checkInRange = (name: string, value: number, range: [number, number], unit = "") => {
  const tol = 1e-6 * Math.max(1, Math.abs(range[1] - range[0]));
  if (value < range[0] - tol || value > range[1] + tol) {
    throw new ToolArgError(`${name} = ${value} is outside the data range [${roundSig(range[0], 4)}, ${roundSig(range[1], 4)}]${unit && ` ${unit}`}`);
  }
};

/** A cut within the ΔPDF's range along x, y or z (0–2); the error names the unit where it is not Å. */
export const checkDpdfCut = (meta: DeltaPdfMeta, axis: number, value: number) =>
  checkInRange(XYZ[axis], value, gridOf(meta).ranges[axis], pdfHasNoCell(meta) ? axisUnit(XYZ[axis], true) : "");

export async function recipMeta(dataset: Dataset): Promise<VolumeMeta> {
  const id = hklVolumeId(dataset);
  const meta = id ? await safe(fetchMeta(id)) : null;
  if (!meta) throw new Error("this dataset has no reciprocal-space volume");
  return meta;
}

export async function dpdfMeta(dataset: Dataset): Promise<DeltaPdfMeta> {
  const id = dpdfVolumeId(dataset);
  if (!id) throw new Error("this dataset has no 3D-ΔPDF yet");
  try {
    return await fetchDpdfMeta(id);
  } catch (e) {
    // One that is there but cannot be read: why, without the browser build's traceback.
    const { message } = e as Error;
    throw new Error(parseDataError(message)?.message ?? message);
  }
}

// The figure a cut is drawn in: the cleanup page (every stage side by side)
// at a reciprocal plane, or the 3D-ΔPDF page at a real-space section, centred
// in the other two axes.
export const cleanupView = (plane: string, value: number): ViewTarget => ({
  view: "cleanup",
  plane,
  value,
  label: planeLabel(plane, value),
  axis: HKL[RECIP_FIXED[plane]],
});

export const dpdfView = (meta: DeltaPdfMeta, plane: string, value: number): ViewTarget => {
  const fixed = DPDF_FIXED[plane];
  const index = meta.shape.map((n) => Math.floor(n / 2)) as Vec3;
  index[fixed] = snapIndex(gridOf(meta), fixed, value);
  return { view: "dpdf", plane, value, label: planeLabel(plane, value, pdfHasNoCell(meta)), index };
};

// ---------------------------------------------------------------- measuring

export async function measureRecip(dataset: Dataset, plane: string, value: number) {
  const meta = await recipMeta(dataset);
  checkInRange(HKL[RECIP_FIXED[plane]], value, recipRange(meta, RECIP_FIXED[plane]));
  const { context, slices } = await loadPipelineContext(dataset, { recip: { plane, value }, dpdf: null, records: false });
  if (!Object.values(slices).some(Boolean)) throw new Error("could not read that reciprocal cut");
  return {
    view: cleanupView(plane, context.cut_value),
    ring_removal: context.ring_removal ?? null,
    bragg_punch_leftover: context.bragg_punch?.leftover ?? null,
    backfill: context.backfill ?? null,
    flatten: context.flatten ?? null,
    notes: (context.notes ?? []).filter((n) => !n.startsWith("delta pdf")),
  };
}

export async function measureDpdf(dataset: Dataset, plane: string, value: number) {
  const meta = await dpdfMeta(dataset);
  checkDpdfCut(meta, DPDF_FIXED[plane], value);
  const { context, slices } = await loadPipelineContext(dataset, { recip: null, dpdf: { plane, value }, records: false, dpdfMeta: meta });
  if (!context.delta_pdf) throw new Error("could not read that ΔPDF section");
  // The back-FFT check is volume-wide (consistency_details), not per section.
  const dpdf = { ...context.delta_pdf };
  delete dpdf.consistency_pearson_r;
  delete dpdf.consistency_normalized_rms;
  const view = dpdfView(meta, plane, cutRead(meta, DPDF_FIXED[plane], value, slices.dpdf));
  return { delta_pdf: dpdf, noCell: pdfHasNoCell(meta), view };
}

// ---------------------------------------------------------------- what the fields mean

/**
 * Whether an earlier call of `tool` in this reply returned its `fields` (what
 * each field means, THY-63 R3): the reply's first result carries them, and
 * the later ones not, as assess_stage sends a stage's whole criterion once.
 */
export function fieldsSent(steps: readonly AgentStep[] | undefined, tool: string): boolean {
  return (steps ?? []).some((s) => {
    if (s.name !== tool || s.status !== "done" || !s.result) return false;
    try {
      return typeof (JSON.parse(s.result) as { fields?: unknown } | null)?.fields === "string";
    } catch {
      return false;
    }
  });
}
