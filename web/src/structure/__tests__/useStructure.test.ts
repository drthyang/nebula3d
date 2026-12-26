import { describe, expect, it } from "vitest";

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { StructureHits } from "../../components/StructureOverlay";
import type { StructureDef } from "../../state/structureStore";
import type { PairSignal } from "../../api/pairSignal";
import type { Cell } from "../cif";
import { sliceMarkers } from "../pairs";
import { buildModel, cellVolume, MAX_PAIR_ATOMS, structureBlockedText, structureWarningText } from "../useStructure";

const CUBIC = (a: number): Cell => ({ a, b: a, c: a, alpha: 90, beta: 90, gamma: 90 });
const rockSalt = (cell: Cell | null): StructureDef => ({
  name: "NaCl",
  cell,
  sites: [
    { label: "Na1", element: "Na", x: 0, y: 0, z: 0, occ: 1 },
    { label: "Cl1", element: "Cl", x: 0.5, y: 0.5, z: 0.5, occ: 1 },
  ],
  ops: "x,y,z\n-x,-y,z\n-x,y,-z\nz,x,y\ny,x,-z\n-x,-y,-z",
  centering: "F",
  notes: [],
});
const p1 = (n: number, a: number): StructureDef => ({
  name: "super",
  cell: CUBIC(a),
  sites: Array.from({ length: n }, (_, k) => ({ label: `O${k}`, element: "O", x: (k * 0.618) % 1, y: (k * 0.414) % 1, z: (k * 0.732) % 1, occ: 1 })),
  ops: "x, y, z",
  centering: "P",
  notes: [],
});

describe("buildModel", () => {
  it("expands rock salt from generators and its centring", () => {
    const m = buildModel(rockSalt(CUBIC(4.2)), 0, CUBIC(4.2));
    expect([m.nOps, m.atoms.length, m.mismatch, m.tooMany]).toEqual([192, 8, false, false]);
    expect(m.keys).toEqual(["Na–Na", "Na–Cl", "Cl–Cl"]);
    expect(m.diffs.reduce((n, d) => n + d.count, 0)).toBe(64);
    expect(structureBlockedText(m)).toBeNull();
  });

  it("still draws a CIF whose cell differs from the ΔPDF's, at the CIF's own lengths, and warns", () => {
    // rock salt on a 4.2 Å cell against a ΔPDF on a doubled 8.4 Å cell
    const m = buildModel(rockSalt(CUBIC(4.2)), 0, CUBIC(8.4));
    expect(m.mismatch).toBe(true);
    expect(m.atoms.length).toBe(8);
    expect(m.diffs.length).toBeGreaterThan(0);
    expect(m.drawLat).toEqual([4.2, 4.2, 4.2]); // real distances, not stretched onto the 8.4 Å cell
    expect(structureBlockedText(m)).toBeNull();
    expect(structureWarningText(m, "here")).toMatch(/differs from this ΔPDF's by 50\.0 % in length.*CIF's own lengths.*axes here/);
    expect(structureWarningText(m)).not.toMatch(/approximate/);
    // the nearest Na–Cl vector sits at a/2 = 2.1 Å along a, as in the CIF
    const marks = sliceMarkers(m.diffs, {
      lat: m.drawLat!, axes: [0, 1, 2], cut: 0, depth: 0.1, hRange: [-3, 3], vRange: [-3, 3],
    });
    expect(marks.some((k) => k.key === "Na–Cl" && Math.abs(k.h - 2.1) < 1e-9 && Math.abs(k.v) < 1e-9)).toBe(true);
  });

  it("places a matching CIF on the ΔPDF's own cell and does not warn", () => {
    const m = buildModel(rockSalt(CUBIC(4.2)), 0, CUBIC(4.25));
    expect([m.mismatch, m.drawLat]).toEqual([false, [4.25, 4.25, 4.25]]);
    expect(structureWarningText(m)).toBeNull();
  });

  it("says vectors off the axes are approximate when the angles differ too", () => {
    const hex = { a: 4.2, b: 4.2, c: 5, alpha: 90, beta: 90, gamma: 120 };
    const m = buildModel({ ...rockSalt(CUBIC(4.2)), cell: hex }, 0, CUBIC(4.2));
    expect(structureWarningText(m)).toMatch(/30\.0° in angle.*approximate/);
  });

  it("builds no pairs above MAX_PAIR_ATOMS atoms and says why", () => {
    const m = buildModel(p1(MAX_PAIR_ATOMS + 1, 25), 0, CUBIC(25));
    expect([m.atoms.length, m.tooMany, m.diffs.length]).toEqual([MAX_PAIR_ATOMS + 1, true, 0]);
    expect(structureBlockedText(m)).toMatch(new RegExp(`${MAX_PAIR_ATOMS + 1} atoms per cell`));
    // 500 atoms at 0.1 per Å³ (a ≈ 17.1 Å): drawn
    const a = Math.cbrt(MAX_PAIR_ATOMS / 0.1);
    const ok = buildModel(p1(MAX_PAIR_ATOMS, a), 0, CUBIC(a));
    expect([ok.tooMany, ok.tooDense, ok.diffs.length]).toEqual([false, false, MAX_PAIR_ATOMS ** 2]);
  });

  it("builds no pairs for more atoms per Å³ than a crystal holds", () => {
    const m = buildModel(p1(300, 4.2), 0, CUBIC(4.2));
    expect([m.atoms.length, m.tooMany, m.tooDense, m.diffs.length]).toEqual([300, false, true, 0]);
    expect(structureBlockedText(m)).toMatch(/denser than any crystal/);
    expect(cellVolume({ a: 2, b: 2, c: 3, alpha: 90, beta: 90, gamma: 120 })).toBeCloseTo(12 * Math.sin((2 * Math.PI) / 3), 9);
  });

  it("counts the atoms but builds no pairs before the ΔPDF's cell is known", () => {
    const m = buildModel(rockSalt(CUBIC(4.2)), 0, null);
    expect([m.atoms.length, m.diffs.length, m.mismatch]).toEqual([8, 0, false]);
    expect(m.keys).toEqual(["Na–Na", "Na–Cl", "Cl–Cl"]);
  });
});

describe("a ΔPDF without a cell", () => {
  // rock salt: the nearest Na–Cl vector is (½, 0, 0), the body diagonal (½, ½, ½), whatever a is
  const at = (cell: Cell | null) => buildModel(rockSalt(cell), 0, null, true);

  it("places the vectors at fractions of a, b, c, with no cell to differ from", () => {
    const m = at(CUBIC(4.2));
    expect([m.drawLat, m.fit, m.mismatch, m.suggested]).toEqual([[1, 1, 1], null, false, null]);
    expect(structureWarningText(m)).toBeNull();
    const marks = sliceMarkers(m.diffs, { lat: m.drawLat!, axes: [0, 1, 2], cut: 0.5, depth: 0.01, hRange: [-1, 1], vRange: [-1, 1] });
    const diagonal = marks.find((k) => k.key === "Na–Cl" && Math.abs(k.h - 0.5) < 1e-9 && Math.abs(k.v - 0.5) < 1e-9)!;
    expect(diagonal.u).toEqual([0.5, 0.5, 0.5]);
  });

  it("takes the density from the CIF's own cell, and has none without it", () => {
    expect(at(CUBIC(4.2)).density).toBeCloseTo(8 / 4.2 ** 3, 12);
    expect(at(null).density).toBeNull();
    expect(at(null).diffs.length).toBeGreaterThan(0);
  });

  it("a cell not known yet still places nothing", () => {
    const m = buildModel(rockSalt(CUBIC(4.2)), 0, null);
    expect([m.drawLat, m.diffs.length]).toEqual([null, 0]);
  });

  it("the readout gives the vector and no length", () => {
    const m = at(CUBIC(4.2));
    const hits = sliceMarkers(m.diffs, { lat: [1, 1, 1], axes: [0, 1, 2], cut: 0.45, depth: 0.1, hRange: [0.4, 0.6], vRange: [0.4, 0.6] });
    const n = m.vectors.length / 3; // every value inside the origin peak: not read
    const source = {
      sigma: 1, skipped: false, originRadius: 0.5, table: Int32Array.from(Array.from({ length: n }, () => [-1, -1, -1, 3, 3, 3]).flat()),
      offsets: Int32Array.from({ length: n }, (_, k) => 27 * k), values: new Float32Array(27 * n).fill(NaN),
    } as unknown as PairSignal;
    const read = (p: object) =>
      renderToStaticMarkup(createElement(StructureHits, {
        hits, elements: m.elements, order: m.keys, lat: [1, 1, 1], angles: [90, 90, 90],
        signal: { source: source, threshold: 3, fade: false, colors: ["", ""], kind: "atomic" }, ...p,
      })).replace(/<[^>]*>/g, "").replace(/&lt;/g, "<");
    const text = read({ noCell: "z" });
    expect(text).toContain("u [0.500, 0.500, 0.500]");
    expect(text).toContain("+0.05 c off the cut");
    expect(text).not.toMatch(/Å|\|u\|/);
    expect(read({})).toContain("+0.05 Å off the cut");
    expect(text).toContain("inside the origin peak");
    expect(read({})).toContain("|u| 0.866 Å");
    expect(read({})).toContain("inside the origin peak (|u| < 0.5 Å)");
  });
});
