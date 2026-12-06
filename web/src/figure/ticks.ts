// Where a figure's ticks go: along its axes, and along the colour bar, whose
// scale may be linear, asinh or logarithmic.

import type { Levels, ScaleKind } from "../components/colorScale";
import { niceStep } from "../components/viewport";
import { tickText } from "./text";

/** More ticks than this along one axis are not drawn (a typed step far too fine for the range). */
export const MAX_TICKS = 200;

/** The multiples of `step` from lo to hi, both ends included; none where there would be too many. */
export function multiples(lo: number, hi: number, step: number): number[] {
  if (!(step > 0) || !(hi >= lo)) return [];
  // n·step for n = ⌈(lo − ε)/step⌉ … ⌊(hi + ε)/step⌋, ε = 10⁻⁶·step: a multiple within ε
  // outside an end (a rounding error) still has its tick
  const eps = step * 1e-6;
  const first = Math.ceil((lo - eps) / step);
  const last = Math.floor((hi + eps) / step);
  if (last - first + 1 > MAX_TICKS) return [];
  return Array.from({ length: last - first + 1 }, (_, i) => Number(((first + i) * step).toPrecision(12)) || 0);
}

/** The step of an axis's labelled ticks: round, with the labels `gap` apart or more along its `length` (both in pt). */
export function axisStep(span: number, length: number, gap: number): number {
  return niceStep(span, Math.max(2, Math.min(9, length / Math.max(1, gap))));
}

/** The step between the small ticks under a labelled step: a fifth, or a quarter of a step of 2. */
export function minorStep(step: number): number {
  // lead = step / 10^⌊log₁₀ step⌋ ∈ [1, 10): the step without its power of ten
  const lead = step / 10 ** Math.floor(Math.log10(step) + 1e-9);
  return step / (Math.abs(lead - 2) < 1e-6 ? 4 : 5);
}

export interface BarTick {
  value: number;
  t: number; // where it sits on the bar, 0 to 1
  label: string; // marked up (text.ts)
}

export interface BarScale {
  ticks: BarTick[];
  /** The power of ten taken out of the numbers (0: none), written beside the bar's name. */
  exponent: number;
}

/** A decade as it is written on a logarithmic bar. */
function decade(v: number): string {
  // |v| = m × 10^e: e = ⌊log₁₀|v|⌋, m = |v| / 10^e rounded to a whole number
  const e = Math.floor(Math.log10(Math.abs(v)) + 1e-9);
  const m = Math.round(Math.abs(v) / 10 ** e);
  if (e >= -2 && e <= 3) return tickText(v, 10 ** Math.min(0, e));
  const ten = `10^{${e}}`;
  return `${v < 0 ? "−" : ""}${m === 1 ? ten : `${m}×${ten}`}`;
}

/**
 * The colour bar's ticks. `toT` is the colour mapping itself (colorScale.ts
 * makeScaler), so a tick stands where its value has its colour. Linear bars
 * take round steps; the others 0 and 1, 2, 5 × 10ⁿ, the roundest first,
 * wherever they keep `gap` (pt) apart along `length` (pt).
 */
export function barScale(toT: (v: number) => number, { lo, hi }: Levels, scale: ScaleKind, length: number, gap: number): BarScale {
  if (!(hi > lo)) return { ticks: [], exponent: 0 };
  if (scale === "lin") {
    const step = axisStep(hi - lo, length, gap);
    const top = Math.max(Math.abs(lo), Math.abs(hi));
    // e = ⌊log₁₀ max(|lo|, |hi|)⌋; 10^e is taken out of the numbers where e ≥ 4 or e ≤ −3
    const e = Math.floor(Math.log10(top) + 1e-9);
    const exponent = e >= 4 || e <= -3 ? e : 0;
    const k = 10 ** exponent;
    const ticks = multiples(lo, hi, step).map((value) => ({ value, t: toT(value), label: tickText(value / k, step / k) }));
    return { ticks, exponent };
  }
  const candidates: { v: number; rank: number }[] = [];
  if (lo <= 0 && hi >= 0 && scale !== "log") candidates.push({ v: 0, rank: -1 });
  // The smallest magnitude ticked: on a log bar lo (hi/1000 where lo ≤ 0);
  // on an asinh bar max(|lo|, |hi|)/10⁴
  const floor = scale === "log" ? (lo > 0 ? lo : hi / 1000) : Math.max(Math.abs(lo), Math.abs(hi)) / 1e4;
  for (const sign of scale === "log" ? [1] : [1, -1]) {
    const top = sign > 0 ? hi : -lo;
    if (!(top > 0)) continue;
    for (let e = Math.floor(Math.log10(top)); 10 ** e * 5 >= floor; e--) {
      for (const [m, rank] of [[1, 0], [5, 1], [2, 1]] as const) {
        const v = Number((m * 10 ** e).toPrecision(12));
        if (v <= top * (1 + 1e-9) && v >= floor * (1 - 1e-9)) candidates.push({ v: sign * v, rank });
      }
    }
  }
  candidates.sort((p, q) => p.rank - q.rank || Math.abs(q.v) - Math.abs(p.v));
  const ticks: BarTick[] = [];
  for (const { v } of candidates) {
    if (v < lo - 1e-12 || v > hi * (1 + 1e-9)) continue;
    const t = toT(v);
    // |Δt|·length = the distance between two ticks along the bar (pt); kept where ≥ gap
    if (!Number.isFinite(t) || ticks.some((k) => Math.abs(k.t - t) * length < gap)) continue;
    ticks.push({ value: v, t, label: v === 0 ? "0" : decade(v) });
  }
  return { ticks: ticks.sort((p, q) => p.t - q.t), exponent: 0 };
}
