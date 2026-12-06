// Bragg profile · width diagnostics — a single-screen QC dashboard for the punch
// peak widths of one dataset (see design_handoff_bragg_profile_Bragg/).  Reads the
// BraggProfile and presents a stat strip, a width-vs-|Q| scatter, per-axis width
// histograms, a sortable peak table, and a selected-peak detail with the real
// intensity around the peak in three orthogonal slices + fit ellipses, zoomed
// and panned together as one linked view about the peak (components/braggView.ts).

import { useEffect, useMemo, useState, type ReactNode } from "react";

import { useQueries } from "@tanstack/react-query";

import { fetchSlice } from "../api/client";
import { useBraggProfile, useDatasets, useMeta } from "../api/hooks";
import type { BraggPeakWidth, Slice, TailSweepRecord, VolumeMeta } from "../api/types";
import { BraggPeakSlice } from "../components/BraggPeakSlice";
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

// Axis colour-coding shared across the whole page (matches Configure / Reciprocal).
// Labels are profile-driven: the spherical punch reports widths along (ρ, θ, φ),
// the legacy frames along the reciprocal axes (a*, b*, c*).
type Axis = { i: 0 | 1 | 2; label: string; color: string };
const AXIS_COLORS = ["#f1a73a", "#74a8ff", "#34c98e"] as const;
const DEFAULT_AXIS_LABELS = ["a*", "b*", "c*"] as const;
function buildAxes(labels?: string[]): Axis[] {
  return [0, 1, 2].map((i) => ({
    i: i as 0 | 1 | 2,
    label: labels?.[i] ?? DEFAULT_AXIS_LABELS[i],
    color: AXIS_COLORS[i],
  }));
}

type SortKey = "q" | "width" | "intensity";
const MAX_ROWS = 400; // cap rendered table rows; scatter + stats cover the full set

// ---- width accessors (measured = pad-free; fall back to fitted for legacy) ----
const fittedQ = (p: BraggPeakWidth, a: number) => p.width_q[a];
const measuredQ = (p: BraggPeakWidth, a: number): number | null => {
  const m = p.measured_width_q;
  if (m === undefined) return p.width_q[a];
  return m === null ? null : m[a];
};
// For display (scatter / table / medians) prefer the pad-free measured width, but
// fall back to the fitted width when measured is absent (older profiles store only
// the fitted widths) so the dataset still plots.
const displayQ = (p: BraggPeakWidth, a: number): number | null => {
  const m = measuredQ(p, a);
  if (m != null && Number.isFinite(m)) return m;
  return Number.isFinite(p.width_q[a]) ? p.width_q[a] : null;
};
const measuredHkl = (p: BraggPeakWidth, a: number): number | null => {
  const m = p.measured_width_hkl;
  if (m === undefined || m === null) return null;
  return m[a];
};
const resLimited = (p: BraggPeakWidth, a: number) =>
  Boolean(p.resolution_limited?.[a]);
const measurable = (p: BraggPeakWidth) => p.measured_width_q !== null;

function median(xs: (number | null | undefined)[]): number | null {
  const v = xs.filter((x): x is number => x != null && Number.isFinite(x)).sort((a, b) => a - b);
  if (!v.length) return null;
  const m = Math.floor(v.length / 2);
  return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2;
}

// Approximate the half-voxel pad floor (not in the payload) from the boundary
// between resolution-limited and clean measured widths.  `null` when underivable.
function deriveFloor(peaks: BraggPeakWidth[], axis: number, hkl: boolean): number | null {
  let flaggedMax = -Infinity;
  let cleanMin = Infinity;
  for (const p of peaks) {
    const w = hkl ? measuredHkl(p, axis) : measuredQ(p, axis);
    if (w == null || !Number.isFinite(w)) continue;
    if (resLimited(p, axis)) flaggedMax = Math.max(flaggedMax, w);
    else cleanMin = Math.min(cleanMin, w);
  }
  if (flaggedMax > -Infinity && cleanMin < Infinity) return (flaggedMax + cleanMin) / 2;
  if (flaggedMax > -Infinity) return flaggedMax;
  return null;
}

function fmt(v: number | null, d = 3): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return v.toFixed(d);
}
function hklStr(c: [number, number, number]): string {
  const r = (x: number) => (Math.abs(x - Math.round(x)) < 0.05 ? String(Math.round(x)) : x.toFixed(2));
  return `${r(c[0])} ${r(c[1])} ${r(c[2])}`;
}

function ticks(min: number, max: number, n = 5): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) return [min, max];
  return Array.from({ length: n }, (_, i) => min + (i * (max - min)) / (n - 1));
}

// ---------------------------------------------------------------------------
// Per-axis Gaussian fit of the width histogram (coarse grid → local refine).
// ---------------------------------------------------------------------------
type FitStats = { mean: number; sigma: number; fwhm: number; amplitude: number; error: number };

function histCounts(values: number[], domain: [number, number], bins: number) {
  const xs = values.filter(Number.isFinite);
  const bw = (domain[1] - domain[0]) / bins;
  const counts = Array.from({ length: bins }, () => 0);
  for (const v of xs) {
    if (v < domain[0] || v > domain[1]) continue;
    const raw = Math.floor(((v - domain[0]) / (domain[1] - domain[0])) * bins);
    counts[Math.max(0, Math.min(bins - 1, raw))] += 1;
  }
  const centers = counts.map((_c, i) => domain[0] + (i + 0.5) * bw);
  return { counts, centers, bw };
}

function fitGaussian(values: number[], domain: [number, number], bins: number): FitStats | null {
  const xs = values.filter(Number.isFinite);
  if (xs.length < 3) return null;
  const { counts, centers, bw } = histCounts(xs, domain, bins);
  const maxCount = Math.max(...counts);
  const total = counts.reduce((a, c) => a + c, 0);
  if (maxCount <= 0 || total <= 0) return null;
  // count-weighted moments of the histogram (bin centres xᵢ, counts cᵢ):
  // μ_w = Σ cᵢ·xᵢ / Σ cᵢ,  σ_w = √(Σ cᵢ·(xᵢ − μ_w)² / Σ cᵢ)
  const wMean = centers.reduce((a, c, i) => a + c * counts[i], 0) / total;
  const wSigma = Math.sqrt(Math.max(centers.reduce((a, c, i) => a + counts[i] * (c - wMean) ** 2, 0) / total, 0));
  const peakMean = centers[counts.indexOf(maxCount)];
  const span = domain[1] - domain[0];
  const minSigma = Math.max(bw * 0.35, span * 0.002);
  const maxSigma = Math.max(minSigma * 1.1, span * 0.5);
  const score = (mean: number, sigma: number): FitStats | null => {
    if (!Number.isFinite(mean) || !Number.isFinite(sigma) || sigma <= 0) return null;
    if (mean < domain[0] || mean > domain[1]) return null;
    // Model A·gᵢ, gᵢ = exp(−½·((xᵢ − μ)/σ)²).  For a trial (μ, σ) the least-squares amplitude is
    // A = Σ cᵢ·gᵢ / Σ gᵢ² (not below 0) and the error is Σ (cᵢ − A·gᵢ)².
    // FWHM = 2·√(2·ln 2)·σ ≈ 2.3548·σ.
    const g = centers.map((c) => Math.exp(-0.5 * ((c - mean) / sigma) ** 2));
    const gg = g.reduce((a, v) => a + v * v, 0);
    if (gg <= 0) return null;
    const amp = Math.max(0, g.reduce((a, v, i) => a + counts[i] * v, 0) / gg);
    const err = g.reduce((a, v, i) => a + (counts[i] - amp * v) ** 2, 0);
    return { mean, sigma, fwhm: 2.354820045 * sigma, amplitude: amp, error: err };
  };
  const means = [wMean, peakMean, peakMean - bw, peakMean + bw, peakMean - 2 * bw, peakMean + 2 * bw];
  const sigmas = [minSigma, bw * 0.5, bw, bw * 1.5, bw * 2.5, Math.max(minSigma, wSigma * 0.5), Math.max(minSigma, wSigma)]
    .map((s) => Math.min(Math.max(s, minSigma), maxSigma));
  let best: FitStats | null = null;
  for (const m of means) for (const s of sigmas) {
    const cand = score(m, s);
    if (cand && (!best || cand.error < best.error)) best = cand;
  }
  if (!best) return null;
  let stepM = Math.max(bw, best.sigma), stepS = Math.max(bw * 0.5, best.sigma * 0.5);
  for (let it = 0; it < 24; it++) {
    let improved = false;
    const cands: [number, number][] = [
      [best.mean - stepM, best.sigma], [best.mean + stepM, best.sigma],
      [best.mean, best.sigma - stepS], [best.mean, best.sigma + stepS],
      [best.mean - stepM, best.sigma - stepS], [best.mean - stepM, best.sigma + stepS],
      [best.mean + stepM, best.sigma - stepS], [best.mean + stepM, best.sigma + stepS],
    ];
    for (const [m, sr] of cands) {
      const cand = score(m, Math.min(Math.max(sr, minSigma), maxSigma));
      if (cand && cand.error < best.error) { best = cand; improved = true; }
    }
    if (!improved) { stepM *= 0.55; stepS *= 0.55; }
  }
  return best;
}

// ---------------------------------------------------------------------------
// Scatter — width vs |Q|, three axis series
// ---------------------------------------------------------------------------
/** A peak a Pilot check listed, ringed on the scatter (the Highlights). */
interface ScatterMark {
  hkl: number[];
  cls: ClassId;
  color: string;
  dash: "solid" | "dashed" | "dotted";
  label?: string;
}
// The Bragg peaks' classes (examine/overlays.ts): counted on the scatter.
const FOOTPRINTS: ClassId[] = ["fpRes", "fpBroad", "fpNone"];

// The page's peak for a listed hkl (bragg_peaks gives it to 4 significant figures).
const sameHkl = (a: readonly number[], b: readonly number[]) => a.every((x, i) => Math.abs(x - b[i]) <= 1e-3 * Math.max(1, Math.abs(x)));

function Scatter({
  peaks,
  axes,
  selected,
  onSelect,
  padFloorQ,
  marks = [],
}: {
  peaks: BraggPeakWidth[];
  axes: Axis[];
  selected: number;
  onSelect: (i: number) => void;
  padFloorQ: number | null;
  marks?: ScatterMark[];
}) {
  const qs = peaks.map((p) => p.q_abs).filter(Number.isFinite);
  const ws: number[] = [];
  peaks.forEach((p) => axes.forEach((a) => { const w = displayQ(p, a.i); if (w != null) ws.push(w); }));
  const qMin = Math.min(...qs, 0), qMax = Math.max(...qs, 1);
  const wMin = Math.max(0, Math.min(...ws) * 0.92), wMax = Math.max(...ws) * 1.05 || 1;
  const X = (q: number) => ((q - qMin) / (qMax - qMin || 1)) * 100;
  const Y = (w: number) => (1 - (w - wMin) / (wMax - wMin || 1)) * 100;

  // Large profiles (thousands of peaks) would mint tens of thousands of DOM dots;
  // sample evenly down to a sane count, always keeping the selected peak.
  const MAX_DOTS = 1200;
  const stride = Math.max(1, Math.ceil(peaks.length / MAX_DOTS));
  const sample = peaks.map((_, i) => i).filter((i) => i % stride === 0 || i === selected);

  const glow = useGlow("bragg", "punch");
  return (
    <div className={`bragg-panel bragg-scatter${glow ? " ai-glow" : ""}`}>
      <div className="bragg-panel-head">
        <span className="bragg-eyebrow">Resolution function · width vs |Q|</span>
        <div className="bragg-legend">
          {axes.map((a) => (
            <span key={a.i} className="bragg-leg"><i style={{ background: a.color }} />{a.label}</span>
          ))}
          <span className="bragg-leg"><i className="bragg-leg-ring" />res-limited</span>
        </div>
      </div>
      <div className="bragg-plot">
        <div className="bragg-plot-grid" />
        {ticks(wMin, wMax).map((t, i) => (
          <span key={`y${i}`} className="bragg-ytick" style={{ top: `${Y(t)}%` }}>{t.toFixed(3)}</span>
        ))}
        {ticks(qMin, qMax).map((t, i) => (
          <span key={`x${i}`} className="bragg-xtick" style={{ left: `${X(t)}%` }}>{t.toFixed(1)}</span>
        ))}
        {padFloorQ != null && (
          <div className="bragg-padline" style={{ top: `${Y(padFloorQ)}%` }}>
            <span>half-voxel pad {padFloorQ.toFixed(3)}</span>
          </div>
        )}
        {sample.map((pi) =>
          axes.map((a) => {
            const p = peaks[pi];
            const w = displayQ(p, a.i);
            if (w == null || !Number.isFinite(p.q_abs)) return null;
            const flagged = resLimited(p, a.i);
            return (
              <button
                key={`${pi}-${a.i}`}
                type="button"
                className={`bragg-dot${flagged ? " flagged" : ""}${pi === selected ? " sel" : ""}`}
                style={{
                  left: `${X(p.q_abs)}%`,
                  top: `${Y(w)}%`,
                  // Semi-transparent fill so dense, overlapping points read as
                  // density (and the grid shows through) instead of a solid blob.
                  background: `${a.color}80`,
                  boxShadow: flagged ? `0 0 0 2px #0d1014, 0 0 0 4px ${a.color}` : undefined,
                }}
                title={`${hklStr(p.center_hkl)} · ${a.label} ${w.toFixed(3)} Å⁻¹`}
                onClick={() => onSelect(pi)}
              />
            );
          }),
        )}
        {marks.map((m, mi) => {
          // The listed peak's dots, one per axis, ringed; its name over the highest.
          const p = peaks.find((x) => sameHkl(m.hkl, x.center_hkl));
          if (!p || !Number.isFinite(p.q_abs)) return null;
          const ws = axes.map((a) => displayQ(p, a.i)).filter((w): w is number => w != null);
          return (
            <span key={`m${mi}`} data-hl={m.cls}>
              {ws.map((w, k) => (
                <span key={k} className="bragg-hl-ring" style={{ left: `${X(p.q_abs)}%`, top: `${Y(w)}%`, borderColor: m.color, borderStyle: m.dash }} />
              ))}
              {m.label && ws.length > 0 && (
                <span className="bragg-hl-label" style={{ left: `${X(p.q_abs)}%`, top: `${Y(Math.max(...ws))}%`, color: m.color }}>
                  {m.label}
                </span>
              )}
            </span>
          );
        })}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Histograms — per-axis width distribution
// ---------------------------------------------------------------------------
function Histograms({ peaks, axes, showMeasured }: { peaks: BraggPeakWidth[]; axes: Axis[]; showMeasured: boolean }) {
  const all: number[] = [];
  peaks.forEach((p) => axes.forEach((a) => { const w = displayQ(p, a.i); if (w != null) all.push(w); }));
  all.sort((x, y) => x - y);
  const q = (f: number) =>
    all.length ? all[Math.max(0, Math.min(all.length - 1, Math.round(f * (all.length - 1))))] : 0;

  // Per-axis values + a first Gaussian fit over a robust data range, used only to
  // locate where each bell sits so we can widen the displayed range to show the
  // *full* curve (both wings) — not just the right half where data happens to be.
  const perAxisVals = axes.map((a) =>
    peaks.map((p) => displayQ(p, a.i)).filter((v): v is number => v != null),
  );
  const fitDomain: [number, number] = [Math.max(0, q(0.005)), Math.max(q(0.98), q(0.005) + 1e-6)];
  const preFits = perAxisVals.map((v) => fitGaussian(v, fitDomain, 30));
  let lo = q(0.01);
  let hi = q(0.9);
  for (const f of preFits) {
    if (!f) continue;
    lo = Math.min(lo, f.mean - 4 * f.sigma);
    hi = Math.max(hi, f.mean + 4 * f.sigma);
  }
  lo = Math.max(0, lo);
  hi = Math.max(hi, lo + 1e-6);
  const domain: [number, number] = [lo, hi];
  const N = 40;
  const glow = useGlow("bragg", "punch");
  return (
    <div className={`bragg-panel bragg-hist${glow ? " ai-glow" : ""}`}>
      <div className="bragg-panel-head">
        <span className="bragg-eyebrow">Width distribution / axis</span>
        <div className="bragg-legend">
          <span className="bragg-leg"><i className="bragg-leg-curve" />Gaussian fit</span>
          {showMeasured && <span className="bragg-leg"><i className="bragg-tick-dash" />measured</span>}
        </div>
      </div>
      {axes.map((a, ai) => {
        const values = perAxisVals[ai];
        const { counts } = histCounts(values, domain, N);
        const fit = fitGaussian(values, domain, N);
        const measMed = median(peaks.map((p) => measuredQ(p, a.i)));
        const yMax = Math.max(1, ...counts, fit?.amplitude ?? 0) * 1.08;
        const pos = (v: number | null) => (v == null ? null : ((v - lo) / (hi - lo)) * 100);
        const curve = fit
          ? Array.from({ length: 64 }, (_, i) => {
              const x = lo + (i / 63) * (hi - lo);
              // the fitted curve y = A·exp(−½·((x − μ)/σ)²)
              const yv = fit.amplitude * Math.exp(-0.5 * ((x - fit.mean) / fit.sigma) ** 2);
              return `${(i / 63) * 100},${Math.max(0, 100 - (yv / yMax) * 100)}`;
            }).join(" ")
          : "";
        return (
          <div key={a.i} className="bragg-hist-row">
            <div className="bragg-hist-label">
              <span style={{ color: a.color }}>{a.label}</span>
              <span className="bragg-hist-med">
                {fit ? `μ ${fmt(fit.mean)} · σ ${fmt(fit.sigma)} · FWHM ${fmt(fit.fwhm)} Å⁻¹` : "no Gaussian fit"}
              </span>
            </div>
            <div className="bragg-bars">
              {counts.map((c, i) => (
                <span key={i} className="bragg-bar" style={{ height: `${(c / yMax) * 100}%`, background: c ? `${a.color}cc` : `${a.color}22` }} />
              ))}
              {fit && (
                <svg className="bragg-hist-curve" viewBox="0 0 100 100" preserveAspectRatio="none">
                  <polyline points={curve} fill="none" stroke={a.color} strokeWidth={1.4} vectorEffect="non-scaling-stroke" />
                </svg>
              )}
              {pos(fit?.mean ?? null) != null && <i className="bragg-bar-fit" style={{ left: `${pos(fit!.mean)}%` }} />}
              {showMeasured && pos(measMed) != null && <i className="bragg-bar-meas" style={{ left: `${pos(measMed)}%` }} />}
            </div>
          </div>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Peak table
// ---------------------------------------------------------------------------
function PeakTable({
  peaks,
  axes,
  order,
  selected,
  sortKey,
  onSort,
  onSelect,
}: {
  peaks: BraggPeakWidth[];
  axes: Axis[];
  order: number[];
  selected: number;
  sortKey: SortKey;
  onSort: (k: SortKey) => void;
  onSelect: (i: number) => void;
}) {
  const glow = useGlow("bragg", "punch");
  return (
    <div className={`bragg-panel bragg-table${glow ? " ai-glow" : ""}`}>
      <div className="bragg-panel-head">
        <span className="bragg-eyebrow">Peak table · {peaks.length} peaks</span>
        <div className="bragg-sort">
          {(["q", "width", "intensity"] as SortKey[]).map((k) => (
            <button key={k} type="button" className={sortKey === k ? "on" : ""} onClick={() => onSort(k)}>
              {k === "q" ? "|Q|" : k === "width" ? "width" : "I"}
            </button>
          ))}
        </div>
      </div>
      <div className="bragg-thead">
        <span>hkl</span><span>|Q|</span><span>I</span>
        {axes.map((a) => <span key={a.i} style={{ color: a.color }}>w {a.label}</span>)}
        <span>fit</span>
      </div>
      <div className="bragg-tbody">
        {order.slice(0, MAX_ROWS).map((pi) => {
          const p = peaks[pi];
          const anyFlag = axes.some((a) => resLimited(p, a.i));
          return (
            <button
              key={pi}
              type="button"
              className={`bragg-trow${pi === selected ? " sel" : ""}`}
              onClick={() => onSelect(pi)}
            >
              <span className="bragg-hkl">{anyFlag && <i className="bragg-flag-dot" />}{hklStr(p.center_hkl)}</span>
              <span>{p.q_abs.toFixed(2)}</span>
              <span>{p.intensity != null ? Math.round(p.intensity).toLocaleString() : "—"}</span>
              {axes.map((a) => {
                const w = displayQ(p, a.i);
                return (
                  <span key={a.i} style={{ color: resLimited(p, a.i) ? "#e8b454" : "#cdd4df" }}>
                    {fmt(w)}
                  </span>
                );
              })}
              <span className="bragg-fit">{p.fit_kind?.slice(0, 3) || "—"}</span>
            </button>
          );
        })}
        {order.length > MAX_ROWS && (
          <div className="bragg-trow-more">
            showing {MAX_ROWS} of {order.length} — sort to surface peaks of interest
          </div>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Selected-peak detail — intensity slices + fit ellipses + readout
// ---------------------------------------------------------------------------
type Tile = TileAxes & { id: string; label: string; color: string; plane: string; xLabel: string; yLabel: string; fixedLabel: string };
const TILES: Tile[] = [
  { id: "hk0", label: "a*·b*", color: "#f1a73a", plane: "hk0", xa: 0, ya: 1, xLabel: "H", yLabel: "K", fixedLabel: "L" },
  { id: "h0l", label: "a*·c*", color: "#34c98e", plane: "h0l", xa: 0, ya: 2, xLabel: "H", yLabel: "L", fixedLabel: "K" },
  { id: "0kl", label: "b*·c*", color: "#74a8ff", plane: "0kl", xa: 1, ya: 2, xLabel: "K", yLabel: "L", fixedLabel: "H" },
];
const TILE_IDS = TILES.map((t) => t.id);
const NO_OFFSET: Hkl = [0, 0, 0];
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
  peaks,
  axes,
  meta,
  slices,
  layout,
  dispatchLayout,
  lut,
  levels,
  scale,
  soft,
  sweep,
  overlay,
  outline,
  legend,
}: {
  overlay?: (i: number, viewport: Viewport) => ReactNode; // the Highlights over tile i, at its view
  legend?: (i: number) => ReactNode; // their legend inside tile i when it is the large one
  outline?: "primary" | "reading"; // the tiles a Pilot check reads
  peak: BraggPeakWidth;
  peaks: BraggPeakWidth[];
  axes: Axis[];
  meta: VolumeMeta | undefined;
  sweep?: TailSweepRecord | null;
  slices: { data?: Slice; isError: boolean; isFetching: boolean }[];
  layout: LayoutState;
  dispatchLayout: LayoutDispatch;
  lut: Uint8ClampedArray;
  levels: Levels;
  scale: ScaleKind;
  soft: number;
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
  const anySwept = TILES.some((t) => sweptOn(t).length > 0);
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

  const floorHkl = axes.map((a) => deriveFloor(peaks, a.i, true));
  const ell = (xa: number, ya: number, src: (p: BraggPeakWidth, a: number) => number | null): Ellipse | null => {
    const rx = src(peak, xa), ry = src(peak, ya);
    return rx != null && ry != null ? { rx: Math.abs(rx), ry: Math.abs(ry) } : null;
  };
  const floorEll = (xa: number, ya: number): Ellipse | null =>
    floorHkl[xa] != null && floorHkl[ya] != null ? { rx: floorHkl[xa]!, ry: floorHkl[ya]! } : null;
  const r = (x: number) => (Math.abs(x - Math.round(x)) < 0.05 ? String(Math.round(x)) : x.toFixed(2));

  const glow = useGlow("bragg", "punch");
  return (
    <div className={`bragg-panel bragg-detail${glow ? " ai-glow" : ""}`}>
      <div className="bragg-panel-head">
        <span className="bragg-eyebrow">Selected peak · intensity slices + fit</span>
        <span className="bragg-sel-hkl">{hklStr(peak.center_hkl)}</span>
      </div>
      <div className="bragg-sel-meta">
        |Q| {peak.q_abs.toFixed(3)} Å⁻¹ · I {peak.intensity != null ? Math.round(peak.intensity).toLocaleString() : "—"} · {peak.fit_kind || "fit"}
      </div>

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
            title: <span style={{ color: t.color }}>{t.label}</span>,
            caption: `${t.fixedLabel} = ${r(fixedValue(centre, t))}`,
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
                >
                  {overlay?.(i, tileViewport(centre, offset, half, t))}
                </BraggPeakSlice>
                {q?.isFetching && q.data && <span className="spin vf-spin" />}
              </>
            ),
          };
        })}
      />

      <div className="bragg-leg-row">
        <span className="bragg-leg"><i className="bragg-ell-leg-fit" />fitted</span>
        <span className="bragg-leg"><i className="bragg-ell-leg-meas" />measured</span>
        <span className="bragg-leg"><i className="bragg-ell-leg-floor" />|Q|-floor</span>
        {anySwept && (
          <span className="bragg-leg" title="Voxels the tail sweep (round 2 of the punch) added beside this peak's hole, along ω × q̂">
            <i className="bragg-r2-leg" />tail sweep
          </span>
        )}
        <span className="bragg-leg bragg-hover">
          {cursor ? `H ${cursor[0].toFixed(3)} · K ${cursor[1].toFixed(3)} · L ${cursor[2].toFixed(3)}` : ""}
        </span>
      </div>

      <div className="bragg-readout">
        <span />
        {axes.map((a) => <span key={a.i} style={{ color: a.color }}>{a.label}</span>)}
        <span className="bragg-readout-key">fitted</span>
        {axes.map((a) => <span key={a.i}>{fmt(fittedQ(peak, a.i))}</span>)}
        <span className="bragg-readout-key">meas.</span>
        {axes.map((a) => (
          <span key={a.i} style={{ color: resLimited(peak, a.i) ? "#e8b454" : "#cdd4df" }}>{fmt(measuredQ(peak, a.i))}</span>
        ))}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------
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

  const [selected, setSelected] = useState(0);
  const [sortKey, setSortKey] = useState<SortKey>("q");
  const [integerHklOnly, setIntegerHklOnly] = useState(true);
  const [layout, dispatchLayout] = useWorkspaceLayout("bragg", TILE_IDS, { mode: "grid", primary: "hk0", lastMulti: "grid" });

  // Per-axis width frame: spherical (ρ, θ, φ) or reciprocal (a*, b*, c*).
  const axes = useMemo(() => buildAxes(profile?.width_labels), [profile?.width_labels]);

  // Optionally keep only near-integer-hkl peaks (the actual Bragg reflections),
  // hiding fractional satellite / diffuse entries.
  const rawPeaks = useMemo(() => profile?.peaks ?? [], [profile]);
  const peaks = useMemo(
    () =>
      integerHklOnly
        ? rawPeaks.filter((p) => p.center_hkl.every((x) => Math.abs(x - Math.round(x)) < 0.15))
        : rawPeaks,
    [rawPeaks, integerHklOnly],
  );

  // pre-punch volume so the peak is visible (ring-removed preferred, raw fallback)
  const sliceVolumeId =
    dataset?.stages.find((s) => s.name === "ringremoved" && s.exists)?.volume_id ??
    dataset?.stages.find((s) => s.name === "raw" && s.exists)?.volume_id;
  const meta = useMeta(sliceVolumeId);

  const order = useMemo(() => {
    const idx = peaks.map((_, i) => i);
    idx.sort((a, b) => {
      const pa = peaks[a], pb = peaks[b];
      if (sortKey === "q") return pa.q_abs - pb.q_abs;
      if (sortKey === "intensity") return (pb.intensity ?? -Infinity) - (pa.intensity ?? -Infinity);
      return (measuredQ(pb, 1) ?? -Infinity) - (measuredQ(pa, 1) ?? -Infinity); // width = b* desc
    });
    return idx;
  }, [peaks, sortKey]);

  // ---- derived stats ----
  const meas = peaks.filter(measurable);
  const flagged = meas.filter((p) => axes.some((a) => resLimited(p, a.i))).length;
  const medQ = axes.map((a) => median(peaks.map((p) => displayQ(p, a.i))));
  const floorQ = axes.map((a) => deriveFloor(peaks, a.i, false));
  const padQ = median(floorQ);
  const qs = peaks.map((p) => p.q_abs).filter(Number.isFinite);

  const lat = meta.data?.lattice;
  const grid = meta.data?.shape;
  // The UB turn the punch read off its peaks, and its tail sweep (THY-60).
  const ubTurn = ubTurnText(profile?.misorientation, profile?.tail_sweep);

  // The assistant pointed at a peak: select the fitted peak nearest that HKL,
  // showing fractional entries too when it is one of them, then clear the ask.
  const peakFocus = useViewerStore((s) => s.peakFocus);
  useEffect(() => {
    if (!peakFocus || !rawPeaks.length) return;
    // |Δhkl| = √(Δh² + Δk² + Δl²): a distance between indices in r.l.u., not |ΔQ| in Å⁻¹
    const dist = (hkl: number[]) => Math.hypot(...hkl.map((v, i) => v - peakFocus[i]));
    const nearest = rawPeaks.reduce((best, p) => (dist(p.center_hkl) < dist(best.center_hkl) ? p : best));
    const at = peaks.indexOf(nearest);
    if (at < 0) {
      setIntegerHklOnly(false); // the next pass finds it among all peaks
      return;
    }
    setSelected(at);
    useViewerStore.getState().setPeakFocus(null);
  }, [peakFocus, rawPeaks, peaks]);

  // Keep selection in range when the dataset / profile changes.
  const selPeak = peaks[selected] ?? peaks[Math.floor(peaks.length / 2)];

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
  // about the selected peak, and the peaks it listed ringed on the scatter.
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
  // The listed peaks are counted on the scatter, where every one of them is.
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
            onChange={(v) => { setIntegerHklOnly(v); setSelected(0); }}
          />
        }
        end={<LayoutControl state={layout} dispatch={dispatchLayout} />}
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
            <div className="bragg-stats">
              <div className="bragg-stat">
                <span className="bragg-stat-eyebrow">Peaks profiled</span>
                <span className="bragg-stat-row"><span className="bragg-stat-v">{peaks.length}</span><span className="bragg-stat-desc">{meas.length === peaks.length ? "all measurable" : `${meas.length} measurable`}</span></span>
              </div>
              <div className="bragg-stat">
                <span className="bragg-stat-eyebrow">Median width · Å⁻¹</span>
                <span className="bragg-stat-row bragg-stat-medrow">
                  {axes.map((a) => (
                    <span key={a.i} className="bragg-stat-med">
                      <span style={{ color: a.color }}>{a.label}</span> {fmt(medQ[a.i])}
                    </span>
                  ))}
                </span>
              </div>
              <div className="bragg-stat">
                <span className="bragg-stat-eyebrow">Resolution-limited</span>
                <span className="bragg-stat-row"><span className="bragg-stat-v">{meas.length ? Math.round((flagged / meas.length) * 100) : 0}%</span><span className="bragg-stat-desc">{flagged} of {meas.length} peaks</span></span>
              </div>
              <div className="bragg-stat">
                <span className="bragg-stat-eyebrow">|Q| range</span>
                <span className="bragg-stat-row"><span className="bragg-stat-v">{qs.length ? `${Math.min(...qs).toFixed(1)}–${Math.max(...qs).toFixed(1)}` : "—"}</span><span className="bragg-stat-desc">Å⁻¹{padQ != null ? ` · floor ${padQ.toFixed(3)}` : ""}</span></span>
              </div>
              <div className="bragg-stat">
                <span className="bragg-stat-eyebrow">Fit kind</span>
                <span className="bragg-stat-row"><span className="bragg-stat-v bragg-stat-fit">{profile?.fit_covariance ? "covariance" : "moment"}</span><span className="bragg-stat-desc">{padQ != null ? `pad ${padQ.toFixed(3)} Å⁻¹` : ""}</span></span>
              </div>
            </div>

            {ubTurn && (
              <p className={`bragg-ub-line${ubTurn.tone === "warn" ? " bragg-ub-line--warn" : ""}`}>
                <span className="bragg-ub-key">UB turn</span>
                {ubTurn.line}
                <HelpTip>{ubTurn.detail}</HelpTip>
              </p>
            )}

            {/* the slices get the wide column: scatter and peak table on the left,
                the selected peak and the width histograms on the right */}
            <div className="bragg-main">
              <Scatter peaks={peaks} axes={axes} selected={selected} onSelect={setSelected} padFloorQ={padQ} marks={hl.enabled ? scatterMarks : []} />
              {selPeak && (
                <SelectedPeak
                  peak={selPeak}
                  peaks={peaks}
                  axes={axes}
                  meta={meta.data}
                  slices={slices}
                  layout={layout}
                  dispatchLayout={dispatchLayout}
                  lut={lut}
                  levels={lv.levels}
                  scale={scale}
                  soft={lv.soft}
                  sweep={profile?.tail_sweep}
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
              <PeakTable peaks={peaks} axes={axes} order={order} selected={selected} sortKey={sortKey} onSort={setSortKey} onSelect={setSelected} />
              <Histograms peaks={peaks} axes={axes} showMeasured />
            </div>

            <div className="bragg-meta">
              {([
                ["Source", dataset?.raw_name ?? "—"],
                ["Punch frame", profile?.punch_frame ?? "unknown"],
                ["Floor r", floorQ.every((f) => f != null) ? `(${floorQ.map((f) => f!.toFixed(3)).join(", ")})` : "—"],
                ...(lat && lat.a != null ? [["Lattice", `a=${lat.a}${lat.b != null ? `, b=${lat.b}` : ""}${lat.c != null ? `, c=${lat.c} Å` : ""}`] as [string, string]] : []),
                ...(grid ? [["Grid", grid.join(" × ")] as [string, string]] : []),
              ] as [string, string][]).map(([key, value]) => (
                <div key={key} className="bragg-meta-item"><span className="bragg-meta-key">{key}</span><span className="bragg-meta-val">{value}</span></div>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
