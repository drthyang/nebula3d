import { describe, expect, it } from "vitest";

import { COLORMAPS } from "../../colormaps/luts";
import { lightnessAt } from "../../components/gridColor";
import { adjustLut, autoGridColour, lutHex, rgbToOklab, saturate } from "../colour";

const at = (lut: Uint8ClampedArray, i: number): [number, number, number] => [lut[i * 4], lut[i * 4 + 1], lut[i * 4 + 2]];
const chroma = (c: [number, number, number]) => Math.hypot(rgbToOklab(c)[1], rgbToOklab(c)[2]);

describe.each(Object.entries(COLORMAPS))("saturation of %s", (_name, lut) => {
  it("100 % is the map itself, the same table", () => {
    expect(adjustLut(lut, { reverse: false, saturation: 1 })).toBe(lut);
  });

  it("0 % is grey at each colour's own lightness", () => {
    const grey = adjustLut(lut, { reverse: false, saturation: 0 });
    for (let i = 0; i < 256; i += 5) {
      const [r, g, b] = at(grey, i);
      expect(Math.max(r, g, b) - Math.min(r, g, b)).toBeLessThanOrEqual(1);
      // The nearest grey 8 bits can hold: the colour's lightness is between its two neighbours'.
      // (Next to black one step is a large one: a fixed tolerance would be too loose everywhere else.)
      const L = (v: number) => rgbToOklab([v, v, v])[0];
      expect(L(Math.max(0, r - 1))).toBeLessThanOrEqual(lightnessAt(lut, i) + 1e-6);
      expect(L(Math.min(255, r + 1))).toBeGreaterThanOrEqual(lightnessAt(lut, i) - 1e-6);
    }
  });

  it.each([0.5, 1.5, 2])("× %s keeps each colour's lightness, and vividness goes the way asked", (k) => {
    const out = adjustLut(lut, { reverse: false, saturation: k });
    for (let i = 0; i < 256; i += 5) {
      expect(Math.abs(lightnessAt(out, i) - lightnessAt(lut, i))).toBeLessThan(0.03);
      if (k < 1) expect(chroma(at(out, i))).toBeLessThanOrEqual(chroma(at(lut, i)) + 0.01);
      else expect(chroma(at(out, i))).toBeGreaterThanOrEqual(chroma(at(lut, i)) - 0.01);
    }
  });
});

it("a colour sRGB cannot show more vividly stays inside it", () => {
  for (const c of saturate([255, 0, 0], 2)) {
    expect(c).toBeGreaterThanOrEqual(0);
    expect(c).toBeLessThanOrEqual(255);
  }
  expect(saturate([128, 128, 128], 2)).toEqual([128, 128, 128]); // grey has nothing to make vivid
});

it("reversing turns the table round, and twice is the map again", () => {
  const lut = COLORMAPS.viridis;
  const r = adjustLut(lut, { reverse: true, saturation: 1 });
  expect(at(r, 0)).toEqual(at(lut, 255));
  expect(adjustLut(r, { reverse: true, saturation: 1 })).toEqual(lut);
});

it("the automatic grid stands out from most of the image", () => {
  expect(autoGridColour(COLORMAPS.inferno, false)).toBe("#ffffff"); // a dark low end
  expect(autoGridColour(COLORMAPS.RdBu_r, true)).not.toBe("#ffffff"); // a white middle
  expect(autoGridColour(adjustLut(COLORMAPS.gray, { reverse: true, saturation: 1 }), false)).not.toBe("#ffffff");
});

it("lutHex reads the table's ends", () => {
  expect(lutHex(COLORMAPS.gray, 0)).toBe("#000000");
  expect(lutHex(COLORMAPS.gray, 1)).toBe("#ffffff");
  expect(lutHex(COLORMAPS.gray, 7)).toBe("#ffffff");
});
