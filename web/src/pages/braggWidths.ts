import type { BraggProfile } from "../api/types";
import { recordWidths, showsExtents, widthFloors, type Grid } from "../components/braggFloor";
import { FLOOR_ESTIMATE_TITLE, FLOOR_TITLE } from "../components/braggPeakFacts";
import { floorEstimate } from "../components/braggPopulation";
import { BRAGG_AXIS_COLORS } from "../components/braggResolutionPlot";

// The three axis colours mean the axes and nothing else on the Bragg page
// (braggResolutionPlot BRAGG_AXIS_COLORS: chosen to stay apart from every
// other mark there, also for colour-blind viewers).  Every other colour is
// taken: red is "broader than trend", amber a warning (the UB turn's line)
// and NEBULA Pilot's "broadened" and "UB turn" highlights, blue the selection
// and the Pilot's "resolution-limited", magenta the tail sweep, grey and
// white the neutral marks (a peak's class: index.css .bragg-g--*).
// Labels follow the record: ρ, θ, φ from the spherical punch; a*, b*, c* for
// recorded reciprocal extents; h, k, l for an older record's grid figures.
const EXTENT_LABELS = ["h", "k", "l"];
const DEFAULT_AXIS_LABELS = ["a*", "b*", "c*"];

/** All width choices for the page, including the separate H, K, L slice floor. */
export function braggWidths(profile: Pick<BraggProfile, "width_labels" | "width_q_kind" | "peaks"> | undefined, grid: Grid | null, integerHklOnly: boolean) {
  const spherical = profile?.width_labels?.[0] === "ρ";
  const extents = showsExtents(spherical, grid, profile?.width_q_kind);
  const labels = extents === true ? EXTENT_LABELS : profile?.width_labels;
  const axes = ([0, 1, 2] as const).map((i) => ({ i, label: labels?.[i] ?? DEFAULT_AXIS_LABELS[i], color: BRAGG_AXIS_COLORS[i] }));
  const rawPeaks = recordWidths(profile?.peaks ?? [], spherical, grid, profile?.width_q_kind);
  const peaks = integerHklOnly ? rawPeaks.filter((p) => p.center_hkl.every((x) => Math.abs(x - Math.round(x)) < 0.15)) : rawPeaks;
  const floors = widthFloors(peaks, spherical, grid, profile?.width_q_kind);
  // Projected Q flags say nothing about H, K, L. New reciprocal records
  // still have a known half-step outline whenever the volume's grid is known.
  const sliceExact = extents === "extent" ? grid != null : floors.exact;
  const floorHkl = spherical ? [null, null, null] : sliceExact && grid ? grid.steps.map((s) => s / 2) :
    extents === "extent" ? [null, null, null] : axes.map((a) => floorEstimate(peaks, a.i, "hkl", spherical));
  const sliceFloor = {
    hkl: floorHkl,
    label: sliceExact ? "half-voxel floor" : "half-voxel floor (estimate)",
    title: extents === "extent"
      ? "Half a grid step along H, K and L, drawn as an ellipse about the peak. The resolution-limited flags use the projected Q extents, not this outline."
      : sliceExact ? FLOOR_TITLE : FLOOR_ESTIMATE_TITLE,
  };
  return { axes, extents, rawPeaks, peaks, floors, sliceFloor };
}
