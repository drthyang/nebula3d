// Reciprocal-space cleanup viewer — replaces examples/explore_slice.py.
// One view per existing HKLVolume stage in a workspace (grid · focus · single),
// all on the same plane and cut, one shared colour scale and one linked view,
// so the cleanup stages are directly comparable.

import { useEffect, useMemo, useState } from "react";

import { keepPreviousData, useQueries } from "@tanstack/react-query";

import { fetchSlice } from "../api/client";
import { useDatasets, useMeta, useRingDiagnostics } from "../api/hooks";
import type { Slice } from "../api/types";
import { COLORMAPS, SEQUENTIAL_NAMES } from "../colormaps/luts";
import { autoLevels, fmtLevel, type AutoLevels, type ScaleKind } from "../components/colorScale";
import { drawnLattice, latticeMissing, NO_CELL_LATTICE } from "../components/lengthUnit";
import { SliceCanvas } from "../components/SliceCanvas";
import {
  EmptyState,
  HelpTip,
  IconAlert,
  MetaStrip,
  Segmented,
  Slider,
} from "../components/ui";
import { powderPhaseText } from "../components/powderPhase";
import { HighlightLayer } from "../components/HighlightLayer";
import { RegionMarks, type MarkItem } from "../components/RegionMarks";
import { sectionOf, snapToGrid, type Section } from "../components/regionMark";
import { HklGrid } from "../components/UnitCellGrid";
import { useLevels } from "../components/useLevels";
import { ViewFrame } from "../components/ViewFrame";
import { clampHalf, extentBounds, fitViewport, sampleIndex, type SliceGeom } from "../components/viewport";
import { useWorkspaceLayout } from "../components/useWorkspaceLayout";
import { LayoutControl, Workspace } from "../components/Workspace";
import { UnitCellsSwitch, WorkspaceHeader } from "../components/WorkspaceHeader";
import {
  AXIS_INDEX,
  AXIS_TO_PLANE,
  type FixedAxis,
  useViewerStore,
} from "../state/viewerStore";
import { useDatasetStore, useInitializeDataset } from "../state/datasetStore";
import { useDpdfStore } from "../state/dpdfStore";
import { isReciprocal, useMarkStore, visibleMarks, WHERE_OUTPUT, type Mark } from "../state/markStore";
import { litStage, useHighlightKeys } from "../llm/highlight";
import { ExamineBar, ViewLegend } from "../llm/components/ExamineBar";
import { legend, viewDraw, type ViewDraw } from "../llm/examine/draw";
import { usePageHighlights } from "../llm/examine/store";
import { useTouchOnly } from "../components/usePlatform";
import { readVerb } from "../components/viewerText";

// The symmetrized volume (the optional stage 0's) is listed when it exists.
const STAGE_ORDER = ["raw", "symmetrized", "ringremoved", "braggpunched", "backfilled", "flattened"];
const STAGE_LABELS: Record<string, string> = {
  raw: "Raw",
  symmetrized: "Symmetrized",
  ringremoved: "Ring-removed",
  braggpunched: "Bragg-punched",
  backfilled: "Backfilled",
  flattened: "Background-corrected",
};
const AXES: FixedAxis[] = ["H", "K", "L"];
// In-plane axes (x, y) for each fixed axis.
const PLANE_AXES: Record<FixedAxis, [FixedAxis, FixedAxis]> = { H: ["K", "L"], K: ["H", "L"], L: ["H", "K"] };

// Auto per slice, cached on the slice object (fetched slices are immutable).
const autoCache = new WeakMap<Slice, Map<string, AutoLevels>>();
function cachedAuto(s: Slice, scale: ScaleKind): AutoLevels {
  let m = autoCache.get(s);
  if (!m) autoCache.set(s, (m = new Map()));
  let a = m.get(scale);
  if (!a) m.set(scale, (a = autoLevels([s.data], { scale })));
  return a;
}

export function ReciprocalViewer() {
  const touch = useTouchOnly();
  const lit = useHighlightKeys();
  const datasetsQ = useDatasets();
  const datasets = useMemo(() => datasetsQ.data ?? [], [datasetsQ.data]);
  useInitializeDataset(datasets);

  const datasetId = useDatasetStore((s) => s.datasetId);
  const fixedAxis = useViewerStore((s) => s.fixedAxis);
  const cutIndex = useViewerStore((s) => s.cutIndex);
  const scale = useViewerStore((s) => s.scale);
  const manual = useViewerStore((s) => s.levels);
  const scaleRef = useViewerStore((s) => s.scaleRef);
  const markScale = useViewerStore((s) => s.markScale);
  const views = useViewerStore((s) => s.views);
  const colormap = useViewerStore((s) => s.colormap);
  const setFixedAxis = useViewerStore((s) => s.setFixedAxis);
  const setCutIndex = useViewerStore((s) => s.setCutIndex);
  const setScale = useViewerStore((s) => s.setScale);
  const setManual = useViewerStore((s) => s.setLevels);
  const setScaleRef = useViewerStore((s) => s.setScaleRef);
  const setView = useViewerStore((s) => s.setView);
  const setColormap = useViewerStore((s) => s.setColormap);
  // "HKL grid" is one setting across the pages (Unit cell on the real-space ones): here the lines of integer h, k, l.
  const gridlines = useDpdfStore((s) => s.gridlines);
  const [cursor, setCursor] = useState<[number, number] | null>(null);

  const dataset = datasets.find((d) => d.id === datasetId);
  const stages = (dataset?.stages ?? [])
    .filter((s) => s.kind === "hkl" && s.exists)
    .sort((a, b) => STAGE_ORDER.indexOf(a.name) - STAGE_ORDER.indexOf(b.name));
  const stageIds = stages.map((s) => s.name);

  const [layout, dispatchLayout] = useWorkspaceLayout("cleanup", STAGE_ORDER, {
    mode: "grid",
    primary: "flattened",
    lastMulti: "grid",
  });

  // Which phase the extra powder rings may be: the ring removal's phase match,
  // where it named one (components/powderPhase.ts).
  const ringStage = stages.find((s) => s.name === "ringremoved");
  const ringRecord = useRingDiagnostics(datasetId, ringStage?.mtime, Boolean(ringStage));
  const phaseText = powderPhaseText(ringRecord.data?.phases);

  const metaVolId = stages[0]?.volume_id;
  const meta = useMeta(metaVolId).data;

  const axisInfo = useMemo(() => {
    if (!meta) return null;
    const i = AXIS_INDEX[fixedAxis];
    const [min, max] = [meta.h_range, meta.k_range, meta.l_range][i];
    const n = meta.shape[i];
    return { min, max, n, step: n > 1 ? (max - min) / (n - 1) : 0 };
  }, [meta, fixedAxis]);

  // Centre the cut when the axis or dataset changes (axisInfo is re-memoised
  // only when meta or the fixed axis changes, not while scrubbing the slider) —
  // unless a cut was asked for (the assistant's "show in viewer"), which the
  // next effect opens instead, whether or not this page was already showing.
  const focus = useViewerStore((s) => s.focus);
  const setFocus = useViewerStore((s) => s.setFocus);
  useEffect(() => {
    if (axisInfo && !useViewerStore.getState().focus) setCutIndex(Math.floor(axisInfo.n / 2));
  }, [axisInfo, setCutIndex]);
  useEffect(() => {
    if (!axisInfo || !focus || focus.axis !== fixedAxis) return;
    const v = Math.max(axisInfo.min, Math.min(focus.value, axisInfo.max));
    setCutIndex(axisInfo.step > 0 ? Math.round((v - axisInfo.min) / axisInfo.step) : 0);
    setFocus(null);
  }, [axisInfo, focus, fixedAxis, setCutIndex, setFocus]);

  const idx = axisInfo ? Math.min(cutIndex, axisInfo.n - 1) : 0;
  // The cut as the grid means it: 0, not the float noise of a float32 axis's sample (snapToGrid).
  const value = axisInfo ? snapToGrid(axisInfo.min + idx * axisInfo.step, axisInfo.step) : 0;
  const plane = AXIS_TO_PLANE[fixedAxis];
  const lut = COLORMAPS[colormap] ?? COLORMAPS.inferno;

  // Snap a typed cut value to the nearest available data point.
  const commitCut = (v: number) => {
    if (!axisInfo || axisInfo.step === 0) return;
    const bounded = Math.max(axisInfo.min, Math.min(v, axisInfo.max));
    setCutIndex(Math.round((bounded - axisInfo.min) / axisInfo.step));
  };

  // The cell the views are drawn with: without one, h, k, l as they are.
  const lattice = drawnLattice(meta?.lattice);
  const a = lattice?.a ?? 1;
  const b = lattice?.b ?? 1;
  const c = lattice?.c ?? 1;
  const lat: Record<FixedAxis, number> = { H: a, K: b, L: c };
  const [xAxis, yAxis] = PLANE_AXES[fixedAxis];
  const latX = lat[xAxis];
  const latY = lat[yAxis];
  const latCut = lat[fixedAxis];
  // r.l.u. → display Å⁻¹: X = x·2π/latX, Y = y·2π/latY, the two axes drawn at a right angle
  const geom: SliceGeom = useMemo(
    () => ({ sx: (2 * Math.PI) / latX, sy: (2 * Math.PI) / latY, angle: 90 }),
    [latX, latY],
  );

  // Displayed slices at the current cut (one per stage).
  const sliceResults = useQueries({
    queries: stages.map((s) => ({
      queryKey: ["slice", s.volume_id, plane, value, false],
      queryFn: () => fetchSlice(s.volume_id, plane, value),
      enabled: Boolean(axisInfo),
      placeholderData: keepPreviousData,
    })),
  });

  // Auto is taken from the CENTRE cut, so the scale holds still while the cut
  // slider is dragged and intensities stay comparable across cut positions.
  const centerValue = axisInfo ? snapToGrid(axisInfo.min + Math.floor(axisInfo.n / 2) * axisInfo.step, axisInfo.step) : 0;
  const scaleResults = useQueries({
    queries: stages.map((s) => ({
      queryKey: ["slice", s.volume_id, plane, centerValue, false],
      queryFn: () => fetchSlice(s.volume_id, plane, centerValue),
      enabled: Boolean(axisInfo),
      staleTime: Infinity,
    })),
  });

  // The shared scale comes from one reference stage (the output stage unless
  // chosen otherwise), or each view scales itself ("panel").
  const perPanel = scaleRef === "panel";
  const refIdx = perPanel
    ? -1
    : stageIds.includes(scaleRef)
      ? stageIds.indexOf(scaleRef)
      : stageIds.includes("flattened")
        ? stageIds.indexOf("flattened")
        : stageIds.length - 1;
  const refCentre = refIdx >= 0 ? scaleResults[refIdx]?.data : undefined;
  const refSamples = useMemo(() => (refCentre ? [refCentre.data] : null), [refCentre]);
  const lv = useLevels({
    samples: refSamples,
    histData: refIdx >= 0 ? sliceResults[refIdx]?.data?.data : null,
    scale,
    manual: manual && manual.dataset === datasetId ? manual : null,
  });
  const setLevels = (l: { lo: number; hi: number }) => datasetId && setManual({ ...l, dataset: datasetId });

  // "Each view": every stage on its own Auto from its centre-cut slice.
  const panelAuto = scaleResults.map((r) => (perPanel && r.data ? cachedAuto(r.data, scale) : null));
  // A shown mark's stage: its view alone on its own Auto (viewerStore, markScale).
  const markIdx = !perPanel && markScale ? stageIds.indexOf(markScale) : -1;
  const markData = markIdx >= 0 ? scaleResults[markIdx]?.data : undefined;
  const markAuto = markData ? cachedAuto(markData, scale) : null;

  // One viewport for every stage view on this plane, shared with the Q–R page.
  const fit = useMemo(() => {
    if (!meta) return { cx: 0, cy: 0, half: 1 };
    const range = { H: meta.h_range, K: meta.k_range, L: meta.l_range };
    return fitViewport({ x_axis: range[xAxis], y_axis: range[yAxis] }, geom);
  }, [meta, xAxis, yAxis, geom]);
  // Panning keeps the view's centre on the data.
  const bounds = useMemo(() => {
    if (!meta) return undefined;
    const range = { H: meta.h_range, K: meta.k_range, L: meta.l_range };
    return extentBounds({ x_axis: range[xAxis], y_axis: range[yAxis] }, geom);
  }, [meta, xAxis, yAxis, geom]);
  const viewport = views[plane] ?? fit;
  const step = (ax: FixedAxis) => {
    if (!meta) return 0.01;
    const [lo, hi] = [meta.h_range, meta.k_range, meta.l_range][AXIS_INDEX[ax]];
    return (hi - lo) / Math.max(1, meta.shape[AXIS_INDEX[ax]] - 1);
  };
  const voxel = Math.min(step(xAxis) * geom.sx, step(yAxis) * geom.sy);
  const limit = (h: number) => clampHalf(h, fit.half, voxel);

  // The Pilot's marks on this plane and cut (state/markStore.ts): each one's
  // section by the cut's one-voxel slab, drawn on every stage's view and
  // outlined, with its label, on the stage it was found in.
  const allMarks = useMarkStore((s) => s.marks);
  const showMarks = useMarkStore((s) => s.showAll);
  const marked = useMemo(() => {
    if (!axisInfo) return [];
    const plane = { u: AXIS_INDEX[xAxis], v: AXIS_INDEX[yAxis], cut: AXIS_INDEX[fixedAxis] };
    return visibleMarks({ marks: allMarks, showAll: showMarks }, datasetId)
      .filter((m) => isReciprocal(m.where))
      .flatMap((mark): { mark: Mark; section: Section }[] => {
        const section = sectionOf(mark.region, plane, value, axisInfo.step / 2);
        return section ? [{ mark, section }] : [];
      });
  }, [allMarks, showMarks, datasetId, axisInfo, xAxis, yAxis, fixedAxis, value]);
  const marksOn = (stage: string): MarkItem[] =>
    marked.map(({ mark, section }) => ({ id: mark.id, label: mark.label, section, primary: WHERE_OUTPUT[mark.where] === stage }));

  // Showing a mark brings its stage forward in the focus and single layouts
  // (state/marks.ts showMark asks; applied once the stages are listed).
  const layoutRequest = useMarkStore((s) => s.layoutRequest);
  const stageKey = stageIds.join(",");
  useEffect(() => {
    if (layoutRequest?.page !== "cleanup" || !stageKey) return;
    if (layout.mode !== "grid" && stageKey.split(",").includes(layoutRequest.primary)) {
      dispatchLayout({ type: "set", mode: layout.mode, id: layoutRequest.primary });
    }
    useMarkStore.getState().setLayoutRequest(null);
  }, [layoutRequest, stageKey, layout.mode, dispatchLayout]);

  // The Highlights (llm/examine/): the shown set of a Pilot check on each
  // stage's view at this cut, while it stands for the outputs as listed; the
  // views the running (or shown) check reads are outlined.
  const { shown, enabled: highlightsOn, off: hlOff, outlined, tones: hlTones, codes: hlCodes } = usePageHighlights(dataset);
  const draws: Record<string, ViewDraw | undefined> = {};
  if (shown && meta && axisInfo) {
    stages.forEach((s, i) => {
      const slice = sliceResults[i]?.data;
      if (!slice) return;
      // The punch's holes are told from the slice before it (no data there is no hole).
      const before = s.name === "braggpunched" && i > 0 ? sliceResults[i - 1]?.data : undefined;
      draws[s.name] = viewDraw(shown.set, {
        stage: s.name,
        plane,
        cut: value,
        cutStep: axisInfo.step,
        sx: geom.sx,
        sy: geom.sy,
        angle: geom.angle,
        lattice,
        ub: meta.ub_matrix,
        slice,
        before,
      });
    });
  }
  const hlLegend = shown ? legend(shown.set, draws) : { counts: {}, notes: {} };

  const valueAt = (s: Slice | undefined, p: [number, number]) => {
    if (!s) return undefined;
    const ij = sampleIndex(s.header, p[0], p[1], geom);
    return ij ? s.data[ij[1] * s.header.nx + ij[0]] : undefined;
  };

  return (
    <div className="page-body qr-page">
      {/* ── Header: raw → flattened pipeline identity · one-liner ── */}
      <div className="qr-header">
        <div className="qr-roundtrip">
          <span className="qr-rt qr-rt--q">raw</span>
          <span className="qr-rt-arrow">→</span>
          <span className="qr-rt">background-corrected</span>
        </div>
        <span className="qr-eyebrow">{stages.length || 5} stages</span>
        <span className="qr-desc">Each stage strips one artifact, leaving the diffuse signal</span>
      </div>

      {/* ── Workspace header (shared order): Box zoom (?) · unit cells │ plane · cut ··· layout, then the display bar ── */}
      <WorkspaceHeader
        overlays={<UnitCellsSwitch kind="hkl" />}
        nav={
          <>
            <Segmented label="Cut axis" options={AXES} value={fixedAxis} onChange={(x) => setFixedAxis(x as FixedAxis)} />
            <div className="ws-cut">
              <Slider
                grow
                label={`Cut ${fixedAxis}`}
                readout={axisInfo ? undefined : "—"}
                valueInput={
                  axisInfo
                    ? { value, prefix: `${fixedAxis} =`, suffix: "r.l.u.", onCommit: commitCut }
                    : undefined
                }
                min={0}
                max={axisInfo ? axisInfo.n - 1 : 0}
                value={idx}
                disabled={!axisInfo}
                onChange={setCutIndex}
              />
            </div>
          </>
        }
        end={<LayoutControl state={layout} dispatch={dispatchLayout} />}
        displays={[
          {
            colormap,
            colormaps: SEQUENTIAL_NAMES,
            onColormap: setColormap,
            lut,
            lv,
            onLevels: setLevels,
            onAuto: () => setManual(null),
            scale,
            onScale: setScale,
            dimRange: perPanel,
          },
        ]}
        displayEnd={
          <label className="ws-field" title="The stage whose centre cut sets the shared colour range">
            <span className="field-label">Scale from</span>
            <select value={perPanel ? "panel" : stageIds[refIdx] ?? scaleRef} onChange={(e) => setScaleRef(e.target.value)}>
              {stages.map((s) => (
                <option key={s.name} value={s.name}>{STAGE_LABELS[s.name] ?? s.name}</option>
              ))}
              <option value="panel">Each view</option>
            </select>
          </label>
        }
      />

      {datasetsQ.isLoading && <EmptyState title="Loading datasets…" />}
      {datasetsQ.isError && (
        <EmptyState
          error
          icon={<IconAlert />}
          title="Backend unreachable"
          hint="Start the API server (nebula3d-web or uvicorn on port 8000) and reload."
        />
      )}
      {dataset && stages.length === 0 && (
        <EmptyState
          title="No processed stages for this dataset"
          hint="Run the pipeline first — the Run pipeline tab will produce the cleanup stages shown here."
        />
      )}

      {/* ── What a Pilot check is examining, and its legend (THY-66) ── */}
      {stages.length > 0 && <ExamineBar shown={shown} counts={hlLegend.counts} notes={hlLegend.notes} stages={stages.map((s) => s.name)} />}

      {/* ── Stage views — same cut, one shared scale, one linked view ── */}
      {stages.length > 0 && (
        <Workspace
          state={layout}
          dispatch={dispatchLayout}
          views={stages.map((s, i) => {
            const r = sliceResults[i];
            const own = perPanel ? panelAuto[i] : i === markIdx ? markAuto : null;
            const lo = own ? own.lo : lv.levels.lo;
            const hi = own ? own.hi : lv.levels.hi;
            return {
              id: s.name,
              glow: litStage(lit, s.name),
              outline: outlined[s.name],
              legend: draws[s.name] && <ViewLegend shown={shown} stage={s.name} counts={draws[s.name]!.counts} notes={draws[s.name]!.notes} />,
              title: STAGE_LABELS[s.name] ?? s.name,
              badge: i + 1,
              badgeClass: i === stages.length - 1 ? "view-badge--out" : "",
              caption: own
                ? `${fmtLevel(own.lo)} – ${fmtLevel(own.hi)}`
                : i === refIdx
                  ? <span className="view-caption--ref" title="This stage sets the shared colour scale">ref</span>
                  : null,
              onResetView: () => setView(plane, null),
              children: r?.isError ? (
                <div className="panel-err">{(r.error as Error)?.message}</div>
              ) : r?.data ? (
                <ViewFrame
                  viewport={viewport}
                  onViewport={(v) => setView(plane, v)}
                  fit={fit}
                  bounds={bounds}
                  limit={limit}
                  axes={{ sx: geom.sx, sy: geom.sy, xLabel: xAxis, yLabel: yAxis, unit: "r.l.u.", fovUnit: "Å⁻¹" }}
                  cursor={cursor}
                  onCursor={setCursor}
                >
                  <SliceCanvas
                    slice={r.data}
                    lut={lut}
                    vmin={lo}
                    vmax={hi}
                    log={false}
                    scale={scale}
                    soft={own ? own.soft : lv.soft}
                    viewport={viewport}
                    reciprocalAxes
                    latX={latX}
                    latY={latY}
                    latCut={latCut}
                  />
                  {gridlines && <HklGrid viewport={viewport} geom={geom} lut={lut} />}
                  {highlightsOn && draws[s.name] && (
                    <HighlightLayer
                      draw={draws[s.name]!}
                      tones={hlTones}
                      codes={hlCodes}
                      off={hlOff}
                      viewport={viewport}
                      sx={geom.sx}
                      sy={geom.sy}
                      angle={geom.angle}
                      extent={r.data.header}
                      primary={shown?.set.views[s.name] === "primary"}
                    />
                  )}
                  {marked.length > 0 && (
                    <RegionMarks items={marksOn(s.name)} geom={geom} viewport={viewport} lut={lut} extent={r.data.header} />
                  )}
                  {r.isFetching && <span className="spin vf-spin" />}
                </ViewFrame>
              ) : (
                <div className="skeleton" style={{ width: "100%", height: "100%" }} />
              ),
            };
          })}
        />
      )}

      {stages.length > 0 && (
        <div className="ws-readout">
          {cursor ? (
            <>
              <b>
                {xAxis} {(cursor[0] / geom.sx).toFixed(3)} · {yAxis} {(cursor[1] / geom.sy).toFixed(3)}
              </b>
              {stages.map((s, i) => {
                const v = valueAt(sliceResults[i]?.data, cursor);
                return (
                  <span key={s.name}>
                    <i>{STAGE_LABELS[s.name] ?? s.name}</i>{" "}
                    {v === undefined ? "—" : Number.isFinite(v) ? fmtLevel(v) : "hole"}
                  </span>
                );
              })}
            </>
          ) : (
            <span className="muted">{readVerb(touch)} a slice to read the same ({xAxis}, {yAxis}) in every stage.</span>
          )}
        </div>
      )}

      {/* The phase the ring removal's match names for the extra powder rings: one line, the evidence behind ?. */}
      {phaseText && (
        <p className="qr-phase-line">
          <span className="qr-phase-key">Extra powder rings</span>
          {phaseText.line}
          <HelpTip className="helptip--phases">
            {phaseText.detail.map((d) => (
              <span key={d.label} className="qr-phase-row">
                <b>{d.label}</b> {d.text}
              </span>
            ))}
          </HelpTip>
        </p>
      )}

      {meta && (
        <MetaStrip
          items={[
            { key: "Source", value: dataset?.raw_name },
            { key: "Plane", value: plane },
            {
              key: "Colour scale",
              value: perPanel ? "per view (Auto)" : `${fmtLevel(lv.levels.lo)} … ${fmtLevel(lv.levels.hi)} · ${scale}`,
            },
            {
              key: "Lattice",
              value: latticeMissing(meta.lattice) ? NO_CELL_LATTICE : `a=${meta.lattice.a?.toFixed(2)}  b=${meta.lattice.b?.toFixed(2)}  c=${meta.lattice.c?.toFixed(2)} Å`,
            },
            { key: "Grid", value: meta.shape.join(" × ") },
          ]}
        />
      )}
    </div>
  );
}
