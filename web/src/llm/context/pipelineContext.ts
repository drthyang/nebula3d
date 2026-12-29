// The seam where viewer state becomes LLM input.  Given the per-stage slices the
// app already fetches (plus the fitted Bragg profile, ΔPDF metadata, and
// consistency metrics), this builds the compact, budgeted JSON context the model
// reasons over.  Everything here is a pure function of already-fetched data — no
// React, no network — which keeps it the most testable part of the module and
// mirrors the metrics-compute-the-truth, LLM-narrates design.
//
// Each stage's slice metrics are computed once for the slices they are given
// (metrics/measuredOnce.ts): a check asks for the same cut's again and again.
// What a metric is given as a function (the cut's |Q|, its H K L) is named
// there by the values the function is made from, all of them.

import type {
  BraggProfile,
  ConsistencyMetrics,
  DeltaPdfMeta,
  FlattenSettings,
  ProtectedLabels,
  Slice,
  StageStatus,
  VolumeMeta,
} from "../../api/types";
import { latticeMissing, pdfHasNoCell } from "../../components/lengthUnit";
import { metricFromUb, qNorm, reciprocalMetric, RIGHT_ANGLE_COS } from "../../components/reciprocal";
import { withoutInference } from "../inference";
import { backfillMetrics } from "../metrics/backfill";
import { dpdfMetrics } from "../metrics/dpdf";
import { FLATTEN_UNRECORDED_NOTE, flattenJudging, flattenMetrics } from "../metrics/flatten";
import { measuredOnce } from "../metrics/measuredOnce";
import { ringMetrics } from "../metrics/rings";
import { scanLeftoverPeaks, summarizePeakProfile } from "../metrics/punch";
import { planarAzimuth, roundSig, type AzimuthFn, type RadiusFn } from "../metrics/sliceStats";

// The slices, keyed by pipeline stage, taken at one shared reciprocal cut (plus
// one real-space ΔPDF orthoslice).  Any of them may be absent.
export interface StageSlices {
  raw?: Slice | null;
  ringremoved?: Slice | null;
  braggpunched?: Slice | null;
  backfilled?: Slice | null;
  flattened?: Slice | null;
  dpdf?: Slice | null;
}

export interface BuildContextInput {
  datasetLabel: string;
  plane: string;
  cutValue: number;
  hklMeta?: VolumeMeta | null;
  dpdfMeta?: DeltaPdfMeta | null;
  braggProfile?: BraggProfile | null;
  consistency?: Pick<ConsistencyMetrics, "pearson_r" | "normalized_rms"> | null;
  slices: StageSlices;
  // The punch's indexing supercell, so leftover peaks are classed at a lattice
  // node or off-lattice against the right nodes (default 1×1×1).
  supercell?: [number, number, number];
  // What the run's search left alone, as labels on the punched cut's grid
  // (GET /api/modulation/{id}/labels: from the run's punch record, never from
  // the form), so leftovers there are told from leftovers the search should
  // have punched. Without it none is marked; a record from before the punch
  // kept it (`recorded` false) marks none, and a note says so.
  protectedLabels?: ProtectedLabels | null;
  // How many leftover peaks the scan lists, strongest first (default: the
  // scan's own, a few); the counts cover every one either way.
  leftoverTopK?: number;
  // The settings the flatten recorded in the flattened stage's file
  // (VolumeMeta.flatten_settings): its floors are judged over the run's own
  // fit range and at its floor percentile (flattenJudging). null: the file
  // records none (a note says so, and the defaults stand in); undefined: not
  // read, the defaults.
  flattenSettings?: FlattenSettings | null;
  // The dataset's stage outputs as its listing has them, for the summary a
  // model with tools starts from (summary, below). Without it, none is listed.
  stages?: readonly StageStatus[];
}

/**
 * What a model with tools starts from in place of the cut's metrics (THY-63
 * C1, docs/pilot-context-design.md): facts about the dataset as the request
 * found it, none measured on a slice. The context's other fields give the
 * dataset's name, cell and grid; these are the rest. Left out of the JSON a
 * model without tools reads (contextToJson), which stays as it was.
 */
export interface DatasetSummary {
  // The reciprocal grid's H, K and L ranges (r.l.u.), as describe_dataset rounds them.
  hkl_ranges?: [[number, number], [number, number], [number, number]];
  // The point group the raw volume declares its data were symmetrised with
  // (its name, else its number of operations); null when it declares none.
  symmetry?: string | null;
  // The Laue class a symmetrised export or a regrid's record declares for a
  // raw volume that declares none (VolumeMeta.declared_for).
  symmetry_declared_for?: string | null;
  // The stage outputs on disk, in the listing's order (describe_dataset's names).
  stages_on_disk?: string[];
}

export interface PipelineContext {
  dataset: string;
  reciprocal_plane: string;
  cut_value: number;
  lattice_A?: { a: number | null; b: number | null; c: number | null };
  cell_angles_deg?: { alpha: number; beta: number; gamma: number };
  grid?: number[];
  ring_removal?: ReturnType<typeof ringMetrics>;
  bragg_punch?: {
    leftover: ReturnType<typeof scanLeftoverPeaks>;
    peak_profile: ReturnType<typeof summarizePeakProfile>;
  };
  backfill?: ReturnType<typeof backfillMetrics>;
  flatten?: ReturnType<typeof flattenMetrics>;
  delta_pdf?: ReturnType<typeof dpdfMetrics>;
  notes?: string[];
  // With tools, the opening message is this and the fields above it, not the
  // cut's metrics (prompts/templates.ts); never in contextToJson.
  summary?: DatasetSummary;
}

/** Why no leftover is marked protected on a run whose punch record predates what its search left alone. */
export const UNRECORDED_PROTECTION_NOTE =
  "the punch's record does not say what its search left alone (a run from before it kept that), so no leftover is marked as in a protected position";

// The in-plane (x, y) reciprocal axes of each plane alias, as H/K/L indices.
const PLANE_HKL_AXES: Record<string, [number, number]> = {
  hk0: [0, 1],
  h0l: [0, 2],
  "0kl": [1, 2],
};

// |Q| (Å⁻¹) of the point (x, y) r.l.u. on the reciprocal cut `plane` at `cut`,
// under the reciprocal metric G* (from the UB when present, else the cell), so
// a powder ring is one radius for any cell.  Undefined without a cell.
export const qRadius = (
  plane: string,
  cut: number,
  meta: Pick<VolumeMeta, "lattice" | "ub_matrix"> | null | undefined,
): RadiusFn | undefined => {
  const G = metricFromUb(meta?.ub_matrix) ?? reciprocalMetric(meta?.lattice);
  const axes = PLANE_HKL_AXES[plane];
  if (!G || !axes) return undefined;
  const [ix, iy] = axes;
  const hkl: [number, number, number] = [cut, cut, cut];
  return (x, y) => {
    hkl[ix] = x;
    hkl[iy] = y;
    return qNorm(G, hkl);
  };
};

// The azimuth (radians) of the point (x, y) r.l.u. on the reciprocal cut `plane` at `cut`: the
// angle, in the plane of the cut's two reciprocal axes, of Q's part in that plane, counted from
// the first axis toward the second.  A |Q| shell on the cut is a circle about the plane's point
// nearest the origin, and this is the angle around it, so sectors equal in it are equal arcs of
// the shell on any cell.  From the metric G* alone: with ê₁ = x̂* and ê₂ ⟂ ê₁ in the plane,
//   Q·ê₁ = (x·G*xx + y·G*xy + cut·G*xc) / √G*xx,
//   Q·ê₂ = (Q·y* − (Q·ê₁)·G*xy/√G*xx) / √(G*yy − G*xy²/G*xx),   Q·y* = x·G*xy + y·G*yy + cut·G*yc.
// Where the two axes are at right angles and of one length, and the cut's own axis does not
// lean into the plane (or the cut is at 0), that is atan2(y, x), which is returned itself: a
// cubic cell's cuts and a tetragonal a*–b* cut read bit for bit as they did.  Undefined
// without a cell.
export const qAzimuth = (
  plane: string,
  cut: number,
  meta: Pick<VolumeMeta, "lattice" | "ub_matrix"> | null | undefined,
): AzimuthFn | undefined => {
  const G = metricFromUb(meta?.ub_matrix) ?? reciprocalMetric(meta?.lattice);
  const axes = PLANE_HKL_AXES[plane];
  if (!G || !axes) return undefined;
  const [ix, iy] = axes;
  const ic = 3 - ix - iy;
  const [gxx, gyy, gcc, gxy, gxc, gyc] = [G[ix][ix], G[iy][iy], G[ic][ic], G[ix][iy], G[ix][ic], G[iy][ic]];
  const right = (g: number, a: number, b: number) => Math.abs(g) <= RIGHT_ANGLE_COS * Math.sqrt(a * b);
  const leans = cut !== 0 && !(right(gxc, gxx, gcc) && right(gyc, gyy, gcc));
  // lengths within 10⁻⁹ of each other: their squares within 2·10⁻⁹
  if (right(gxy, gxx, gyy) && Math.abs(gxx - gyy) <= 2e-9 * Math.max(gxx, gyy) && !leans) return planarAzimuth;
  const n1 = Math.sqrt(gxx);
  const n2 = Math.sqrt(gyy - (gxy * gxy) / gxx);
  return (x, y) => {
    const q1 = (x * gxx + y * gxy + cut * gxc) / n1;
    const q2 = (x * gxy + y * gyy + cut * gyc - (q1 * gxy) / n1) / n2;
    return Math.atan2(q2, q1);
  };
};

const range4 = (r: [number, number]): [number, number] => [roundSig(r[0], 4), roundSig(r[1], 4)];

/** The summary's facts, from the reciprocal volume's meta and the dataset's listing: each left out when not read. */
export function datasetSummary(meta: VolumeMeta | null | undefined, stages: readonly StageStatus[] | undefined): DatasetSummary {
  const summary: DatasetSummary = {};
  if (meta?.h_range && meta.k_range && meta.l_range) summary.hkl_ranges = [range4(meta.h_range), range4(meta.k_range), range4(meta.l_range)];
  if (meta) {
    summary.symmetry = meta.symmetry || (meta.symmetry_ops?.length ? `${meta.symmetry_ops.length} operations` : null);
    if (!summary.symmetry && meta.declared_for?.symmetry) summary.symmetry_declared_for = meta.declared_for.symmetry;
  }
  if (stages) summary.stages_on_disk = stages.filter((s) => s.exists).map((s) => s.name);
  return summary;
}

export type ScanInput = Pick<BuildContextInput, "plane" | "cutValue" | "hklMeta" | "dpdfMeta" | "supercell" | "protectedLabels">;

/** Both scans use the punched cut's coordinates and labels. After the fill, its holes still come from the punch. */
export function scanCut(input: ScanInput, slice: Slice, before?: Slice | null, topK?: number, punched?: Slice) {
  const { plane, cutValue, hklMeta, supercell } = input;
  const axes = PLANE_HKL_AXES[plane];
  const toHkl = axes
    ? (x: number, y: number): [number, number, number] => {
        const hkl: [number, number, number] = [cutValue, cutValue, cutValue];
        hkl[axes[0]] = x;
        hkl[axes[1]] = y;
        return hkl;
      }
    : undefined;
  const lattice = hklMeta?.lattice ?? input.dpdfMeta?.lattice;
  const G = metricFromUb(hklMeta?.ub_matrix) ?? reciprocalMetric(lattice);
  const qOf = G ? (v: [number, number, number]) => qNorm(G, v) : undefined;
  const protectedLabels = input.protectedLabels?.header.recorded === false ? null : input.protectedLabels;
  return measuredOnce(
    "leftovers",
    [slice, protectedLabels, before, punched],
    { plane, cutValue, ub: hklMeta?.ub_matrix, lattice, supercell, topK },
    () => scanLeftoverPeaks(slice, { toHkl, supercell, protectedLabels, topK, before, punched, qOf }),
  );
}

export const buildPipelineContext = (input: BuildContextInput): PipelineContext => {
  const { datasetLabel, plane, cutValue, hklMeta, dpdfMeta, braggProfile, consistency, slices } = input;
  const notes: string[] = [];
  const ctx: PipelineContext = {
    dataset: datasetLabel,
    reciprocal_plane: plane,
    cut_value: cutValue,
  };

  const lat = hklMeta?.lattice ?? dpdfMeta?.lattice;
  if (lat && !latticeMissing(lat)) ctx.lattice_A = { a: lat.a, b: lat.b, c: lat.c };
  if (lat?.alpha != null && lat.beta != null && lat.gamma != null) {
    ctx.cell_angles_deg = { alpha: lat.alpha, beta: lat.beta, gamma: lat.gamma };
  }
  if (hklMeta?.shape) ctx.grid = hklMeta.shape;
  ctx.summary = datasetSummary(hklMeta, input.stages);

  const radiusFrom: Pick<VolumeMeta, "lattice" | "ub_matrix"> | null = hklMeta ?? (lat ? { lattice: lat } : null);
  const radius = qRadius(plane, cutValue, radiusFrom);
  // What `radius` is made from (qRadius), all of it.
  const radiusValues = { plane, cutValue, ub: radiusFrom?.ub_matrix, lattice: radiusFrom?.lattice };

  // 1. Ring removal — raw vs ring-removed radial profiles.
  if (slices.raw || slices.ringremoved) {
    const [before, after] = [slices.raw ?? null, slices.ringremoved ?? null];
    ctx.ring_removal = measuredOnce("rings", [before, after], radiusValues, () => ringMetrics(before, after, radius));
  } else {
    notes.push("ring removal: no raw/ring-removed slice available at this cut");
  }

  // 2. Bragg punch — leftover-peak scan on the punched slice + fitted profile.
  const punchSlice = slices.braggpunched;
  if (punchSlice || braggProfile) {
    ctx.bragg_punch = {
      leftover: punchSlice
        ? scanCut(input, punchSlice, slices.ringremoved, input.leftoverTopK)
        : { suspicious_peaks: [], n_suspicious: 0, n_skipped_noisy: 0, scan_sigma_threshold: 8 },
      peak_profile: summarizePeakProfile(braggProfile),
    };
    if (!punchSlice) notes.push("bragg punch: no punched slice at this cut; leftover-peak scan skipped");
    else if (input.protectedLabels?.header.recorded === false) notes.push(`bragg punch: ${UNRECORDED_PROTECTION_NOTE}`);
  }

  // 3. Backfill — punched (holes) vs backfilled at the same cut.
  if (slices.braggpunched && slices.backfilled) {
    const [punched, filled] = [slices.braggpunched, slices.backfilled];
    ctx.backfill = measuredOnce("backfill", [punched, filled], null, () => backfillMetrics(punched, filled));
  } else {
    notes.push("backfill: needs both punched and backfilled slices at this cut");
  }

  // 4. Flatten — the per-|Q|-shell floors, backfilled vs flattened, over the
  // run's own fit range and at its floor percentile (plan 4.11).
  if (slices.flattened) {
    const judging = flattenJudging(input.flattenSettings);
    const [before, after] = [slices.backfilled ?? null, slices.flattened];
    const qRange = radius ? (judging.fitQ ?? undefined) : undefined;
    ctx.flatten = measuredOnce("flatten", [before, after], { ...radiusValues, qRange, percentile: judging.percentile }, () =>
      flattenMetrics(before, after, radius, qRange, judging.percentile),
    );
    if (input.flattenSettings === null) notes.push(`flatten: ${FLATTEN_UNRECORDED_NOTE}`);
  }

  // 5. 3D-ΔPDF — feature/anisotropy/trend on the real-space orthoslice.
  const noCell = dpdfMeta ? pdfHasNoCell(dpdfMeta) : null; // null: its unit is not known
  if (slices.dpdf) {
    const section = slices.dpdf;
    const values = { consistency: consistency ?? null, noCell };
    ctx.delta_pdf = measuredOnce("dpdf", [section], values, () => dpdfMetrics(section, values));
  } else if (consistency) {
    ctx.delta_pdf = dpdfMetrics(null, { consistency, noCell });
    notes.push("delta pdf: no ΔPDF orthoslice; only back-FFT consistency reported");
  } else {
    notes.push("delta pdf: no ΔPDF slice available");
  }

  if (notes.length) ctx.notes = notes;
  return ctx;
};

export const CONTEXT_CHAR_BUDGET = 6000;

// Serialize the context, trimming the only unbounded field (the leftover-peak
// list) if the JSON overruns the budget — recorded, never silent. With the
// skills off (the switch, skills.ts) its prose is its definitions only
// (inference.ts). The summary for a model with tools is not part of it.
export const contextToJson = (whole: PipelineContext, budget = CONTEXT_CHAR_BUDGET, { skills = true }: { skills?: boolean } = {}): string => {
  const { summary: _summary, ...context } = whole;
  void _summary;
  const shown = (c: PipelineContext): unknown => (skills ? c : withoutInference(c));
  let json = JSON.stringify(shown(context), null, 1);
  if (json.length <= budget) return json;
  const peaks = context.bragg_punch?.leftover.suspicious_peaks;
  if (peaks && peaks.length > 3) {
    const trimmed: PipelineContext = {
      ...context,
      bragg_punch: context.bragg_punch
        ? {
            ...context.bragg_punch,
            leftover: {
              ...context.bragg_punch.leftover,
              suspicious_peaks: peaks.slice(0, 3),
            },
          }
        : undefined,
      notes: [...(context.notes ?? []), `leftover peaks truncated to 3 of ${peaks.length} for length`],
    };
    json = JSON.stringify(shown(trimmed), null, 1);
  }
  return json;
};
