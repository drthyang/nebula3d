// The Bragg page's three axis colours stay apart from each other and from
// every other mark on the page, for colour-blind viewers too.
//
// Method: each colour is taken through a simulation of the viewer (none;
// protanopia, deuteranopia, tritanopia after Machado, Oliveira and Fernandes
// 2009 at severity 1, a 3×3 matrix on linear sRGB), then to CIELAB (D65), and
// the difference is CIEDE2000 (ΔE00).  Two colours' distance is the least of
// the four.  The axis colours were found by a search over sRGB in steps of
// 15 for three colours of L* ≥ 55 and chroma ≥ 30, each at least 10 from the
// other two and from every mark below.  The colours are compared as opaque
// marks on the plot's dark well.

import { describe, expect, it } from "vitest";

import { BRAGG_AXIS_COLORS } from "../braggResolutionPlot";

type V3 = [number, number, number];
const VIEWERS: Record<string, V3[]> = {
  normal: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
  protanopia: [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
  deuteranopia: [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.01182, 0.04294, 0.968881]],
  tritanopia: [[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602], [0.004733, 0.691367, 0.3039]],
};

const linear = (c: number) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const rgb = (hex: string): V3 => [1, 3, 5].map((i) => linear(parseInt(hex.slice(i, i + 2), 16) / 255)) as V3;

/** Linear sRGB (clipped to 0–1) to CIELAB, D65. */
function lab(c: V3): V3 {
  const [r, g, b] = c.map((v) => Math.min(1, Math.max(0, v)));
  const X = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047;
  const Y = 0.2126729 * r + 0.7151522 * g + 0.072175 * b;
  const Z = (0.0193339 * r + 0.119192 * g + 0.9503041 * b) / 1.08883;
  const f = (t: number) => (t > 216 / 24389 ? Math.cbrt(t) : ((24389 / 27) * t + 16) / 116);
  return [116 * f(Y) - 16, 500 * (f(X) - f(Y)), 200 * (f(Y) - f(Z))];
}

/** CIEDE2000 (Sharma, Wu and Dalal 2005). */
function deltaE00([L1, a1, b1]: V3, [L2, a2, b2]: V3): number {
  const rad = Math.PI / 180;
  const Cb = (Math.hypot(a1, b1) + Math.hypot(a2, b2)) / 2;
  const G = 0.5 * (1 - Math.sqrt(Cb ** 7 / (Cb ** 7 + 25 ** 7)));
  const a1p = (1 + G) * a1, a2p = (1 + G) * a2;
  const C1 = Math.hypot(a1p, b1), C2 = Math.hypot(a2p, b2);
  const hue = (b: number, a: number) => (b === 0 && a === 0 ? 0 : (Math.atan2(b, a) / rad + 360) % 360);
  const h1 = hue(b1, a1p), h2 = hue(b2, a2p);
  const dh = C1 * C2 === 0 ? 0 : Math.abs(h2 - h1) <= 180 ? h2 - h1 : h2 - h1 > 180 ? h2 - h1 - 360 : h2 - h1 + 360;
  const dL = L2 - L1, dC = C2 - C1, dH = 2 * Math.sqrt(C1 * C2) * Math.sin((dh / 2) * rad);
  const Lm = (L1 + L2) / 2, Cm = (C1 + C2) / 2;
  const hm = C1 * C2 === 0 ? h1 + h2 : Math.abs(h1 - h2) <= 180 ? (h1 + h2) / 2 : h1 + h2 < 360 ? (h1 + h2 + 360) / 2 : (h1 + h2 - 360) / 2;
  const T = 1 - 0.17 * Math.cos((hm - 30) * rad) + 0.24 * Math.cos(2 * hm * rad) + 0.32 * Math.cos((3 * hm + 6) * rad) - 0.2 * Math.cos((4 * hm - 63) * rad);
  const SL = 1 + (0.015 * (Lm - 50) ** 2) / Math.sqrt(20 + (Lm - 50) ** 2), SC = 1 + 0.045 * Cm, SH = 1 + 0.015 * Cm * T;
  const RT = -2 * Math.sqrt(Cm ** 7 / (Cm ** 7 + 25 ** 7)) * Math.sin(60 * Math.exp(-(((hm - 275) / 25) ** 2)) * rad);
  return Math.sqrt((dL / SL) ** 2 + (dC / SC) ** 2 + (dH / SH) ** 2 + RT * (dC / SC) * (dH / SH));
}

const seenBy = (hex: string): V3[] => Object.values(VIEWERS).map((m) => lab(m.map((row) => row[0] * rgb(hex)[0] + row[1] * rgb(hex)[1] + row[2] * rgb(hex)[2]) as V3));
/** The least ΔE00 between two colours over the four viewers. */
const apart = (a: string, b: string): number => Math.min(...seenBy(a).map((x, i) => deltaE00(x, seenBy(b)[i])));

// Every other mark on the page (index.css tokens and .bragg-* rules, BraggResolution's INK).
const MARKS: Record<string, string> = {
  "broader than trend (--red)": "#ef6a6a",
  "warning, and the Pilot's broadened and UB turn (--amber)": "#e8b454",
  "the Pilot's resolution-limited (--accent-hi)": "#74a8ff",
  "the selected row": "#4f8ff7",
  "as the trend: the grey dot": "#9aa4b2",
  "resolution-limited: the grey ring": "#cdd4df",
  "no width: the tick": "#8b94a3",
  "the trend's line": "#e8ebf0",
  "the floor's line": "#6c7686",
  "the tail sweep (--r2)": "#ff4fd8",
  "the punch ellipsoid": "#7fd4ff",
  "the plot's well": "#0d1014",
};

describe("the Bragg page's axis colours", () => {
  it("measures colour difference as the references do", () => {
    // Sharma, Wu and Dalal's test pairs 1 and 17
    expect(deltaE00([50, 2.6772, -79.7751], [50, 0, -82.7485])).toBeCloseTo(2.0425, 4);
    expect(deltaE00([50, 2.5, 0], [61, -5, 29])).toBeCloseTo(22.8977, 4);
    // a simulated viewer sees greys as they are (each matrix's rows sum to 1)
    for (const m of Object.values(VIEWERS)) for (const row of m) expect(row[0] + row[1] + row[2]).toBeCloseTo(1, 5);
  });

  it("are at least 10 ΔE00 from each other, for every viewer", () => {
    const [a, b, c] = BRAGG_AXIS_COLORS;
    for (const [x, y] of [[a, b], [a, c], [b, c]]) expect(apart(x, y)).toBeGreaterThanOrEqual(10);
  });

  it("are at least 10 ΔE00 from every other mark on the page, for every viewer", () => {
    for (const axis of BRAGG_AXIS_COLORS) {
      for (const [name, mark] of Object.entries(MARKS)) expect(apart(axis, mark), `${axis} against ${name}`).toBeGreaterThanOrEqual(10);
    }
  });

  it("would not pass with the colours of review round 1, nor with the first ones", () => {
    // violet against the Pilot's blue, lime against amber, teal against the grey dot
    expect(apart("#b794f6", "#74a8ff")).toBeLessThan(3);
    expect(apart("#b8d552", "#e8b454")).toBeLessThan(3);
    expect(apart("#2ec4b6", "#9aa4b2")).toBeLessThan(3);
    // the first amber against amber, and blue against the Pilot's blue (the same colour)
    expect(apart("#f1a73a", "#e8b454")).toBeLessThan(3);
    expect(apart("#74a8ff", "#74a8ff")).toBe(0);
  });
});
