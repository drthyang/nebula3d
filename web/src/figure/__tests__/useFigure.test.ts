// What the page works out of a dataset and its own state, without drawing it.

import { describe, expect, it } from "vitest";

import type { Dataset, StageStatus } from "../../api/types";
import { NO_WORDS } from "../../state/figureStore";
import { PLANES, planeSpec, swapPlane } from "../geometry";
import { automaticWords, cutIndex, cutText, figureStages, openingCut, stageLabel, wordsOf } from "../useFigure";

const stage = (name: string, exists = true): StageStatus => ({ name, exists, kind: name === "delta_pdf" ? "delta_pdf" : "hkl", volume_id: `d:${name}` });
const dataset = (stages: StageStatus[]): Dataset => ({ id: "d", temperature: null, raw_name: "d.nxs", stem: "d", stages });

describe("the volumes offered", () => {
  it("are the stages on disk, in the pipeline's order, the ΔPDF last", () => {
    const d = dataset([stage("delta_pdf"), stage("flattened"), stage("raw"), stage("ringremoved", false), stage("symmetrized")]);
    expect(figureStages(d).map((s) => s.name)).toEqual(["raw", "symmetrized", "flattened", "delta_pdf"]);
    expect(figureStages(undefined)).toEqual([]);
  });
  it("have names, and a stage added later shows its own", () => {
    expect(stageLabel(stage("flattened"))).toBe("Background-corrected");
    expect(stageLabel(stage("newstage"))).toBe("newstage");
    expect(figureStages(dataset([stage("newstage"), stage("raw")])).map((s) => s.name)).toEqual(["raw", "newstage"]);
  });
});

describe("the cut", () => {
  const a = { min: -4, max: 4, n: 81, step: 0.1 };
  it("goes to the nearest plane, and stays on the volume", () => {
    expect(cutIndex(a, 0.33)).toBe(43);
    expect(cutIndex(a, 99)).toBe(80);
    expect(cutIndex(a, -99)).toBe(0);
    expect(cutIndex({ min: 1, max: 1, n: 1, step: 0 }, 5)).toBe(0);
  });
  it("opens through the origin, or in the middle of a volume that does not reach it", () => {
    expect(openingCut(a)).toBe(0);
    expect(openingCut({ min: 2, max: 4, n: 21, step: 0.1 })).toBeCloseTo(3, 12);
    expect(openingCut({ min: 0, max: 4, n: 41, step: 0.1 })).toBe(0); // half a volume
  });
  it.each([[0, "0"], [-0, "0"], [0.5, "0.5"], [1 / 3, "0.3333"], [10, "10"], [-2.25, "−2.25"], [100, "100"], [1e-9, "0"]])("%s is written %s", (v, want) => expect(cutText(v)).toBe(want));
});

describe("the words", () => {
  it("name the axes drawn, the cut and the colours", () => {
    expect(automaticWords("hkl", planeSpec("hkl", "hk0"), 0.5, { cutTitle: true })).toEqual({
      x: "*H* (r.l.u.)", y: "*K* (r.l.u.)", bar: "Intensity (arb. units)", title: "*L* = 0.5", panel: "",
    });
    expect(automaticWords("delta_pdf", planeSpec("delta_pdf", "xz"), -2, { cutTitle: true })).toMatchObject({ x: "*x*_{H} (Å)", y: "*z*_{L} (Å)", title: "*y*_{K} = −2 Å" });
    // without a cell each axis has its own unit
    expect(automaticWords("delta_pdf", planeSpec("delta_pdf", "xy"), 2, { cutTitle: true }, true)).toMatchObject({ x: "*x* (a)", y: "*y* (b)", title: "*z* = 2 c" });
    expect(automaticWords("delta_pdf", swapPlane(planeSpec("delta_pdf", "yz")), 0, { cutTitle: true }, true)).toMatchObject({ x: "*z* (c)", y: "*y* (b)", title: "*x* = 0 a" });
    expect(automaticWords("hkl", swapPlane(planeSpec("hkl", "h0l")), 0, { cutTitle: false })).toMatchObject({ x: "*L* (r.l.u.)", y: "*H* (r.l.u.)", title: "" });
  });
  it("typed ones replace the automatic, one by one", () => {
    const auto = automaticWords("hkl", PLANES.hkl[2], 0, { cutTitle: true });
    expect(wordsOf(NO_WORDS, auto)).toEqual(auto);
    expect(wordsOf({ ...NO_WORDS, x: "h", panel: "(b)" }, auto)).toEqual({ ...auto, x: "h", panel: "(b)" });
  });
});
