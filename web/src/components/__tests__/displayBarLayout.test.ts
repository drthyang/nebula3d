// The display bar's colour range, on every page: a colour bar that grows with
// the header's room (180 px at least, 460 px at most), a 150 px Brightness
// slider in steps of 0.02 stops, and under 1360 px the colour range on a line
// of its own.  The rendered widths at 1440 × 900 and 1280 × 800 are checked in
// the browser (docs/web.md, "Display bar"); here the rules that give them.

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { BrightnessKnob, DisplayBar } from "../DisplayBar";
import { WorkspaceHeader } from "../WorkspaceHeader";

interface Fs {
  readFileSync(p: URL, e: "utf8"): string;
}
const SRC = new URL("../../", import.meta.url); // web/src/

async function css(): Promise<string> {
  const spec = "node:fs";
  const fs = (await import(/* @vite-ignore */ spec)) as unknown as Fs;
  return fs.readFileSync(new URL("index.css", SRC), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
}

/** The declarations of the first rule with exactly this selector, outside or inside a media block. */
function rule(sheet: string, selector: string): string {
  const esc = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`(?:^|[\\n}])\\s*${esc}\\s*\\{([^}]*)\\}`).exec(sheet)?.[1] ?? "";
}

/** The body of the first block that opens with this at-rule. */
function block(sheet: string, atRule: string): string {
  const start = sheet.indexOf(`${atRule} {`);
  if (start < 0) return "";
  let depth = 0;
  for (let k = sheet.indexOf("{", start); k < sheet.length; k++) {
    if (sheet[k] === "{") depth++;
    else if (sheet[k] === "}" && --depth === 0) return sheet.slice(sheet.indexOf("{", start) + 1, k);
  }
  return "";
}

const GROW = "@container main (min-width: 561px)";
const LINE = "@media (min-width: 1100px) and (max-width: 1359px)";

const BAR = {
  colormap: "inferno",
  colormaps: ["inferno"],
  onColormap: () => {},
  lut: new Uint8ClampedArray(256 * 4),
  lv: { levels: { lo: 0, hi: 1 }, auto: { lo: 0, hi: 1, soft: 0.1 }, soft: 0.1, domain: [0, 1.6] as [number, number], hist: new Float32Array(8), isAuto: true },
  onLevels: () => {},
  onAuto: () => {},
};

describe("the display bar's colour range", () => {
  it("lets the colour bar grow from 180 px to 460 px in a header's display row", async () => {
    const track = rule(block(await css(), GROW), ".ws-display .ws-range .lv-track");
    expect(track).toMatch(/flex:\s*1 1 180px/);
    expect(track).toMatch(/min-width:\s*180px/);
    expect(track).toMatch(/max-width:\s*460px/);
  });

  it("keeps the 180 px bar wherever there is no header row to grow in", async () => {
    expect(rule(await css(), ".lv-track")).toMatch(/width:\s*180px/);
  });

  it("leaves a page 560 px wide or narrower to its own rules: no growing bar, no 180 px minimum there", async () => {
    const sheet = await css();
    // every rule that sizes the display row's range is inside the wide-page block
    const outside = sheet.replace(block(sheet, GROW), "");
    expect(outside).not.toMatch(/\.ws-display \.ws-range/);
    expect(outside).not.toMatch(/\.ws-display \.ws-display-group/);
    // and the narrow page's own rules are as they were
    const narrow = sheet.slice(sheet.lastIndexOf("@container main (max-width: 560px)"));
    expect(rule(narrow, ".ws-range .lv-track")).toMatch(/min-width:\s*64px/);
    expect(rule(narrow, ".ws-range")).toMatch(/flex:\s*1 1 100%/);
  });

  it("gives the colour range a line of its own from 1100 px up to 1360 px, on a page that asks for it", async () => {
    const sheet = await css();
    expect(rule(block(sheet, LINE), ".ws-display--line .ws-display-break")).toMatch(/display:\s*block/);
    expect(block(sheet, LINE)).not.toMatch(/(^|\n)\s*\.ws-display-break\s*\{/);
    // hidden everywhere else
    expect(rule(sheet, ".ws-display-break")).toMatch(/display:\s*none/);
  });

  it("puts the line break after the colour range, before the scale, Auto and Brightness", () => {
    const html = renderToStaticMarkup(createElement(DisplayBar, { ...BAR, scale: "asinh", onScale: () => {} }));
    const at = (s: string) => html.indexOf(s);
    expect(at("ws-range")).toBeGreaterThan(-1);
    expect(at("ws-display-break")).toBeGreaterThan(at("ws-range"));
    expect(at("ws-display-break")).toBeLessThan(at('aria-label="Scale"'));
    expect(at("Brightness")).toBeGreaterThan(at("ws-display-break"));
  });
});

describe("which headers take the own line", () => {
  const header = (props: object) => renderToStaticMarkup(createElement(WorkspaceHeader, { displays: [BAR], ...props }));

  it("is the page that asks (the Bragg profile page), and no other", () => {
    expect(header({ rangeLine: true })).toContain("ws-display--line");
    expect(header({})).not.toContain("ws-display--line");
    expect(header({ displays: [BAR, BAR] })).not.toContain("ws-display--line"); // Q–R
  });
});

describe("Brightness", () => {
  const knob = (hi: number) => renderToStaticMarkup(createElement(BrightnessKnob, { autoHi: 8, hi, onChange: () => {} }));

  it("moves in steps of 0.02 stops over ±3, right brighter", () => {
    const html = knob(8);
    expect(html).toContain('step="0.02"');
    expect(html).toContain('min="-3"');
    expect(html).toContain('max="3"');
  });

  it("reads to the step: two decimals", () => {
    expect(knob(8)).toContain("+0.00");
    expect(knob(4)).toContain("+1.00"); // vmax halved: one stop brighter
    expect(knob(8 * 2 ** 0.02)).toContain("−0.02");
  });

  it("is 150 px wide", async () => {
    expect(rule(await css(), ".brightness input")).toMatch(/width:\s*150px/);
  });

  it("keeps its 96 px on a page 560 px wide or narrower", async () => {
    const sheet = await css();
    const narrow = sheet.slice(sheet.lastIndexOf("@container main (max-width: 560px)"));
    expect(rule(narrow, ".brightness input")).toMatch(/width:\s*96px/);
  });
});
