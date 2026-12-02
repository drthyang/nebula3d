// A figure's lettering: a line of text with a little markup, and its width.
//
//   *H* (r.l.u.)     italic between stars
//   x_{H}, x_H       a subscript: one character, or what the braces hold
//   Å^{-1}           a superscript; a hyphen before a digit is a minus sign
//   \* \_ \^ \\      the character itself
//
// The text stays live text in the SVG: each run is a tspan, sub- and
// superscripts moved by dy (baseline-shift is not drawn by every program).

export interface Run {
  text: string;
  italic: boolean;
  shift: -1 | 0 | 1; // −1 subscript, +1 superscript
}

/** Size of a sub- or superscript, as a share of its line's. */
export const SCRIPT = 0.7;
/** How far a subscript is lowered, and a superscript raised, per pt of the line. */
export const DROP = 0.22;
export const RISE = 0.36;

export function parseMarkup(source: string): Run[] {
  const runs: Run[] = [];
  let italic = false;
  const push = (text: string, shift: Run["shift"], it = italic) => {
    if (text === "") return;
    const last = runs[runs.length - 1];
    if (last && last.italic === it && last.shift === shift) last.text += text;
    else runs.push({ text, italic: it, shift });
  };
  for (let i = 0; i < source.length; i++) {
    const c = source[i];
    if (c === "\\" && i + 1 < source.length) {
      push(source[++i], 0);
    } else if (c === "*" && (italic || source.indexOf("*", i + 1) > i)) {
      italic = !italic; // a star without a partner is a star
    } else if ((c === "_" || c === "^") && i + 1 < source.length && source[i + 1] !== " ") {
      const shift = c === "_" ? -1 : 1;
      const close = source[i + 1] === "{" ? source.indexOf("}", i + 2) : -1;
      const body = close > 0 ? source.slice(i + 2, close) : source[i + 1];
      i = close > 0 ? close : i + 1;
      push(body.replace(/-(?=\d)/g, "−"), shift);
    } else {
      push(c, 0);
    }
  }
  return runs;
}

/** The text without its markup. */
export const plainText = (source: string): string => parseMarkup(source).map((r) => r.text).join("");

export const escapeXml = (s: string): string =>
  s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;")
    // eslint-disable-next-line no-control-regex
    .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, "");

const num = (v: number): string => String(Number(v.toFixed(3)));

/** The runs as tspans at `pt`, the baseline put back after each script. */
export function runsToSvg(runs: readonly Run[], pt: number): string {
  let at = 0; // the baseline's shift where the pen is
  return runs
    .map((r) => {
      const to = r.shift < 0 ? DROP * pt : r.shift > 0 ? -RISE * pt : 0;
      const dy = to - at;
      at = to;
      const attrs = [
        dy !== 0 ? ` dy="${num(dy)}"` : "",
        r.shift !== 0 ? ` font-size="${num(pt * SCRIPT)}"` : "",
        r.italic ? ' font-style="italic"' : "",
      ].join("");
      return attrs ? `<tspan${attrs}>${escapeXml(r.text)}</tspan>` : escapeXml(r.text);
    })
    .join("");
}

/** The width of `text` at `pt` in the figure's font, bold or at the figure's weight. */
export type Measure = (text: string, pt: number, bold?: boolean) => number;

/** A width without a font to measure: wide enough for a sans serif's digits and lower case; bold a little wider. */
export const roughMeasure: Measure = (text, pt, bold = false) =>
  [...text].reduce((w, c) => w + (/[il.,:;|' ]/.test(c) ? 0.3 : /[mwMW]/.test(c) ? 0.88 : 0.58), 0) * pt * (bold ? 1.08 : 1);

/** The width of a marked-up line. */
export function lineWidth(source: string, pt: number, measure: Measure, bold = false): number {
  return parseMarkup(source).reduce((w, r) => w + measure(r.text, r.shift === 0 ? pt : pt * SCRIPT, bold), 0);
}

/** A tick's number, to the decimals its step needs, with a true minus sign. */
export function tickText(value: number, step: number): string {
  const decimals = Math.max(0, Math.min(6, decimalsOf(step)));
  const v = Math.abs(value) < Math.abs(step) * 1e-6 ? 0 : value;
  return v.toFixed(decimals).replace(/^-/, "−");
}

/** The decimals a step is written with (0.25 → 2, 0.5 → 1, 20 → 0). */
function decimalsOf(step: number): number {
  for (let d = 0; d < 6; d++) {
    const scaled = Math.abs(step) * 10 ** d;
    if (Math.abs(scaled - Math.round(scaled)) < 1e-6 * Math.max(1, scaled)) return d;
  }
  return 6;
}
