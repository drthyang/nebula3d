// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Tsung-Han Yang
//
// From MOTIF (src/ui/App.tsx), by the same author: the fonts offered for the
// lettering, and whether this computer has them. All are fonts of the computer:
// the PNG is drawn from the SVG alone, which cannot use a font the page loads.

import { roughMeasure, type Measure } from "./text";

export const FONT_GROUPS: readonly { label: string; fonts: readonly string[] }[] = [
  { label: "macOS", fonts: ["Avenir", "Avenir Next", "Helvetica Neue", "Helvetica", "Arial", "Gill Sans", "Futura", "Optima", "Verdana", "Times New Roman", "Georgia", "Palatino", "Menlo"] },
  { label: "Google Fonts (free)", fonts: ["Open Sans", "Roboto", "Lato", "Source Sans 3", "Noto Sans", "Inter", "Montserrat"] },
  { label: "IBM Plex (free)", fonts: ["IBM Plex Sans", "IBM Plex Sans Condensed", "IBM Plex Serif", "IBM Plex Mono"] },
  { label: "DejaVu (free)", fonts: ["DejaVu Sans", "DejaVu Sans Condensed"] },
];

export const FONTS: readonly string[] = FONT_GROUPS.flatMap((g) => g.fonts);

/** A font's name with nothing in it that could end a quoted CSS or SVG value. */
export const fontName = (family: string): string => family.replace(/[^A-Za-z0-9 -]/g, "").trim();

const context = (): CanvasRenderingContext2D | null =>
  typeof document === "undefined" ? null : document.createElement("canvas").getContext("2d");

const installed = new Map<string, boolean>();

/**
 * Whether this computer has the font: text set in it is measured against the
 * same text in two generic fonts; a missing one falls back to the generic and
 * measures the same both times.
 */
export function fontInstalled(family: string): boolean {
  const name = fontName(family);
  if (name === "") return true;
  const known = installed.get(name);
  if (known !== undefined) return known;
  const ctx = context();
  if (!ctx) return true;
  const width = (font: string): number => {
    ctx.font = `72px ${font}`;
    return ctx.measureText("abcdefgHIJKLMNOP 0123456789 mmmwwwiii").width;
  };
  const has = ["monospace", "serif"].some((generic) => Math.abs(width(`'${name}', ${generic}`) - width(generic)) > 0.01);
  installed.set(name, has);
  return has;
}

const heights = new Map<string, number>();

/** Height of a capital as a share of the font's size, measured here (0.72 where it cannot be). */
export function capHeight(family: string): number {
  const name = fontName(family);
  const known = heights.get(name);
  if (known !== undefined) return known;
  const ctx = context();
  let h = 0.72;
  if (ctx) {
    ctx.font = `200px '${name}', sans-serif`;
    const m = ctx.measureText("H");
    if (m.actualBoundingBoxAscent > 0) h = m.actualBoundingBoxAscent / 200;
  }
  heights.set(name, h);
  return h;
}

/** Widths of text in this font, as this browser draws it. */
export function measureIn(family: string, weight: number): Measure {
  const ctx = context();
  if (!ctx) return roughMeasure;
  return (text, pt, bold = false) => {
    ctx.font = `${bold ? 700 : weight} 100px '${fontName(family)}', sans-serif`;
    return (ctx.measureText(text).width * pt) / 100;
  };
}
