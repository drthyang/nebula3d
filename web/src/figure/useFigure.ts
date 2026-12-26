// What the Figure page draws, from the dataset and the page's state: the volume
// and its cut, read through the same client (and kept under the same query
// keys) as the viewer pages, then the colours, the layout and the SVG. The
// page and the side column both read the one object this returns.

import { useMemo } from "react";

import { useQuery } from "@tanstack/react-query";

import { fetchDpdfSlice, fetchSlice } from "../api/client";
import { useDatasets, useDpdfMeta, useMeta } from "../api/hooks";
import type { Dataset, Lattice, Slice, StageStatus, VolumeKind } from "../api/types";
import { COLORMAPS, DIVERGING_NAME } from "../colormaps/luts";
import { fmtLevel, makeScaler, type Levels, type ScaleKind } from "../components/colorScale";
import { DPDF_AUTO_PERCENTILE, withoutOrigin } from "../components/dpdfLevels";
import { openingHalf, pdfHasNoCell } from "../components/lengthUnit";
import { snapToGrid } from "../components/regionMark";
import { useLevels, type LevelsModel } from "../components/useLevels";
import type { SliceGeom } from "../components/viewport";
import { useDatasetStore, useInitializeDataset } from "../state/datasetStore";
import { figureKey, NO_STEPS, NO_WORDS, useFigureStore, type TypedWords } from "../state/figureStore";
import { adjustLut, autoGridColour } from "./colour";
import { measureIn } from "./fonts";
import {
  AXIS_NAME, axisLettering, axisUnits, clampRegion, coveredRange, fullRegion, planeSpec, realGeom, reciprocalGeom, swapGeom,
  swapPlane, swapSlice, withinHalf, type PlaneSpec, type Region,
} from "./geometry";
import { layoutFigure, type FigureLayout, type FigureWords, type TickSteps } from "./layout";
import { coreFamily, renderPdf, type CoreFamily, type PdfFile } from "./pdf";
import { blockSize, imageMatrix, rasterise, sampleWindow, type Raster } from "./raster";
import { colormapOf, type FigureStyle } from "./style";
import { renderSvg } from "./svg";
import { tickText } from "./text";

const STAGE_ORDER = ["raw", "symmetrized", "ringremoved", "braggpunched", "backfilled", "flattened", "delta_pdf"];
export const STAGE_LABELS: Record<string, string> = {
  raw: "Raw",
  symmetrized: "Symmetrized",
  ringremoved: "Ring-removed",
  braggpunched: "Bragg-punched",
  backfilled: "Backfilled",
  flattened: "Background-corrected",
  delta_pdf: "3D-ΔPDF",
};
export const stageLabel = (s: StageStatus): string => STAGE_LABELS[s.name] ?? s.name;

/** The image's longer side, about: while the figure is worked on, and in a saved one. */
const SHOWN_PX = 900;
const SAVED_PX = 2400;

/** The volumes a figure can be made from: the dataset's stages on disk, in the pipeline's order. */
export function figureStages(d: Dataset | undefined): StageStatus[] {
  const rank = (s: StageStatus) => {
    const i = STAGE_ORDER.indexOf(s.name);
    return i < 0 ? STAGE_ORDER.length : i;
  };
  return (d?.stages ?? []).filter((s) => s.exists).sort((a, b) => rank(a) - rank(b));
}

/** The axis a figure is cut along. */
export interface CutAxis {
  min: number;
  max: number;
  n: number;
  step: number;
}

/** The sample nearest to `v`. */
export const cutIndex = (a: CutAxis, v: number): number => (a.step > 0 ? Math.max(0, Math.min(a.n - 1, Math.round((v - a.min) / a.step))) : 0);

/** Where a figure opens: the plane through the origin, or the middle one where the volume does not reach it. */
export const openingCut = (a: CutAxis): number => (a.min <= 0 && a.max >= 0 ? 0 : a.min + Math.floor(a.n / 2) * a.step);

/** The cut as written on a figure: 4 significant decimals, −0 as 0. */
export const cutText = (v: number): string => tickText(Number(v.toFixed(4)), 1e-4).replace(/\.?0+$/, "");

/** The words a figure carries when none are typed. */
export function automaticWords(kind: VolumeKind, plane: PlaneSpec, value: number, style: Pick<FigureStyle, "cutTitle">, noCell = false): FigureWords {
  const names = axisLettering(kind, noCell);
  const units = axisUnits(kind, noCell);
  return {
    x: `${names[plane.h]} (${units[plane.h]})`,
    y: `${names[plane.v]} (${units[plane.v]})`,
    bar: kind === "hkl" ? "Intensity (arb. units)" : "3D-ΔPDF (arb. units)",
    title: style.cutTitle ? `${names[plane.cut]} = ${cutText(value)}${kind === "hkl" ? "" : ` ${units[plane.cut]}`}` : "",
    panel: "",
  };
}

export const wordsOf = (typed: TypedWords, auto: FigureWords): FigureWords => ({
  x: typed.x ?? auto.x,
  y: typed.y ?? auto.y,
  bar: typed.bar ?? auto.bar,
  title: typed.title ?? auto.title,
  panel: typed.panel,
});

/** The raster as a PNG data URL, for the SVG's one image. */
export function rasterUrl(r: Raster): string | null {
  const canvas = document.createElement("canvas");
  canvas.width = r.width;
  canvas.height = r.height;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const img = ctx.createImageData(r.width, r.height);
  img.data.set(r.rgba);
  ctx.putImageData(img, 0, 0);
  return canvas.toDataURL("image/png");
}

const rgbOf = (hex: string | null): [number, number, number] | null =>
  hex === null ? null : [parseInt(hex.slice(1, 3), 16), parseInt(hex.slice(3, 5), 16), parseInt(hex.slice(5, 7), 16)];

export interface FigureModel {
  loading: boolean; // the dataset list
  error: string | null;
  dataset: Dataset | undefined;
  stages: StageStatus[];
  stage: StageStatus | undefined;
  kind: VolumeKind;
  shape: [number, number, number] | null;
  ranges: [[number, number], [number, number], [number, number]] | null;
  lattice: Lattice | null;
  noCell: boolean; // a ΔPDF of a file without a cell: lengths in units of a, b, c
  units: readonly [string, string, string]; // of the three axes
  plane: PlaneSpec; // as drawn (its axes exchanged by Swap axes)
  cutKey: string;
  axis: CutAxis | null;
  value: number; // the cut, in the volume's units
  slice: Slice | undefined; // as drawn
  fetching: boolean;
  settled: boolean; // the slice on show is the cut asked for, not the one before it
  geom: SliceGeom;
  trueAngle: number; // the angle the axes really make, whatever is drawn
  fit: Region | null;
  region: Region | null;
  regionKey: string;
  setRegion: (r: Region | null) => void;
  levelsKey: string;
  lv: LevelsModel;
  setLevels: (l: Levels | null) => void;
  scale: ScaleKind;
  signed: boolean;
  lut: Uint8ClampedArray;
  gridColour: string;
  overSlice: string; // the colour that stands out on the slice
  auto: FigureWords;
  typed: TypedWords;
  words: FigureWords; // the typed ones, the automatic where there are none
  setWords: (change: Partial<TypedWords>) => void;
  steps: TickSteps;
  setSteps: (change: Partial<TickSteps>) => void;
  layout: FigureLayout | null;
  svg: string | null; // as shown
  svgToSave: () => string | null; // the same, its image at full size
  pdfToSave: () => Promise<PdfFile> | null; // the same layout and image as a PDF
  pdfFont: CoreFamily; // the core font the PDF's lettering is set in
  description: string;
  fileName: string;
}

export function useFigure(frame: { w: number; h: number }): FigureModel {
  const datasetsQ = useDatasets();
  const datasets = useMemo(() => datasetsQ.data ?? [], [datasetsQ.data]);
  useInitializeDataset(datasets);
  const datasetId = useDatasetStore((s) => s.datasetId) ?? "";
  const st = useFigureStore();
  const { style } = st;

  const dataset = datasets.find((d) => d.id === datasetId);
  const stages = useMemo(() => figureStages(dataset), [dataset]);
  const stage = stages.find((s) => s.name === st.stage) ?? stages[stages.length - 1];
  const kind: VolumeKind = stage?.kind ?? "hkl";
  const id = stage?.volume_id;
  const hkl = kind === "hkl";

  const metaQ = useMeta(hkl ? id : undefined);
  const dmetaQ = useDpdfMeta(hkl ? undefined : id);
  const meta = hkl ? metaQ.data : undefined;
  const dmeta = hkl ? undefined : dmetaQ.data;
  const shape = meta?.shape ?? dmeta?.shape ?? null;
  const lattice = meta?.lattice ?? dmeta?.lattice ?? null;
  const noCell = pdfHasNoCell(dmeta);
  const units = axisUnits(kind, noCell);
  const ranges = useMemo<FigureModel["ranges"]>(
    () => (meta ? [meta.h_range, meta.k_range, meta.l_range] : dmeta ? [dmeta.x_range, dmeta.y_range, dmeta.z_range] : null),
    [meta, dmeta],
  );

  // The cut: the sample nearest to it, or just there when it is interpolated.
  const spec = planeSpec(kind, st.plane[kind]);
  const cutKey = figureKey(datasetId, kind, spec.id);
  const axis = useMemo<CutAxis | null>(() => {
    if (!ranges || !shape) return null;
    const [min, max] = ranges[spec.cut];
    const n = shape[spec.cut];
    return { min, max, n, step: n > 1 ? (max - min) / (n - 1) : 0 };
  }, [ranges, shape, spec.cut]);
  const interp = hkl && st.interp;
  const wanted = axis ? st.cuts[cutKey] ?? openingCut(axis) : 0;
  // The value asked for is the viewer pages' own, so a cut they read is not read again.
  const sample = (i: number) => (!axis ? 0 : hkl ? snapToGrid(axis.min + i * axis.step, axis.step) : axis.min + i * axis.step);
  const asked = !axis ? 0 : interp ? Math.max(axis.min, Math.min(axis.max, wanted)) : sample(cutIndex(axis, wanted));
  const value = axis ? (interp ? asked : snapToGrid(asked, axis.step)) : 0;

  // A slice of another volume or plane is never kept on show: its geometry is not this one's.
  const same = (key: readonly unknown[] | undefined) => key?.[1] === id && key?.[2] === spec.id;
  const sliceQ = useQuery({
    queryKey: hkl ? ["slice", id, spec.id, asked, interp] : ["dpdfSlice", id, spec.id, asked],
    queryFn: () => (hkl ? fetchSlice(id as string, spec.id, asked, interp) : fetchDpdfSlice(id as string, spec.id, asked)),
    enabled: Boolean(id && axis),
    placeholderData: (prev: Slice | undefined, q) => (same(q?.queryKey) ? prev : undefined),
  });
  const raw = sliceQ.data;
  const slice = useMemo(() => (raw && st.swap ? swapSlice(raw) : raw), [raw, st.swap]);
  const plane = st.swap ? swapPlane(spec) : spec;

  // Auto, as on the viewer pages: the middle cut of a reciprocal volume, the
  // three middle sections of a ΔPDF with its origin left out.
  const middleOf = (a: 0 | 1 | 2) => {
    if (!ranges || !shape) return 0;
    const [min, max] = ranges[a];
    const step = shape[a] > 1 ? (max - min) / (shape[a] - 1) : 0;
    const v = min + Math.floor(shape[a] / 2) * step;
    return hkl ? snapToGrid(v, step) : v;
  };
  const midQ = useQuery({
    queryKey: ["slice", id, spec.id, middleOf(spec.cut), false],
    queryFn: () => fetchSlice(id as string, spec.id, middleOf(spec.cut)),
    enabled: Boolean(hkl && id && axis),
    staleTime: Infinity,
  });
  const centre = (p: "xy" | "xz" | "yz", a: 0 | 1 | 2) => ({
    queryKey: ["dpdfSlice", id, p, middleOf(a)],
    queryFn: () => fetchDpdfSlice(id as string, p, middleOf(a)),
    enabled: Boolean(!hkl && id && axis),
  });
  const cXY = useQuery(centre("xy", 2)).data;
  const cXZ = useQuery(centre("xz", 1)).data;
  const cYZ = useQuery(centre("yz", 0)).data;
  const mid = midQ.data;
  const samples = useMemo(() => {
    if (hkl) return mid ? [mid.data] : null;
    return cXY && cXZ && cYZ ? [cXY, cXZ, cYZ].map(withoutOrigin) : null;
  }, [hkl, mid, cXY, cXZ, cYZ]);
  const levelsKey = figureKey(datasetId, stage?.name ?? "");
  const manual = st.levels[levelsKey] ?? null;
  const scale: ScaleKind = hkl ? style.scale : "lin";
  const lv = useLevels({ samples, histData: slice?.data, signed: !hkl, scale, percentile: hkl ? undefined : DPDF_AUTO_PERCENTILE, manual });
  const { lo, hi } = lv.levels;
  const toT = useMemo(() => makeScaler({ lo, hi }, scale, lv.soft, !hkl), [lo, hi, scale, lv.soft, hkl]);

  const mapName = colormapOf(style, kind);
  const lut = useMemo(
    () => adjustLut(COLORMAPS[mapName] ?? COLORMAPS[hkl ? "inferno" : DIVERGING_NAME], { reverse: style.reverse, saturation: style.saturation }),
    [mapName, hkl, style.reverse, style.saturation],
  );
  const overSlice = autoGridColour(lut, !hkl);
  const gridColour = style.gridColour ?? overSlice;

  // How the section is drawn.
  const real = useMemo<SliceGeom>(
    () => (hkl ? reciprocalGeom(meta?.lattice, meta?.ub_matrix, spec, true) : raw ? realGeom(raw, true) : { sx: 1, sy: 1, angle: 90 }),
    [hkl, meta, spec, raw],
  );
  const geom = useMemo<SliceGeom>(() => {
    const g = style.trueAngle ? real : { ...real, angle: 90 };
    return st.swap ? swapGeom(g) : g;
  }, [real, style.trueAngle, st.swap]);

  const fit = useMemo(() => {
    if (!slice) return null;
    const full = fullRegion(slice.header);
    return hkl ? full : withinHalf(full, openingHalf(noCell));
  }, [slice, hkl, noCell]);
  const regionKey = figureKey(datasetId, kind, spec.id, st.swap ? "swapped" : "");
  const region = slice ? st.regions[regionKey] ?? fit : null;
  const setRegion = (r: Region | null) => st.setRegion(regionKey, r && slice ? clampRegion(r, slice.header) : null);
  const setLevels = (l: Levels | null) => st.setLevels(levelsKey, l);

  const auto = automaticWords(kind, plane, value, style, noCell);
  const typed = st.words[regionKey] ?? NO_WORDS;
  const steps = st.steps[regionKey] ?? NO_STEPS;
  const words = wordsOf(typed, auto);

  const { fontFamily, fontWeight } = style;
  const measure = useMemo(() => measureIn(fontFamily, fontWeight), [fontFamily, fontWeight]);
  const edge = (a: 0 | 1 | 2): number | null => (hkl ? 1 : [lattice?.a, lattice?.b, lattice?.c][a] ?? null);
  const layout =
    slice && region
      ? layoutFigure({
          geom, region, style, words, steps, levels: lv.levels, scale, toT, measure, frame,
          lattice: [edge(plane.h), edge(plane.v)],
        })
      : null;

  // The image: made again only when what it shows changes, not with the lettering.
  const covered = region ? coveredRange(region, geom, style.frame) : null;
  const win = slice && covered ? sampleWindow(slice.header, covered) : null;
  const draw = (target: number): Raster | null =>
    slice && win ? rasterise(slice, win, { k: blockSize(win, target), lut, toT, smooth: style.smooth, noData: rgbOf(style.noData) }) : null;
  const winKey = win ? `${win.ix0},${win.ix1},${win.iy0},${win.iy1}` : "";
  const shown = useMemo(() => {
    const r = draw(SHOWN_PX);
    const href = r ? rasterUrl(r) : null;
    return r && href ? { href, width: r.width, height: r.height, window: r.window, k: r.k } : null;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- draw's own inputs, by value
  }, [slice, winKey, lut, toT, style.smooth, style.noData]);

  const label = stage ? stageLabel(stage) : "";
  const description = layout && region && dataset
    ? [
        `NEBULA3D figure: ${dataset.stem}, ${label}`,
        `${plane.label} plane at ${AXIS_NAME[kind][plane.cut]} = ${cutText(value)} ${units[plane.cut]}${interp ? " (interpolated)" : ""}`,
        `${AXIS_NAME[kind][plane.h]} ${cutText(region.x0)} to ${cutText(region.x1)}, ${AXIS_NAME[kind][plane.v]} ${cutText(region.y0)} to ${cutText(region.y1)}`,
        `axes at ${Number(geom.angle.toFixed(2))} degrees`,
        `${mapName}${style.reverse ? " reversed" : ""}, saturation ${Math.round(style.saturation * 100)} %, ${scale} scale ${fmtLevel(lo)} to ${fmtLevel(hi)}`,
      ].join("; ")
    : "";

  const svgWith = (img: { href: string; width: number; height: number; window: Raster["window"]; k: number } | null): string | null =>
    layout && slice
      ? renderSvg({
          layout, style, lut, gridColour, overSlice, description,
          image: img && { ...img, matrix: imageMatrix(slice.header, img.window, img.k, geom, layout.scale, layout.origin) },
        })
      : null;

  const failed = sliceQ.error ?? metaQ.error ?? dmetaQ.error ?? datasetsQ.error;
  const safe = (s: string) => s.replace(/[^\w.+-]+/g, "_").replace(/^_+|_+$/g, "");
  return {
    loading: datasetsQ.isLoading,
    error: failed ? (failed instanceof Error ? failed.message : String(failed)) : null,
    dataset, stages, stage, kind, shape, ranges, lattice, noCell, units, plane, cutKey, axis, value, slice,
    fetching: sliceQ.isFetching,
    settled: Boolean(slice) && !sliceQ.isPlaceholderData,
    geom,
    trueAngle: real.angle,
    fit, region, regionKey, setRegion, levelsKey, lv, setLevels, scale,
    signed: !hkl,
    lut, gridColour, overSlice, auto, typed, words,
    setWords: (change) => st.setWords(regionKey, change),
    steps,
    setSteps: (change) => st.setSteps(regionKey, change),
    layout,
    svg: svgWith(shown),
    svgToSave: () => {
      const r = draw(SAVED_PX);
      const href = r ? rasterUrl(r) : null;
      return svgWith(r && href ? { href, width: r.width, height: r.height, window: r.window, k: r.k } : null);
    },
    pdfToSave: () => {
      if (!layout || !slice) return null;
      const r = draw(SAVED_PX);
      return renderPdf({
        layout, style, lut, gridColour, overSlice, description,
        image: r && { rgba: r.rgba, width: r.width, height: r.height, matrix: imageMatrix(slice.header, r.window, r.k, geom, layout.scale, layout.origin) },
      });
    },
    pdfFont: coreFamily(style.fontFamily),
    description,
    fileName: safe([dataset?.stem ?? "figure", stage?.name ?? "", spec.id, `${AXIS_NAME[kind][spec.cut]}${cutText(value).replace("−", "-")}`].filter(Boolean).join("_")),
  };
}
