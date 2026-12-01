import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { COLORMAPS } from "../../colormaps/luts";
import { JOURNALS, journalSize, journalTextPt, partWidth } from "../journals";
import { crc32, withResolution } from "../png";
import { rulerTicks } from "../ruler";
import { keepStyle, openingStyle, readSettingsFile, setStartName, settingsFileText, storedSettings, storeSettings } from "../saved";
import { applyValues, canvasOk, DEFAULT_STYLE, shapeRatio, withCanvas } from "../style";

describe("applyValues", () => {
  it("accepts every default, and whatever it saved", () => {
    expect(applyValues(DEFAULT_STYLE, { ...DEFAULT_STYLE })).toEqual({ style: DEFAULT_STYLE, skipped: [] });
    const other = { ...DEFAULT_STYLE, saturation: 0.3, margins: [1, 2, 3, 4], gridColour: "#123456", journal: "aps-1" };
    expect(applyValues(DEFAULT_STYLE, JSON.parse(JSON.stringify(other)) as Record<string, unknown>)).toEqual({ style: other, skipped: [] });
  });
  it.each([
    ["mapHkl", "toString"], ["saturation", 3], ["saturation", NaN], ["saturation", "1"], ["gridColour", "red"], ["fontWeight", 450],
    ["margins", [1, 2, 3]], ["margins", [1, 2, 3, -1]], ["shape", "7:1"], ["journal", "nowhere-1"], ["dpi", 1e9], ["fontFamily", ""], ["bar", null], ["nothing", 1], ["__proto__x", {}],
  ])("leaves out %s = %s, and says so", (key, value) => {
    const { style, skipped } = applyValues(DEFAULT_STYLE, { [key]: value, reverse: true });
    expect(skipped).toEqual([key]);
    expect(style).toEqual({ ...DEFAULT_STYLE, reverse: true });
  });
});

describe("withCanvas", () => {
  const s = { ...DEFAULT_STYLE, width: 8, height: 6 };
  it("a shape sets the height from the width, or the width from a typed height", () => {
    expect(withCanvas(s, { shape: "2:1" })).toMatchObject({ width: 8, height: 4 });
    expect(withCanvas({ ...s, shape: "2:1" }, { height: 3 })).toMatchObject({ width: 6, height: 3 });
    expect(withCanvas({ ...s, shape: "2:1" }, { portrait: true })).toMatchObject({ width: 8, height: 16 });
    expect(shapeRatio("fit", false)).toBeNull();
  });
  it("another unit is the same size on paper", () => {
    const inch = withCanvas(s, { unit: "in" });
    expect(inch.width * 2.54).toBeCloseTo(8, 2);
    expect(inch.height * 2.54).toBeCloseTo(6, 2);
  });
  it("a free canvas turned round swaps its sides", () => {
    expect(withCanvas({ ...s, shape: "free" }, { portrait: true })).toMatchObject({ width: 6, height: 8 });
  });
  it("only sizes that can be drawn are", () => {
    expect(canvasOk(s)).toBe(true);
    expect(canvasOk({ ...s, width: 0.5 })).toBe(false);
    expect(canvasOk({ ...s, width: 500, canvas: "frame" })).toBe(true);
    expect(canvasOk({ ...s, shape: "free", height: 90 })).toBe(false);
    expect(canvasOk({ ...s, shape: "fit", height: 90 })).toBe(true); // the height is not used
  });
});

describe("journal templates", () => {
  it("every one is found by its id, and drawable", () => {
    for (const j of JOURNALS) for (const x of j.sizes) {
      expect(journalSize(x.id)?.of).toBe(j);
      expect(canvasOk({ ...DEFAULT_STYLE, unit: x.unit, width: partWidth(x.width, "1/4") })).toBe(true);
      expect(applyValues(DEFAULT_STYLE, { journal: x.id }).skipped).toEqual([]);
    }
  });
  it("sets the size a journal states: Nature's 89 mm, half of an APS column, capitals 2 mm high", () => {
    expect(journalSize("nature-1")).toMatchObject({ width: 8.9, unit: "cm" });
    expect(partWidth(journalSize("aps-1")!.width, "1/2")).toBe(4.3);
    const aps = journalSize("aps-1")!.of;
    const pt = journalTextPt(aps, 0.72);
    expect(pt * 0.72 * (25.4 / 72)).toBeGreaterThanOrEqual(2);
    expect(pt).toBe(8);
    expect(journalTextPt(journalSize("nature-1")!.of, 0.72)).toBe(7);
  });
});

describe("settings files", () => {
  const saved = { name: "Paper", values: { saturation: 0.5 } };
  it("come back as they were written", () => expect(readSettingsFile(settingsFileText(saved))).toEqual(saved));
  it.each([
    ["not JSON", "{"], ["not one", "{}"], ["MOTIF's", '{"motif":"settings","version":1,"values":{}}'],
    ["of a later format", '{"nebula3d":"figure-settings","version":2,"values":{}}'], ["empty", '{"nebula3d":"figure-settings","version":1}'], ["null", "null"],
  ])("%s is refused in words", (_what, text) => expect(() => readSettingsFile(text)).toThrow(/settings/));
});

describe("kept in this browser", () => {
  const had = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  const set = (store: Partial<Storage>) => Object.defineProperty(globalThis, "localStorage", { value: store, configurable: true });
  beforeEach(() => {
    const map = new Map<string, string>();
    set({ getItem: (k) => map.get(k) ?? null, setItem: (k, v) => void map.set(k, v) });
  });
  afterEach(() => {
    if (had) Object.defineProperty(globalThis, "localStorage", had);
    else delete (globalThis as { localStorage?: unknown }).localStorage;
  });

  it("the page opens as it was left, or with the settings marked for it", () => {
    expect(openingStyle()).toEqual(DEFAULT_STYLE);
    keepStyle({ ...DEFAULT_STYLE, saturation: 0.2 });
    expect(openingStyle().saturation).toBe(0.2);
    storeSettings([{ name: "Paper", values: { saturation: 1.4 } }]);
    setStartName("Paper");
    expect(openingStyle().saturation).toBe(1.4);
    expect(storedSettings()).toHaveLength(1);
  });
  it("what cannot be read or is not accepted falls back to the default", () => {
    set({ getItem: (k) => (k.endsWith("style") ? '{"saturation": 99, "mapHkl": "viridis"}' : "not json"), setItem: () => undefined });
    expect(openingStyle()).toEqual({ ...DEFAULT_STYLE, mapHkl: "viridis" });
    expect(storedSettings()).toEqual([]);
  });
  it("a browser that keeps nothing is no error", () => {
    const refuse = () => {
      throw new Error("no storage");
    };
    set({ getItem: refuse, setItem: refuse });
    expect(openingStyle()).toEqual(DEFAULT_STYLE);
    expect(keepStyle(DEFAULT_STYLE)).toBe(false);
    expect(storeSettings([])).toBe(false);
  });
});

describe("the PNG's resolution", () => {
  // A 1 × 1 PNG's chunks: the signature, IHDR, IEND.
  const chunk = (type: string, data: number[]) => {
    const body = [...type].map((c) => c.charCodeAt(0)).concat(data);
    const be = (v: number) => [(v >>> 24) & 255, (v >>> 16) & 255, (v >>> 8) & 255, v & 255];
    return [...be(data.length), ...body, ...be(crc32(Uint8Array.from(body)))];
  };
  const png = Uint8Array.from([137, 80, 78, 71, 13, 10, 26, 10, ...chunk("IHDR", [0, 0, 0, 1, 0, 0, 0, 1, 8, 6, 0, 0, 0]), ...chunk("IEND", [])]);
  const phys = (p: Uint8Array) => [...p.keys()].filter((i) => String.fromCharCode(...p.slice(i, i + 4)) === "pHYs");

  it("has the CRC of the PNG specification", () => expect(crc32(Uint8Array.from([..."IEND"].map((c) => c.charCodeAt(0))))).toBe(0xae426082));
  it("is written once, in pixels per metre, and replaces one there", () => {
    const at300 = withResolution(png, 300);
    const [i] = phys(at300);
    const v = new DataView(at300.buffer);
    expect([v.getUint32(i + 4), v.getUint32(i + 8), at300[i + 12]]).toEqual([11811, 11811, 1]);
    expect(v.getUint32(i + 13)).toBe(crc32(at300.subarray(i, i + 13)));
    const at600 = withResolution(at300, 600);
    expect(phys(at600)).toHaveLength(1);
    expect(at600).toHaveLength(at300.length);
  });
});

it("rulers measure the whole figure, whole centimetres labelled", () => {
  const ticks = rulerTicks(8.9, "cm", 80);
  expect(ticks[0]).toEqual({ at: 0, major: true, label: "0" });
  expect(ticks[ticks.length - 1].at).toBe(8.9);
  expect(ticks.filter((t) => t.label).map((t) => t.label)).toEqual(["0", "1", "2", "3", "4", "5", "6", "7", "8"]);
});

it("the default maps exist", () => expect([DEFAULT_STYLE.mapHkl, DEFAULT_STYLE.mapDpdf].every((m) => m in COLORMAPS)).toBe(true));
