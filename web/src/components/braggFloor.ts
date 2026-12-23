// The half-voxel floor of the Bragg page's widths, and how a width at it is
// written.
//
// The punch flags a measured width as resolution-limited when it is under
// half a voxel along its axis (nebula3d.pipeline bragg_profile_from_records):
// the grid sets such a width, not the peak, so the page never prints it as a
// number ("0.000").  It prints "under <the floor>", and no ratio to the trend.
//
// The record holds the flags, not the floor.  For a record on the spherical
// frame (widths along ρ, θ, φ) the floor follows from the volume's grid, as
// the punch computes it: along a unit vector û it is ½·√(Σⱼ (û·vⱼ)²), with
// vⱼ one voxel step along grid axis j as a Q vector (UB's column j × the
// step, Å⁻¹).  It is computed here per peak and checked against every flag
// of the record; where the grid is not known, the record is on the reciprocal
// axes (its flags are set on r.l.u. widths, its Å⁻¹ widths are along
// Cartesian axes), or a flag disagrees, the page falls back to the estimate
// read off the flags (braggPopulation.floorEstimate) and says so.

import type { BraggPeakWidth } from "../api/types";
import { floorEstimate, measuredQ, median, resLimited } from "./braggPopulation";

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
  /** Per width axis, one figure for the plot's line and the run's details: the peaks' median when exact. */
  axis: (number | null)[];
}

/** A flag and a computed floor disagree only beyond this relative margin (the page reads the grid through JSON). */
const AGREE = 1e-6;

/** The half-voxel floor of every peak's widths: from the grid where that is sound, else the estimate (see the top of this file). */
export function widthFloors(peaks: readonly BraggPeakWidth[], spherical: boolean, grid: Grid | null): Floors {
  if (spherical && grid) {
    const perPeak = peaks.map((p) => {
      const frame = sphericalFrame(grid.ub, p.center_hkl);
      return frame ? frame.map((u) => halfVoxelAlong(grid, u)) : [null, null, null];
    });
    const agrees = peaks.every((p, i) =>
      [0, 1, 2].every((a) => {
        const w = measuredQ(p, a), f = perPeak[i][a];
        if (p.resolution_limited == null || w == null) return true;
        if (f == null) return false;
        return resLimited(p, a) === w < f || Math.abs(w - f) <= AGREE * f;
      }),
    );
    if (agrees) return { exact: true, perPeak, axis: [0, 1, 2].map((a) => median(perPeak.map((f) => f[a]))) };
  }
  const axis = [0, 1, 2].map((a) => floorEstimate(peaks, a, "q", spherical));
  return { exact: false, perPeak: peaks.map(() => axis), axis };
}

/** A floor as the page prints it: three decimals, rounded up, so "under 0.038" holds for every width under 0.0374. */
export function floorNumber(floor: number): string {
  return (Math.ceil(floor * 1000 - 1e-6) / 1000).toFixed(3);
}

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
  if (floor != null && floor > 0 && w < floor) return short ? `<${floorNumber(floor)}` : `under ${floorNumber(floor)}`;
  return short ? "floor" : "at the floor";
}
