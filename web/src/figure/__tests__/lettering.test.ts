// Bold and italic, for each kind of lettering on its own.

import { describe, expect, it } from "vitest";

import { boundsOf } from "../geometry";
import { layoutFigure } from "../layout";
import { DEFAULT_STYLE, letteringOf, type FigureStyle, type Lettering } from "../style";
import { lineWidth, roughMeasure } from "../text";
import { inputOf, svgOf } from "./fixtures";

// Each kind at a size of its own, so a line's size says its kind (the letter shares the title's size: its words tell it).
const SIZES: Partial<FigureStyle> = { ptNames: 10, ptTicks: 9, ptBar: 8, ptTitle: 11 };
const KINDS: Lettering[] = ["Names", "Ticks", "Bar", "Title", "Letter"];

/** Each <text> of the SVG: its kind, and whether it is set bold and italic. */
function texts(svg: string): { text: string; kind: Lettering; bold: boolean; italic: boolean }[] {
  return [...svg.matchAll(/<text ([^>]*)>(.*?)<\/text>/g)].map((m) => {
    const size = Number(/font-size="([\d.]+)"/.exec(m[1])![1]);
    const text = m[2].replace(/<\/?tspan[^>]*>/g, "");
    const kind: Lettering = text === "(a)" ? "Letter" : ({ 10: "Names", 9: "Ticks", 8: "Bar", 11: "Title" } as const)[size as 10 | 9 | 8 | 11];
    return { text, kind, bold: /font-weight="700"/.test(m[1]), italic: /font-style="italic"/.test(m[1]) };
  });
}

describe("each kind of lettering", () => {
  it("is regular and upright by default, the panel letter bold; every kind is on the figure", () => {
    const all = texts(svgOf(inputOf(SIZES)));
    expect(new Set(all.map((t) => t.kind))).toEqual(new Set(KINDS));
    for (const t of all) expect([t.bold, t.italic], `${t.kind}: ${t.text}`).toEqual([t.kind === "Letter", false]);
  });

  it.each(KINDS)("%s: bold and italic set it alone", (kind) => {
    const style: Partial<FigureStyle> = { ...SIZES, [`bold${kind}`]: true, [`italic${kind}`]: true, boldLetter: kind === "Letter" };
    const all = texts(svgOf(inputOf(style)));
    expect(all.some((t) => t.kind === kind)).toBe(true);
    for (const t of all) expect([t.bold, t.italic], `${t.kind}: ${t.text}`).toEqual(t.kind === kind ? [true, true] : [false, false]);
  });

  it("bold is 700 whatever the figure's weight, and off it is the figure's own", () => {
    expect(letteringOf({ ...DEFAULT_STYLE, fontWeight: 500, boldTicks: true }, "Ticks")).toEqual({ weight: 700 });
    expect(letteringOf({ ...DEFAULT_STYLE, fontWeight: 500 }, "Ticks")).toEqual({});
    expect(svgOf(inputOf({ fontWeight: 500 }))).toMatch(/^<svg [^>]*font-weight="500"/);
  });

  it("an italic name keeps its italic letters italic, its markup still read", () => {
    const svg = svgOf(inputOf({ italicNames: true }));
    expect(svg).toMatch(/<text [^>]*font-style="italic"[^>]*><tspan font-style="italic">H<\/tspan> \(r\.l\.u\.\)<\/text>/);
  });
});

describe("bold takes the room it needs", () => {
  it("bold numbers are measured bold: the margin beside them grows, and every line stays on the canvas", () => {
    const plain = layoutFigure(inputOf({ shape: "4:3" }));
    const bold = layoutFigure(inputOf({ shape: "4:3", boldTicks: true, boldNames: true, boldBar: true }));
    expect(boundsOf(bold.corners).x0).toBeGreaterThan(boundsOf(plain.corners).x0);
    for (const t of bold.texts.filter((t) => t.weight === 700 && t.rotate === 0)) {
      const w = lineWidth(t.text, t.pt, roughMeasure, true);
      const x0 = t.anchor === "start" ? t.x : t.anchor === "middle" ? t.x - w / 2 : t.x - w;
      expect(x0).toBeGreaterThanOrEqual(-0.01);
      expect(x0 + w).toBeLessThanOrEqual(bold.width + 0.01);
    }
  });

  it("a rough bold width is wider than a regular one", () => {
    expect(roughMeasure("12345", 10, true)).toBeGreaterThan(roughMeasure("12345", 10));
  });
});
