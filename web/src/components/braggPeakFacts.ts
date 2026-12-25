// What the Bragg page says of one peak, as rows: the facts and the per-axis
// widths, split into what stays in sight and what folds behind "More".  Pure,
// so the peak panel and the card a click on a slice opens read one peak the
// same way.  A field the record does not hold keeps its row and says so: a
// row that came and went would read as an oversight.

import type { BraggPeakWidth } from "../api/types";
import { floorNumber, floorVaries, underFloor, widthText } from "./braggFloor";
import { CLASS_LABEL, fittedQ, measurable, MEASURED_N_SIGMA_DEFAULT, measuredQ, resLimited, type PeakStanding } from "./braggPopulation";

/** A peak the record holds no width for: the page's words for it (it states no cause: braggPopulation CLASS_LABEL). */
export const NOT_MEASURED = CLASS_LABEL.none;
/** A field a record written by an older version does not hold. */
export const NOT_RECORDED = "not recorded";

export interface Fact {
  key: string;
  value: string;
  missing?: true;
}

/** A width to three decimals; "—" for one axis without a value. */
export function fmtWidth(v: number | null | undefined, d = 3): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return v.toFixed(d);
}

/** A number to three significant figures, grouped above a hundred. */
export function fmtSig(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return Math.abs(v) >= 100 ? Math.round(v).toLocaleString() : String(Number(v.toPrecision(3)));
}

/** A centre's H, K and L to three decimals, with a true minus sign and no signed zero. */
export function centreText(c: readonly number[]): string {
  return c
    .map((v) => {
      const t = v.toFixed(3);
      return Number(t) === 0 ? "0.000" : t.replace(/^-/, "−");
    })
    .join("  ");
}

const fact = (key: string, value: string | null): Fact => (value == null ? { key, value: NOT_RECORDED, missing: true } : { key, value });
const num = (v: number | null | undefined, unit = ""): string | null => (v == null || !Number.isFinite(v) ? null : `${fmtSig(v)}${unit}`);

/** The peak's facts: `shown` stay in sight, `more` fold behind "More". */
export function peakFacts(peak: BraggPeakWidth): { shown: Fact[]; more: Fact[] } {
  return {
    shown: [
      fact("|Q|", Number.isFinite(peak.q_abs) ? `${peak.q_abs.toFixed(3)} Å⁻¹` : null),
      fact("Peak I", num(peak.intensity)),
      fact("Significance", num(peak.significance, " σ")),
    ],
    more: [
      fact("Background", num(peak.local_background)),
      fact("Footprint", peak.fit_kind || null),
      fact("Found by", peak.found_by ? (peak.found_by === "integer" ? "node test" : peak.found_by) : null),
    ],
  };
}

/** The integer-H guard's default half-width (r.l.u.): PunchParams.integer_h_guard_hkl. The record does not hold the run's own. */
export const H_GUARD_DEFAULT = 0.12;
// (With a declared symmetry the guard holds along every image of H under the
// group: BraggRemover._h_forms, applied in _punch_one.)
const H_GUARD_NOTE = `Along H, and along H's symmetry images when a symmetry is declared, the hole of a peak on a node is trimmed to ±${H_GUARD_DEFAULT} r.l.u. about the node (the guard's default; a run can set another value or switch it off, and the record does not hold it).`;
// A run that cut the Tail-following hole (the record's punch_footprint
// "tail"): its guard was off unless the run declared a modulation
// (nebula3d.analysis.bragg, BraggRemover._bind), so the sentence above, that
// the hole was trimmed to ±0.12, is not true of it.
const TAIL_GUARD_NOTE = "This run cut the Tail-following hole: the H guard was off unless a modulation was declared (the record does not hold it).";
// A peak of such a run cut from the ellipsoid (too few peaks to learn a
// profile): its hole is not the Tail-following one.
const TAIL_FALLBACK_NOTE =
  "In this Tail-following run this peak's hole was cut from the ellipsoid, and the H guard was off unless a modulation was declared (the record does not hold it).";
/** What the page says of the integer-H guard, by the footprint the record names (`punch_footprint`; none in an older record) and how the peak was cut. */
const guardNote = (tail: boolean, relation: PunchRelation): string => (!tail ? H_GUARD_NOTE : relation === "enlarged" ? TAIL_FALLBACK_NOTE : TAIL_GUARD_NOTE);
/**
 * What the recorded punch ellipsoid is to the hole as cut depends on how the
 * peak's punch was made (nebula3d.analysis.bragg BraggRemover._final_punch),
 * which the record names per peak as `fit_kind`:
 *   recorded — a learned footprint ("own", "profile"): punched as recorded,
 *              then trimmed by the integer-H guard;
 *   enlarged — the ellipsoid footprint's covariance fit ("tilted") and the
 *              base ellipsoid of a peak with no fit ("spherical",
 *              "axis_aligned"): enlarged by the intensity scaling, the φ-tail
 *              and the margin, none of which the record holds, then trimmed
 *              by the guard.  None of the three can shrink it (the scaling's
 *              factor is clipped to [1, max_radius_scale]; the φ-tail and
 *              the margin are clamped at 0), so the hole is the recorded
 *              ellipsoid or larger: equal only when all three are off;
 *   unknown  — any other kind (an older record): the page claims neither.
 * The row, the slices' legend and their tooltips are worded by it, so the
 * page never calls the recorded ellipsoid the hole as cut.  What they say of
 * the guard follows the run's footprint (the record's `punch_footprint`):
 * a Tail-following run's guard was off unless a modulation was declared, so
 * no word of its peaks says that the guard trimmed the hole.
 */
export type PunchRelation = "recorded" | "enlarged" | "unknown";
export interface PunchWording {
  relation: PunchRelation;
  note: string; // under the row's name
  rowTitle: string;
  legend: string; // the slices' legend entry for the drawn ellipse
  legendTitle: string;
}
const RECORDED_KINDS = new Set(["own", "profile"]);
const ENLARGED_KINDS = new Set(["tilted", "spherical", "axis_aligned"]);
const enlargedNote = (tail: boolean): string =>
  "For this peak the hole as cut is this ellipsoid enlarged by the intensity scaling, the φ-tail and the margin, as far as the run set them (none of them can shrink it, and the record holds none of them)" +
  (tail ? ". " : ", and then trimmed by the integer-H guard. ");

export function punchWording(fitKind: string | null | undefined, footprint?: string | null): PunchWording {
  const kind = fitKind ?? "";
  const relation: PunchRelation = RECORDED_KINDS.has(kind) ? "recorded" : ENLARGED_KINDS.has(kind) ? "enlarged" : "unknown";
  const tail = footprint === "tail";
  const guard = guardNote(tail, relation);
  const row = "The punch ellipsoid's half-width along each axis";
  const section = "The punch ellipsoid's section by this plane";
  if (relation === "recorded") {
    const before = tail ? "before any" : "before the"; // under "tail" the run may have had no guard
    return {
      relation,
      note: `${before} H guard`,
      rowTitle: `${row}, pad and floor included, as recorded: ${before} integer-H guard. ${guard}`,
      legend: `punch ellipsoid, ${before} H guard`,
      legendTitle: `${section}, as recorded: ${before} integer-H guard. ${guard}`,
    };
  }
  if (relation === "enlarged") {
    return {
      relation,
      note: "as recorded: the hole is this or larger",
      rowTitle: `${row}, as recorded. ${enlargedNote(tail)}${guard}`,
      legend: "punch ellipsoid, as recorded: the hole is this or larger",
      legendTitle: `${section}, as recorded. ${enlargedNote(tail)}${guard}`,
    };
  }
  const unknown = `The record's fit kind for this peak${kind ? ` (${kind})` : ""} does not say how the hole was cut from it.`;
  return {
    relation,
    note: "as recorded",
    rowTitle: `${row}, as recorded. ${unknown}`,
    legend: "punch ellipsoid, as recorded",
    legendTitle: `${section}, as recorded. ${unknown}`,
  };
}

/**
 * The floor per axis (Å⁻¹) in one line, as widthText prints it: one figure
 * where every peak has the same floor on the axis, the lowest and the highest
 * where it differs from peak to peak; "—" for an axis without one, or alone
 * when none has one.
 */
export function floorText(axes: readonly { i: number; label: string }[], ranges: readonly (readonly [number, number] | null)[]): string {
  if (axes.every((a) => ranges[a.i] == null)) return "—";
  const one = (r: readonly [number, number] | null) => (r == null ? "—" : floorVaries(r) ? `${floorNumber(r[0])}–${floorNumber(r[1])}` : floorNumber(r[1]));
  return `${axes.map((a) => `${a.label} ${one(ranges[a.i])}`).join(", ")} Å⁻¹`;
}

/** What the floor is, where the page computed it from the volume's grid (braggFloor.ts). */
export const FLOOR_TITLE =
  "Half a voxel along the axis, from the volume's grid. A width under it is set by the grid, not the peak: the punch flags it, and the page gives it as \"under\" this figure, never as a number. " +
  "Where the voxels are not equally long in every direction the floor differs from peak to peak: the plot then draws its lowest and its highest, and each peak is given its own.";

/**
 * What the figures are for a record on the reciprocal axes (braggFloor
 * recordWidths), behind the widths table's "?".
 */
export const EXTENT_NOTE =
  "This run's punch was on the reciprocal axes, and its record holds each peak's half-width along h, k and l only, no covariance. " +
  "So each figure here is the peak's extent along a reciprocal axis: the r.l.u. half-width × the length of a*, b* or c*, in Å⁻¹, for the measured width and the punch ellipsoid alike. " +
  "They are extents along the reciprocal axes, not widths along orthogonal directions. Where a*, b* and c* are at right angles the two are the same.";

/** New reciprocal records use the same projection for the peak and punch. */
export const FULL_EXTENT_NOTE =
  "The full extent of the peak along a*, b*, c*, in Å⁻¹, including its tilt: a half-width from the peak's centre. The measured width and punch ellipsoid use the same rule. " +
  "On an oblique cell, an axis too sharp for the grid can still read above zero: the extent includes part of the other axes.";

/** What "Measured" is: the page's one definition, for the row, the table's columns and the plot. */
export const MEASURED_NOTE = `half-width, ${MEASURED_N_SIGMA_DEFAULT} σ (default)`;
export const MEASURED_TITLE =
  `${MEASURED_N_SIGMA_DEFAULT} × the σ of the peak's core along the axis, from the core's intensity-weighted covariance, used as a half-width (for a Gaussian peak, 1.06 × its FWHM). ` +
  `${MEASURED_N_SIGMA_DEFAULT} is the punch's default multiple: a run can set another, and the record does not hold the run's own. No pad and no floor are added. ` +
  "A width under half a voxel is given as \"under\" that floor, and has no ratio to the trend.";

/**
 * The floor the page draws is read off the record, which holds each width's
 * resolution-limited flag but not the pad it was tested against.
 */
export const FLOOR_ESTIMATE_TITLE =
  "An estimate from the record: midway between the widest width the punch flagged as resolution-limited and the narrowest it did not. " +
  "The punch tests each width against its own half-voxel pad, which the record does not hold.";

export interface WidthCell {
  text: string;
  tone?: "res" | "broad" | "dim"; // at the half-voxel floor · broader than trend · a reference value
}
/** One row of the widths table: a cell per axis, or `missing` across the row. */
export interface WidthRow {
  key: string;
  note?: string; // a second line under the name
  title?: string;
  cells?: WidthCell[];
  missing?: string;
}

const cell = (text: string, tone?: WidthCell["tone"]): WidthCell => (tone ? { text, tone } : { text });

/**
 * The peak's widths per axis (Å⁻¹): `shown` stay in sight, `more` fold behind
 * "More".  `floors` are the half-voxel floors this peak's widths were tested
 * against, per axis (braggFloor.ts): a width at the floor reads "under
 * <floor>" and its ratio to the trend "—".  `footprint` is the run's punch
 * footprint as the record names it, for what the punch row says of the guard.
 */
export function widthRows(
  peak: BraggPeakWidth,
  standing: PeakStanding,
  axes: readonly { i: number }[],
  floors?: readonly (number | null)[] | null,
  footprint?: string | null,
): { shown: WidthRow[]; more: WidthRow[] } {
  const measured = measurable(peak);
  const punch = punchWording(peak.fit_kind, footprint);
  return {
    shown: [
      {
        key: "Measured",
        note: MEASURED_NOTE,
        title: MEASURED_TITLE,
        ...(measured
          ? { cells: axes.map((a) => cell(widthText(measuredQ(peak, a.i), resLimited(peak, a.i), floors?.[a.i]), resLimited(peak, a.i) ? "res" : standing.broad[a.i] ? "broad" : undefined)) }
          : { missing: NOT_MEASURED }),
      },
      {
        key: "Measured ÷ trend",
        title: "The measured width ÷ the trend of the narrower peaks' widths at this |Q|. \"—\" for a width under the half-voxel floor.",
        ...(measured
          ? {
              // no ratio for a width at the floor: the grid set it, not the peak
              cells: axes.map((a) => cell(standing.ratio[a.i] != null && !resLimited(peak, a.i) ? `${standing.ratio[a.i]!.toFixed(2)}×` : "—", standing.broad[a.i] ? "broad" : undefined)),
            }
          : { missing: NOT_MEASURED }),
      },
    ],
    more: [
      {
        // The record holds the punch's ellipsoid, not the hole as cut (punchWording).
        key: "Punch ellipsoid",
        note: punch.note,
        title: punch.rowTitle,
        cells: axes.map((a) => cell(fmtWidth(fittedQ(peak, a.i)))),
      },
      {
        key: "Trend at this |Q|",
        title: "The trend of the measured widths (a line through the narrower peaks) at this peak's |Q|",
        cells: axes.map((a) => cell(fmtWidth(standing.trend[a.i]), "dim")),
      },
    ],
  };
}

const listOf = (xs: string[]) => (xs.length > 1 ? `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}` : xs[0] ?? "");

/** In one sentence, where the peak's widths stand against the trend at its |Q|. */
export function peakReading(
  peak: BraggPeakWidth,
  s: PeakStanding,
  axes: readonly { i: number; label: string }[],
  factor: number,
  floors?: readonly (number | null)[] | null,
  floorsExact = true, // false: the floors are the estimate read off the record's flags
): string {
  const flagged = axes.filter((a) => resLimited(peak, a.i));
  const atFloor = flagged.map((a) => a.label);
  // The floor in figures only where every flagged width is under the figure
  // the page has for it, as its row reads (widthText): one figure when they
  // print alike.  Else no figure, as the row's "at the floor".
  const under = flagged.length > 0 && flagged.every((a) => underFloor(measuredQ(peak, a.i), floors?.[a.i]));
  const figures = under ? flagged.map((a) => floorNumber(floors![a.i]!)) : [];
  const list = new Set(figures).size === 1 ? figures[0] : figures.join(", ");
  const figure = !under ? "" : floorsExact ? ` (${list} Å⁻¹)` : ` (about ${list} Å⁻¹, an estimate)`;
  // (no sentence opens with an axis's name: a capital θ or ρ is another letter)
  const floorNote = !atFloor.length
    ? ""
    : `${under ? `Under half a voxel${figure}` : "At the half-voxel floor"} along ${listOf(atFloor)}: the grid sets ${atFloor.length > 1 ? "those widths" : "that width"}, not the peak.`;
  if (s.cls === "none") return "No width is recorded for this peak, so it has no place against the trend.";
  if (s.cls === "broad") {
    const wide = axes.filter((a) => s.broad[a.i]).map((a) => `${a.label} ${s.ratio[a.i]!.toFixed(1)}×`);
    return `Broader than the trend at this |Q|: ${wide.join(", ")}. ${floorNote}`.trim();
  }
  if (s.cls === "res") return floorNote;
  if (s.ratio.every((r) => r == null)) return "Too few measured peaks to draw a trend to compare with.";
  return `Within ${factor}× the trend at this |Q| on every axis: ${axes.map((a) => `${a.label} ${s.ratio[a.i] != null ? `${s.ratio[a.i]!.toFixed(1)}×` : "—"}`).join(", ")}.`;
}

/**
 * The slices' legend: an entry for each thing drawn on at least one of the
 * three slices, and no other.  The punch ellipsoid is drawn on every slice
 * that is drawn; null while none is (loading, or failed).
 */
/** One slice, for the legend: is it drawn at all (in the layout, loaded, not failed), and what is on it. */
export interface SliceState extends SliceDrawn {
  shown: boolean;
}
/** What the slices that are drawn show between them; null when none is drawn. */
export function slicesDrawn(tiles: readonly SliceState[]): SliceDrawn | null {
  const on = tiles.filter((t) => t.shown);
  if (!on.length) return null;
  return { measured: on.some((t) => t.measured), floor: on.some((t) => t.floor), q: on.some((t) => t.q), swept: on.some((t) => t.swept) };
}

export interface SliceDrawn {
  measured: boolean; // a measured-width ellipse (both of a slice's widths above zero)
  floor: boolean; // a floor ellipse
  q: boolean; // the arrow along Q
  swept: boolean; // tail-sweep voxels
}
export type SliceLegendKey = "punch" | "measured" | "floor" | "q" | "swept";
export function sliceLegend(drawn: SliceDrawn | null): SliceLegendKey[] {
  if (!drawn) return []; // no slice is drawn yet (loading, or failed)
  return ["punch", ...(["measured", "floor", "q", "swept"] as const).filter((k) => drawn[k])];
}
