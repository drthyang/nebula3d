import type { Extents } from "./braggFloor";
// The Bragg page's rows for one peak (braggPeakFacts.ts) as elements, and its
// two disclosures: "More" under the peak's widths and "Run details" at the
// page's foot.  Both are closed at first; nothing is removed, only folded.

import type { ReactNode } from "react";

import type { BraggPeakWidth } from "../api/types";
import type { PeakStanding } from "./braggPopulation";
import { EXTENT_NOTE, FULL_EXTENT_NOTE, peakFacts, widthRows, type Fact, type WidthRow } from "./braggPeakFacts";
import { HelpTip } from "./ui";

export interface PeakAxis {
  i: 0 | 1 | 2;
  label: string;
  color: string;
}

/** Fact cells in a row: the key over its value. */
export function FactCells({ facts }: { facts: Fact[] }) {
  return (
    <div className="bragg-facts">
      {facts.map((f) => (
        <div key={f.key} className="bragg-fact">
          <span className="bragg-stat-eyebrow">{f.key}</span>
          <span className={`bragg-fact-v${f.missing ? " is-missing" : ""}`}>{f.value}</span>
        </div>
      ))}
    </div>
  );
}

/** The facts kept in sight: |Q|, peak intensity, significance. */
export function PeakFacts({ peak }: { peak: BraggPeakWidth }) {
  return <FactCells facts={peakFacts(peak).shown} />;
}

/**
 * A widths table: a row per entry, a cell per axis.  `extents`: the record
 * is on the reciprocal axes: "extent" means full extents along a*, b*, c*;
 * true means legacy grid figures along h, k, l, with their meaning behind
 * a "?".
 */
export function WidthTable({ rows, axes, label, extents }: { rows: WidthRow[]; axes: readonly PeakAxis[]; label: string; extents?: Extents }) {
  return (
    <div className={`bragg-widths${extents ? " bragg-widths--extents" : ""}`} role="table" aria-label={extents ? `${label}: ${extents === "extent" ? "full extent along a*, b*, c*" : "extents along h, k and l"}` : label}>
      <span className="bragg-widths-key">{extents ? <>{extents === "extent" ? "full extent along, Å⁻¹" : "extent along, Å⁻¹"} <HelpTip>{extents === "extent" ? FULL_EXTENT_NOTE : EXTENT_NOTE}</HelpTip></> : "Å⁻¹"}</span>
      {axes.map((a) => <span key={a.i} className="bragg-widths-head" style={{ color: a.color }}>{a.label}</span>)}
      {rows.map((row) => [
        <span key={row.key} className="bragg-widths-key" title={row.title}>
          {row.key}
          {row.note && <small className="bragg-widths-note">{row.note}</small>}
        </span>,
        row.cells
          ? row.cells.map((c, k) => <span key={`${row.key}${k}`} className={c.tone ? `is-${c.tone}` : undefined}>{c.text}</span>)
          : <span key={`${row.key}-missing`} className="bragg-widths-missing">{row.missing}</span>,
      ])}
    </div>
  );
}

/** The width rows kept in sight: measured, and measured ÷ trend. */
export function PeakWidths({ peak, standing, axes, floors, extents }: { peak: BraggPeakWidth; standing: PeakStanding; axes: readonly PeakAxis[]; floors?: readonly (number | null)[] | null; extents?: Extents }) {
  return <WidthTable rows={widthRows(peak, standing, axes, floors).shown} axes={axes} label="Widths of the selected peak, Å⁻¹" extents={extents} />;
}

function Fold({ className, summary, defaultOpen, children }: { className: string; summary: string; defaultOpen?: boolean; children: ReactNode }) {
  return (
    <details className={`bragg-fold ${className}`} open={defaultOpen || undefined}>
      <summary>{summary}</summary>
      {children}
    </details>
  );
}

/** "More": background, footprint and found by; the punch ellipsoid and the trend per axis. */
export function PeakMore({ peak, standing, axes, defaultOpen, extents, footprint }: { peak: BraggPeakWidth; standing: PeakStanding; axes: readonly PeakAxis[]; defaultOpen?: boolean; extents?: Extents; footprint?: string | null }) {
  return (
    <Fold className="bragg-more" summary="More" defaultOpen={defaultOpen}>
      <div className="bragg-fold-body">
        <FactCells facts={peakFacts(peak).more} />
        <WidthTable rows={widthRows(peak, standing, axes, null, footprint).more} axes={axes} label="The punch ellipsoid and the trend at the selected peak, Å⁻¹" extents={extents} />
      </div>
    </Fold>
  );
}

/** "Run details": the run's figures (typical widths, |Q| range, source, punch, floor, lattice, grid), one closed line at the page's foot. */
export function RunDetails({ items, defaultOpen, children }: { items: [string, ReactNode][]; defaultOpen?: boolean; children?: ReactNode }) {
  return (
    <Fold className="bragg-run" summary="Run details" defaultOpen={defaultOpen}>
      <div className="bragg-fold-body">
        {children}
        <div className="bragg-meta">
          {items.map(([key, value]) => (
            <div key={key} className="bragg-meta-item"><span className="bragg-meta-key">{key}</span><span className="bragg-meta-val">{value}</span></div>
          ))}
        </div>
      </div>
    </Fold>
  );
}
