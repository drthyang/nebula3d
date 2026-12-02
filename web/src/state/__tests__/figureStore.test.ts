import { beforeEach, describe, expect, it } from "vitest";

import { DEFAULT_STYLE } from "../../figure/style";
import { figureKey, NO_WORDS, useFigureStore } from "../figureStore";
import { resetVolumeState } from "../volumeReset";

const S = () => useFigureStore.getState();

beforeEach(() => useFigureStore.setState(useFigureStore.getInitialState(), true));

describe("figureStore", () => {
  it("closing the volume lets the figure go and keeps its look", () => {
    S().setStyle({ saturation: 0.4 });
    S().setTab("layout");
    S().setStage("raw");
    S().setCut("d|hkl|hk0", 2);
    S().setRegion("d|hkl|hk0|", { x0: 0, x1: 1, y0: 0, y1: 1 });
    S().setLevels("d|raw", { lo: 0, hi: 5 });
    S().setWords("d|hkl|hk0|", { title: "T", panel: "(a)" });
    S().setSteps("d|hkl|hk0|", { x: 1 });
    resetVolumeState();
    expect(S()).toMatchObject({ stage: null, cuts: {}, regions: {}, levels: {}, words: {}, steps: {}, tab: "layout" });
    expect(S().style).toEqual({ ...DEFAULT_STYLE, saturation: 0.4 });
  });

  it("each dataset's figure is its own", () => {
    const a = figureKey("a", "hkl", "hk0"), b = figureKey("b", "hkl", "hk0");
    S().setCut(a, 1);
    S().setCut(b, 2);
    expect([S().cuts[a], S().cuts[b]]).toEqual([1, 2]);
  });

  it("a region or a range put back is gone, not stored as none", () => {
    S().setRegion("k", { x0: 0, x1: 1, y0: 0, y1: 1 });
    S().setRegion("k", null);
    S().setLevels("k", { lo: 0, hi: 1 });
    S().setLevels("k", null);
    expect([S().regions, S().levels]).toEqual([{}, {}]);
  });

  it("words typed on one figure never stand on another's data or axes", () => {
    const a = figureKey("a", "hkl", "hk0", ""), b = figureKey("b", "hkl", "hk0", ""), c = figureKey("a", "delta_pdf", "xy", "");
    S().setWords(a, { title: "Sample A", x: "h" });
    S().setWords(a, { panel: "(a)" });
    S().setSteps(a, { y: 2 });
    expect(S().words[a]).toEqual({ ...NO_WORDS, title: "Sample A", x: "h", panel: "(a)" });
    expect(S().steps[a]).toEqual({ x: null, y: 2 });
    for (const other of [b, c]) expect([S().words[other], S().steps[other]]).toEqual([undefined, undefined]);
    expect(new Set([a, b, c, figureKey("a", "hkl", "h0l", ""), figureKey("a", "hkl", "hk0", "swapped")]).size).toBe(5);
  });

  it("a plane is kept per kind of volume", () => {
    S().setPlane("hkl", "h0l");
    expect(S().plane).toEqual({ hkl: "h0l", delta_pdf: "xy" });
  });

  it("a style may be changed by a function of the one before", () => {
    S().setStyle((s) => ({ ...s, dpi: s.dpi * 2 }));
    expect(S().style.dpi).toBe(600);
  });
});
