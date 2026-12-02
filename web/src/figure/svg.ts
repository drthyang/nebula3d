// The figure as an SVG: the one thing shown on the page, saved as SVG, and
// drawn into the PNG. One user unit is one point, so lettering and lines are
// exactly the sizes set. The slice is one image; everything else is vector and
// live text, in named groups, to be edited in Illustrator, Inkscape or Keynote.

import { lutHex } from "./colour";
import { fontName } from "./fonts";
import type { FigureLayout, Line } from "./layout";
import type { Matrix } from "./raster";
import type { FigureStyle } from "./style";
import { escapeXml, parseMarkup, runsToSvg } from "./text";

export interface SvgInput {
  layout: FigureLayout;
  style: FigureStyle;
  /** The colormap as drawn (colour.ts adjustLut). */
  lut: Uint8ClampedArray;
  gridColour: string;
  /** The colour that stands out on the slice, for the ticks drawn over it. */
  overSlice: string;
  /** The slice's image and where its pixels go (raster.ts); null while there is none. */
  image: { href: string; width: number; height: number; matrix: Matrix } | null;
  /** What the figure is, for a reader of the file. */
  description: string;
}

const INK = "#000000";
const n = (v: number): string => String(Number(v.toFixed(3)));
const pair = ([x, y]: readonly [number, number]) => `${n(x)},${n(y)}`;
// Matrix entries may be small (pt per pixel): 6 decimals keep a 2000 px image's far edge to 0.002 pt.
const m6 = (v: number): string => String(Number(v.toFixed(6)));

/** Stops of the colour bar's gradient: every fourth colour of the table, and the last. */
const STOPS = 64;

function dashes(style: FigureStyle): string {
  const w = style.gridWidth;
  if (style.gridLine === "dashed") return ` stroke-dasharray="${n(w * 5)} ${n(w * 3)}"`;
  if (style.gridLine === "dotted") return ` stroke-dasharray="0 ${n(w * 2.5)}" stroke-linecap="round"`;
  return "";
}

const lines = (ls: readonly Line[]): string => ls.map(([x1, y1, x2, y2]) => `<line x1="${n(x1)}" y1="${n(y1)}" x2="${n(x2)}" y2="${n(y2)}"/>`).join("");

/** The size on paper an SVG states, so a drawing program opens it at that size. */
function sizeOf(layout: FigureLayout, style: FigureStyle): string {
  if (style.canvas === "frame") return `width="${n(layout.width)}pt" height="${n(layout.height)}pt"`;
  const per = style.unit === "cm" ? 72 / 2.54 : 72;
  return `width="${n(layout.width / per)}${style.unit}" height="${n(layout.height / per)}${style.unit}"`;
}

export function renderSvg({ layout, style, lut, gridColour, overSlice, image, description }: SvgInput): string {
  const { width, height, corners, bar } = layout;
  const outline = corners.map(pair).join(" ");
  const out: string[] = [];
  out.push(
    `<svg xmlns="http://www.w3.org/2000/svg" ${sizeOf(layout, style)} viewBox="0 0 ${n(width)} ${n(height)}" font-family="'${fontName(style.fontFamily)}', Helvetica, Arial, sans-serif" font-weight="${style.fontWeight}" fill="${INK}">`,
    `<desc>${escapeXml(description)}</desc>`,
    `<defs><clipPath id="nf-panel"><polygon points="${outline}"/></clipPath>`,
  );
  if (bar) {
    const stops = Array.from({ length: STOPS + 1 }, (_, i) => `<stop offset="${n(i / STOPS)}" stop-color="${lutHex(lut, i / STOPS)}"/>`).join("");
    out.push(`<linearGradient id="nf-bar" ${bar.vertical ? 'x1="0" y1="1" x2="0" y2="0"' : 'x1="0" y1="0" x2="1" y2="0"'}>${stops}</linearGradient>`);
  }
  out.push("</defs>");
  if (!style.transparent) out.push(`<rect id="nf-background" width="${n(width)}" height="${n(height)}" fill="#ffffff"/>`);

  // The slice, clipped to the panel. The clip is on the group: the image's own transform would shear it.
  if (image) {
    out.push(
      `<g id="nf-slice" clip-path="url(#nf-panel)"><image href="${image.href}" width="${image.width}" height="${image.height}" preserveAspectRatio="none" transform="matrix(${image.matrix.map(m6).join(" ")})" style="image-rendering:${style.smooth ? "auto" : "pixelated"}"/></g>`,
    );
  }
  if (layout.grid.length) {
    out.push(`<g id="nf-grid" clip-path="url(#nf-panel)"><g fill="none" stroke="${gridColour}" stroke-width="${n(style.gridWidth)}" stroke-opacity="${n(style.gridOpacity)}"${dashes(style)}>${lines(layout.grid)}</g></g>`);
  }

  const inward = style.ticks === "in" ? -1 : 1;
  const tickLine = (t: FigureLayout["xTicks"][number], [dx, dy]: readonly [number, number]): Line => {
    const len = style.tickLength * (t.major ? 1 : 0.6) * inward;
    return [t.at[0], t.at[1], t.at[0] + dx * len, t.at[1] + dy * len];
  };
  const opposite = ([dx, dy]: readonly [number, number]): [number, number] => [-dx, -dy];
  const marks = [
    ...layout.xTicks.map((t) => tickLine(t, layout.outX)),
    ...layout.yTicks.map((t) => tickLine(t, layout.outY)),
    ...layout.topTicks.map((t) => tickLine(t, opposite(layout.outX))),
    ...layout.rightTicks.map((t) => tickLine(t, opposite(layout.outY))),
  ];
  const line = n(style.frameWidth || 0.5);
  const tickColour = style.tickColour ?? (style.ticks === "in" && image ? overSlice : INK);
  if (marks.length) out.push(`<g id="nf-ticks" fill="none" stroke="${tickColour}" stroke-width="${line}">${lines(marks)}</g>`);
  if (style.frameWidth > 0) out.push(`<polygon id="nf-frame" points="${outline}" fill="none" stroke="${INK}" stroke-width="${line}" stroke-linejoin="miter"/>`);

  if (bar) {
    const tick = (at: readonly [number, number]): Line => (bar.vertical ? [at[0], at[1], at[0] - style.barWidth * 0.25, at[1]] : [at[0], at[1], at[0], at[1] - style.barWidth * 0.25]);
    out.push(
      `<g id="nf-colourbar"><rect x="${n(bar.x)}" y="${n(bar.y)}" width="${n(bar.w)}" height="${n(bar.h)}" fill="url(#nf-bar)" stroke="${INK}" stroke-width="${line}"/>`,
      bar.ticks.length ? `<g fill="none" stroke="${INK}" stroke-width="${line}">${lines(bar.ticks.map((t) => tick(t.at)))}</g>` : "",
      "</g>",
    );
  }

  if (layout.texts.length) {
    out.push('<g id="nf-lettering">');
    for (const t of layout.texts) {
      const turn = t.rotate !== 0 ? ` transform="rotate(${n(t.rotate)} ${n(t.x)} ${n(t.y)})"` : "";
      const weight = t.weight ? ` font-weight="${t.weight}"` : "";
      const italic = t.italic ? ' font-style="italic"' : "";
      out.push(`<text x="${n(t.x)}" y="${n(t.y)}" font-size="${n(t.pt)}" text-anchor="${t.anchor}"${weight}${italic}${turn}>${runsToSvg(parseMarkup(t.text), t.pt)}</text>`);
    }
    out.push("</g>");
  }
  out.push("</svg>");
  return out.join("");
}

/** The PNG's pixels at `dpi`. */
export const pngSize = (layout: Pick<FigureLayout, "width" | "height">, dpi: number): [number, number] => [
  Math.round((layout.width / 72) * dpi),
  Math.round((layout.height / 72) * dpi),
];
