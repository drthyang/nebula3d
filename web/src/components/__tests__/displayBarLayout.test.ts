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

describe("the display bar's colour range", () => {
  it("lets the colour bar grow from 180 px to 460 px in a header's display row", async () => {
    const track = rule(await css(), ".ws-display .ws-range .lv-track");
    expect(track).toMatch(/flex:\s*1 1 180px/);
    expect(track).toMatch(/min-width:\s*180px/);
    expect(track).toMatch(/max-width:\s*460px/);
  });

  it("keeps the 180 px bar wherever there is no header row to grow in", async () => {
    expect(rule(await css(), ".lv-track")).toMatch(/width:\s*180px/);
  });

  it("gives the colour range a line of its own from 1100 px up to 1360 px", async () => {
    const sheet = await css();
    const block = /@media \(min-width: 1100px\) and \(max-width: 1359px\)\s*\{([\s\S]*?\n)\}/.exec(sheet)?.[1] ?? "";
    expect(rule(block, ".ws-display:not(.ws-display--multi) .ws-display-break")).toMatch(/display:\s*block/);
    // hidden everywhere else
    expect(rule(sheet, ".ws-display-break")).toMatch(/display:\s*none/);
  });

  it("puts the line break after the colour range, before the scale, Auto and Brightness", () => {
    const html = renderToStaticMarkup(
      createElement(DisplayBar, {
        colormap: "inferno",
        colormaps: ["inferno"],
        onColormap: () => {},
        lut: new Uint8ClampedArray(256 * 4),
        lv: { levels: { lo: 0, hi: 1 }, auto: { lo: 0, hi: 1, soft: 0.1 }, soft: 0.1, domain: [0, 1.6], hist: new Float32Array(8), isAuto: true },
        onLevels: () => {},
        onAuto: () => {},
        scale: "asinh",
        onScale: () => {},
      }),
    );
    const at = (s: string) => html.indexOf(s);
    expect(at("ws-range")).toBeGreaterThan(-1);
    expect(at("ws-display-break")).toBeGreaterThan(at("ws-range"));
    expect(at("ws-display-break")).toBeLessThan(at('aria-label="Scale"'));
    expect(at("Brightness")).toBeGreaterThan(at("ws-display-break"));
  });
});

describe("a header with two display bars (Q–R)", () => {
  const bar = {
    colormap: "inferno",
    colormaps: ["inferno"],
    onColormap: () => {},
    lut: new Uint8ClampedArray(256 * 4),
    lv: { levels: { lo: 0, hi: 1 }, auto: { lo: 0, hi: 1, soft: 0.1 }, soft: 0.1, domain: [0, 1.6] as [number, number], hist: new Float32Array(8), isAuto: true },
    onLevels: () => {},
    onAuto: () => {},
  };
  const header = (n: number) => renderToStaticMarkup(createElement(WorkspaceHeader, { displays: Array.from({ length: n }, () => bar) }));

  it("is marked, and a header with one bar is not", () => {
    expect(header(2)).toContain("ws-display--multi");
    expect(header(1)).not.toContain("ws-display--multi");
  });

  it("has no forced line break: its bars wrap only when they must, as before", async () => {
    const sheet = await css();
    const block = /@media \(min-width: 1100px\) and \(max-width: 1359px\)\s*\{([\s\S]*?\n)\}/.exec(sheet)?.[1] ?? "";
    expect(rule(block, ".ws-display:not(.ws-display--multi) .ws-display-break")).toMatch(/display:\s*block/);
    expect(block).not.toMatch(/(^|\n)\s*\.ws-display-break\s*\{/);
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
});
