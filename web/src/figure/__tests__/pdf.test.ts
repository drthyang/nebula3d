import { describe, expect, it } from "vitest";

import { COLORMAPS } from "../../colormaps/luts";
import { adjustLut } from "../colour";
import { layoutFigure, type FigureLayout, type LayoutInput } from "../layout";
import { coreFamily, unitSquareMatrix } from "../pdf";
import type { Matrix } from "../raster";
import { DEFAULT_STYLE, type FigureStyle } from "../style";
import { plainText, RISE, SCRIPT } from "../text";
import { axis, inputOf, pdfOf, sliceOf } from "./fixtures";
import { PROBES } from "./probes";

// A reader of the file the tests write: its objects by the index's offsets, the page's drawing, and its text.

interface Obj {
  dict: string;
  stream: Uint8Array | null;
}

const latin1 = (b: Uint8Array): string => Array.from(b, (c) => String.fromCharCode(c)).join("");

function read(bytes: Uint8Array): { objects: Map<number, Obj>; page: string; content: string } {
  const text = latin1(bytes);
  expect(text.startsWith("%PDF-1.4\n")).toBe(true);
  const xref = Number(/startxref\n(\d+)\n%%EOF\n$/.exec(text)![1]);
  const table = text.slice(xref).split("\n");
  expect(table[0]).toBe("xref");
  const size = Number(/^0 (\d+)$/.exec(table[1])![1]);
  expect(text).toContain(`trailer\n<< /Size ${size} /Root 1 0 R`);
  const objects = new Map<number, Obj>();
  for (let id = 1; id < size; id++) {
    const entry = table[2 + id];
    expect(entry).toMatch(/^\d{10} 00000 n $/);
    const at = Number(entry.slice(0, 10));
    const head = `${id} 0 obj\n`;
    expect(text.slice(at, at + head.length)).toBe(head);
    const body = at + head.length;
    const streamAt = text.indexOf("\nstream\n", body);
    const endAt = text.indexOf("\nendobj\n", body);
    if (streamAt >= 0 && streamAt < endAt) {
      const dict = text.slice(body, streamAt);
      const length = Number(/\/Length (\d+)/.exec(dict)![1]);
      const start = streamAt + "\nstream\n".length;
      expect(text.slice(start + length, start + length + "\nendstream".length)).toBe("\nendstream");
      objects.set(id, { dict, stream: bytes.subarray(start, start + length) });
    } else {
      objects.set(id, { dict: text.slice(body, endAt), stream: null });
    }
  }
  const page = [...objects.values()].find((o) => o.dict.includes("/Type /Page "))!.dict;
  const contents = objects.get(Number(/\/Contents (\d+) 0 R/.exec(page)![1]))!;
  return { objects, page, content: latin1(contents.stream!) };
}

const inflate = async (b: Uint8Array): Promise<Uint8Array> =>
  new Uint8Array(await new Response(new Blob([b as Uint8Array<ArrayBuffer>]).stream().pipeThrough(new DecompressionStream("deflate"))).arrayBuffer());

/** The page's fonts by their resource name: BaseFont, dictionary, and code → character from its ToUnicode map. */
function fontsOf(file: ReturnType<typeof read>): Map<string, { base: string; dict: string; chars: Map<number, string> }> {
  const out = new Map<string, { base: string; dict: string; chars: Map<number, string> }>();
  const res = /\/Font << (.*?) >>/.exec(file.page)?.[1] ?? "";
  for (const [, key, id] of res.matchAll(/\/(F\d+) (\d+) 0 R/g)) {
    const dict = file.objects.get(Number(id))!.dict;
    const cmap = latin1(file.objects.get(Number(/\/ToUnicode (\d+) 0 R/.exec(dict)![1]))!.stream!);
    const chars = new Map<number, string>();
    for (const [, code, u] of cmap.matchAll(/<([0-9A-F]{2})> <([0-9A-F]{4,})>/g)) chars.set(parseInt(code, 16), String.fromCharCode(...u.match(/.{4}/g)!.map((h) => parseInt(h, 16))));
    out.set(key, { base: /\/BaseFont \/(\S+)/.exec(dict)![1], dict, chars });
  }
  return out;
}

interface Shown {
  font: string;
  base: string;
  pt: number;
  tm: number[];
  text: string;
}

/** Every piece of text the page shows, in order. */
function shown(file: ReturnType<typeof read>): Shown[] {
  const fonts = fontsOf(file);
  return [...file.content.matchAll(/\/(F\d+) ([\d.]+) Tf ((?:\S+ ){6})Tm <([0-9a-f]*)> Tj/g)].map(([, key, pt, tm, hex]) => {
    const f = fonts.get(key)!;
    const codes = hex.match(/.{2}/g)!.map((h) => parseInt(h, 16));
    return { font: key, base: f.base, pt: Number(pt), tm: tm.trim().split(" ").map(Number), text: codes.map((c) => f.chars.get(c) ?? "�").join("") };
  });
}

const fileOf = async (style: Partial<FigureStyle> = {}, change?: (input: LayoutInput) => void) => {
  const input = inputOf(style);
  change?.(input);
  const layout = layoutFigure(input);
  const pdf = await pdfOf(input, layout);
  return { input, layout, pdf, file: read(pdf.bytes) };
};

const textOf = (layout: FigureLayout, kind: string) => layout.texts.find((t) => (t as { kind?: string }).kind === kind)!;
const near = (a: number, b: number) => expect(a).toBeCloseTo(b, 2);

describe("the figure as a PDF", () => {
  it("is a file a reader can index: every object starts where the index says", async () => {
    const { file } = await fileOf();
    expect(file.objects.size).toBeGreaterThan(8);
    expect([...file.objects.values()].some((o) => o.dict.includes("/Type /Catalog"))).toBe(true);
  });

  it("is one page of the figure's size on paper, one unit a point", async () => {
    for (const style of [{ width: 8.9, unit: "cm" }, { width: 3.375, unit: "in", shape: "4:3" }] as const) {
      const { layout, file } = await fileOf(style);
      const [, w, h] = /\/MediaBox \[0 0 ([\d.]+) ([\d.]+)\]/.exec(file.page)!;
      near(Number(w), style.unit === "cm" ? (style.width / 2.54) * 72 : style.width * 72);
      near(Number(w), layout.width);
      near(Number(h), layout.height);
    }
  });

  it("letters every line of the layout, in order, as the SVG writes it", async () => {
    const { layout, file } = await fileOf({ tickRight: true, minorTicks: true });
    const expected = layout.texts.map((t) => plainText(t.text).replace(/\s+/g, " ").trim()).join("");
    expect(shown(file).map((s) => s.text).join("")).toBe(expected);
  });

  it.each([
    // The numbers upright, *H*, *K* and *L* italic, the letter (a) bold.
    ["Helvetica", {}, ["Helvetica", "Helvetica-Bold", "Helvetica-Oblique"]],
    ["Avenir", { fontFamily: "Avenir" }, ["Helvetica", "Helvetica-Bold", "Helvetica-Oblique"]],
    ["Georgia", { fontFamily: "Georgia" }, ["Times-Roman", "Times-Bold", "Times-Italic"]],
    ["IBM Plex Serif", { fontFamily: "IBM Plex Serif" }, ["Times-Roman", "Times-Bold", "Times-Italic"]],
    ["Menlo", { fontFamily: "Menlo" }, ["Courier", "Courier-Bold", "Courier-Oblique"]],
    // Bold italic names: all of a name bold and italic; the title's *L* italic still, at its own weight.
    ["bold italic names", { boldNames: true, italicNames: true }, ["Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-BoldOblique"]],
  ] as const)("sets the lettering in the core font nearest %s, and embeds none", async (_, style, bases) => {
    const { file } = await fileOf(style);
    const fonts = [...fontsOf(file).values()];
    expect(new Set(fonts.map((f) => f.base))).toEqual(new Set(bases));
    for (const f of fonts) {
      expect(f.dict).toMatch(/\/Subtype \/Type1 /);
      expect(f.dict).toMatch(/\/FontDescriptor \d+ 0 R/);
      expect(f.dict).not.toMatch(/FontFile/);
    }
    const descriptors = [...file.objects.values()].filter((o) => o.dict.includes("/Type /FontDescriptor"));
    expect(descriptors.every((d) => !/FontFile/.test(d.dict))).toBe(true);
  });

  it("knows its core fonts by name", () => {
    expect(["Helvetica", "Arial", "Helvetica Neue", "Avenir Next", "IBM Plex Sans", "DejaVu Sans Condensed"].map(coreFamily)).toEqual(Array(6).fill("Helvetica"));
    expect(["Times New Roman", "Georgia", "Palatino", "IBM Plex Serif"].map(coreFamily)).toEqual(Array(4).fill("Times"));
    expect(["Menlo", "IBM Plex Mono"].map(coreFamily)).toEqual(["Courier", "Courier"]);
  });

  it("places a line by its anchor, at the core font's widths (Adobe's Helvetica metrics)", async () => {
    const { layout, file } = await fileOf({ barName: false, ptTitle: 10, ptTicks: 9 }, (input) => {
      input.words = { ...input.words, title: "Intensity" };
    });
    const pieces = shown(file);
    // I n t e n s i t y: 278 556 278 556 556 500 222 278 500 = 3724/1000 of the size, centred on the title's x.
    const title = textOf(layout, "Title");
    const t = pieces.find((p) => p.text === "Intensity")!;
    near(t.tm[4], title.x - (3.724 * 10) / 2);
    near(t.tm[5], title.y);
    expect(t.tm.slice(0, 4)).toEqual([1, 0, 0, -1]); // upright on a page drawn y down
    // A number on the left ends at its x: − 2 is 584 + 556 (the minus is not a hyphen's 333).
    const label = layout.texts.find((x) => x.anchor === "end" && x.text === "−2")!;
    const two = pieces.find((p) => p.text === "−2" && Math.abs(p.tm[5] - label.y) < 1e-3)!;
    near(two.tm[4], label.x - (1.14 * 9));
  });

  it("turns a name with the layout's rotation, reading upwards", async () => {
    const { layout, file } = await fileOf({ frame: "rect" });
    const name = layout.texts.find((t) => t.rotate === -90 && t.text === "Intensity")!;
    const p = shown(file).find((s) => s.text === "Intensity")!;
    near(p.tm[0], 0);
    near(p.tm[1], -1); // along the line is up the page
    near(p.tm[2], -1);
    near(p.tm[3], 0);
    near(p.tm[4], name.x);
    near(p.tm[5], name.y + (3.724 * name.pt) / 2); // centred: the start is half its length below
  });

  it("writes a minus, Greek and scripts with the glyphs they are, and says what it has not", async () => {
    const { layout, pdf, file } = await fileOf({ ptTitle: 10 }, (input) => {
      input.words = { ...input.words, title: "Δ*Q* = 0.5 Å^{-1} α ℏ" };
    });
    const pieces = shown(file);
    expect(pieces.map((p) => p.text).join("")).toContain("ΔQ = 0.5 Å−1 α ?");
    expect(pdf.missing).toEqual(["ℏ"]);
    const helvetica = [...fontsOf(file).values()].find((f) => f.base === "Helvetica")!;
    expect(helvetica.dict).toMatch(/\/Differences \[[^\]]*\/Delta/);
    expect(helvetica.dict).toMatch(/\/Differences \[[^\]]*\/Aring/);
    const alpha = pieces.find((p) => p.text === "α")!;
    expect(alpha.base).toBe("Symbol");
    // The superscript: 0.7 of the size, raised RISE of the line's size.
    const title = textOf(layout, "Title");
    const sup = pieces[pieces.findIndex((p) => p.text.endsWith("Å")) + 1];
    expect(sup.text).toBe("−1");
    expect(sup.pt).toBeCloseTo(10 * SCRIPT, 3);
    near(sup.tm[5], title.y - RISE * 10);
  });

  it("slants Symbol's Greek where the lettering is italic, and only there", async () => {
    const { file } = await fileOf({}, (input) => {
      input.words = { ...input.words, title: "α*β*" };
    });
    const [alpha, beta] = shown(file).filter((p) => p.base === "Symbol");
    expect([alpha.text, beta.text]).toEqual(["α", "β"]);
    near(alpha.tm[2], 0); // upright: the matrix's c is sin(0)
    near(beta.tm[2], 0.2); // a 0.2 shear, as an oblique's
  });

  it("lets nothing typed out of its string", async () => {
    const typed = "(a) <b> \\ ) Tj /F1 99 Tf (";
    const { file } = await fileOf({}, (input) => {
      input.words = { ...input.words, title: typed };
    });
    expect(shown(file).map((s) => s.text)).toContain(plainText(typed).replace(/\s+/g, " "));
    expect(file.content).not.toContain("99 Tf");
  });

  it("draws the slice as one image, its pixels the raster's, clipped by the panel", async () => {
    const { file } = await fileOf();
    const im = [...file.objects.values()].find((o) => o.dict.includes("/Subtype /Image"))!;
    expect(im.dict).toMatch(/\/ColorSpace \/DeviceRGB/);
    expect(im.dict).not.toMatch(/SMask|Interpolate/);
    const [, w, h] = /\/Width (\d+) \/Height (\d+)/.exec(im.dict)!.map(Number);
    const rgb = await inflate(im.stream!);
    expect(rgb.length).toBe(w * h * 3);
    // The first pixel is the top left sample's colour: y = 3, x = −4 on the fixture's slice, value 26 of 0..20, the top of inferno.
    const lut = adjustLut(COLORMAPS.inferno, { reverse: false, saturation: 1 });
    expect([...rgb.subarray(0, 3)]).toEqual([lut[255 * 4], lut[255 * 4 + 1], lut[255 * 4 + 2]]);
    expect(file.content).toMatch(/q [^Q]* h W n [-\d. ]+ cm \/Im1 Do Q/);
    const smooth = [...(await fileOf({ smooth: true })).file.objects.values()].find((o) => o.dict.includes("/Subtype /Image"))!;
    expect(smooth.dict).toMatch(/\/Interpolate true/);
  });

  it("leaves no data clear through a soft mask where no colour is given for it", async () => {
    const holed = sliceOf(axis(-4, 4, 41), axis(-3, 3, 31), (x, y) => (Math.abs(x) < 0.3 && Math.abs(y) < 0.3 ? NaN : x + 10 * y));
    const input = inputOf({ noData: null });
    const pdf = await pdfOf(input, layoutFigure(input), holed);
    const file = read(pdf.bytes);
    const images = [...file.objects.values()].filter((o) => o.dict.includes("/Subtype /Image"));
    const mask = images.find((o) => o.dict.includes("/DeviceGray"))!;
    const colour = images.find((o) => o.dict.includes("/DeviceRGB"))!;
    expect(colour.dict).toMatch(/\/SMask \d+ 0 R/);
    const alpha = await inflate(mask.stream!);
    expect(alpha.includes(0)).toBe(true);
    expect(alpha.includes(255)).toBe(true);
    expect(alpha.every((a) => a === 0 || a === 255)).toBe(true);
  });

  it("places the image's unit square where the SVG places its pixels", () => {
    const m: Matrix = [0.7, 0.1, -0.35, 0.6, 40, 12];
    const [w, h] = [30, 20];
    const svg = ([x, y]: [number, number]) => [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]];
    const u = unitSquareMatrix(m, w, h);
    const pdf = ([s, t]: [number, number]) => [u[0] * s + u[2] * t + u[4], u[1] * s + u[3] * t + u[5]];
    // The image's first row is the top of PDF's unit square.
    for (const [unit, pixel] of [[[0, 1], [0, 0]], [[1, 1], [w, 0]], [[0, 0], [0, h]], [[1, 0], [w, h]]] as [[number, number], [number, number]][]) {
      pdf(unit).forEach((v, i) => near(v, svg(pixel)[i]));
    }
  });

  it("is opaque white unless transparent", async () => {
    const { layout, file } = await fileOf();
    expect(file.content).toContain(`1 g 0 0 ${Number(layout.width.toFixed(3))} ${Number(layout.height.toFixed(3))} re f`);
    expect((await fileOf({ transparent: true })).file.content).not.toMatch(/ re f\b/);
  });

  it("strokes each grid line on its own, at the grid's opacity, dashed as the SVG", async () => {
    const { layout, file } = await fileOf({ grid: "lattice", gridLine: "dotted", gridWidth: 0.5, gridOpacity: 0.7 });
    const grid = /q [^\n]* W n \/GS1 gs [^\n]*\n([\s\S]*?)\nQ/.exec(file.content)!;
    expect(grid[0]).toMatch(/\[0 1\.25\] 0 d 1 J/); // dots: no dash, a gap of 2.5 widths, round ends
    expect(grid[1].split("\n").filter((l) => / l S$/.test(l))).toHaveLength(layout.grid.length);
    expect(file.page).toMatch(/\/GS1 << \/Type \/ExtGState \/CA 0\.7 >>/);
  });

  it("fills the colour bar with the colormap's 256 colours, low at the bottom", async () => {
    const { layout, file } = await fileOf({ mapHkl: "viridis", reverse: true });
    const fn = [...file.objects.values()].find((o) => o.dict.includes("/FunctionType 0"))!;
    const lut = adjustLut(COLORMAPS.viridis, { reverse: true, saturation: 1 });
    expect([...fn.stream!]).toEqual(Array.from({ length: 768 }, (_, i) => lut[Math.floor(i / 3) * 4 + (i % 3)]));
    const bar = layout.bar!;
    const coords = /\/Coords \[([^\]]+)\]/.exec(file.page)![1].split(" ").map(Number);
    [bar.x, bar.y + bar.h, bar.x, bar.y].forEach((v, i) => near(coords[i], v));
  });
});

describe("every setting changes the PDF", () => {
  for (const [key, probe] of Object.entries(PROBES)) {
    if ("not" in probe) continue;
    it(key, async () => {
      const base = { ...DEFAULT_STYLE, ...probe.with };
      const [a, b] = await Promise.all([pdfOf(inputOf({ ...base, [key]: probe.to })), pdfOf(inputOf(base))]);
      expect(latin1(a.bytes)).not.toBe(latin1(b.bytes));
    });
  }
});
