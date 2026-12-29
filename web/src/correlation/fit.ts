// The correlation-length panel of the 3D-ΔPDF page (components/CorrelationPanel.tsx),
// without its drawing: what its fields ask of the fit
// (nebula3d.analysis.correlation_length, POST /api/deltapdf/{id}/correlation-lengths),
// and what it says about a fit that came back. docs/algorithms/correlation_length.md
// has the model; nothing here fits anything.

import type { CorrelationFit, CorrelationRequest } from "../api/types";
import { parseCoordinate } from "../structure/cif";
import { centringShifts, type Centering } from "../structure/symops";

type Vec3 = [number, number, number];

/** The panel's fields as typed; a blank text field is the fit's default. */
export interface CorrelationInputs {
  k: string; // the propagation vector, r.l.u.: "1/3 0 0"; blank: no sign pattern
  resolution: string; // Gaussian FWHM, Å⁻¹: one value, or three on straight cuts along a*, b*, c*; blank: none
  rMax: string; // Å; blank: every vector in the volume
  centering: Centering | null; // the vectors fitted; null: the structure's centring, else P
  symmetry: string | null; // a Laue class by name (state/laue.ts presets); null: the one the dataset declares
  lat: Vec3 | null; // cell lengths to place the vectors at, Å; null: the ΔPDF's own
  form: DecayForm;
  isotropic: boolean; // one length for every direction
}

/** exp(−r/ξ), or the Ornstein–Zernike exp(−r/ξ)/r of a correlation in three dimensions. */
export type DecayForm = "exponential" | "oz";
export const DECAY_FORMS: readonly DecayForm[] = ["exponential", "oz"];
export const FORM_WORDS: Record<DecayForm, { label: string; title: string; power: number }> = {
  exponential: { label: "exp(−r/ξ)", title: "A plain exponential decay", power: 0 },
  oz: {
    label: "exp(−r/ξ)/r",
    title: "Ornstein–Zernike: the transform of a Lorentzian peak of half-width 1/ξ in three dimensions",
    power: 1,
  },
};

export const BLANK_INPUTS: CorrelationInputs = {
  k: "",
  resolution: "",
  rMax: "",
  centering: null,
  symmetry: null,
  lat: null,
  form: "exponential",
  isotropic: false,
};

const parts = (text: string): string[] =>
  text
    .trim()
    .replace(/^[()[\]⟨⟩\s]+|[()[\]⟨⟩\s]+$/g, "")
    .split(/[\s,;]+/)
    .filter(Boolean);

/** A field's reading: its value (undefined for a blank field), or why it cannot be read. */
export type Read<T> = { value?: T; error?: string };

/** k as three components, each a decimal or a fraction (1/3). */
export function readK(text: string): Read<Vec3> {
  const p = parts(text);
  if (!p.length) return {};
  const v = p.map(parseCoordinate);
  if (p.length !== 3 || v.some((x) => x === null)) {
    return { error: "k is three numbers along a*, b*, c*, such as 1/3 0 0" };
  }
  if (v.every((x) => x === 0)) return { error: "k = (0 0 0) is no modulation: leave the field blank" };
  return { value: v as Vec3 };
}

/** The resolution's FWHM: one width for every direction, or three, each on a straight cut through the peak's centre along a*, b*, c*. */
export function readResolution(text: string): Read<number | Vec3> {
  const p = parts(text);
  if (!p.length) return {};
  const v = p.map(Number);
  if ((p.length !== 1 && p.length !== 3) || v.some((x) => !Number.isFinite(x) || x < 0)) {
    return { error: "The FWHM is one width in Å⁻¹, or three, each on a straight cut through the peak's centre along a*, b*, c*" };
  }
  if (v.every((x) => x === 0)) return {};
  return { value: v.length === 1 ? v[0] : (v as Vec3) };
}

/** The longest vector fitted, Å. */
export function readRMax(text: string): Read<number> {
  if (!text.trim()) return {};
  const v = Number(text);
  return Number.isFinite(v) && v > 0 ? { value: v } : { error: "The range is a length in Å" };
}

/** The pair differences a centring fits: the lattice vectors and its translations. */
export function centringDifferences(centering: Centering): Vec3[] {
  return [[0, 0, 0], ...centringShifts(centering).map((s) => [...s] as Vec3)];
}

/** Bootstrap fits per request: the fit's own default. */
export const N_BOOT = 200;

/**
 * What the fields ask of the fit, or the fields that cannot be read (then no
 * request: nothing is asked while one stands). `structure` is the centring of
 * the structure drawn on the page, used while the panel's own is not set.
 */
export function correlationRequest(
  inputs: CorrelationInputs,
  structure: Centering | null,
): { request: CorrelationRequest | null; errors: Partial<Record<"k" | "resolution" | "rMax", string>> } {
  const k = readK(inputs.k);
  const resolution = readResolution(inputs.resolution);
  const rMax = readRMax(inputs.rMax);
  const errors: Partial<Record<"k" | "resolution" | "rMax", string>> = {};
  if (k.error) errors.k = k.error;
  if (resolution.error) errors.resolution = resolution.error;
  if (rMax.error) errors.rMax = rMax.error;
  if (Object.keys(errors).length) return { request: null, errors };
  const centering = inputs.centering ?? structure ?? "P";
  const request: CorrelationRequest = { n_boot: N_BOOT };
  if (inputs.lat) request.lat = inputs.lat;
  if (centering !== "P") request.differences = centringDifferences(centering);
  if (inputs.symmetry) request.symmetry = inputs.symmetry;
  if (k.value) request.modulation = k.value;
  if (resolution.value !== undefined) request.resolution_fwhm = resolution.value;
  if (FORM_WORDS[inputs.form].power) request.power = FORM_WORDS[inputs.form].power;
  if (rMax.value !== undefined) request.r_max = rMax.value;
  if (inputs.isotropic) request.isotropic = true;
  return { request, errors };
}

/* ------------------------------------------------------------ reading a fit */

/**
 * The cell boxes after `text` is typed in box `i`: the lengths so far, and the
 * whole cell once all three are there (a ΔPDF without a cell starts with none).
 * An emptied box is empty again while the cell is not whole. Null when the
 * text is no length.
 */
export function typedCell(cell: readonly (number | null)[], i: number, text: string): { cell: (number | null)[]; whole: Vec3 | null } | null {
  if (!text && cell.every((c) => c !== null)) return null;
  const v = text ? Number(text) : null;
  if (v !== null && !(Number.isFinite(v) && v > 0)) return null;
  const next = cell.map((c, j) => (j === i ? v : c));
  return { cell: next, whole: wholeCell(next) };
}

/** Cell lengths as typed, null while a box is empty. */
export type TypedCell = readonly (number | null)[];

/** The typed lengths once all three are there. */
export const wholeCell = (cell: TypedCell | undefined): Vec3 | null =>
  cell?.length === 3 && cell.every((c) => c !== null) ? (cell as Vec3) : null;

/** The lengths in the boxes: a whole typed cell, else the ΔPDF's own; without a unit cell those typed so far. */
export const shownCell = (typed: TypedCell | undefined, own: TypedCell, noCell: boolean): TypedCell =>
  wholeCell(typed) ?? (noCell ? (typed ?? [null, null, null]) : own);

/**
 * What is kept once box `i` holds `text`: the lengths, null to forget them (the
 * file's own typed back), undefined to change nothing.  Without a unit cell the
 * boxes fill one by one; with one only a whole cell is kept.
 */
export function typedLength(typed: TypedCell | undefined, own: TypedCell, noCell: boolean, i: number, text: string): TypedCell | null | undefined {
  const next = typedCell(shownCell(typed, own, noCell), i, text);
  if (!next || (!next.whole && !noCell)) return undefined;
  const same = next.whole?.every((c, j) => own[j] !== null && Math.abs(c - own[j]!) < 1e-9);
  return same ? null : next.cell;
}

/** A length in Å as the panel writes it: three figures, no more than two decimals. */
export function fmtLength(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const a = Math.abs(v);
  return a >= 100 ? v.toFixed(0) : a >= 10 ? v.toFixed(1) : v.toFixed(2);
}

/** The bootstrap's 16th to 84th percentile, or a dash when it was not measured. */
export function rangeText(low: number | null | undefined, high: number | null | undefined): string {
  return low == null || high == null ? "—" : `${fmtLength(low)} – ${fmtLength(high)}`;
}

/** A direction along a, b, c as [u v w], components to two decimals. */
export function uvwText(v: readonly number[]): string {
  return `[${v.map((x) => Number(x.toFixed(2)) + 0).join(" ")}]`;
}

/** Whether the principal directions are a, b and c themselves (then the axis table says everything). */
export function alongAxes(fit: CorrelationFit): boolean {
  return fit.directions_uvw.every((v) => v.filter((x) => Math.abs(x) > 0.02).length === 1);
}

const CEILING_WORDS: Record<CorrelationFit["ceiling_from"], string> = {
  range: "the vectors fitted reach no further",
  punch: "a longer correlation is a peak narrower than the punch, removed with the Bragg peak",
  resolution: "the resolution damps the features to 1/e there; with three widths, in the direction where the peak is widest",
};
export const ceilingWhy = (fit: CorrelationFit): string => CEILING_WORDS[fit.ceiling_from];

/** A plateau of this many σ or more is said aloud: the lengths were measured on top of it. */
export const PLATEAU_NOTE = 3;
/** With no k given, a scatter at or above this is said aloud: often an unmodelled sign pattern. */
export const SCATTER_NOTE = 0.9;
/** A share of the features with k's signs below this is said aloud: near ½ it is not the pattern. */
export const AGREEMENT_NOTE = 0.75;

export interface FitNote {
  tone: "warn" | "info";
  text: string;
}

const AXES = ["a", "b", "c"] as const;
const list = (names: readonly string[]) =>
  names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;

/**
 * What to keep in mind when reading a fit (the "Reading the result" part of
 * docs/algorithms/correlation_length.md), worst first: a length at its
 * ceiling, a plateau, signs that are not k's, a scatter with no k, a length
 * that rests on the first shells.
 */
export function fitNotes(fit: CorrelationFit): FitNote[] {
  const notes: FitNote[] = [];
  const at = AXES.filter((_, i) => fit.xi_axes[i] >= fit.ceiling);
  const reach = AXES.filter((_, i) => fit.xi_axes[i] < fit.ceiling && (fit.xi_axes_high[i] ?? 0) >= fit.ceiling);
  if (at.length) {
    notes.push({
      tone: "warn",
      text: `ξ along ${list(at)} is at the ceiling of ${fmtLength(fit.ceiling)} Å (${ceilingWhy(fit)}): not distinguished from no decay.`,
    });
  }
  if (reach.length) {
    notes.push({
      tone: "info",
      text: `The upper limit along ${list(reach)} reaches the ceiling of ${fmtLength(fit.ceiling)} Å: read it as a lower bound.`,
    });
  }
  if (fit.plateau >= PLATEAU_NOTE) {
    notes.push({
      tone: "warn",
      text: `A plateau of ${fit.plateau.toFixed(1)}σ does not decay inside the volume: long-range order, or Bragg intensity the punch left. Check the punch before reading the lengths.`,
    });
  }
  if (fit.pattern_agreement !== null && fit.pattern_agreement < AGREEMENT_NOTE) {
    notes.push({
      tone: "warn",
      text: `Only ${Math.round(fit.pattern_agreement * 100)} % of the features have this k's signs (near 50 % it is not the pattern).`,
    });
  }
  if (fit.modulation === null && fit.scatter >= SCATTER_NOTE) {
    notes.push({
      tone: "info",
      text: "The sizes are spread about zero, so what is fitted is the decay of that spread. If the correlation has a propagation vector, give k.",
    });
  }
  if (Math.min(...fit.xi_axes) <= fit.r_nearest) {
    notes.push({
      tone: "info",
      text: `The shortest length is no longer than the nearest vector fitted (${fmtLength(fit.r_nearest)} Å): it rests on the first one or two shells.`,
    });
  }
  return notes;
}

/* ------------------------------------------------------------- the decay plot */

/** The fitted envelope A·exp(−ρ)·ρ^(−power) + plateau, in σ. */
export function envelopeAt(fit: CorrelationFit, rho: number): number {
  return fit.amplitude * Math.exp(-rho) * rho ** -fit.power + fit.plateau;
}

export interface DecayPoint {
  rho: number; // distance in correlation lengths along the vector's own direction
  size: number; // σ on the fitted envelope's scale
  value: number; // as read, σ (signed)
  r: number; // Å
  feature: boolean; // |value| at or above the fit's threshold
}

/** The plot's points, features last (drawn over the rest). */
export function decayPoints(fit: CorrelationFit): DecayPoint[] {
  const { r, rho, value, gain, damping } = fit.points;
  const out: DecayPoint[] = [];
  for (let i = 0; i < rho.length; i++) {
    if (!(gain[i] > 0) || !(rho[i] > 0)) continue;
    const size = (Math.abs(value[i]) - damping[i] * fit.plateau) / gain[i] + fit.plateau;
    out.push({ rho: rho[i], size, value: value[i], r: r[i], feature: Math.abs(value[i]) >= fit.min_sigma });
  }
  return out.sort((p, q) => Number(p.feature) - Number(q.feature));
}

/** Decades shown below the largest size: sizes under it sit on the plot's floor. */
export const DECADES = 4;

/**
 * The plot's scales: ρ linear from 0, size logarithmic over at most DECADES
 * below the top (the larger of the largest point and the envelope at the
 * nearest one), down to no lower than a tenth of σ.
 */
export function decayScales(fit: CorrelationFit, points: readonly DecayPoint[]): { rhoMax: number; top: number; floor: number } {
  const rhoMax = points.reduce((m, p) => Math.max(m, p.rho), 0) || 1;
  const rhoMin = points.reduce((m, p) => Math.min(m, p.rho), Infinity);
  const largest = points.reduce((m, p) => Math.max(m, p.size), 0);
  const top = 10 ** Math.ceil(Math.log10(Math.max(largest, envelopeAt(fit, Number.isFinite(rhoMin) ? rhoMin : 1), 1)));
  const lowest = points.reduce((m, p) => (p.size > 0 ? Math.min(m, p.size) : m), Infinity);
  const floor = 10 ** Math.floor(Math.log10(Math.max(lowest, top / 10 ** DECADES, 0.1)));
  return { rhoMax, top, floor: Math.min(floor, top / 10) };
}

/** The powers of ten from `floor` to `top`. */
export function decadeTicks(floor: number, top: number): number[] {
  const out: number[] = [];
  for (let e = Math.round(Math.log10(floor)); e <= Math.round(Math.log10(top)); e++) out.push(10 ** e);
  return out;
}
