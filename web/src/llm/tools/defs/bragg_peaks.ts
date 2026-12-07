// bragg_peaks: the punch's fitted Bragg peaks, sorted by a property or by
// distance to an HKL point.

import { fetchBraggProfile } from "../../../api/client";
import { hklDistance, metricFromUb, reciprocalMetric } from "../../../components/reciprocal";
import { safe } from "../../context/loadContext";
import { roundSig } from "../../metrics/sliceStats";
import { num, oneOf } from "../shared/args";
import { recipMeta } from "../shared/cuts";
import { r4 } from "../shared/figures";
import { columnTable } from "../shared/table";
import { ToolArgError, type ChatTool } from "../types";
import type { BraggFootprint } from "../../examine/data";

type V3 = [number, number, number];

export const bragg_peaks: ChatTool = {
  name: "bragg_peaks",
  facts: { label: "Looked up Bragg peaks", acts: null, offeredFor: ["punch", "lattice", "general"], highlights: ["bragg"] },
  description:
    "Peaks from the punch stage's fitted Bragg profile: position (HKL and |Q|), intensity, local background, significance, measured width per axis (Å⁻¹), whether each axis is resolution-limited, and anisotropy (largest/smallest principal width). Sort by a property or by distance to an HKL point.",
  parameters: {
    type: "object",
    properties: {
      sort_by: { type: "string", enum: ["significance", "intensity", "anisotropy", "width", "q"], description: "Default significance" },
      near_hkl: { type: "array", items: { type: "number" }, minItems: 3, maxItems: 3, description: "Sort by distance to this (H, K, L) instead" },
      limit: { type: "integer", minimum: 1, maximum: 25, description: "Default 10" },
    },
  },
  run: async (args, { dataset }) => {
    const sortBy = oneOf(args, "sort_by", ["significance", "intensity", "anisotropy", "width", "q"] as const, "significance");
    const limit = Math.round(Math.min(25, Math.max(1, num(args, "limit", 10))));
    const near = Array.isArray(args.near_hkl) && args.near_hkl.length === 3 ? args.near_hkl.map(Number) : null;
    if (near && near.some((v) => !Number.isFinite(v))) throw new ToolArgError("near_hkl must be three numbers");
    const profile = await safe(fetchBraggProfile(dataset.id));
    if (!profile?.has_profile) {
      return { result: { has_profile: false }, summary: "no fitted Bragg profile (run the punch stage)" };
    }
    // The reciprocal metric G* (from the UB, else the cell), for the distance to near_hkl.
    const meta = near ? await safe(recipMeta(dataset)) : null;
    const metric = metricFromUb(meta?.ub_matrix) ?? reciprocalMetric(meta?.lattice);
    // Each row with its peak as the profile gives it (its fit, for the Highlights).
    const fitOf = new Map<object, (typeof profile.peaks)[number]>();
    const peaks = profile.peaks.map((p) => {
      const w = p.principal_width_q ?? p.measured_width_q ?? p.width_q;
      const ws = (w ?? []).filter((v): v is number => Number.isFinite(v) && v > 0);
      const row = {
        hkl: p.center_hkl.map((v) => roundSig(v, 4)),
        q: r4(p.q_abs),
        intensity: r4(p.intensity),
        local_background: r4(p.local_background),
        significance: r4(p.significance ?? null),
        measured_width_q: p.measured_width_q?.map((v) => roundSig(v, 3)) ?? null,
        resolution_limited: p.resolution_limited ?? null,
        anisotropy: ws.length >= 2 ? roundSig(Math.max(...ws) / Math.min(...ws), 3) : null,
        fit: p.fit_kind,
      };
      fitOf.set(row, p);
      return row;
    });
    // Larger key first; a missing value sorts last.
    const LAST = -Number.MAX_VALUE;
    // Nearest first by |ΔQ| (Å⁻¹) under the volume's reciprocal metric (hklDistance).
    const offset = (p: (typeof peaks)[number]): V3 => p.hkl.map((v, i) => v - near![i]) as V3;
    const distance = near ? hklDistance(metric, peaks.map(offset)) : null;
    const key = (p: (typeof peaks)[number]): number => {
      if (distance) return -distance(offset(p));
      if (sortBy === "width") return p.measured_width_q?.length ? Math.max(...p.measured_width_q) : LAST;
      if (sortBy === "q") return p.q != null ? -p.q : LAST;
      return p[sortBy] ?? LAST;
    };
    peaks.sort((x, y) => key(y) - key(x));
    const listed = peaks.slice(0, limit);
    const sortedBy = near ? `distance to ${near.join(", ")}` : sortBy;
    const result = {
      n_peaks: profile.n_peaks,
      punch_frame: profile.punch_frame,
      sorted_by: sortedBy,
      // A row per peak (a column table, tools/shared/table.ts).
      peaks: columnTable(listed, ["hkl", "q", "intensity", "local_background", "significance", "measured_width_q", "resolution_limited", "anisotropy", "fit"]),
    };
    const top = listed[0];
    // The listed peaks' footprints, beside the result (examine/data.ts).
    const braggPeaks: BraggFootprint[] = listed.flatMap((row) => {
      const p = fitOf.get(row);
      const v3 = (x: unknown): V3 | null => (Array.isArray(x) && x.length === 3 && x.every(Number.isFinite) ? ([...x] as V3) : null);
      const widths = v3(p?.width_hkl);
      return p && widths ? [{ hkl: [...row.hkl] as V3, widths, principal: v3(p.principal_width_hkl), dirs: Array.isArray(p.principal_directions_hkl) ? p.principal_directions_hkl : null }] : [];
    });
    return {
      result,
      overlay: { braggPeaks },
      summary: `${profile.n_peaks} fitted peaks; top ${listed.length} by ${sortedBy}`,
      view: top && {
        view: "bragg",
        hkl: top.hkl as [number, number, number],
        label: `the peak at (${top.hkl.join(", ")})`,
      },
    };
  },
};
