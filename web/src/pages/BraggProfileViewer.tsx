// Bragg profile · width diagnostics — a single-screen QC dashboard for the punch
// peak widths of one dataset.  Reads the BraggProfile and presents a summary
// row whose class counts filter the page, the peaks' widths against |Q| (measured
// width against |Q|, a panel per width axis, components/BraggResolution.tsx), a
// sortable, searchable peak table (components/BraggPeakTable.tsx), and the
// selected peak: where it stands against the trend, and the real intensity
// around it in three orthogonal slices + fit ellipses, zoomed and panned
// together as one linked view about the peak (components/braggView.ts).

import { useEffect, useMemo, useReducer, useRef, useState, type ReactNode } from "react";

import { useQueries } from "@tanstack/react-query";

import { fetchSlice } from "../api/client";
import { useBraggProfile, useDatasets, useMeta } from "../api/hooks";
import type { BraggPeakWidth, Slice, TailSweepRecord, VolumeMeta } from "../api/types";
import { PeakFacts, PeakMore, PeakWidths, RunDetails } from "../components/BraggPeakDetails";
import { gridOf, recordWidths, showsExtents, widthFloors } from "../components/braggFloor";
import { BRAGG_AXIS_COLORS } from "../components/braggResolutionPlot";
import { FLOOR_ESTIMATE_TITLE, FLOOR_TITLE, floorText, fmtWidth as fmt, MEASURED_NOTE, peakReading, punchWording, sliceLegend, slicesDrawn } from "../components/braggPeakFacts";
import { BraggPeakCard } from "../components/BraggPeakCard";
import { cardReducer, peaksOnPlane } from "../components/braggHit";
import { BraggPeakSlice } from "../components/BraggPeakSlice";
import { BraggPeakTable } from "../components/BraggPeakTable";
import {
  BROAD_FACTOR,
  CLASS_LABEL,
  defaultPeak,
  hklNumber,
  hklStr,
  matchesHkl,
  measurable,
  measuredHkl,
  measuredQ,
  floorEstimate,
  median,
  orderPeaks,
  PEAK_CLASSES,
  peakStanding,
  sameHkl,
  widthTrend,
  type PeakClass,
  type PeakStanding,
  type Sort,
} from "../components/braggPopulation";
import { BraggResolution, type ScatterMark, type WidthAxis } from "../components/BraggResolution";
import {
  absoluteLevels,
  BRAGG_AUTO_PERCENTILE,
  cursorFromTile,
  fitWindowSamples,
  fittedEllipse,
  linkFromTile,
  peakColourHalf,
  peakFitHalf,
  peakHalfLimit,
  relativeLevels,
  tileBounds,
  tileCursor,
  tileViewport,
  type Ellipse,
  type Hkl,
  type TileAxes,
} from "../components/braggView";
import { autoLevels, type Levels, type ScaleKind } from "../components/colorScale";
import type { LayoutState } from "../components/layout";
import { EmptyState, HelpTip, IconAlert, IconLattice, Switch } from "../components/ui";
import { sweptOnPlane, ubTurnText } from "../components/ubTurn";
import { useLevels } from "../components/useLevels";
import { useWorkspaceLayout, type LayoutDispatch } from "../components/useWorkspaceLayout";
import { AUTO_TITLES } from "../components/viewerText";
import type { Viewport } from "../components/viewport";
import { LayoutControl, Workspace } from "../components/Workspace";
import { UnitCellsSwitch, WorkspaceHeader } from "../components/WorkspaceHeader";
import { COLORMAPS, SEQUENTIAL_NAMES } from "../colormaps/luts";
import { useDatasetStore, useInitializeDataset } from "../state/datasetStore";
import { useDpdfStore } from "../state/dpdfStore";
import { useViewerStore } from "../state/viewerStore";
import { useGlow } from "../llm/highlight";
import { HighlightLayer } from "../components/HighlightLayer";
import { TONE } from "../components/highlightTones";
import { ExamineBar, ViewLegend } from "../llm/components/ExamineBar";
import { legend, viewDraw, type ViewDraw } from "../llm/examine/draw";
import { BRAGG, type ClassId } from "../llm/examine/overlays";
import { usePageHighlights } from "../llm/examine/store";

// Axis colour-coding shared across the whole page.
// These three colours mean the axes and nothing else on this page
// (braggResolutionPlot BRAGG_AXIS_COLORS: chosen to stay apart from every
// other mark here, also for colour-blind viewers).  Every other colour is
// taken: red is "broader than trend", amber a warning (the UB turn's line)
// and NEBULA Pilot's "broadened" and "UB turn" highlights, blue the selection
// and the Pilot's "resolution-limited", magenta the tail sweep, grey and
// white the neutral marks (a peak's class: index.css .bragg-g--*).
// Labels are profile-driven: the spherical punch reports widths along (ρ, θ, φ);
// a record on the reciprocal axes is shown as extents along h, k, l where the
// volume's grid is known (braggFloor recordWidths), else under the record's
// own names (a*, b*, c*).
const AXIS_COLORS = BRAGG_AXIS_COLORS;
const EXTENT_LABELS = ["h", "k", "l"];
const DEFAULT_AXIS_LABELS = ["a*", "b*", "c*"] as const;
function buildAxes(labels?: string[]): WidthAxis[] {
  return [0, 1, 2].map((i) => ({
    i: i as 0 | 1 | 2,
    label: labels?.[i] ?? DEFAULT_AXIS_LABELS[i],
    color: AXIS_COLORS[i],
  }));
}

// The peaks' classes a Pilot check lists (examine/overlays.ts): counted on the plot.
const FOOTPRINTS: ClassId[] = ["fpRes", "fpBroad", "fpNone"];

const sentence = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

// ---------------------------------------------------------------------------
// Selected peak — where it stands, intensity slices + fit ellipses, widths
// ---------------------------------------------------------------------------
type Tile = TileAxes & { id: string; label: string; plane: string; xLabel: string; yLabel: string; fixedLabel: string };
const TILES: Tile[] = [
  { id: "hk0", label: "a*·b*", plane: "hk0", xa: 0, ya: 1, xLabel: "H", yLabel: "K", fixedLabel: "L" },
  { id: "h0l", label: "a*·c*", plane: "h0l", xa: 0, ya: 2, xLabel: "H", yLabel: "L", fixedLabel: "K" },
  { id: "0kl", label: "b*·c*", plane: "0kl", xa: 1, ya: 2, xLabel: "K", yLabel: "L", fixedLabel: "H" },
];
const TILE_IDS = TILES.map((t) => t.id);
const NO_OFFSET: Hkl = [0, 0, 0];
/** A measured width (r.l.u.) at or under this is zero: far below any voxel, above the record's rounding dust. */
const ZERO_WIDTH = 1e-6;
/** The coordinate a tile's plane holds fixed: the peak's third index. */
const fixedValue = (c: Hkl, t: Tile) => c[3 - t.xa - t.ya];

/** The three slices through a peak's centre, one per tile (pre-punch volume). */
function usePeakSlices(volumeId: string | undefined, centre: Hkl | undefined) {
  return useQueries({
    queries: TILES.map((t) => {
      const value = centre ? fixedValue(centre, t) : 0;
      return {
        queryKey: ["braggSlice", volumeId, t.plane, value],
        queryFn: () => fetchSlice(volumeId as string, t.plane, value, true),
        enabled: !!volumeId && !!centre,
        staleTime: 5 * 60 * 1000,
      };
    }),
  });
}

function SelectedPeak({
  peak,
  standing,
  factor,
  peaks,
  axes,
  floors,
  floorsExact,
  extents,
  meta,
  slices,
  layout,
  dispatchLayout,
  lut,
  levels,
  scale,
  soft,
  sweep,
  footprint,
  overlay,
  outline,
  legend,
  onStep,
  standings,
  selectedAt,
  onSelect,
}: {
  overlay?: (i: number, viewport: Viewport) => ReactNode; // the Highlights over tile i, at its view
  legend?: (i: number) => ReactNode; // their legend inside tile i when it is the large one
  outline?: "primary" | "reading"; // the tiles a Pilot check reads
  peak: BraggPeakWidth;
  standing: PeakStanding;
  factor: number; // the multiple of the trend the page counts as broader
  peaks: BraggPeakWidth[];
  axes: WidthAxis[];
  floors: (number | null)[][]; // per listed peak, per axis: the half-voxel floor (braggFloor.ts)
  floorsExact: boolean; // from the volume's grid; false: an estimate
  extents: boolean; // a record on the reciprocal axes: the figures are extents along h, k, l
  meta: VolumeMeta | undefined;
  sweep?: TailSweepRecord | null;
  footprint?: string | null; // the run's punch footprint, as the record names it
  slices: { data?: Slice; isError: boolean; isFetching: boolean }[];
  layout: LayoutState;
  dispatchLayout: LayoutDispatch;
  lut: Uint8ClampedArray;
  levels: Levels;
  scale: ScaleKind;
  soft: number;
  onStep: (by: -1 | 1) => void; // to the peak before or after in the table's order
  standings: PeakStanding[]; // every listed peak's, for the card a click on a slice opens
  selectedAt: number; // the selected peak's place in `peaks`
  onSelect: (at: number) => void;
}) {
  const centre = peak.center_hkl;
  const gridlines = useDpdfStore((s) => s.gridlines);

  // One linked view for the three tiles: the hkl point they centre on, as an
  // offset from the peak, and a zoom relative to the peak's fit window. Another
  // peak opens centred on itself at the same zoom (as the Zoom slider kept it).
  const fitHalf = peakFitHalf(peak.width_hkl);
  const ranges = meta ? ([meta.h_range, meta.k_range, meta.l_range] as const) : null;
  const voxel = meta
    ? Math.min(...ranges!.map((r, i) => Math.abs(r[1] - r[0]) / Math.max(1, meta.shape[i] - 1)))
    : 0;
  const limit = peakHalfLimit(fitHalf, voxel);
  // A voxel's size along H, K and L (r.l.u.), for the tail sweep's voxels.
  const steps = ranges ? ranges.map((r, i) => Math.abs(r[1] - r[0]) / Math.max(1, meta!.shape[i] - 1)) : null;
  const sweptOn = (t: Tile) =>
    steps ? sweptOnPlane(sweep, (3 - t.xa - t.ya) as 0 | 1 | 2, fixedValue(centre, t), steps[3 - t.xa - t.ya], t.xa, t.ya) : [];
  const peakKey = centre.join(",");
  const [link, setLink] = useState<{ peak: string; offset: Hkl; zoom: number }>({ peak: peakKey, offset: NO_OFFSET, zoom: 1 });
  const offset = link.peak === peakKey ? link.offset : NO_OFFSET;
  const half = limit(fitHalf * link.zoom);
  const moveTile = (t: Tile) => (v: Viewport) => {
    const next = linkFromTile(centre, offset, t, v);
    setLink({ peak: peakKey, offset: next.offset, zoom: next.half / fitHalf });
  };
  const resetView = () => setLink({ peak: peakKey, offset: NO_OFFSET, zoom: 1 });
  const [cursor, setCursor] = useState<Hkl | null>(null);

  // A click on a recorded peak in a slice opens its card (braggHit.ts,
  // BraggPeakCard.tsx).  The card belongs to the view it was opened on: a
  // zoom, a pan or another selected peak closes it.
  const viewKey = `${peakKey}|${offset.join(",")}|${half}`;
  const [card, dispatchCard] = useReducer(cardReducer, null);
  // Once the view is another the card's state is dropped, so a reset back to
  // the view it was opened on does not bring it back (cardReducer).
  useEffect(() => dispatchCard({ type: "view", view: viewKey }), [viewKey]);
  const openCard = card && card.view === viewKey ? card : null; // (not shown in the render before that effect)
  const onPlane = (t: Tile) => peaksOnPlane(peaks, t, fixedValue(centre, t), steps ? steps[3 - t.xa - t.ya] : 0);

  // The record's width axes are ρ, θ, φ for the spherical punch (the page's axes are labelled from it).
  const spherical = axes[0].label === "ρ";
  // The floor along H, K and L, for a record on the reciprocal axes: half a
  // voxel where the grid gave the floors (braggFloor.ts), else the estimate.
  // None from a spherical record, whose flags are ρ, θ and φ's.
  const floorHkl = spherical ? [null, null, null] : floorsExact && steps ? steps.map((x) => x / 2) : axes.map((a) => floorEstimate(peaks, a.i, "hkl", spherical));
  // The measured-width ellipse on a slice: drawn only where both of the
  // slice's widths are above zero (a zero width has no outline to draw; the
  // record gives one as 0 or as rounding dust, 1e-15 r.l.u.).
  const ell = (xa: number, ya: number, src: (p: BraggPeakWidth, a: number) => number | null): Ellipse | null => {
    const rx = src(peak, xa), ry = src(peak, ya);
    return rx != null && ry != null && Math.abs(rx) > ZERO_WIDTH && Math.abs(ry) > ZERO_WIDTH ? { rx: Math.abs(rx), ry: Math.abs(ry) } : null;
  };
  const floorEll = (xa: number, ya: number): Ellipse | null =>
    floorHkl[xa] != null && floorHkl[ya] != null ? { rx: floorHkl[xa]!, ry: floorHkl[ya]! } : null;
  // (a true minus sign, and no signed zero)
  const r = (x: number) => hklNumber(x).replace(/^-/, "−");
  const ownFloors = floors[selectedAt];

  // The spherical punch's first width axis is along Q: an arrow on each tile
  // shows that direction (the peak's own hkl, on the tile's two axes).
  const qColor = axes[0].label === "ρ" ? axes[0].color : undefined;

  // What the drawn ellipse is to this peak's hole, by its fit kind.
  const punch = punchWording(peak.fit_kind, footprint);
  const glow = useGlow("bragg", "punch");
  const panel = useRef<HTMLDivElement>(null);
  return (
    <div ref={panel} tabIndex={-1} className={`bragg-panel bragg-detail${layout.mode === "grid" ? " bragg-detail--sticky" : ""}${glow ? " ai-glow" : ""}`}>
      <div className="bragg-panel-head bragg-peak-head">
        <span className="bragg-eyebrow">Peak</span>
        <span className="bragg-sel-hkl">{hklStr(peak.center_hkl)}</span>
        <span className="bragg-tag"><i className={`bragg-g bragg-g--${standing.cls}`} />{CLASS_LABEL[standing.cls]}</span>
        <span className="bragg-step">
          <button type="button" title="The peak before this one in the table's order" aria-label="Previous peak" onClick={() => onStep(-1)}>‹</button>
          <button type="button" title="The peak after this one in the table's order" aria-label="Next peak" onClick={() => onStep(1)}>›</button>
        </span>
      </div>
      {/* the result first: where the peak stands, then the three facts kept in sight */}
      <p className={`bragg-reading${standing.cls === "broad" ? " bragg-reading--broad" : ""}`}>{peakReading(peak, standing, axes, factor, ownFloors, floorsExact)}</p>
      <PeakFacts peak={peak} />

      <Workspace
        className="bragg-ws"
        state={layout}
        dispatch={dispatchLayout}
        views={TILES.map((t, i) => {
          const q = slices[i];
          return {
            id: t.id,
            outline,
            legend: legend?.(i),
            // Headed by the plane's fixed index, which says which slice this
            // is; the two indices in the plane are named on the slice itself
            // (BraggPeakSlice), and the plane's name shows where there is room.
            title: `${t.fixedLabel} = ${r(fixedValue(centre, t))}`,
            caption: `${t.label} plane`,
            onResetView: resetView,
            children: (
              <>
                <BraggPeakSlice
                  slice={q?.data}
                  failed={q?.isError}
                  centre={[centre[t.xa], centre[t.ya]]}
                  viewport={tileViewport(centre, offset, half, t)}
                  onViewport={moveTile(t)}
                  onReset={resetView}
                  fit={tileViewport(centre, NO_OFFSET, fitHalf, t)}
                  bounds={ranges ? tileBounds(ranges, t) : undefined}
                  limit={limit}
                  cursor={cursor ? tileCursor(cursor, t) : null}
                  onCursor={(pt) => setCursor(pt ? cursorFromTile(centre, t, pt) : null)}
                  xLabel={t.xLabel}
                  yLabel={t.yLabel}
                  gridlines={gridlines}
                  lut={lut}
                  levels={levels}
                  scale={scale}
                  soft={soft}
                  fitted={fittedEllipse(peak, t.xa, t.ya)}
                  measured={ell(t.xa, t.ya, measuredHkl)}
                  floor={floorEll(t.xa, t.ya)}
                  swept={sweptOn(t)}
                  sweptStep={steps ? [steps[t.xa], steps[t.ya]] : undefined}
                  qColor={qColor}
                  peaks={onPlane(t)}
                  onPeaks={(ats, at) => dispatchCard({ type: "open", ats, at, view: viewKey })}
                >
                  {overlay?.(i, tileViewport(centre, offset, half, t))}
                </BraggPeakSlice>
                {q?.isFetching && q.data && <span className="spin vf-spin" />}
              </>
            ),
          };
        })}
      />

      {/* an entry for each thing drawn on a slice, and no other (braggPeakFacts.sliceLegend) */}
      <div className="bragg-leg-row">
        {sliceLegend(
          slicesDrawn(
            TILES.map((t, i) => ({
              // a slice is drawn when the layout shows it (the one-view layout shows the primary
              // alone), it has loaded, and it has not failed (a failed one reads "slice failed",
              // also when an earlier load is still held)
              shown: (layout.mode !== "single" || layout.primary === t.id) && Boolean(slices[i]?.data) && !slices[i]?.isError,
              measured: Boolean(ell(t.xa, t.ya, measuredHkl)),
              floor: Boolean(floorEll(t.xa, t.ya)),
              q: Boolean(qColor) && Math.hypot(centre[t.xa], centre[t.ya]) > 1e-6,
              swept: sweptOn(t).length > 0,
            })),
          ),
        ).map((k) =>
          k === "punch" ? (
            <span key={k} className="bragg-leg" title={punch.legendTitle}><i className="bragg-ell-leg-fit" />{punch.legend}</span>
          ) : k === "measured" ? (
            <span key={k} className="bragg-leg" title={`The measured widths along the slice's two axes (${MEASURED_NOTE}, r.l.u.), as an ellipse about the peak`}><i className="bragg-ell-leg-meas" />measured ({MEASURED_NOTE})</span>
          ) : k === "floor" ? (
            <span key={k} className="bragg-leg" title={floorsExact ? FLOOR_TITLE : FLOOR_ESTIMATE_TITLE}><i className="bragg-ell-leg-floor" />{floorsExact ? "half-voxel floor" : "half-voxel floor (estimate)"}</span>
          ) : k === "q" ? (
            <span key={k} className="bragg-leg" title="The direction of Q at this peak, on the slice's two axes: the ρ width is measured along it">
              <i className="bragg-q-leg" style={{ color: qColor }}>→</i>Q
            </span>
          ) : (
            <span key={k} className="bragg-leg" title="Voxels the tail sweep (round 2 of the punch) added beside this peak's hole, along ω × q̂">
              <i className="bragg-r2-leg" />tail sweep
            </span>
          ),
        )}
      </div>
      {/* the pointer's H, K, L on a line of its own, kept when empty, so nothing below moves on hover */}
      <div className="bragg-hover" aria-live="off">
        {cursor ? `H ${cursor[0].toFixed(3)} · K ${cursor[1].toFixed(3)} · L ${cursor[2].toFixed(3)}` : ""}
      </div>

      <PeakWidths peak={peak} standing={standing} axes={axes} floors={ownFloors} extents={extents} />
      <PeakMore peak={peak} standing={standing} axes={axes} extents={extents} footprint={footprint} />
      {openCard && (
        <BraggPeakCard
          key={`${openCard.ats.join(",")}@${openCard.at.join(",")}`}
          items={openCard.ats.filter((at) => peaks[at] && standings[at]).map((at) => ({ at, peak: peaks[at], standing: standings[at], floors: floors[at], floorsExact, extents, footprint }))}
          axes={axes}
          factor={factor}
          at={openCard.at}
          selectedAt={selectedAt}
          onShow={(at) => {
            dispatchCard({ type: "close" });
            onSelect(at);
            // The slices are drawn again for that peak, so the one that had
            // focus is gone: focus goes to this panel, which now describes it.
            panel.current?.focus({ preventScroll: true });
          }}
          onClose={() => dispatchCard({ type: "close" })}
        />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------
type ClassFilter = PeakClass | "all";
const CLASS_FILTERS: ClassFilter[] = ["all", ...PEAK_CLASSES];

export function BraggProfileViewer() {
  const datasetsQ = useDatasets();
  const datasets = useMemo(() => datasetsQ.data ?? [], [datasetsQ.data]);
  useInitializeDataset(datasets);
  const datasetId = useDatasetStore((s) => s.datasetId);
  const colormap = useViewerStore((s) => s.colormap);
  const setColormap = useViewerStore((s) => s.setColormap);
  const scale = useViewerStore((s) => s.braggScale);
  const setScale = useViewerStore((s) => s.setBraggScale);
  const relLevels = useViewerStore((s) => s.braggLevels);
  const setRelLevels = useViewerStore((s) => s.setBraggLevels);

  const profileQ = useBraggProfile(datasetId ?? undefined);
  const dataset = datasets.find((d) => d.id === datasetId);
  const profile = profileQ.data;

  // The selected peak, by the dataset it belongs to and its index in the
  // record: it stays selected when a filter changes what is listed.
  const [sel, setSel] = useState<{ dataset: string | null; index: number } | null>(null);
  const [sort, setSort] = useState<Sort>({ key: "q", dir: 1 });
  const [classFilter, setClassFilter] = useState<ClassFilter>("all");
  const [query, setQuery] = useState("");
  const [factor, setFactor] = useState<number>(BROAD_FACTOR);
  const [integerHklOnly, setIntegerHklOnly] = useState(true);
  const [layout, dispatchLayout] = useWorkspaceLayout("bragg", TILE_IDS, { mode: "grid", primary: "hk0", lastMulti: "grid" });

  // pre-punch volume so the peak is visible (ring-removed preferred, raw fallback)
  const sliceVolumeId =
    dataset?.stages.find((s) => s.name === "ringremoved" && s.exists)?.volume_id ??
    dataset?.stages.find((s) => s.name === "raw" && s.exists)?.volume_id;
  const meta = useMeta(sliceVolumeId);
  const volumeGrid = useMemo(() => gridOf(meta.data), [meta.data]);
  const sphericalFrame = profile?.width_labels?.[0] === "ρ";
  // A record on the reciprocal axes, with the grid known: its figures are extents along h, k, l.
  const extents = showsExtents(sphericalFrame, volumeGrid);

  // Per-axis width frame: spherical (ρ, θ, φ), extents (h, k, l), or the record's own names.
  const axes = useMemo(() => buildAxes(extents ? EXTENT_LABELS : profile?.width_labels), [extents, profile?.width_labels]);

  // The record's peaks with the Å⁻¹ widths the page shows (braggFloor.recordWidths:
  // a record on the reciprocal axes has them from its r.l.u. widths).
  // Optionally keep only near-integer-hkl peaks (the actual Bragg reflections),
  // hiding fractional satellite / diffuse entries.
  const rawPeaks = useMemo(() => recordWidths(profile?.peaks ?? [], sphericalFrame, volumeGrid), [profile, sphericalFrame, volumeGrid]);
  const peaks = useMemo(
    () =>
      integerHklOnly
        ? rawPeaks.filter((p) => p.center_hkl.every((x) => Math.abs(x - Math.round(x)) < 0.15))
        : rawPeaks,
    [rawPeaks, integerHklOnly],
  );

  // The widths' trend with |Q| per axis, each peak's standing against it, and
  // what the class filter and the find box leave, in the table's order.
  const trends = useMemo(() => axes.map((a) => widthTrend(peaks, a.i)), [peaks, axes]);
  const standings = useMemo(() => peaks.map((p) => peakStanding(p, trends, factor)), [peaks, trends, factor]);
  const counts = useMemo(() => {
    const n: Record<PeakClass, number> = { clean: 0, res: 0, broad: 0, none: 0 };
    for (const s of standings) n[s.cls] += 1;
    return n;
  }, [standings]);
  const listed = useMemo(
    () => peaks.map((_, i) => i).filter((i) => (classFilter === "all" || standings[i].cls === classFilter) && matchesHkl(peaks[i], query)),
    [peaks, standings, classFilter, query],
  );
  const order = useMemo(() => orderPeaks(peaks, standings, listed, sort), [peaks, standings, listed, sort]);
  const shown = useMemo(() => (listed.length === peaks.length ? null : new Set(listed)), [listed, peaks.length]);

  const selected = useMemo(() => {
    if (sel && sel.dataset === (datasetId ?? null)) {
      const at = peaks.findIndex((p) => p.index === sel.index);
      if (at >= 0) return at;
    }
    // The opening peak needs the volume's ranges (braggPopulation.defaultPeak):
    // none is shown until they are in, so the page does not open on one peak
    // and move to another.
    if (sliceVolumeId && meta.isLoading) return -1;
    return defaultPeak(peaks, meta.data ? [meta.data.h_range, meta.data.k_range, meta.data.l_range] : null);
  }, [sel, datasetId, peaks, sliceVolumeId, meta.isLoading, meta.data]);
  const select = (i: number) => setSel({ dataset: datasetId ?? null, index: peaks[i].index });
  const stepPeak = (by: -1 | 1) => {
    if (!order.length) return;
    const at = order.indexOf(selected);
    select(order[at < 0 ? 0 : Math.max(0, Math.min(order.length - 1, at + by))]);
  };

  // ---- the summary row's figures ----
  const stats = useMemo(() => {
    const qs = peaks.map((p) => p.q_abs).filter(Number.isFinite);
    return {
      measured: peaks.filter(measurable).length,
      median: axes.map((a) => median(peaks.map((p) => measuredQ(p, a.i)))),
      q: qs.length ? ([Math.min(...qs), Math.max(...qs)] as const) : null,
    };
  }, [peaks, axes]);
  // The half-voxel floor of every listed peak's widths: from the volume's grid
  // where that holds for the record, else an estimate (braggFloor.ts).
  const floors = useMemo(() => widthFloors(peaks, sphericalFrame, volumeGrid), [peaks, sphericalFrame, volumeGrid]);
  const floorQ = floors.range;

  const lat = meta.data?.lattice;
  const grid = meta.data?.shape;
  // The UB turn the punch read off its peaks, and its tail sweep (THY-60).
  const ubTurn = ubTurnText(profile?.misorientation, profile?.tail_sweep);

  // The assistant pointed at a peak: select the fitted peak nearest that HKL,
  // showing fractional entries too when it is one of them and listing every
  // peak again, then clear the ask.
  const peakFocus = useViewerStore((s) => s.peakFocus);
  useEffect(() => {
    if (!peakFocus || !rawPeaks.length) return;
    // |Δhkl| = √(Δh² + Δk² + Δl²): a distance between indices in r.l.u., not |ΔQ| in Å⁻¹
    const dist = (hkl: number[]) => Math.hypot(...hkl.map((v, i) => v - peakFocus[i]));
    const nearest = rawPeaks.reduce((best, p) => (dist(p.center_hkl) < dist(best.center_hkl) ? p : best));
    if (!peaks.includes(nearest)) {
      setIntegerHklOnly(false); // the next pass finds it among all peaks
      return;
    }
    setSel({ dataset: datasetId ?? null, index: nearest.index });
    setClassFilter("all");
    setQuery("");
    useViewerStore.getState().setPeakFocus(null);
  }, [peakFocus, rawPeaks, peaks, datasetId]);

  const selPeak = selected >= 0 ? peaks[selected] : undefined;

  // The tiles' one colour scale: Auto from the three fit windows about the
  // peak (braggView.ts), the user's limits relative to it.
  const slices = usePeakSlices(sliceVolumeId, selPeak?.center_hkl);
  const colourHalf = selPeak ? peakColourHalf(selPeak.width_hkl) : 0;
  const s0 = slices[0]?.data, s1 = slices[1]?.data, s2 = slices[2]?.data;
  const centre = selPeak?.center_hkl;
  const samples = useMemo(() => {
    if (!centre || !s0 || !s1 || !s2) return null;
    return [s0, s1, s2].map((sl, i) => fitWindowSamples(sl, centre[TILES[i].xa], centre[TILES[i].ya], colourHalf));
  }, [centre, s0, s1, s2, colourHalf]);
  const pooled = useMemo(() => (samples ? Float32Array.from(samples.flatMap((x) => Array.from(x))) : null), [samples]);
  const autoHi = useMemo(
    () => autoLevels(samples ?? [], { scale, percentile: BRAGG_AUTO_PERCENTILE }).hi,
    [samples, scale],
  );
  const lv = useLevels({
    samples,
    histData: pooled,
    scale,
    percentile: BRAGG_AUTO_PERCENTILE,
    manual: relLevels ? absoluteLevels(relLevels, autoHi) : null,
  });
  const lut = COLORMAPS[colormap] ?? COLORMAPS.inferno;

  // The Highlights (llm/examine/): a Pilot check's overlays on the three tiles
  // about the selected peak, and the peaks it listed ringed on the plot.
  const hl = usePageHighlights(dataset);
  const shape = meta.data?.shape;
  const ranges = meta.data ? [meta.data.h_range, meta.data.k_range, meta.data.l_range] : null;
  const tileDraws: (ViewDraw | undefined)[] = TILES.map((t, i) => {
    const sl = slices[i]?.data;
    if (!hl.shown || !sl || !centre || !ranges || !shape) return undefined;
    const fixed = 3 - t.xa - t.ya;
    return viewDraw(hl.shown.set, {
      stage: BRAGG,
      plane: t.plane,
      cut: fixedValue(centre, t),
      cutStep: Math.abs(ranges[fixed][1] - ranges[fixed][0]) / Math.max(1, shape[fixed] - 1),
      sx: 1,
      sy: 1,
      lattice: meta.data?.lattice,
      ub: meta.data?.ub_matrix,
      slice: sl,
    });
  });
  const scatterMarks: ScatterMark[] = (hl.shown?.set.items ?? []).flatMap((it) =>
    (it.kind === "footprint" || it.kind === "spot") && FOOTPRINTS.includes(it.cls) && !hl.off.includes(it.cls)
      ? [{ hkl: it.at, cls: it.cls, color: TONE[hl.tones[it.cls] ?? "accent"], dash: it.cls === "fpBroad" ? "dashed" : it.cls === "fpNone" ? "dotted" : "solid", ...(it.label ? { label: it.label } : {}) }]
      : [],
  );
  const hlLegend = hl.shown ? legend(hl.shown.set, tileDraws.map((draw) => ({ stage: BRAGG, draw }))) : { counts: {}, notes: {} };
  // The listed peaks are counted on the plot, where every one of them is.
  const listedOn = (cls: ClassId) => (hl.shown?.set.items ?? []).filter((it) => (it.kind === "footprint" || it.kind === "spot") && it.cls === cls && peaks.some((p) => sameHkl(it.at, p.center_hkl))).length;
  const hlCounts = { ...hlLegend.counts, ...Object.fromEntries(FOOTPRINTS.map((c) => [c, listedOn(c)])) };

  const empty = (() => {
    if (datasetsQ.isLoading) return <EmptyState title="Loading datasets…" />;
    if (datasetsQ.isError) return <EmptyState error icon={<IconAlert />} title="Backend unreachable" hint="Start the API server and reload." />;
    if (!datasetsQ.isLoading && datasets.length === 0) return <EmptyState icon={<IconLattice />} title="No datasets" hint="Load a volume and run the pipeline on the Configure page first." />;
    if (!datasetId) return <EmptyState icon={<IconLattice />} title="No dataset selected" hint="Pick a dataset to view its Bragg profile." />;
    if (profileQ.isLoading || !profile) return <EmptyState title="Loading Bragg profile…" />;
    if (profileQ.isError) return <EmptyState error icon={<IconAlert />} title="Could not load Bragg profile" hint={(profileQ.error as Error).message} />;
    if (profile && !profile.has_profile) return <EmptyState icon={<IconLattice />} title="No Bragg profile for this dataset" hint="Run the pipeline with Bragg-punch peak-shape fitting enabled to create the review profile." />;
    if (profile?.has_profile && rawPeaks.length === 0) return <EmptyState title="No peaks recorded" hint="The punch stage completed, but no Bragg peaks were detected." />;
    if (profile?.has_profile && peaks.length === 0) return <EmptyState title="All peaks filtered out" hint="Turn off “Integer HKL only” to show fractional-hkl peaks." />;
    return null;
  })();

  const punchSettings = [
    profile?.punch_footprint && `${profile.punch_footprint} footprint`,
    `${profile?.punch_frame ?? "unknown"} frame`,
    profile?.fit_covariance ? "covariance fit" : "moment fit",
  ].filter(Boolean).join(" · ");
  const cell = (v: number) => String(Number(v.toFixed(4)));

  return (
    <div className="page-body qr-page bragg-page">
      {/* ── Workspace header (shared order): Box zoom (?) · unit cells │ peak filter ··· tile layout, then the display bar ── */}
      <WorkspaceHeader
        overlays={<UnitCellsSwitch kind="hkl" />}
        nav={
          <Switch
            label="Integer HKL only"
            title="Hide fractional-hkl entries (satellites, diffuse)"
            checked={integerHklOnly}
            disabled={!profile?.has_profile}
            onChange={setIntegerHklOnly}
          />
        }
        end={<LayoutControl state={layout} dispatch={dispatchLayout} />}
        peakCard
        rangeLine
        displays={[
          {
            colormap,
            colormaps: SEQUENTIAL_NAMES,
            onColormap: setColormap,
            lut,
            lv,
            onLevels: (l) => setRelLevels(relativeLevels(l, autoHi)),
            onAuto: () => setRelLevels(null),
            scale,
            onScale: setScale,
            autoTitle: AUTO_TITLES.bragg,
          },
        ]}
      />

      {/* ── What a Pilot check is examining, and its legend (THY-66) ── */}
      <ExamineBar shown={hl.shown} counts={hlCounts} notes={hlLegend.notes} stages={[BRAGG]} />

      <div className="bragg-card">
        {empty ?? (
          <>
            {/* the population in one row: how many peaks, by class (the counts filter the plot and the table), and the typical widths */}
            <div className="bragg-summary">
              <div className="bragg-sum-count">
                <span className="bragg-stat-v">{peaks.length.toLocaleString()}</span>
                <span className="bragg-sum-unit">peaks</span>
                <span className="bragg-stat-desc">{stats.measured === peaks.length ? "all with a measured width" : `${stats.measured.toLocaleString()} with a measured width`}</span>
              </div>
              <div className="bragg-chips" role="group" aria-label="List peaks by class">
                {CLASS_FILTERS.map((c) => {
                  const n = c === "all" ? peaks.length : counts[c];
                  return (
                    <button
                      key={c}
                      type="button"
                      className={`bragg-chip${classFilter === c ? " on" : ""}`}
                      aria-pressed={classFilter === c}
                      disabled={c !== "all" && n === 0}
                      onClick={() => setClassFilter(c)}
                    >
                      {c !== "all" && <i className={`bragg-g bragg-g--${c}`} />}
                      {c === "all" ? "All" : sentence(CLASS_LABEL[c])}
                      <b>{n.toLocaleString()}</b>
                    </button>
                  );
                })}
                <HelpTip>
                  <b>As the trend</b>: every measured width within {factor}× the trend. <b>Resolution-limited</b>: a width under
                  half a voxel, which the grid sets, and none broader. <b>Broader than trend</b>: a width over {factor}× the trend
                  (the multiple is set on the plot). <b>No width recorded</b>: the punch measured none, and the record does not
                  say why. The usual causes: the peak's core is under 3 voxels (sharper than the grid); or the punch's noise test
                  refused it, which compares the core's cut with the scatter of the fit window, so a weak peak fails it, and so
                  does a strong, broad one that fills the window. The trend, one per axis, is a straight line through the 25th
                  percentile of the widths in each bin of |Q|: a quarter of a bin's widths are narrower.
                </HelpTip>
              </div>
              {/* the classes in one plain line; the detail is behind the "?" */}
              <p className="bragg-class-line">Each peak's measured widths are compared with the trend at its |Q|. Pick a class to list only its peaks.</p>
            </div>

            {/* in sight only when the punch found a turn; otherwise under "Run details" */}
            {ubTurn?.found && (
              <p className={`bragg-ub-line${ubTurn.tone === "warn" ? " bragg-ub-line--warn" : ""}`}>
                <span className="bragg-ub-key">UB turn</span>
                {ubTurn.line}
                <HelpTip>{ubTurn.detail}</HelpTip>
              </p>
            )}

            {/* the population on the left (the plot, then the table); the selected peak on the right, in view while the left scrolls */}
            <div className="bragg-main">
              <BraggResolution
                peaks={peaks}
                axes={axes}
                trends={trends}
                standings={standings}
                factor={factor}
                onFactor={setFactor}
                floors={floorQ}
                floorsExact={floors.exact}
                peakFloors={floors.perPeak}
                shown={shown}
                selected={selected}
                onSelect={select}
                marks={hl.enabled ? scatterMarks : []}
              />
              {selPeak && (
                <SelectedPeak
                  peak={selPeak}
                  standing={standings[selected]}
                  factor={factor}
                  peaks={peaks}
                  axes={axes}
                  floors={floors.perPeak}
                  floorsExact={floors.exact}
                  extents={extents}
                  meta={meta.data}
                  slices={slices}
                  layout={layout}
                  dispatchLayout={dispatchLayout}
                  lut={lut}
                  levels={lv.levels}
                  scale={scale}
                  soft={lv.soft}
                  sweep={profile?.tail_sweep}
                  footprint={profile?.punch_footprint}
                  onStep={stepPeak}
                  standings={standings}
                  selectedAt={selected}
                  onSelect={select}
                  outline={hl.outlined[BRAGG]}
                  legend={(i) => tileDraws[i] && <ViewLegend shown={hl.shown} stage={BRAGG} counts={tileDraws[i]!.counts} notes={tileDraws[i]!.notes} />}
                  overlay={(i, viewport) => {
                    const draw = tileDraws[i];
                    const sl = slices[i]?.data;
                    if (!hl.enabled || !draw || !sl || !hl.shown) return null;
                    return (
                      <HighlightLayer
                        draw={draw}
                        tones={hl.tones}
                        codes={hl.codes}
                        off={hl.off}
                        viewport={viewport}
                        sx={1}
                        sy={1}
                        extent={sl.header}
                        primary={hl.shown.set.views[BRAGG] === "primary"}
                      />
                    );
                  }}
                />
              )}
              <BraggPeakTable
                peaks={peaks}
                axes={axes}
                standings={standings}
                floors={floors.perPeak}
                order={order}
                selected={selected}
                onSelect={select}
                sort={sort}
                onSort={setSort}
                query={query}
                onQuery={setQuery}
              />
            </div>

            <RunDetails
              items={[
                [`Median width (${MEASURED_NOTE})`, <>{axes.map((a) => <span key={a.i} className="bragg-run-med"><span style={{ color: a.color }}>{a.label}</span> {fmt(stats.median[a.i])}</span>)} Å⁻¹</>],
                ["|Q| range", stats.q ? `${stats.q[0].toFixed(1)}–${stats.q[1].toFixed(1)} Å⁻¹` : "—"],
                ["Source", dataset?.raw_name ?? "—"],
                ["Punch", punchSettings],
                [floors.exact ? "Half-voxel floor" : "Half-voxel floor (estimate)", <span title={floors.exact ? FLOOR_TITLE : FLOOR_ESTIMATE_TITLE}>{floorText(axes, floorQ)}</span>],
                ...(lat && lat.a != null ? [["Lattice", `a ${cell(lat.a)}${lat.b != null ? `, b ${cell(lat.b)}` : ""}${lat.c != null ? `, c ${cell(lat.c)} Å` : ""}`] as [string, string]] : []),
                ...(grid ? [["Grid", grid.join(" × ")] as [string, string]] : []),
              ]}
            >
              {ubTurn && !ubTurn.found && (
                <p className="bragg-ub-line">
                  <span className="bragg-ub-key">UB turn</span>
                  {ubTurn.line}
                  <HelpTip>{ubTurn.detail}</HelpTip>
                </p>
              )}
            </RunDetails>
          </>
        )}
      </div>
    </div>
  );
}
