// The half-voxel floor of the Bragg page's widths, and how a width at it is
// written.
//
// The punch flags a measured width as resolution-limited when it is under
// half a voxel along its axis (nebula3d.pipeline bragg_profile_from_records):
// the grid sets such a width, not the peak, so the page never prints it as a
// number ("0.000").  It prints "under <the floor>", and no ratio to the trend.
//
// The record holds the flags, not the floor.  The floor follows from the
// volume's grid, as the punch computes it, and is checked here against every
// flag of the record:
//   - a record on the spherical frame (widths along ρ, θ, φ): along a unit
//     vector û it is ½·√(Σⱼ (û·vⱼ)²), with vⱼ one voxel step along grid axis
//     j as a Q vector (UB's column j × the step, Å⁻¹), per peak;
//   - a record on the reciprocal axes (a*, b*, c*): the flag is set on the
//     r.l.u. width along the grid axis, under half a step; in Å⁻¹ along that
//     axis the floor is ½ · step · |the axis's reciprocal vector|.
// Where the grid is not known or a flag disagrees, the page falls back to an
// estimate read off the flags (braggPopulation.floorEstimate) and says so.
//
// A record on the reciprocal axes also gets its Å⁻¹ figures from here
// (recordWidths).  That record holds no covariance, only half-widths along
// the grid's h, k and l, so what the page can truly show is the peak's
// extent along each reciprocal axis: the r.l.u. half-width × the length of
// a*, b* or c*, for the measured width and the punch ellipsoid alike.  On an
// oblique cell that is not a width along a direction (√(ûᵀΣû) needs the
// covariance), and the page heads it "extent" along h, k, l and says so.  It
// does not read the record's own Å⁻¹ figures there: they are along Cartesian
// axes, and the measured ones lose the finite widths of a peak that has one
// width of zero (they read 0).

import type { BraggPeakWidth } from "../api/types";
import { floorEstimate, measuredQ, resLimited } from "./braggPopulation";

type V3 = [number, number, number];

/** The volume's grid as the floor needs it: UB (hkl → Q, Å⁻¹) and a voxel's size along H, K, L (r.l.u.). */
export interface Grid {
  ub: readonly (readonly number[])[];
  steps: readonly [number, number, number];
}

const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm = (v: V3) => Math.hypot(v[0], v[1], v[2]);
const unit = (v: V3, n = norm(v)): V3 => [v[0] / n, v[1] / n, v[2] / n];

/**
 * The spherical frame (ρ̂, θ̂, φ̂) at a peak, as the punch builds it
 * (nebula3d.analysis.footprint.spherical_frame): ρ̂ = Q/|Q|;
 * φ̂ = ẑ × ρ̂ / |ẑ × ρ̂| with ẑ the unit c* (â* for ẑ when Q ∥ c*);
 * θ̂ = φ̂ × ρ̂.  Null at the origin.
 */
export function sphericalFrame(ub: Grid["ub"], hkl: readonly number[]): [V3, V3, V3] | null {
  const col = (j: number): V3 => [ub[0][j], ub[1][j], ub[2][j]];
  const q: V3 = [0, 1, 2].map((i) => ub[i][0] * hkl[0] + ub[i][1] * hkl[1] + ub[i][2] * hkl[2]) as V3;
  const nq = norm(q);
  if (!(nq > 0) || !Number.isFinite(nq)) return null;
  const rho = unit(q, nq);
  let phi = cross(unit(col(2)), rho);
  if (norm(phi) < 1e-8) phi = cross(unit(col(0)), rho);
  const phiHat = unit(phi);
  return [rho, cross(phiHat, rho), phiHat];
}

/** Half a voxel along the unit vector `u` (Å⁻¹): ½·√(Σⱼ (û·vⱼ)²), vⱼ = UB's column j × the step along axis j. */
export function halfVoxelAlong(grid: Grid, u: readonly number[]): number {
  let sum = 0;
  for (let j = 0; j < 3; j++) {
    const along = (u[0] * grid.ub[0][j] + u[1] * grid.ub[1][j] + u[2] * grid.ub[2][j]) * grid.steps[j];
    sum += along * along;
  }
  return 0.5 * Math.sqrt(sum);
}

/** The grid of a volume, from its meta; null when the meta holds no UB. */
export function gridOf(meta: { ub_matrix?: number[][] | null; shape: readonly number[]; h_range: readonly number[]; k_range: readonly number[]; l_range: readonly number[] } | null | undefined): Grid | null {
  const ub = meta?.ub_matrix;
  if (!meta || !ub || ub.length !== 3 || ub.some((r) => r.length !== 3 || r.some((v) => !Number.isFinite(v)))) return null;
  const steps = [meta.h_range, meta.k_range, meta.l_range].map((r, i) => Math.abs(r[1] - r[0]) / Math.max(1, meta.shape[i] - 1)) as V3;
  return steps.every((s) => s > 0 && Number.isFinite(s)) ? { ub, steps } : null;
}

export interface Floors {
  /** True: computed from the grid and in step with every flag of the record.  False: the estimate read off the flags. */
  exact: boolean;
  /** Per peak (as `peaks`), per width axis: the floor its width was tested against (Å⁻¹), null when not known. */
  perPeak: (number | null)[][];
  /** Per width axis, the lowest and the highest floor over the peaks (equal on a grid whose voxels are as long in every direction); null when not known. */
  range: ([number, number] | null)[];
}

/** A flag and a computed floor disagree only beyond this relative margin (the page reads the grid through JSON). */
const AGREE = 1e-6;

/** |column a of UB|: the length of the reciprocal vector of grid axis `a` (Å⁻¹ per r.l.u.). */
const axisLength = (grid: Grid, a: number): number => Math.hypot(grid.ub[0][a], grid.ub[1][a], grid.ub[2][a]);

const rangeOf = (perPeak: readonly (number | null)[][], a: number): [number, number] | null => {
  const v = perPeak.map((f) => f[a]).filter((x): x is number => x != null && Number.isFinite(x));
  return v.length ? [Math.min(...v), Math.max(...v)] : null;
};

/**
 * Does the page show this record's figures as extents along h, k and l
 * (recordWidths): a record on the reciprocal axes, with the grid known?
 */
export const showsExtents = (spherical: boolean, grid: Grid | null): boolean => !spherical && grid != null;

/**
 * The peaks with the Å⁻¹ figures the page shows.  A record on the spherical
 * frame is taken as it is.  For one on the reciprocal axes, where the grid
 * is known, the measured width and the punch ellipsoid's half-width along
 * axis a are both the recorded r.l.u. half-width × |that axis's reciprocal
 * vector| (Å⁻¹): the peak's extent along h, k and l (showsExtents).  Where
 * the grid is not known, the record's own Å⁻¹ figures are kept, except a
 * measured one that reads 0 beside an r.l.u. width above zero, which the
 * record lost: it becomes "no figure" (NaN, shown as "—").
 */
export function recordWidths(peaks: readonly BraggPeakWidth[], spherical: boolean, grid: Grid | null): BraggPeakWidth[] {
  if (spherical) return peaks as BraggPeakWidth[];
  return peaks.map((p) => {
    const hkl = p.measured_width_hkl, q = p.measured_width_q;
    const along = (w: readonly number[]) => w.map((x, a) => Math.abs(x) * axisLength(grid!, a)) as [number, number, number];
    // the punch ellipsoid, on the same footing as the measured width
    const out: BraggPeakWidth = grid && p.width_hkl?.length === 3 ? { ...p, width_q: along(p.width_hkl) } : p;
    if (!hkl || !q) return out;
    const measured_width_q = grid ? along(hkl) : q.map((w, a) => (Math.abs(hkl[a]) > 0 && !(w > 0) ? NaN : w));
    return { ...out, measured_width_q: measured_width_q as [number, number, number] };
  });
}

/**
 * The half-voxel floor of every peak's widths: from the grid where that is
 * sound, else the estimate (see the top of this file).  `peaks` are those
 * the page shows (recordWidths).
 */
export function widthFloors(peaks: readonly BraggPeakWidth[], spherical: boolean, grid: Grid | null): Floors {
  if (grid) {
    const own = [0, 1, 2].map((a) => 0.5 * grid.steps[a] * axisLength(grid, a));
    const perPeak = peaks.map((p) => {
      if (!spherical) return own;
      const frame = sphericalFrame(grid.ub, p.center_hkl);
      return frame ? frame.map((u) => halfVoxelAlong(grid, u)) : [null, null, null];
    });
    const agrees = peaks.every((p, i) =>
      [0, 1, 2].every((a) => {
        // the width the flag was set on, and its floor: Å⁻¹ along ρ, θ, φ; r.l.u. along H, K, L
        const w = spherical ? measuredQ(p, a) : (p.measured_width_hkl?.[a] ?? null);
        const f = spherical ? perPeak[i][a] : 0.5 * grid.steps[a];
        if (p.resolution_limited == null || w == null) return true;
        if (f == null) return false;
        return resLimited(p, a) === w < f || Math.abs(w - f) <= AGREE * f;
      }),
    );
    if (agrees) return { exact: true, perPeak, range: [0, 1, 2].map((a) => rangeOf(perPeak, a)) };
  }
  const axis = [0, 1, 2].map((a) => floorEstimate(peaks, a, "q", spherical));
  return { exact: false, perPeak: peaks.map(() => axis), range: axis.map((f) => (f != null ? [f, f] : null)) };
}

/** Do an axis's floors differ from peak to peak by more than a hundredth? */
export const floorVaries = (range: readonly [number, number] | null | undefined): boolean => range != null && range[1] > range[0] * 1.01;

/**
 * A floor as the page prints it: three decimals, never below the floor
 * itself, so that "under 0.038" holds for every width under a floor of
 * 0.0374.  A floor under 0.001 prints as 0.001, never as 0.000.
 */
export function floorNumber(floor: number): string {
  let thousandths = Math.max(1, Math.ceil(floor * 1000));
  // (the product can land a hair over a whole number: 0.037 × 1000 = 37.000000000000004)
  if (thousandths > 1 && (thousandths - 1) / 1000 >= floor) thousandths -= 1;
  return (thousandths / 1000).toFixed(3);
}

/** Is a flagged width under the figure the page has for its floor (always, for a floor from the grid; not always for an estimate)? */
export const underFloor = (w: number | null | undefined, floor: number | null | undefined): boolean =>
  w != null && Number.isFinite(w) && floor != null && floor > 0 && w < floor;

/**
 * A measured width as the page prints it (Å⁻¹).  One the punch flagged at
 * the half-voxel floor is never a number: "under <floor>", or "at the floor"
 * when the floor is not known or the width is not under the figure the page
 * has for it (an estimate).  "—" for no width.  `short` is the peak table's
 * form, a column as wide as a number: "<0.038", "floor".
 */
export function widthText(w: number | null | undefined, flagged: boolean, floor: number | null | undefined, short = false): string {
  if (w == null || !Number.isFinite(w)) return "—";
  if (!flagged) return w.toFixed(3);
  if (underFloor(w, floor)) return short ? `<${floorNumber(floor!)}` : `under ${floorNumber(floor!)}`;
  return short ? "floor" : "at the floor";
}
