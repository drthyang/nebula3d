// Real-space lengths on the ΔPDF, Compare, Q–R and Figure pages.  With a unit
// cell every axis is in Å.  Without one (the file's UB matrix is the identity)
// no length in Å exists: x, y and z are fractions of the unknown a, b and c, so
// each axis has a unit of its own and lengths across two axes are never given.

import type { DeltaPdfMeta, Lattice } from "../api/types";
import { DEFAULT_DPDF_HALF } from "../state/dpdfStore";
import type { Viewport } from "./viewport";

export type RealAxis = "x" | "y" | "z";

/** The server's `length_unit` of a ΔPDF without a cell (nebula3d.server.deltapdf). */
export const NO_CELL_LENGTH_UNIT = "a, b, c";

export const NO_CELL_NOTICE = "No unit cell in this file: distances are in units of a, b, c, not Å.";
export const NO_CELL_TIP =
  "NEBULA3D reads a UB matrix equal to the identity as no cell. A real cubic cell with a = 2π = 6.28319 Å and no rotation gives the same matrix: if that is yours, one unit is 6.28319 Å. The page draws a, b and c equally long.";
/** The Lattice line of the pages. */
export const NO_CELL_LATTICE = "none in this file";
/** Under the correlation panel's cell boxes. */
export const NO_CELL_CORRELATION =
  "This file has no cell: the lengths come from the cell you type here, with right angles between a, b and c.";
/** The hint above it: the vectors are placed in cells, so they move with the length typed. */
export const NO_CELL_REPEAT =
  "Where the features repeat. A length 1 % off puts the correlation length along it about 1 % off.";
/** Under its resolution box: Q is read from the identity, so a width's unit is the index. */
export const NO_CELL_WIDTHS =
  "Widths of straight cuts along H, K or L on this file's pages are in reciprocal lattice units. If a, b and c are at right angles, multiply by 2π/a, 2π/b or 2π/c for Å⁻¹.";

const NAME: Record<RealAxis, string> = { x: "x_H", y: "y_K", z: "z_L" };
const UNIT: Record<RealAxis, string> = { x: "a", y: "b", z: "c" };

/** Whether a ΔPDF's axes are in units of a, b, c (false until its metadata are there). */
export function pdfHasNoCell(meta: Pick<DeltaPdfMeta, "length_unit"> | null | undefined): boolean {
  return meta?.length_unit === NO_CELL_LENGTH_UNIT;
}

/**
 * Whether a volume's cell is known to be missing (false until its metadata are
 * there).  Not for a ΔPDF: an old file in Å may record no lengths (pdfHasNoCell).
 */
export function latticeMissing(lat: Lattice | null | undefined): boolean {
  return lat != null && lat.a == null && lat.b == null && lat.c == null;
}

export const axisUnit = (a: RealAxis, noCell: boolean): string => (noCell ? UNIT[a] : "Å");
export const axisName = (a: RealAxis, noCell: boolean): string => (noCell ? a : NAME[a]);
/** "x (a)" */
export const axisNameWithUnit = (a: RealAxis, noCell: boolean): string => `${axisName(a, noCell)} (${axisUnit(a, noCell)})`;

/** One cut: "z = 2.00 c", or "z_L = 2.00 Å". */
export function cutText(a: RealAxis, value: number, noCell: boolean): string {
  return `${axisName(a, noCell)} = ${value.toFixed(2)} ${axisUnit(a, noCell)}`;
}

/** A view's caption: "fixed z · 2.00 c". */
export function axisCaption(a: RealAxis, value: number, noCell: boolean): string {
  return `fixed ${a} · ${value.toFixed(2)} ${axisUnit(a, noCell)}`;
}

/** A point: "x = 2.00 a, y = 1.00 b, z = 0.00 c", or "x_H 2.00 · y_K 1.00 · z_L 0.00 Å". */
export function positionText(at: readonly (readonly [RealAxis, number])[], noCell: boolean): string {
  if (noCell) return at.map(([a, v]) => cutText(a, v, true)).join(", ");
  return `${at.map(([a, v]) => `${NAME[a]} ${v.toFixed(2)}`).join(" · ")} Å`;
}

const sig3 = (x: number): string => String(Number(x.toPrecision(3)) + 0);
/** A feature's place without a cell, to three figures: "x = 2 a, y = 1 b, z = 0 c". */
export const unitPosition = (v: readonly number[]): string =>
  (["x", "y", "z"] as const).map((a, i) => `${a} = ${sig3(v[i])} ${UNIT[a]}`).join(", ");
/** The same as a label on a view: "(2, 1, 0)". */
export const vectorText = (v: readonly number[]): string => `(${v.map(sig3).join(", ")})`;

/** An Å length of the pages' own (an opening view, a colour hint) in the file's units: without a cell 2π Å count as one a, b or c. */
export function pageLength(angstrom: number, noCell: boolean): number {
  return noCell ? angstrom / (2 * Math.PI) : angstrom;
}

/** Half-width a real-space view opens at: ±40 Å, or the same picture without a cell. */
export const openingHalf = (noCell: boolean): number => pageLength(DEFAULT_DPDF_HALF, noCell);
export const openingView = (noCell: boolean): Viewport => ({ cx: 0, cy: 0, half: openingHalf(noCell) });

/** The key of a plane's view in dpdfStore: a zoom set in Å is not reused in a, b, c, nor the reverse. */
export const viewKey = (plane: string, noCell: boolean): string => (noCell ? `${plane}:a,b,c` : plane);

/** A half-width as the views write it. */
export function fmtHalf(h: number): string {
  return h >= 100 ? h.toFixed(0) : h >= 1 ? h.toFixed(1) : h.toPrecision(2);
}

/** The view's size: "±40.0 Å", or per axis "±6.4 a, ±6.4 b". */
export function viewSizeText(half: number, unitX: string, unitY: string = unitX): string {
  const size = (unit: string) => `±${fmtHalf(half)} ${unit}`;
  return unitX === unitY ? size(unitX) : `${size(unitX)}, ${size(unitY)}`;
}

/** The Q–R page's |R| band without a cell: its radius is √(x² + y² + z²) in units of a, b, c. */
export const NO_CELL_RADIUS = "Radius, taking a = b = c";

/** The far end of the radius band: the data's largest radius up to the band's next step (1 Å, or 0.1). */
export const radiusSpan = (max: number, noCell: boolean): number => (noCell ? Math.ceil(max * 10) / 10 : Math.ceil(max));

/** "0 … 40 Å", or "0.0 … 6.4 a". */
export function radiusBandText(band: { min: number; max: number }, noCell: boolean): string {
  return noCell ? `${band.min.toFixed(1)} … ${band.max.toFixed(1)} a` : `${band.min.toFixed(0)} … ${band.max.toFixed(0)} Å`;
}

/** The labels and units of a real-space view (ViewFrame's `axes`, without its scales). */
export function viewFrameAxes(h: RealAxis, v: RealAxis, noCell: boolean) {
  return noCell
    ? { xLabel: axisName(h, true), yLabel: axisNameWithUnit(v, true), unit: UNIT[h], fovUnit: UNIT[h], fovUnitY: UNIT[v] }
    : { xLabel: NAME[h], yLabel: NAME[v], unit: "Å", fovUnit: "Å" };
}

const CUBE: Lattice = { a: 2 * Math.PI, b: 2 * Math.PI, c: 2 * Math.PI, alpha: 90, beta: 90, gamma: 90 };

/**
 * The cell reciprocal space is drawn with.  Without one h, k and l are drawn as
 * they are, on equal axes at right angles: the cube a = b = c = 2π, for which
 * 2π/a = 1.  For drawing only; no length of it is ever shown.
 */
export function drawnLattice<T extends Lattice | null | undefined>(lat: T): T | Lattice {
  return latticeMissing(lat) ? CUBE : lat;
}
