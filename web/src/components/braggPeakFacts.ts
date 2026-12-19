// What the Bragg page says of one peak, as rows: the facts and the per-axis
// widths, split into what stays in sight and what folds behind "More".  Pure,
// so the peak panel and the card a click on a slice opens read one peak the
// same way.  A field the record does not hold keeps its row and says so: a
// row that came and went would read as an oversight.

import type { BraggPeakWidth } from "../api/types";
import { fittedQ, measurable, measuredQ, resLimited, type PeakStanding } from "./braggPopulation";

/** A width that could not be measured (no positive excess, or too few voxels). */
export const NOT_MEASURED = "not measured";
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

export interface WidthCell {
  text: string;
  tone?: "res" | "broad" | "dim"; // at the half-voxel floor · broader than trend · a reference value
}
/** One row of the widths table: a cell per axis, or `missing` across the row. */
export interface WidthRow {
  key: string;
  title?: string;
  cells?: WidthCell[];
  missing?: string;
}

const cell = (text: string, tone?: WidthCell["tone"]): WidthCell => (tone ? { text, tone } : { text });

/** The peak's widths per axis (Å⁻¹): `shown` stay in sight, `more` fold behind "More". */
export function widthRows(peak: BraggPeakWidth, standing: PeakStanding, axes: readonly { i: number }[]): { shown: WidthRow[]; more: WidthRow[] } {
  const measured = measurable(peak);
  return {
    shown: [
      {
        key: "Measured",
        title: "The peak's own width on the same scale, without the pad or the floor",
        ...(measured
          ? { cells: axes.map((a) => cell(fmtWidth(measuredQ(peak, a.i)), resLimited(peak, a.i) ? "res" : standing.broad[a.i] ? "broad" : undefined)) }
          : { missing: NOT_MEASURED }),
      },
      {
        key: "Measured ÷ trend",
        ...(measured
          ? { cells: axes.map((a) => cell(standing.ratio[a.i] != null ? `${standing.ratio[a.i]!.toFixed(2)}×` : "—", standing.broad[a.i] ? "broad" : undefined)) }
          : { missing: NOT_MEASURED }),
      },
    ],
    more: [
      {
        key: "Punch radius",
        title: "The half-width of the hole the punch cut along each axis, pad and floor included",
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
