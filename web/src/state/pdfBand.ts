// The |Q| band of the 3D-ΔPDF's transform (pdfQMin, pdfQMax), as the
// Configure page writes it: each edge in Å⁻¹ to two decimals, both blank for
// the whole span (the default). Its slider writes through pdfQBandPatch, and
// an Apply card's band (llm/tune/userSettings.ts) through pdfQEdge, so the
// run reads either the same way (formToParams).

/** A band edge as the page writes it. */
export const pdfQEdge = (q: number): string => q.toFixed(2);

/** The band the slider sets: clamped to [0, the volume's span], both blank when it is the whole span. */
export function pdfQBandPatch(lo: number, hi: number, spanMax: number): { pdfQMin: string; pdfQMax: string } {
  const nextLo = Math.max(0, Math.min(lo, spanMax));
  const nextHi = Math.max(nextLo, Math.min(hi, spanMax));
  const isFull = nextLo <= 0 && Math.abs(nextHi - spanMax) < 0.025;
  return { pdfQMin: isFull ? "" : pdfQEdge(nextLo), pdfQMax: isFull ? "" : pdfQEdge(nextHi) };
}

// The same band on the Q–R page, which opens at the one the run was made with.

/** A |Q| band, Å⁻¹. */
export interface QEdges {
  min: number;
  max: number;
}

/** The |Q| band a run's ΔPDF records (ConsistencySettings.run_q_band), or null for the full range. */
export function runQBand(edges: readonly (number | null)[] | null | undefined): QEdges | null {
  if (edges?.length !== 2) return null;
  const [min, max] = edges;
  return min != null && max != null && max > min && max > 0 ? { min: Math.max(0, min), max } : null;
}

/** An applied band (null: full) as the page's slider holds it, on [0, the page's span]. */
export function bandOnSpan(band: QEdges | null, spanMax: number): QEdges {
  return band ? { min: Math.min(band.min, spanMax), max: Math.min(band.max, spanMax) } : { min: 0, max: spanMax };
}

/**
 * The band's edges where the data are: the span is the data's |Q| max rounded
 * up, so an outer edge past that max is the max itself (where the contour is
 * drawn and what the readout says).
 */
export function dataQEdges(band: QEdges, qDataMax: number | undefined): [number, number] {
  const top = qDataMax ?? band.max;
  return [Math.min(band.min, top), Math.min(band.max, top)];
}
