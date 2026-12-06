// The figure as a PDF, for LaTeX or a journal: the layout the SVG draws
// (svg.ts), on a page of the figure's size on paper, one unit a point. The
// frame, ticks, grid and colour bar are vector, their marks from marks.ts as the
// SVG's are; the slice is the same one image, placed by the same matrix; the
// lettering is text. It is set in the PDF's core fonts: Helvetica, Times or
// Courier, whichever is nearest the font chosen, with Symbol for the Greek they
// lack. Every PDF reader has these fonts, so none is embedded (as matplotlib's
// pdf.use14corefonts), and they are the fonts journals ask for; the font itself
// is the SVG's. A PDF of this kind is a few objects and an index of where each
// starts, so it is written here, with no library.

import { DESCRIPTORS, LATIN_GLYPHS, LATIN_WIDTHS, SYMBOL_GLYPHS } from "./coreFonts";
import type { FigureLayout, Line, Placed } from "./layout";
import { barMarks, gridDashes, INK, lineWidth, tickColour, tickMarks } from "./marks";
import type { Matrix } from "./raster";
import type { FigureStyle } from "./style";
import { DROP, parseMarkup, RISE, SCRIPT } from "./text";

export interface PdfInput {
  layout: FigureLayout;
  style: FigureStyle;
  /** The colormap as drawn (colour.ts adjustLut). */
  lut: Uint8ClampedArray;
  gridColour: string;
  /** The colour that stands out on the slice, for the ticks drawn over it. */
  overSlice: string;
  /** The slice's image, as the SVG's (raster.ts), and where its pixels go; null while there is none. */
  image: { rgba: Uint8ClampedArray; width: number; height: number; matrix: Matrix } | null;
  /** What the figure is, for a reader of the file. */
  description: string;
}

export interface PdfFile {
  bytes: Uint8Array<ArrayBuffer>;
  /** The core font the lettering is set in. */
  font: CoreFamily;
  /** Characters no core font has, written as "?". */
  missing: string[];
}

export type CoreFamily = "Helvetica" | "Times" | "Courier";

/** The core font nearest a font: Courier for a monospaced one, Times for a serif, Helvetica for the rest. */
export function coreFamily(family: string): CoreFamily {
  const f = family.toLowerCase();
  if (/mono|menlo|courier|consol/.test(f)) return "Courier";
  if ((/serif/.test(f) && !/sans/.test(f)) || /times|georgia|palatino|garamond|baskerville|cambria/.test(f)) return "Times";
  return "Helvetica";
}

/** The core font's PostScript name, bold or italic. */
export function coreName(family: CoreFamily, bold: boolean, italic: boolean): string {
  if (family === "Times") return `Times-${bold ? (italic ? "BoldItalic" : "Bold") : italic ? "Italic" : "Roman"}`;
  return family + (bold ? (italic ? "-BoldOblique" : "-Bold") : italic ? "-Oblique" : "");
}

// ---------------------------------------------------------------------------
// Glyphs

const LATIN = new Map<string, number>(); // a character → its glyph in LATIN_GLYPHS
LATIN_GLYPHS.forEach(([, chars], i) => {
  for (const c of chars) if (!LATIN.has(c)) LATIN.set(c, i);
});
const SYMBOL = new Map<string, readonly [string, number, number]>(); // a character → Symbol's name, code, width
for (const [name, code, width, chars] of SYMBOL_GLYPHS) for (const c of chars) if (!SYMBOL.has(c)) SYMBOL.set(c, [name, code, width]);

/** A Latin glyph's advance in 1/1000 of the size. */
function latinWidth(base: string, glyph: number): number {
  if (base.startsWith("Courier")) return 600;
  const upright = base.replace(/-?Oblique$/, ""); // oblique Helvetica is as wide as upright
  return LATIN_WIDTHS[upright as keyof typeof LATIN_WIDTHS][glyph];
}

/** Codes a Latin font gives the glyphs that are not printable ASCII (which keep their own). */
const SPARE = [...Array.from({ length: 128 }, (_, i) => 128 + i), ...Array.from({ length: 31 }, (_, i) => 1 + i), 127];

/** One font of the page: a core font and the codes given to the glyphs used. */
interface Font {
  key: string; // its name in the page's resources
  base: string;
  symbol: boolean;
  codes: Map<string, number>; // glyph name → code
  names: Map<number, string>; // code → glyph name
  widths: Map<number, number>;
  unicode: Map<number, string>; // code → the character written
}

class Fonts {
  readonly list: Font[] = [];
  readonly missing = new Set<string>();

  private font(base: string, symbol: boolean, room: (f: Font) => boolean): Font {
    const found = this.list.find((f) => f.base === base && room(f));
    if (found) return found;
    const f: Font = { key: `F${this.list.length + 1}`, base, symbol, codes: new Map(), names: new Map(), widths: new Map(), unicode: new Map() };
    this.list.push(f);
    return f;
  }

  /** The font and code a character is written with, and its advance in 1/1000 of the size. */
  glyph(c: string, base: string): { font: Font; code: number; width: number } {
    const latin = LATIN.get(c);
    if (latin !== undefined) {
      const name = LATIN_GLYPHS[latin][0];
      const own = c.length === 1 && c >= " " && c <= "~" ? c.charCodeAt(0) : -1;
      const font = this.font(base, false, (f) => f.codes.has(name) || (own >= 0 && !f.names.has(own)) || SPARE.some((k) => !f.names.has(k)));
      let code = font.codes.get(name);
      if (code === undefined) {
        code = own >= 0 && !font.names.has(own) ? own : SPARE.find((k) => !font.names.has(k))!;
        font.codes.set(name, code);
        font.names.set(code, name);
        font.widths.set(code, latinWidth(base, latin));
        font.unicode.set(code, c);
      }
      return { font, code, width: font.widths.get(code)! };
    }
    const sym = SYMBOL.get(c);
    if (sym) {
      const [name, code, width] = sym;
      const font = this.font("Symbol", true, () => true);
      if (!font.names.has(code)) {
        font.codes.set(name, code);
        font.names.set(code, name);
        font.widths.set(code, width);
        font.unicode.set(code, c);
      }
      return { font, code, width };
    }
    this.missing.add(c);
    return this.glyph("?", base);
  }
}

// ---------------------------------------------------------------------------
// The page's drawing

const n = (v: number): string => String(Number(v.toFixed(3)));
const n6 = (v: number): string => String(Number(v.toFixed(6)));
const rgb = (hex: string): string => {
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
  return m ? m.slice(1).map((h) => n(parseInt(h, 16) / 255)).join(" ") : "0 0 0";
};
const path = (points: readonly (readonly [number, number])[]): string =>
  points.map(([x, y], i) => `${n(x)} ${n(y)} ${i === 0 ? "m" : "l"}`).join(" ") + " h";
const segment = ([x1, y1, x2, y2]: Line): string => `${n(x1)} ${n(y1)} m ${n(x2)} ${n(y2)} l`;

/** A run of text in one font, size and baseline. */
interface Piece {
  font: Font;
  codes: number[];
  pt: number;
  rise: number; // pt above the line's baseline
  slant: number; // a synthetic oblique, for Symbol's Greek in italic lettering
  at: number; // pt along the baseline from the text's start
}

/** A line of lettering, its spaces as the SVG draws them: none at either end, one for many. */
function pieces(t: Placed, style: FigureStyle, fonts: Fonts): { pieces: Piece[]; width: number } {
  const bold = (t.weight ?? style.fontWeight) >= 600;
  const family = coreFamily(style.fontFamily);
  const out: Piece[] = [];
  let at = 0;
  let space = true; // the last character written was a space, or there is none yet
  for (const run of parseMarkup(t.text)) {
    const italic = Boolean(t.italic) || run.italic;
    const pt = run.shift === 0 ? t.pt : t.pt * SCRIPT;
    const rise = run.shift < 0 ? -DROP * t.pt : run.shift > 0 ? RISE * t.pt : 0;
    const base = coreName(family, bold, italic);
    for (let c of run.text) {
      if (/[ \t\n\r]/.test(c)) {
        if (space) continue;
        c = " ";
      }
      space = c === " ";
      const g = fonts.glyph(c, base);
      const slant = g.font.symbol && italic ? 0.2 : 0;
      const last = out[out.length - 1];
      if (last && last.font === g.font && last.pt === pt && last.rise === rise && last.slant === slant) last.codes.push(g.code);
      else out.push({ font: g.font, codes: [g.code], pt, rise, slant, at });
      // advance (pt) = width·pt/1000: a core font's widths are in 1/1000 of the font size
      at += (g.width * pt) / 1000;
    }
  }
  // A space at the end is not drawn, and takes no room.
  const last = out[out.length - 1];
  if (last && last.codes.length && last.font.names.get(last.codes[last.codes.length - 1]) === "space") {
    at -= (last.font.widths.get(last.codes.pop()!)! * last.pt) / 1000;
    if (!last.codes.length) out.pop();
  }
  return { pieces: out, width: at };
}

/** The operators that write one line of lettering. The page is y down, so each piece's matrix turns its glyphs upright. */
function lettering(t: Placed, style: FigureStyle, fonts: Fonts): string {
  const { pieces: ps, width } = pieces(t, style, fonts);
  if (!ps.length) return "";
  const a = (t.rotate * Math.PI) / 180;
  const cos = Math.cos(a), sin = Math.sin(a);
  const back = t.anchor === "middle" ? width / 2 : t.anchor === "end" ? width : 0;
  return ps
    .map((p) => {
      // Along the baseline by `at - back`, up by `rise`; in the page's y-down space, turned by the rotation.
      const u = p.at - back, v = -p.rise;
      const x = t.x + cos * u - sin * v, y = t.y + sin * u + cos * v;
      // Text matrix [a b c d e f]: glyph x → (cos, sin), along the baseline; glyph y →
      // (sin, −cos) + slant·(cos, sin): up on the y-down page, sheared along the baseline
      const tm = [cos, sin, p.slant * cos + sin, p.slant * sin - cos, x, y].map(n6).join(" ");
      const hex = p.codes.map((c) => c.toString(16).padStart(2, "0")).join("");
      return `/${p.font.key} ${n(p.pt)} Tf ${tm} Tm <${hex}> Tj`;
    })
    .join("\n");
}

/** The image's matrix for PDF's unit square (its first row at the top), from the SVG's for its pixels. */
export function unitSquareMatrix([a, b, c, d, e, f]: Matrix, width: number, height: number): Matrix {
  // The SVG's matrix: x = a·i + c·j + e, y = b·i + d·j + f for pixel (i, j). PDF's unit square
  // (s, t), t up, holds the image with i = s·width, j = (1 − t)·height: substitute
  return [a * width, b * width, -c * height, -d * height, c * height + e, d * height + f];
}

// ---------------------------------------------------------------------------
// The file

const ascii = (s: string): Uint8Array<ArrayBuffer> => {
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c > 0x7e) throw new Error("A PDF object's text must be ASCII.");
    out[i] = c;
  }
  return out;
};

/** A text string of the Info dictionary: UTF-16, as hex. */
const textString = (s: string): string =>
  "<FEFF" + Array.from({ length: s.length }, (_, i) => s.charCodeAt(i).toString(16).padStart(4, "0").toUpperCase()).join("") + ">";

/** The bytes compressed for FlateDecode (zlib), or null where the browser cannot. */
async function deflate(bytes: Uint8Array<ArrayBuffer>): Promise<Uint8Array<ArrayBuffer> | null> {
  if (typeof CompressionStream === "undefined") return null;
  const stream = new Blob([bytes]).stream().pipeThrough(new CompressionStream("deflate"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

async function streamOf(entries: string, bytes: Uint8Array<ArrayBuffer>): Promise<{ dict: string; stream: Uint8Array }> {
  const packed = await deflate(bytes);
  return packed ? { dict: `${entries} /Filter /FlateDecode`, stream: packed } : { dict: entries, stream: bytes };
}

class Writer {
  private objects: { dict: string; stream?: Uint8Array }[] = [];
  /** A number for an object written later with `set`. */
  reserve(): number {
    this.objects.push({ dict: "null" });
    return this.objects.length;
  }
  set(id: number, dict: string, stream?: Uint8Array): number {
    this.objects[id - 1] = { dict: stream ? `<< ${dict} /Length ${stream.length} >>` : dict, stream };
    return id;
  }
  add(dict: string, stream?: Uint8Array): number {
    return this.set(this.reserve(), dict, stream);
  }
  bytes(root: number, info: number): Uint8Array<ArrayBuffer> {
    const parts: Uint8Array[] = [new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31, 0x2e, 0x34, 0x0a, 0x25, 0xe2, 0xe3, 0xcf, 0xd3, 0x0a])]; // %PDF-1.4, and a line of high bytes
    let at = parts[0].length;
    const offsets: number[] = [];
    const put = (b: Uint8Array) => {
      parts.push(b);
      at += b.length;
    };
    this.objects.forEach((o, i) => {
      offsets.push(at);
      put(ascii(`${i + 1} 0 obj\n${o.dict}\n`));
      if (o.stream) {
        put(ascii("stream\n"));
        put(o.stream);
        put(ascii("\nendstream\n"));
      }
      put(ascii("endobj\n"));
    });
    const xref = at;
    const size = this.objects.length + 1;
    put(ascii(`xref\n0 ${size}\n0000000000 65535 f \n${offsets.map((o) => `${String(o).padStart(10, "0")} 00000 n \n`).join("")}`));
    put(ascii(`trailer\n<< /Size ${size} /Root ${root} 0 R /Info ${info} 0 R >>\nstartxref\n${xref}\n%%EOF\n`));
    const out = new Uint8Array(at);
    let k = 0;
    for (const p of parts) {
      out.set(p, k);
      k += p.length;
    }
    return out;
  }
}

/** A font's ToUnicode map: each code to the character written with it, so the text can be searched and copied. */
function toUnicode(font: Font): string {
  const hex4 = (s: string) => Array.from({ length: s.length }, (_, i) => s.charCodeAt(i).toString(16).padStart(4, "0").toUpperCase()).join("");
  const pairs = [...font.unicode].sort((a, b) => a[0] - b[0]).map(([code, c]) => `<${code.toString(16).padStart(2, "0").toUpperCase()}> <${hex4(c)}>`);
  const blocks: string[] = [];
  for (let i = 0; i < pairs.length; i += 100) blocks.push(`${Math.min(100, pairs.length - i)} beginbfchar\n${pairs.slice(i, i + 100).join("\n")}\nendbfchar`);
  return [
    "/CIDInit /ProcSet findresource begin 12 dict begin begincmap",
    "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
    "/CMapName /Adobe-Identity-UCS def /CMapType 2 def",
    "1 begincodespacerange <00> <FF> endcodespacerange",
    ...blocks,
    "endcmap CMapName currentdict /CMap defineresource pop end end",
  ].join("\n");
}

export async function renderPdf({ layout, style, lut, gridColour, overSlice, image, description }: PdfInput): Promise<PdfFile> {
  const { width, height, corners, bar } = layout;
  const w = new Writer();
  const catalog = w.reserve();
  const pages = w.reserve();
  const page = w.reserve();
  const fonts = new Fonts();
  const xobjects: string[] = [];
  const states: string[] = [];
  const shadings: string[] = [];
  const ops: string[] = [
    // y down and one unit a point, as the SVG; the SVG's miter limit.
    `1 0 0 -1 0 ${n(height)} cm 4 M`,
  ];
  const outline = path(corners);

  if (!style.transparent) ops.push(`1 g 0 0 ${n(width)} ${n(height)} re f`);

  if (image) {
    const pixels = image.width * image.height;
    const rgbBytes = new Uint8Array(pixels * 3);
    const alpha = new Uint8Array(pixels);
    let clear = false;
    for (let i = 0; i < pixels; i++) {
      rgbBytes[i * 3] = image.rgba[i * 4];
      rgbBytes[i * 3 + 1] = image.rgba[i * 4 + 1];
      rgbBytes[i * 3 + 2] = image.rgba[i * 4 + 2];
      alpha[i] = image.rgba[i * 4 + 3];
      if (alpha[i] !== 255) clear = true;
    }
    const size = `/Type /XObject /Subtype /Image /Width ${image.width} /Height ${image.height} /BitsPerComponent 8`;
    const smooth = style.smooth ? " /Interpolate true" : "";
    let mask = "";
    if (clear) {
      const s = await streamOf(`${size} /ColorSpace /DeviceGray${smooth}`, alpha);
      mask = ` /SMask ${w.add(s.dict, s.stream)} 0 R`;
    }
    const s = await streamOf(`${size} /ColorSpace /DeviceRGB${smooth}${mask}`, rgbBytes);
    xobjects.push(`/Im1 ${w.add(s.dict, s.stream)} 0 R`);
    // Clipped by the panel, as the SVG's group is: the image's own matrix would shear the clip.
    ops.push(`q ${outline} W n ${unitSquareMatrix(image.matrix, image.width, image.height).map(n6).join(" ")} cm /Im1 Do Q`);
  }

  if (layout.grid.length) {
    states.push(`/GS1 << /Type /ExtGState /CA ${n(style.gridOpacity)} >>`);
    const d = gridDashes(style);
    const dash = d ? ` [${d.dash.map(n).join(" ")}] 0 d${d.round ? " 1 J" : ""}` : "";
    // Each line stroked on its own, as each of the SVG's: where two cross, both show.
    ops.push(`q ${outline} W n /GS1 gs ${rgb(gridColour)} RG ${n(style.gridWidth)} w${dash}`, ...layout.grid.map((l) => `${segment(l)} S`), "Q");
  }

  const line = n(lineWidth(style));
  const marks = tickMarks(layout, style);
  if (marks.length) ops.push(`q ${rgb(tickColour(style, image !== null, overSlice))} RG ${line} w`, ...marks.map(segment), "S Q");
  if (style.frameWidth > 0) ops.push(`q ${rgb(INK)} RG ${line} w 0 j ${outline} S Q`);

  if (bar) {
    // The colour bar: the colormap's 256 colours as a sampled function, low to high, bottom to top or left to right.
    const samples = new Uint8Array(256 * 3);
    for (let i = 0; i < 256; i++) samples.set([lut[i * 4], lut[i * 4 + 1], lut[i * 4 + 2]], i * 3);
    const fn = w.add("/FunctionType 0 /Domain [0 1] /Range [0 1 0 1 0 1] /Size [256] /BitsPerSample 8", samples);
    const axis = bar.vertical ? [bar.x, bar.y + bar.h, bar.x, bar.y] : [bar.x, bar.y, bar.x + bar.w, bar.y];
    shadings.push(`/Sh1 << /ShadingType 2 /ColorSpace /DeviceRGB /Coords [${axis.map(n).join(" ")}] /Function ${fn} 0 R /Extend [true true] >>`);
    const rect = `${n(bar.x)} ${n(bar.y)} ${n(bar.w)} ${n(bar.h)} re`;
    ops.push(`q ${rect} W n /Sh1 sh Q`, `q ${rgb(INK)} RG ${line} w ${rect} S`, ...barMarks(bar, style).map(segment), bar.ticks.length ? "S Q" : "Q");
  }

  const text = layout.texts.map((t) => lettering(t, style, fonts)).filter(Boolean);
  if (text.length) ops.push(`BT ${rgb(INK)} rg`, ...text, "ET");

  const fontRefs = fonts.list.map((f) => {
    const codes = [...f.names.keys()].sort((a, b) => a - b);
    const first = codes[0], last = codes[codes.length - 1];
    const widths = Array.from({ length: last - first + 1 }, (_, i) => f.widths.get(first + i) ?? 0).join(" ");
    const encoding = f.symbol ? "" : ` /Encoding << /Type /Encoding /Differences [${codes.map((c) => `${c} /${f.names.get(c)}`).join(" ")}] >>`;
    const cmap = w.add("", ascii(toUnicode(f)));
    // A descriptor, which PDF 2.0 asks of every font: a reader without the font picks a stand-in by it.
    const d = DESCRIPTORS[f.base];
    const flags = (d.fixed ? 1 : 0) | (f.base.startsWith("Times") ? 2 : 0) | (f.symbol ? 4 : 32) | (d.italicAngle !== 0 ? 64 : 0) | (d.bold ? 1 << 18 : 0);
    const descriptor = w.add(
      `<< /Type /FontDescriptor /FontName /${f.base} /Flags ${flags} /FontBBox [${d.bbox.join(" ")}] /ItalicAngle ${d.italicAngle} /Ascent ${d.ascent} /Descent ${d.descent} /CapHeight ${d.capHeight} /XHeight ${d.xHeight} /StemV ${d.stemV} >>`,
    );
    return `/${f.key} ${w.add(`<< /Type /Font /Subtype /Type1 /BaseFont /${f.base}${encoding} /FirstChar ${first} /LastChar ${last} /Widths [${widths}] /FontDescriptor ${descriptor} 0 R /ToUnicode ${cmap} 0 R >>`)} 0 R`;
  });

  const contents = w.add("", ascii(ops.join("\n") + "\n"));
  const group = (name: string, items: string[]) => (items.length ? ` /${name} << ${items.join(" ")} >>` : "");
  const resources = `<< /ProcSet [/PDF /Text /ImageB /ImageC]${group("Font", fontRefs)}${group("XObject", xobjects)}${group("ExtGState", states)}${group("Shading", shadings)} >>`;
  w.set(page, `<< /Type /Page /Parent ${pages} 0 R /MediaBox [0 0 ${n(width)} ${n(height)}] /Resources ${resources} /Contents ${contents} 0 R >>`);
  w.set(pages, `<< /Type /Pages /Kids [${page} 0 R] /Count 1 >>`);
  w.set(catalog, `<< /Type /Catalog /Pages ${pages} 0 R >>`);
  const info = w.add(`<< /Producer (NEBULA3D) /Creator (NEBULA3D Figure production) /Subject ${textString(description)} >>`);
  return { bytes: w.bytes(catalog, info), font: coreFamily(style.fontFamily), missing: [...fonts.missing] };
}
