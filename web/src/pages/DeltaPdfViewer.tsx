// Single-temperature 3D-ΔPDF orthoslice viewer — replaces
// examples/explore_delta_pdf_ortho.py.  Three linked orthogonal real-space cuts
// in a workspace (grid · focus · single), each with its own cut slider, one
// shared ± colour scale, a unit-cell gridline toggle and an optional overlay of
// a crystal structure's pair vectors.  Hovering a view reads the ΔPDF (and the
// pair vectors) under the pointer.

import { useCallback, useEffect, useMemo, useState } from "react";

import { useDatasets, useDpdfMeta, useDpdfSlice } from "../api/hooks";
import type { Slice } from "../api/types";
import { COLORMAPS, DIVERGING_NAMES, DIVERGING_NAME } from "../colormaps/luts";
import { fmtLevel } from "../components/colorScale";
import { CorrelationPanel } from "../components/CorrelationPanel";
import { DPDF_AUTO_PERCENTILE, withoutOrigin } from "../components/dpdfLevels";
import { axisCaption, axisName, axisUnit, openingView, pageLength, pdfHasNoCell, positionText, type RealAxis, viewFrameAxes, viewKey } from "../components/lengthUnit";
import { NoCellNotice } from "../components/NoCellNotice";
import { latticeLabel } from "../components/oblique";
import { SliceCanvas } from "../components/SliceCanvas";
import { StructureHits, StructureOverlay } from "../components/StructureOverlay";
import { StructureLegend, StructurePanel } from "../components/StructurePanel";
import {
  EmptyState,
  MetaStrip,
  Slider,
  Switch,
  type ValueInputConfig,
} from "../components/ui";
import { RegionMarks, type MarkItem } from "../components/RegionMarks";
import { sectionOf } from "../components/regionMark";
import { UnitCellGrid } from "../components/UnitCellGrid";
import { useLevels } from "../components/useLevels";
import { ViewFrame } from "../components/ViewFrame";
import { clampHalf, displayToSlice, extentBounds, sampleIndex, type Viewport } from "../components/viewport";
import { useWorkspaceLayout } from "../components/useWorkspaceLayout";
import { LayoutControl, Workspace } from "../components/Workspace";
import { UnitCellsSwitch, WorkspaceHeader } from "../components/WorkspaceHeader";
import { useTouchOnly } from "../components/usePlatform";
import { AUTO_TITLES, CORRELATION_TITLE, EDIT_STRUCTURE_TITLE, readVerb, STRUCTURE_TITLE } from "../components/viewerText";
import { useCorrelationStore } from "../state/correlationStore";
import { useDatasetStore, useInitializeDataset } from "../state/datasetStore";
import { useDpdfStore } from "../state/dpdfStore";
import { marksInFileUnits, useMarkStore, visibleMarks } from "../state/markStore";
import { useStructureStore } from "../state/structureStore";
import type { Marker } from "../structure/pairs";
import { markersNear, useOverlaySignal, usePlaneMarkers, useStructureModel } from "../structure/useStructure";
import { useGlow } from "../llm/highlight";
import { HighlightLayer } from "../components/HighlightLayer";
import { ExamineBar, ViewLegend } from "../llm/components/ExamineBar";
import { legend, viewDraw, type ViewDraw } from "../llm/examine/draw";
import { DPDF } from "../llm/examine/overlays";
import { usePageHighlights } from "../llm/examine/store";

function axisValue(
  range: [number, number] | undefined,
  n: number | undefined,
  idx: number,
): number {
  if (!range || !n || n < 2) return 0;
  return range[0] + Math.min(idx, n - 1) * ((range[1] - range[0]) / (n - 1));
}

// Snap a position back to the nearest grid index along an axis.
function commitAngstrom(
  range: [number, number],
  n: number,
  setIdx: (i: number) => void,
): (v: number) => void {
  return (v) => {
    if (n < 2) return;
    const step = (range[1] - range[0]) / (n - 1);
    const i = Math.round((v - range[0]) / step);
    setIdx(Math.max(0, Math.min(n - 1, i)));
  };
}

type Ax = RealAxis;
// Each orthoslice: its plane, in-plane axes (h, v) and the axis it is cut along.
const PLANES: { plane: "xy" | "xz" | "yz"; h: Ax; v: Ax; cut: Ax; badgeClass: string }[] = [
  { plane: "xy", h: "x", v: "y", cut: "z", badgeClass: "qr-rt--qp" },
  { plane: "xz", h: "x", v: "z", cut: "y", badgeClass: "qr-rt--r" },
  { plane: "yz", h: "y", v: "z", cut: "x", badgeClass: "qr-rt--q" },
];
const AX_HUE: Record<Ax, string> = { x: "dpdf-cut--x", y: "dpdf-cut--y", z: "dpdf-cut--z" };
const AX_LAT: Record<Ax, string> = { x: "a", y: "b", z: "c" };
const AX_INDEX: Record<Ax, 0 | 1 | 2> = { x: 0, y: 1, z: 2 };

export function DeltaPdfViewer() {
  const touch = useTouchOnly();
  const pdfLit = useGlow("pdf");
  const datasetsQ = useDatasets();
  const datasets = useMemo(() => datasetsQ.data ?? [], [datasetsQ.data]);
  useInitializeDataset(datasets);

  const datasetId = useDatasetStore((s) => s.datasetId);
  const cutX = useDpdfStore((s) => s.cutX);
  const cutY = useDpdfStore((s) => s.cutY);
  const cutZ = useDpdfStore((s) => s.cutZ);
  const manual = useDpdfStore((s) => s.limit);
  const gridlines = useDpdfStore((s) => s.gridlines);
  const colormap = useDpdfStore((s) => s.colormap);
  const views = useDpdfStore((s) => s.views);
  const setColormap = useDpdfStore((s) => s.setColormap);
  const centered = useDpdfStore((s) => s.centered);
  const setCutX = useDpdfStore((s) => s.setCutX);
  const setCutY = useDpdfStore((s) => s.setCutY);
  const setCutZ = useDpdfStore((s) => s.setCutZ);
  const setManual = useDpdfStore((s) => s.setLimit);
  const setView = useDpdfStore((s) => s.setView);
  const center = useDpdfStore((s) => s.center);
  const [cursor, setCursor] = useState<{ plane: string; p: [number, number] } | null>(null);

  const [layout, dispatchLayout] = useWorkspaceLayout("dpdf", ["xy", "xz", "yz"], {
    mode: "grid",
    primary: "xy",
    lastMulti: "grid",
  });

  const dataset = datasets.find((d) => d.id === datasetId);
  const pdfStage = dataset?.stages.find((s) => s.name === "delta_pdf");
  const volumeId = pdfStage?.volume_id;
  const meta = useDpdfMeta(volumeId).data;
  const noCell = pdfHasNoCell(meta);

  const recenter = useCallback(() => {
    if (!meta) return;
    center(
      Math.floor(meta.shape[0] / 2),
      Math.floor(meta.shape[1] / 2),
      Math.floor(meta.shape[2] / 2),
    );
  }, [meta, center]);

  useEffect(() => {
    if (meta && !centered) recenter();
  }, [meta, centered, recenter]);

  const lut = COLORMAPS[colormap] ?? COLORMAPS[DIVERGING_NAME];
  const lat: Record<Ax, number | null> = {
    x: meta?.lattice.a ?? null,
    y: meta?.lattice.b ?? null,
    z: meta?.lattice.c ?? null,
  };
  const range: Record<Ax, [number, number] | undefined> = { x: meta?.x_range, y: meta?.y_range, z: meta?.z_range };
  const shape: Record<Ax, number | undefined> = { x: meta?.shape[0], y: meta?.shape[1], z: meta?.shape[2] };
  const idx: Record<Ax, number> = { x: cutX, y: cutY, z: cutZ };
  const setIdx: Record<Ax, (i: number) => void> = { x: setCutX, y: setCutY, z: setCutZ };
  const val = (a: Ax) => axisValue(range[a], shape[a], idx[a]);
  const centreVal = (a: Ax) => axisValue(range[a], shape[a], shape[a] ? Math.floor(shape[a]! / 2) : 0);

  // Current slices, and the centre-cut slices that set Auto (so the scale holds
  // still while the cuts move).  Fixed hook count: one per plane.
  const sXY = useDpdfSlice(volumeId, "xy", val("z"));
  const sXZ = useDpdfSlice(volumeId, "xz", val("y"));
  const sYZ = useDpdfSlice(volumeId, "yz", val("x"));
  const cXY = useDpdfSlice(volumeId, "xy", centreVal("z")).data;
  const cXZ = useDpdfSlice(volumeId, "xz", centreVal("y")).data;
  const cYZ = useDpdfSlice(volumeId, "yz", centreVal("x")).data;
  const results = { xy: sXY, xz: sXZ, yz: sYZ };
  // Auto reads the features, not the FFT ripple around them (dpdfLevels.ts).
  const samples = useMemo(
    () => (cXY && cXZ && cYZ ? [cXY, cXZ, cYZ].map(withoutOrigin) : null),
    [cXY, cXZ, cYZ],
  );
  const lv = useLevels({
    samples,
    histData: sXY.data?.data,
    signed: true,
    percentile: DPDF_AUTO_PERCENTILE,
    manual: manual && manual.dataset === datasetId ? { lo: -manual.value, hi: manual.value } : null,
  });
  const setLimit = (hi: number) => datasetId && setManual({ value: Math.abs(hi), dataset: datasetId });

  // Two editable boxes per axis: the cut in Å (a, b or c without a cell: one box), and the cut divided by the lattice
  // parameter along that direction (a/b/c).  Editing either snaps the cut.
  const axisInputs = (a: Ax): ValueInputConfig[] | undefined => {
    const r = range[a], n = shape[a];
    if (!r || !n) return undefined;
    const commit = commitAngstrom(r, n, setIdx[a]);
    const inputs: ValueInputConfig[] = [{ value: val(a), suffix: axisUnit(a, noCell), onCommit: commit }];
    const l = lat[a];
    if (l != null && l !== 0) {
      inputs.push({ value: val(a) / l, prefix: `/${AX_LAT[a]}`, onCommit: (u) => commit(u * l) });
    }
    return inputs;
  };

  const fullHalf = meta
    ? Math.max(...[meta.x_range, meta.y_range, meta.z_range].map((r) => Math.max(Math.abs(r[0]), Math.abs(r[1]))))
    : 100;
  const voxel = meta && meta.shape[0] > 1 ? (meta.x_range[1] - meta.x_range[0]) / (meta.shape[0] - 1) : 0.5;
  const fit = openingView(noCell);
  // Zooming out reaches the opening view however small the data: the first
  // zoom step from it never jumps (as on the Q–R page).
  const limit = (h: number) => clampHalf(h, Math.max(fullHalf, fit.half), voxel);

  // Structure overlay: pair vectors within ± depth of each cut (default half a
  // voxel along the cut axis, i.e. the vectors this slice holds).
  const structure = useStructureModel(meta?.lattice, noCell);
  const showStructure = useStructureStore((s) => s.show) && structure !== null;
  const setShowStructure = useStructureStore((s) => s.setShow);
  const storedDepth = useStructureStore((s) => s.depth);
  const [structurePanel, setStructurePanel] = useState(false);
  const correlationPanel = useCorrelationStore((s) => s.open);
  const setCorrelationPanel = useCorrelationStore((s) => s.setOpen);
  // What the ΔPDF holds at each pair vector: read once per structure, not per cut.
  const signal = useOverlaySignal(volumeId, structure, lut, showStructure);
  const depthFor = (a: Ax) => {
    const r = range[a], n = shape[a];
    if (storedDepth !== null) return pageLength(storedDepth, noCell);
    return r && n && n > 1 ? (r[1] - r[0]) / (n - 1) / 2 : 0;
  };
  const planeMarkers = (p: (typeof PLANES)[number]) => ({
    h: p.h, v: p.v, cut: p.cut, value: val(p.cut), hRange: range[p.h] ?? null, vRange: range[p.v] ?? null,
  });
  const markers: Record<string, Marker[]> = {
    xy: usePlaneMarkers(structure, meta?.lattice, planeMarkers(PLANES[0]), depthFor("z")),
    xz: usePlaneMarkers(structure, meta?.lattice, planeMarkers(PLANES[1]), depthFor("y")),
    yz: usePlaneMarkers(structure, meta?.lattice, planeMarkers(PLANES[2]), depthFor("x")),
  };
  const cellAngles: [number, number, number] = [
    meta?.lattice.alpha ?? 90,
    meta?.lattice.beta ?? 90,
    meta?.lattice.gamma ?? 90,
  ];

  // The Pilot's ΔPDF marks (state/markStore.ts): each one's section by each
  // view's cut, a one-voxel slab along its cut axis.
  const allMarks = useMarkStore((s) => s.marks);
  const showMarks = useMarkStore((s) => s.showAll);
  const dpdfMarks = useMemo(
    () => marksInFileUnits(visibleMarks({ marks: allMarks, showAll: showMarks }, datasetId).filter((m) => m.where === "pdf"), noCell),
    [allMarks, showMarks, datasetId, noCell],
  );
  const marksOn = (p: (typeof PLANES)[number]): MarkItem[] => {
    const r = range[p.cut], n = shape[p.cut];
    const slab = r && n && n > 1 ? (r[1] - r[0]) / (n - 1) / 2 : 0;
    const axes = { u: AX_INDEX[p.h], v: AX_INDEX[p.v], cut: AX_INDEX[p.cut] };
    return dpdfMarks.flatMap((mark) => {
      const section = sectionOf(mark.region, axes, val(p.cut), slab);
      return section ? [{ id: mark.id, label: mark.label, section, primary: true }] : [];
    });
  };

  // The Highlights (llm/examine/): a Pilot check's overlays on each section,
  // drawn within half a voxel of it; the sections are outlined while it reads them.
  const hl = usePageHighlights(dataset);
  const step = (a: Ax) => {
    const r = range[a], n = shape[a];
    return r && n && n > 1 ? Math.abs(r[1] - r[0]) / (n - 1) : 0;
  };
  const hlDraws: Record<string, ViewDraw | undefined> = {};
  if (hl.shown) {
    for (const p of PLANES) {
      const sl = results[p.plane].data;
      if (!sl) continue;
      hlDraws[p.plane] = viewDraw(hl.shown.set, { stage: DPDF, plane: p.plane, cut: val(p.cut), cutStep: step(p.cut), sx: 1, sy: 1, angle: sl.header.axes_angle ?? 90, slice: sl, noCell });
    }
  }
  const hlLegend = hl.shown ? legend(hl.shown.set, PLANES.map((p) => ({ stage: DPDF, draw: hlDraws[p.plane] }))) : { counts: {}, notes: {} };

  const valueAt = (s: Slice | undefined, pt: [number, number]) => {
    if (!s) return undefined;
    const ij = sampleIndex(s.header, pt[0], pt[1], { sx: 1, sy: 1, angle: s.header.axes_angle ?? 90 });
    return ij ? s.data[ij[1] * s.header.nx + ij[0]] : undefined;
  };

  return (
    <div className="page-body qr-page">
      {/* ── Header: x·y·z orthoslice identity · recenter ───────── */}
      <div className="qr-header">
        <div className="qr-roundtrip">
          <span className="qr-rt qr-rt--q">x</span>
          <span className="qr-rt-arrow">·</span>
          <span className="qr-rt qr-rt--r">y</span>
          <span className="qr-rt-arrow">·</span>
          <span className="qr-rt qr-rt--qp">z</span>
        </div>
        <span className="qr-eyebrow">Orthoslices</span>
        <span className="qr-desc">Three linked real-space cuts about the origin</span>
        <div className="qr-header-actions">
          <button type="button" className="btn btn-ghost" disabled={!meta} onClick={recenter}>
            Recenter cuts
          </button>
        </div>
      </div>

      {/* ── Workspace header (shared order): Box zoom (?) · unit cells · structure ··· layout, then the display bar ── */}
      <WorkspaceHeader
        notes={noCell && <NoCellNotice />}
        overlays={
          <>
            <UnitCellsSwitch kind="cell" />
            <Switch label="Structure" title={STRUCTURE_TITLE} checked={showStructure} disabled={!structure} onChange={setShowStructure} />
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              title={EDIT_STRUCTURE_TITLE}
              aria-expanded={structurePanel}
              onClick={() => setStructurePanel((o) => !o)}
            >
              {structure ? "Edit structure…" : "Add structure…"}
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              title={CORRELATION_TITLE}
              aria-expanded={correlationPanel}
              disabled={!volumeId}
              onClick={() => setCorrelationPanel(!correlationPanel)}
            >
              Correlation lengths…
            </button>
          </>
        }
        end={<LayoutControl state={layout} dispatch={dispatchLayout} />}
        rows={
          showStructure &&
          structure && (
            <div className="ws-row">
              <StructureLegend model={structure} signal={signal} />
            </div>
          )
        }
        displays={[
          {
            colormap,
            colormaps: DIVERGING_NAMES,
            onColormap: setColormap,
            lut,
            lv,
            onLevels: (l) => setLimit(l.hi),
            onAuto: () => setManual(null),
            symmetric: true,
            autoTitle: AUTO_TITLES.dpdf,
          },
        ]}
      />

      {/* ── What a Pilot check is examining, and its legend (THY-66) ── */}
      {volumeId && <ExamineBar shown={hl.shown} counts={hlLegend.counts} notes={hlLegend.notes} stages={[DPDF]} />}

      {structurePanel && (
        <StructurePanel
          model={structure}
          lattice={meta?.lattice}
          noCell={noCell}
          halfVoxel={voxel / 2}
          onClose={() => setStructurePanel(false)}
        />
      )}

      {correlationPanel && volumeId && (
        <CorrelationPanel
          volumeId={volumeId}
          written={pdfStage?.mtime ?? null}
          datasetId={datasetId ?? undefined}
          lattice={meta?.lattice}
          noCell={noCell}
          structureCentering={structure?.def.centering ?? null}
          onClose={() => setCorrelationPanel(false)}
        />
      )}

      {datasetsQ.isSuccess && !volumeId && (
        <EmptyState
          title="No ΔPDF volume available for this dataset"
          hint="Run this dataset through the ΔPDF stage — the Run pipeline tab produces the real-space volume shown here."
        />
      )}

      {volumeId && (
        <Workspace
          state={layout}
          dispatch={dispatchLayout}
          views={PLANES.map((p) => {
            const r = results[p.plane];
            const viewport: Viewport = views[viewKey(p.plane, noCell)] ?? fit;
            return {
              id: p.plane,
              glow: pdfLit,
              outline: hl.outlined[DPDF],
              legend: hlDraws[p.plane] && <ViewLegend shown={hl.shown} stage={DPDF} counts={hlDraws[p.plane]!.counts} notes={hlDraws[p.plane]!.notes} />,
              title: `${axisName(p.h, noCell)} – ${axisName(p.v, noCell)}`,
              badge: axisName(p.cut, noCell),
              badgeClass: `qr-rt-badge ${p.badgeClass}`,
              caption: axisCaption(p.cut, val(p.cut), noCell),
              onResetView: () => setView(viewKey(p.plane, noCell), null),
              footer: (
                <div className={`qr-foot-cut dpdf-cut ${AX_HUE[p.cut]}`}>
                  <Slider
                    label={`Cut ${axisName(p.cut, noCell)}`}
                    readout={meta ? undefined : "—"}
                    valueInputs={axisInputs(p.cut)}
                    min={0}
                    max={shape[p.cut] ? shape[p.cut]! - 1 : 0}
                    value={idx[p.cut]}
                    disabled={!meta}
                    onChange={setIdx[p.cut]}
                  />
                </div>
              ),
              children: r.isError ? (
                <div className="panel-err">{(r.error as Error).message}</div>
              ) : r.data ? (
                <ViewFrame
                  viewport={viewport}
                  onViewport={(v) => setView(viewKey(p.plane, noCell), v)}
                  fit={fit}
                  bounds={extentBounds(r.data.header, { sx: 1, sy: 1, angle: r.data.header.axes_angle ?? 90 })}
                  limit={limit}
                  axes={{ sx: 1, sy: 1, angle: r.data.header.axes_angle ?? 90, ...viewFrameAxes(p.h, p.v, noCell) }}
                  cursor={cursor?.plane === p.plane ? cursor.p : null}
                  onCursor={(pt) => setCursor(pt ? { plane: p.plane, p: pt } : null)}
                >
                  <SliceCanvas
                    slice={r.data}
                    lut={lut}
                    vmax={lv.levels.hi}
                    log={false}
                    diverging
                    viewport={viewport}
                  />
                  {gridlines && (
                    <UnitCellGrid
                      half={viewport.half}
                      viewport={viewport}
                      latX={lat[p.h]}
                      latY={lat[p.v]}
                      angle={r.data.header.axes_angle}
                      lut={lut}
                    />
                  )}
                  {hl.enabled && hlDraws[p.plane] && (
                    <HighlightLayer
                      draw={hlDraws[p.plane]!}
                      tones={hl.tones}
                      codes={hl.codes}
                      off={hl.off}
                      viewport={viewport}
                      sx={1}
                      sy={1}
                      angle={r.data.header.axes_angle ?? 90}
                      extent={r.data.header}
                      primary={hl.shown?.set.views[DPDF] === "primary"}
                    />
                  )}
                  {dpdfMarks.length > 0 && (
                    <RegionMarks
                      items={marksOn(p)}
                      geom={{ sx: 1, sy: 1, angle: r.data.header.axes_angle ?? 90 }}
                      viewport={viewport}
                      lut={lut}
                      extent={r.data.header}
                    />
                  )}
                  {showStructure && structure && (
                    <StructureOverlay
                      markers={markers[p.plane]}
                      elements={structure.elements}
                      order={structure.keys}
                      angle={r.data.header.axes_angle ?? 90}
                      viewport={viewport}
                      depth={depthFor(p.cut)}
                      signal={signal}
                    />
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

      {volumeId && (
        <div className="ws-readout">
          {cursor ? (
            (() => {
              const p = PLANES.find((q) => q.plane === cursor.plane)!;
              const s = results[p.plane].data;
              const [h, v] = displayToSlice(cursor.p[0], cursor.p[1], { sx: 1, sy: 1, angle: s?.header.axes_angle ?? 90 });
              const value = valueAt(s, cursor.p);
              const vp = views[viewKey(p.plane, noCell)] ?? fit;
              const hits = showStructure && structure
                ? markersNear(markers[p.plane], cursor.p[0], cursor.p[1], s?.header.axes_angle ?? 90, vp.half * 0.035)
                : [];
              return (
                <>
                  <b>
                    {positionText([[p.h, h], [p.v, v], [p.cut, val(p.cut)]], noCell)}
                  </b>
                  <span>
                    <i>ΔPDF</i> {value === undefined ? "—" : fmtLevel(value)}
                  </span>
                  {structure && (
                    <StructureHits
                      hits={hits}
                      elements={structure.elements}
                      order={structure.keys}
                      lat={[lat.x ?? 1, lat.y ?? 1, lat.z ?? 1]}
                      angles={cellAngles}
                      signal={signal}
                      noCell={noCell ? p.cut : null}
                    />
                  )}
                </>
              );
            })()
          ) : (
            <span className="muted">{readVerb(touch)} a slice to read the ΔPDF{showStructure ? " and the pair vectors under the pointer" : ""}.</span>
          )}
        </div>
      )}

      {meta && (
        <MetaStrip
          items={[
            { key: "Source", value: dataset?.raw_name },
            { key: "Colour scale", value: `±${fmtLevel(lv.levels.hi)}${lv.isAuto ? " (Auto)" : ""}` },
            { key: "Lattice", value: latticeLabel(meta.lattice) },
            { key: "|Q| max", value: `${meta.q_max?.toFixed(1)} Å⁻¹` },
            ...(structure
              ? [{ key: "Structure", value: `${structure.def.name} · ${structure.atoms.length} atoms per cell` }]
              : []),
          ]}
        />
      )}
    </div>
  );
}
