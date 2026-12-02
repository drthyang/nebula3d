import { describe, expect, it } from "vitest";

import { insidePanel, layoutFigure } from "../layout";
import { pngSize } from "../svg";
import { DEFAULT_STYLE, type FigureStyle } from "../style";
import { inputOf, svgOf } from "./fixtures";

describe("the figure as an SVG", () => {
  it("states its size on paper, one user unit a point", () => {
    const svg = svgOf(inputOf({ width: 8.9, unit: "cm" }));
    expect(svg).toMatch(/^<svg [^>]*width="8\.9cm" height="[\d.]+cm" viewBox="0 0 252\.283 [\d.]+"/);
    expect(svgOf(inputOf({ width: 3.375, unit: "in" }))).toMatch(/width="3\.375in"/);
  });

  it("clips the slice with the panel through the group: the image's own shear must not turn the clip", () => {
    const svg = svgOf(inputOf());
    expect(svg).toMatch(/<g id="nf-slice" clip-path="url\(#nf-panel\)"><image [^>]*transform="matrix\(/);
    expect(svg).not.toMatch(/<image [^>]*clip-path/);
  });

  it("keeps text as text, in the font asked for", () => {
    const svg = svgOf(inputOf({ fontFamily: "Arial" }));
    expect(svg).toContain("font-family=\"'Arial', Helvetica, Arial, sans-serif\"");
    expect(svg).toMatch(/<text [^>]*><tspan font-style="italic">H<\/tspan> \(r\.l\.u\.\)<\/text>/);
  });

  it("writes every line of text at the size set, scripts in proportion", () => {
    const input = inputOf({ ptNames: 11, ptTicks: 8, ptBar: 6, ptTitle: 13 });
    input.words = { ...input.words, title: "x_{H}" };
    const svg = svgOf(input);
    const size = (inner: RegExp) => new Set([...svg.matchAll(/<text [^>]*font-size="([\d.]+)"[^>]*>(.*?)<\/text>/g)].filter((m) => inner.test(m[2])).map((m) => Number(m[1])));
    expect(size(/r\.l\.u\./)).toEqual(new Set([11]));
    expect(size(/^−?[24]$/)).toEqual(new Set([8, 6])); // the axes' numbers and the bar's
    expect(size(/^Intensity$/)).toEqual(new Set([6]));
    expect(size(/^x<tspan/)).toEqual(new Set([13]));
    expect(svg).toMatch(/<tspan dy="[\d.]+" font-size="9\.1">H<\/tspan>/);
  });

  it.each(['</text><script>alert("1")</script>', '*</text><script>alert("1")</script>*', 'x_{</text><script>alert("1")</script>}'])("lets nothing typed out of its place: %s", (title) => {
    const input = inputOf({ fontFamily: "x\" onload='alert(1)' <b>" });
    input.words = { ...input.words, title };
    const svg = svgOf(input);
    expect(svg).not.toContain("<script");
    expect(svg).not.toContain("<b>");
    expect(svg).not.toMatch(/ onload=/);
  });

  it("is opaque white unless transparent, and the PNG follows the dpi", () => {
    expect(svgOf(inputOf())).toContain('<rect id="nf-background"');
    expect(svgOf(inputOf({ transparent: true }))).not.toContain("nf-background");
    const l = layoutFigure(inputOf({ shape: "4:3" }));
    expect(pngSize(l, 300)).toEqual([Math.round((8.9 / 2.54) * 300), Math.round((8.9 / 2.54) * 225)]);
  });
});

describe("the ticks", () => {
  const strokes = (style: Partial<FigureStyle>) => /id="nf-ticks" fill="none" stroke="([^"]+)"/.exec(svgOf(inputOf(style)))?.[1];
  it("inward ones stand out on the map, outward ones are black", () => {
    expect(strokes({ ticks: "in", mapHkl: "inferno" })).toBe("#ffffff");
    expect(strokes({ ticks: "in", mapHkl: "gray", reverse: true })).toBe("#101218");
    expect(strokes({ ticks: "out", mapHkl: "inferno" })).toBe("#000000");
    expect(strokes({ ticks: "in", tickColour: "#ff0000" })).toBe("#ff0000");
  });
  it("inward ones stay in the panel and outward ones out of it, on every side", () => {
    for (const ticks of ["in", "out"] as const) for (const frame of ["cell", "rect"] as const) {
      const input = inputOf({ ticks, frame, tickTop: true, tickRight: true });
      const l = layoutFigure(input);
      const svg = svgOf(input, l);
      const marks = [.../<g id="nf-ticks"[^>]*>(.*?)<\/g>/.exec(svg)![1].matchAll(/x1="([^"]+)" y1="([^"]+)" x2="([^"]+)" y2="([^"]+)"/g)].map((m) => m.slice(1).map(Number));
      expect(marks).toHaveLength(l.xTicks.length + l.yTicks.length + l.topTicks.length + l.rightTicks.length);
      // A tick at a corner runs along the other edge; the rest are clear of the edges.
      const c = l.corners;
      const nearCorner = (x: number, y: number) => c.some((p) => Math.hypot(p[0] - x, p[1] - y) < input.style.tickLength * 2);
      const clear = marks.filter(([x, y]) => !nearCorner(x, y));
      expect(clear.length).toBeGreaterThan(10);
      for (const [, , x2, y2] of clear) expect(insidePanel(l, x2, y2)).toBe(ticks === "in");
    }
  });
});

// Every setting of a figure's look and layout, with another value: a setting
// that changes nothing on the figure is a control that does nothing. A new
// setting without a line here does not compile.
type Probe<K extends keyof FigureStyle> = { to: FigureStyle[K]; with?: Partial<FigureStyle> } | { not: string };
const PROBES: { [K in keyof FigureStyle]: Probe<K> } = {
  mapHkl: { to: "viridis" },
  mapDpdf: { not: "the same table lookup, for the other kind of volume (useFigure.ts)" },
  reverse: { to: true },
  saturation: { to: 0.4 },
  scale: { not: "goes into the colour mapping the layout is given (useFigure.ts; ticks.test.ts)" },
  smooth: { to: true },
  noData: { not: "goes into the raster (raster.test.ts)" },
  bar: { to: "bottom" },
  barWidth: { to: 14 },
  barLength: { to: 0.5 },
  barTicks: { to: false },
  barName: { to: false },
  grid: { to: "lattice" },
  gridEvery: { to: 3, with: { grid: "lattice" } },
  gridLine: { to: "dotted", with: { grid: "lattice" } },
  gridWidth: { to: 1.5, with: { grid: "lattice" } },
  gridColour: { to: "#00ff00", with: { grid: "lattice" } },
  gridOpacity: { to: 0.3, with: { grid: "lattice" } },
  frame: { to: "rect" },
  trueAngle: { not: "sets the geometry the layout is given (geometry.test.ts)" },
  frameWidth: { to: 2 },
  ticks: { to: "out" },
  tickTop: { to: false },
  tickRight: { to: true },
  tickColour: { to: "#00ff00" },
  tickLength: { to: 6 },
  minorTicks: { to: true },
  tickNumbers: { to: false },
  axisNames: { to: false },
  fontFamily: { to: "Georgia" },
  fontWeight: { to: 700 },
  ptNames: { to: 12 },
  ptTicks: { to: 12 },
  ptBar: { to: 12 },
  ptTitle: { to: 12 },
  boldNames: { to: true },
  italicNames: { to: true },
  boldTicks: { to: true },
  italicTicks: { to: true },
  boldBar: { to: true },
  italicBar: { to: true },
  boldTitle: { to: true },
  italicTitle: { to: true },
  boldLetter: { to: false },
  italicLetter: { to: true },
  cutTitle: { not: "sets the automatic words (useFigure.test.ts)" },
  canvas: { to: "frame" },
  unit: { to: "in" },
  width: { to: 5 },
  height: { to: 12, with: { shape: "free" } },
  shape: { to: "1:1" },
  portrait: { to: true, with: { shape: "4:3" } },
  margins: { to: [20, 20, 20, 20] },
  rulers: { not: "on the page only" },
  transparent: { to: true },
  dpi: { not: "the PNG's pixels (above)" },
  journal: { not: "a record of the template chosen; it sets the width and the text sizes" },
  part: { not: "as journal" },
};

describe("every setting changes the figure", () => {
  for (const [key, probe] of Object.entries(PROBES)) {
    if ("not" in probe) continue;
    it(key, () => {
      const base = { ...DEFAULT_STYLE, ...probe.with };
      expect(svgOf(inputOf({ ...base, [key]: probe.to }))).not.toBe(svgOf(inputOf(base)));
    });
  }
});
