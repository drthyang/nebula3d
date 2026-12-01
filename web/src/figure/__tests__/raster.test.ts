import { describe, expect, it } from "vitest";

import { COLORMAPS } from "../../colormaps/luts";
import { sliceToDisplay } from "../../components/viewport";
import { blockSize, imageMatrix, rasterise, sampleWindow } from "../raster";
import { axis, sliceOf } from "./fixtures";

const H = { x_axis: axis(-4, 4, 81), y_axis: axis(0, 6, 31) }; // steps 0.1 and 0.2

describe("sampleWindow", () => {
  it("takes the samples whose cell touches the region", () => {
    expect(sampleWindow(H, { x0: -4, x1: 4, y0: 0, y1: 6 })).toEqual({ ix0: 0, ix1: 80, iy0: 0, iy1: 30 });
    expect(sampleWindow(H, { x0: -1, x1: 1, y0: 1, y1: 2 })).toEqual({ ix0: 30, ix1: 50, iy0: 5, iy1: 10 });
    expect(sampleWindow(H, { x0: 0.06, x1: 0.14, y0: 1, y1: 2 })).toMatchObject({ ix0: 41, ix1: 41 });
  });
  it("past the slice it stops at the slice; off it there is none", () => {
    expect(sampleWindow(H, { x0: -9, x1: 9, y0: -9, y1: 9 })).toEqual({ ix0: 0, ix1: 80, iy0: 0, iy1: 30 });
    expect(sampleWindow(H, { x0: 10, x1: 12, y0: 0, y1: 6 })).toBeNull();
    expect(sampleWindow(H, { x0: -12, x1: -10, y0: 0, y1: 6 })).toBeNull();
  });
});

it("blockSize makes small slices' samples blocks, never shrinks a large one", () => {
  expect(blockSize({ ix0: 0, ix1: 80, iy0: 0, iy1: 30 }, 900)).toBe(8);
  expect(blockSize({ ix0: 0, ix1: 299, iy0: 0, iy1: 10 }, 900)).toBe(3);
  expect(blockSize({ ix0: 0, ix1: 3999, iy0: 0, iy1: 10 }, 900)).toBe(1);
});

const toT = (v: number) => (Number.isFinite(v) ? Math.max(0, Math.min(1, v)) : NaN);
const opts = { lut: COLORMAPS.gray, toT, smooth: false, noData: [200, 10, 20] as [number, number, number] };

describe("rasterise", () => {
  const s = sliceOf([0, 1, 2], [0, 1], (x, y) => (x === 2 && y === 1 ? NaN : x / 4 + y / 2));
  const all = { ix0: 0, ix1: 2, iy0: 0, iy1: 1 };

  it("draws the highest y on top, every sample a block of its own colour", () => {
    const r = rasterise(s, all, { ...opts, k: 2 });
    expect([r.width, r.height]).toEqual([6, 4]);
    const px = (x: number, y: number) => [...r.rgba.slice((y * 6 + x) * 4, (y * 6 + x) * 4 + 4)];
    const grey = (v: number) => {
      const g = opts.lut[Math.round(v * 255) * 4];
      return [g, g, g, 255];
    };
    for (const [bx, by] of [[0, 0], [1, 0], [0, 1], [1, 1]]) {
      expect(px(bx, 2 + by)).toEqual(grey(0)); // x = 0, y = 0
      expect(px(2 + bx, by)).toEqual(grey(0.75)); // x = 1, y = 1
    }
    expect(px(4, 0)).toEqual([200, 10, 20, 255]); // no data
    expect(px(4, 2)).toEqual(grey(0.5)); // x = 2, y = 0
  });

  it("leaves no data clear when asked", () => {
    const r = rasterise(s, all, { ...opts, k: 1, noData: null });
    expect(r.rgba[2 * 4 + 3]).toBe(0);
    expect(r.rgba[0 * 4 + 3]).toBe(255);
  });

  it("smooth goes between the samples, keeps them where they are and never spreads into no data", () => {
    const r = rasterise(s, all, { ...opts, k: 5, smooth: true });
    const g = (x: number, y: number) => r.rgba[(y * 15 + x) * 4];
    expect(g(2, 7)).toBe(opts.lut[0]); // the sample at (0, 0)
    expect(g(7, 2)).toBe(opts.lut[Math.round(0.75 * 255) * 4]); // at (1, 1)
    expect(g(4, 7)).toBeGreaterThan(g(2, 7));
    expect(g(4, 7)).toBeLessThan(g(7, 7));
    for (let y = 0; y < 5; y++) for (let x = 10; x < 15; x++) expect(g(x, y)).toBe(200);
  });

  it("draws only the window", () => {
    const r = rasterise(s, { ix0: 1, ix1: 1, iy0: 1, iy1: 1 }, { ...opts, k: 1 });
    expect([r.width, r.height, r.rgba[0]]).toEqual([1, 1, opts.lut[Math.round(0.75 * 255) * 4]]);
  });
});

describe.each([{ sx: 1, sy: 1, angle: 90 }, { sx: 1.2, sy: 0.8, angle: 60 }, { sx: 1, sy: 1, angle: 120 }])("imageMatrix at $angle°", (g) => {
  it("puts every sample's middle where its native coordinates go on paper", () => {
    const w = { ix0: 10, ix1: 50, iy0: 4, iy1: 20 };
    const k = 3, scale = 17, origin: [number, number] = [100, 200];
    const [a, b, c, d, e, f] = imageMatrix(H, w, k, g, scale, origin);
    for (const [ix, iy] of [[10, 4], [50, 20], [10, 20], [31, 9]]) {
      const u = (ix - w.ix0 + 0.5) * k, v = (w.iy1 - iy + 0.5) * k; // pixel of the sample's middle
      const [X, Y] = sliceToDisplay(H.x_axis[ix], H.y_axis[iy], g);
      expect(a * u + c * v + e).toBeCloseTo(origin[0] + scale * X, 8);
      expect(b * u + d * v + f).toBeCloseTo(origin[1] - scale * Y, 8);
    }
  });
});
