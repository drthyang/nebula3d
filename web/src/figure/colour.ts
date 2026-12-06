// A figure's colours: the colormap reversed and its saturation changed, and
// the grid's automatic colour. Pure functions over 256-entry RGBA tables
// (colormaps/luts.ts).
//
// Saturation scales the chroma of every colour in OKLab and leaves its
// lightness and hue, so the order light-to-dark a reader goes by does not move:
// 0 is the greyscale of the same lightness, 1 the map as it is, 2 twice as
// vivid, each colour only as far as sRGB can show it.

import { GRID_BLACK, GRID_WHITE, lightnessAt } from "../components/gridColor";

// sRGB byte → linear light: v = c/255; v/12.92 for v ≤ 0.04045, else ((v + 0.055)/1.055)^2.4
const toLinear = (c: number) => {
  const v = c / 255;
  return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
};
// linear light → sRGB byte: 255·(12.92·v for v ≤ 0.0031308, else 1.055·v^(1/2.4) − 0.055)
const toByte = (v: number) => 255 * (v <= 0.0031308 ? 12.92 * v : 1.055 * Math.pow(v, 1 / 2.4) - 0.055);

type Triple = [number, number, number];

export function rgbToOklab([r, g, b]: Triple): Triple {
  const R = toLinear(r), G = toLinear(g), B = toLinear(b);
  // OKLab: (l, m, s) = ∛(M₁·(R, G, B)) on linear R, G, B (each component's cube root),
  // then (L, a, b) = M₂·(l, m, s); M₁ and M₂ are OKLab's two matrices
  const l = Math.cbrt(0.4122214708 * R + 0.5363325363 * G + 0.0514459929 * B);
  const m = Math.cbrt(0.2119034982 * R + 0.6806995451 * G + 0.1073969566 * B);
  const s = Math.cbrt(0.0883024619 * R + 0.2817188376 * G + 0.6299787005 * B);
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s,
  ];
}

/** OKLab → linear sRGB, not clipped. */
function oklabToLinear([L, a, b]: Triple): Triple {
  // The inverse: (l, m, s) = (M₂⁻¹·(L, a, b))³, then (R, G, B) = M₁⁻¹·(l, m, s)
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  return [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ];
}

const inGamut = (v: Triple) => v.every((c) => c >= -1e-4 && c <= 1 + 1e-4);

/** One colour with its chroma times `k`, brought back along its hue to what sRGB can show. */
export function saturate(rgb: Triple, k: number): Triple {
  const [L, a, b] = rgbToOklab(rgb);
  // (a, b) → (k·a, k·b): chroma C = √(a² + b²) times k; hue atan2(b, a) and lightness L kept
  let linear = oklabToLinear([L, a * k, b * k]);
  if (!inGamut(linear) && k > 1) {
    // Bisection on the factor in [1, k], 14 halvings: the largest sRGB can show, to (k − 1)/2¹⁴
    let lo = 1, hi = k; // the colour itself (k = 1) can be shown
    for (let i = 0; i < 14; i++) {
      const mid = (lo + hi) / 2;
      if (inGamut(oklabToLinear([L, a * mid, b * mid]))) lo = mid;
      else hi = mid;
    }
    linear = oklabToLinear([L, a * lo, b * lo]);
  }
  return linear.map((v) => Math.round(Math.max(0, Math.min(255, toByte(Math.max(0, Math.min(1, v))))))) as Triple;
}

/** The colormap reversed and with its saturation changed; the same table back when neither asks for a change. */
export function adjustLut(lut: Uint8ClampedArray, { reverse, saturation }: { reverse: boolean; saturation: number }): Uint8ClampedArray {
  if (!reverse && saturation === 1) return lut;
  const n = lut.length / 4;
  const out = new Uint8ClampedArray(lut.length);
  for (let i = 0; i < n; i++) {
    const j = (reverse ? n - 1 - i : i) * 4;
    const rgb: Triple = [lut[j], lut[j + 1], lut[j + 2]];
    const c = saturation === 1 ? rgb : saturate(rgb, saturation);
    out.set([c[0], c[1], c[2], 255], i * 4);
  }
  return out;
}

export const hex = (r: number, g: number, b: number): string =>
  `#${[r, g, b].map((v) => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, "0")).join("")}`;

/** The colour of the table at t in [0, 1], as the raster picks it. */
export function lutHex(lut: Uint8ClampedArray, t: number): string {
  const i = Math.max(0, Math.min(255, Math.round(t * 255))) * 4;
  return hex(lut[i], lut[i + 1], lut[i + 2]);
}

/**
 * The grid's colour when none is chosen: white or near-black, whichever stands
 * out from the background of most of the image, the low end of the scale, or
 * its middle when the scale is centred on zero.
 */
export function autoGridColour(lut: Uint8ClampedArray, centred: boolean): string {
  return lightnessAt(lut, centred ? 128 : 0) < 0.6 ? cssHex(GRID_WHITE) : cssHex(GRID_BLACK);
}

/** "rgba(r, g, b, a)" as "#rrggbb" (its opacity is the grid's own setting). */
function cssHex(rgba: string): string {
  const [r, g, b] = (rgba.match(/[\d.]+/g) ?? []).map(Number);
  return hex(r, g, b);
}
