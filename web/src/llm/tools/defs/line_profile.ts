// line_profile: the intensity along a line parallel to one axis, through any
// stage's volume.

import { fetchDpdfSlice, fetchSlice } from "../../../api/client";
import { axisUnit, pdfHasNoCell } from "../../../components/lengthUnit";
import { gridValue, snapIndex, type VolumeGrid } from "../../../components/regionMark";
import { dpdfVolumeId, RECIP_STAGES, safe, stageVolumeId } from "../../context/loadContext";
import { reading } from "../../inference";
import { median, roundSig } from "../../metrics/sliceStats";
import { keysOf } from "../facts";
import { num, oneOf } from "../shared/args";
import {
  checkInRange,
  cleanupView,
  DPDF_FIXED,
  DPDF_PLANES,
  dpdfMeta,
  dpdfView,
  HKL,
  noCellFact,
  RECIP_FIXED,
  RECIP_PLANES,
  recipMeta,
  XYZ,
} from "../shared/cuts";
import { described, description } from "../shared/describe";
import { ToolArgError, type Args, type ChatTool } from "../types";

const LINE_STAGES = [...RECIP_STAGES, "delta_pdf"] as const;
const ALL_AXES = ["H", "K", "L", "x", "y", "z"] as const;

export const line_profile: ChatTool = {
  name: "line_profile",
  facts: {
    label: "Took a line profile",
    acts: null,
    // A line through the ΔPDF measures its correlations.
    settles: (args) => (args.stage === "delta_pdf" ? ["features"] : []),
    highlights: (args) => keysOf([args.stage]),
  },
  ...described(
    description("line_profile")`Intensity along a straight line parallel to one axis through any stage volume${reading(" — e.g. along H through (H, 1/3, 0) to see a satellite row, or across a residual ring")}. Reciprocal stages take H/K/L (r.l.u.); delta_pdf takes x/y/z (Å). Returns sampled points plus the exact maximum, minimum and median.`,
  ),
  parameters: {
    type: "object",
    properties: {
      stage: { type: "string", enum: LINE_STAGES },
      along: { type: "string", enum: ALL_AXES, description: "The axis the line runs along" },
      at: {
        type: "object",
        description: "The other two coordinates on the line (missing: 0), e.g. {\"K\": 0.333, \"L\": 0}",
        properties: Object.fromEntries(ALL_AXES.map((a) => [a, { type: "number" }])),
      },
      n_points: { type: "integer", minimum: 16, maximum: 128, description: "Points to return (block-averaged); default 64" },
    },
    required: ["stage", "along"],
  },
  run: async (args, { dataset }) => {
    const stage = oneOf(args, "stage", LINE_STAGES);
    const real = stage === "delta_pdf";
    const axes: readonly string[] = real ? XYZ : HKL;
    const along = oneOf(args, "along", axes);
    const a = axes.indexOf(along);
    const at = (args.at && typeof args.at === "object" ? args.at : {}) as Args;
    const [across, fixed] = ([0, 1, 2] as const).filter((i) => i !== a);
    const coord = (i: number) => num(at, axes[i], 0);
    const nPoints = Math.round(Math.min(128, Math.max(16, num(args, "n_points", 64))));

    const meta = real ? await dpdfMeta(dataset) : await recipMeta(dataset);
    const id = real ? dpdfVolumeId(dataset) : stageVolumeId(dataset, stage);
    if (!id) throw new ToolArgError(`stage ${stage} has no output for this dataset`);
    const dpdf = "x_range" in meta;
    const noCell = dpdf && pdfHasNoCell(meta);
    const ranges: VolumeGrid["ranges"] = dpdf
      ? [meta.x_range, meta.y_range, meta.z_range]
      : [meta.h_range, meta.k_range, meta.l_range];
    for (const i of at[axes[across]] == null ? [fixed] : [fixed, across]) {
      checkInRange(axes[i], coord(i), ranges[i], noCell ? axisUnit(XYZ[i], true) : "");
    }
    const plane = real
      ? DPDF_PLANES.find((p) => DPDF_FIXED[p] === fixed)!
      : RECIP_PLANES.find((p) => RECIP_FIXED[p] === fixed)!;
    const read = real ? fetchDpdfSlice : fetchSlice;
    const slice = await safe(read(id, plane, coord(fixed)));
    if (!slice) throw new Error(`could not read the ${stage} slice`);
    const grid = { ranges, shape: meta.shape };
    const cut = gridValue(grid, fixed, snapIndex(grid, fixed, slice.header.cut_value ?? coord(fixed)));
    const view = dpdf ? dpdfView(meta, plane, cut) : cleanupView(plane, cut);

    // In each plane the lower-indexed in-plane axis is x, the other y.
    const { nx, ny, x_axis, y_axis } = slice.header;
    const alongIsX = a < across;
    const lineAxis = alongIsX ? x_axis : y_axis;
    const crossAxis = alongIsX ? y_axis : x_axis;
    let cross = 0;
    for (let i = 1; i < crossAxis.length; i++) {
      if (Math.abs(crossAxis[i] - coord(across)) < Math.abs(crossAxis[cross] - coord(across))) cross = i;
    }
    const n = alongIsX ? nx : ny;
    const value = (i: number) => slice.data[alongIsX ? cross * nx + i : i * nx + cross];

    const finite: number[] = [];
    let max = -Infinity, min = Infinity, argMax = 0, argMin = 0;
    for (let i = 0; i < n; i++) {
      const v = value(i);
      if (!Number.isFinite(v)) continue;
      finite.push(v);
      if (v > max) [max, argMax] = [v, i];
      if (v < min) [min, argMin] = [v, i];
    }
    const points: [number, number | null][] = [];
    const block = Math.max(1, Math.ceil(n / nPoints));
    for (let start = 0; start < n; start += block) {
      let sum = 0, cnt = 0, pos = 0;
      for (let i = start; i < Math.min(n, start + block); i++) {
        pos += lineAxis[i];
        const v = value(i);
        if (Number.isFinite(v)) [sum, cnt] = [sum + v, cnt + 1];
      }
      const m = Math.min(n, start + block) - start;
      points.push([roundSig(pos / m, 4), cnt ? roundSig(sum / cnt, 4) : null]);
    }
    const through = { [axes[across]]: roundSig(crossAxis[cross], 4), [axes[fixed]]: roundSig(cut, 4) };
    const result = {
      stage,
      along,
      through,
      units: real ? axisUnit(XYZ[a], noCell) : "r.l.u.",
      ...noCellFact(noCell),
      points, // [position, block mean]; null = masked
      max: finite.length ? { at: roundSig(lineAxis[argMax], 4), value: roundSig(max, 4) } : null,
      min: finite.length ? { at: roundSig(lineAxis[argMin], 4), value: roundSig(min, 4) } : null,
      median: finite.length ? roundSig(median(finite), 4) : null,
      masked_fraction: roundSig(1 - finite.length / Math.max(1, n), 3),
    };
    const where = Object.entries(through).map(([k, v]) => `${k}=${v}`).join(", ");
    return {
      result,
      summary: `${stage} along ${along} at ${where}: max ${result.max?.value ?? "–"} at ${result.max?.at ?? "–"}`,
      view,
    };
  },
};
