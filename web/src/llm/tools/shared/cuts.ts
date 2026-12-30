// The cuts the tools measure and show: the reciprocal planes and the ΔPDF's
// real-space sections, the axis each is cut along and its label, the data's
// ranges a cut must sit in, and the figure a cut is drawn in (a ViewTarget,
// openView.ts). measureRecip and measureDpdf take the metrics at one cut, for
// measure_reciprocal_cut, measure_dpdf_cut and compare_datasets.

import { fetchDpdfMeta, fetchMeta } from "../../../api/client";
import { parseDataError } from "../../../api/dataError";
import type { Dataset, DeltaPdfMeta, VolumeMeta } from "../../../api/types";
import { nearestPlane, planeStep } from "../../../components/cutPlane";
import { axisUnit, pdfHasNoCell } from "../../../components/lengthUnit";
import type { FixedAxis } from "../../../state/viewerStore";
import { dpdfVolumeId, hklVolumeId, loadPipelineContext, safe } from "../../context/loadContext";
import { roundSig } from "../../metrics/sliceStats";
import type { AgentStep } from "../../agent";
import type { ViewTarget } from "../openView";
import { ToolArgError } from "../types";

export const RECIP_PLANES = ["hk0", "h0l", "0kl"] as const;
export const DPDF_PLANES = ["xy", "xz", "yz"] as const;
// The fixed (cut) axis of each plane, as an H/K/L or x/y/z index.
export const RECIP_FIXED: Record<string, 0 | 1 | 2> = { hk0: 2, h0l: 1, "0kl": 0 };
export const DPDF_FIXED: Record<string, 0 | 1 | 2> = { xy: 2, xz: 1, yz: 0 };
export const HKL = ["H", "K", "L"] as const;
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

export const recipRange = (meta: VolumeMeta, axis: number): [number, number] =>
  [meta.h_range, meta.k_range, meta.l_range][axis];
export const dpdfRange = (meta: DeltaPdfMeta, axis: number): [number, number] =>
  [meta.x_range, meta.y_range, meta.z_range][axis];

/** Keep on-grid inputs exact. At a tie the lower index wins, as in extract_slice. */
export function checkedCut(meta: VolumeMeta | DeltaPdfMeta, axis: number, value: number): number {
  const real = "x_range" in meta;
  const range = real ? dpdfRange(meta, axis) : recipRange(meta, axis);
  const [lo, hi] = range;
  const tol = 1e-6 * Math.max(1, Math.abs(hi - lo));
  if (value < lo - tol || value > hi + tol) {
    const name = (real ? XYZ : HKL)[axis];
    const unit = real && pdfHasNoCell(meta) ? ` ${axisUnit(XYZ[axis], true)}` : "";
    throw new ToolArgError(`${name} = ${value} is outside the data range [${roundSig(lo, 4)}, ${roundSig(hi, 4)}]${unit}`);
  }
  const step = planeStep(range, meta.shape[axis]);
  if (step === 0) return lo + 0;
  const index = nearestPlane(range, meta.shape[axis], value);
  if (index === 0 || index === meta.shape[axis] - 1) return (index === 0 ? lo : hi) + 0;
  const plane = lo + index * step;
  if (Math.abs(value - plane) <= 4 * Number.EPSILON * Math.max(Math.abs(value), Math.abs(value - lo))) return value + 0;
  return Math.abs(plane) <= 1e-5 * Math.abs(step) ? 0 : plane;
}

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
  axis: HKL[RECIP_FIXED[plane]] as FixedAxis,
});

export const dpdfView = (meta: DeltaPdfMeta, plane: string, value: number): ViewTarget => {
  const fixed = DPDF_FIXED[plane];
  const index = meta.shape.map((n, i) => {
    if (i !== fixed) return Math.floor(n / 2);
    return nearestPlane(dpdfRange(meta, i), n, value);
  }) as [number, number, number];
  return { view: "dpdf", plane, value, label: planeLabel(plane, value, pdfHasNoCell(meta)), index };
};

// ---------------------------------------------------------------- measuring

export async function measureRecip(dataset: Dataset, plane: string, asked: number) {
  const value = checkedCut(await recipMeta(dataset), RECIP_FIXED[plane], asked);
  const { context } = await loadPipelineContext(dataset, { recip: { plane, value }, dpdf: null, records: false });
  return {
    value,
    cut: planeLabel(plane, value),
    ring_removal: context.ring_removal ?? null,
    bragg_punch_leftover: context.bragg_punch?.leftover ?? null,
    backfill: context.backfill ?? null,
    flatten: context.flatten ?? null,
    notes: (context.notes ?? []).filter((n) => !n.startsWith("delta pdf")),
  };
}

export async function measureDpdf(dataset: Dataset, plane: string, asked: number) {
  const meta = await dpdfMeta(dataset);
  const value = checkedCut(meta, DPDF_FIXED[plane], asked);
  const { context } = await loadPipelineContext(dataset, { recip: null, dpdf: { plane, value }, records: false, dpdfMeta: meta });
  if (!context.delta_pdf) throw new Error("could not read that ΔPDF section");
  // The back-FFT check is volume-wide (consistency_details), not per section.
  const dpdf = { ...context.delta_pdf };
  delete dpdf.consistency_pearson_r;
  delete dpdf.consistency_normalized_rms;
  const noCell = pdfHasNoCell(meta);
  return { cut: planeLabel(plane, value, noCell), delta_pdf: dpdf, noCell, meta, value };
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
