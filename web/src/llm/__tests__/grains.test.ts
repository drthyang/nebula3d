// The second-grain check on synthetic crystals: a grain rotated 23° indexes as
// one, Bragg peaks displaced by a UB that is 0.9° off read as a UB error, and
// peaks at random directions index as neither.

import { describe, expect, it } from "vitest";

import { grainCheck, orbits, type OffLatticePeak } from "../metrics/grains";
import { judge } from "../verdicts";

type V3 = [number, number, number];
type M3 = [V3, V3, V3];

// A hexagonal cell (a = 8, c = 10 Å; γ = 120°) in the UB convention Q = UB·hkl.
const astar = (4 * Math.PI) / (Math.sqrt(3) * 8);
const UB: M3 = [
  [astar, astar * 0.5, 0],
  [0, astar * Math.sin(Math.PI / 3), 0],
  [0, 0, (2 * Math.PI) / 10],
];
const I3: M3 = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];

const mv = (m: M3, v: V3): V3 => [0, 1, 2].map((i) => m[i][0] * v[0] + m[i][1] * v[1] + m[i][2] * v[2]) as V3;
function rot(axis: V3, deg: number): M3 {
  const n = Math.hypot(...axis);
  const [x, y, z] = axis.map((a) => a / n);
  const c = Math.cos((deg * Math.PI) / 180), s = Math.sin((deg * Math.PI) / 180), t = 1 - c;
  return [
    [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
    [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
    [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
  ];
}
function inv(m: M3): M3 {
  const [a, b, c] = m;
  const cr = (u: V3, v: V3): V3 => [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
  const det = a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0]);
  const r = [cr(b, c), cr(c, a), cr(a, b)].map((v) => v.map((x) => x / det));
  return [[r[0][0], r[1][0], r[2][0]], [r[0][1], r[1][1], r[2][1]], [r[0][2], r[1][2], r[2][2]]];
}
const ubInv = inv(UB);

// Peaks at the nodes of a lattice rotated by R, written in the main grain's hkl.
function rotatedNodes(R: M3, qmax: number): OffLatticePeak[] {
  const out: OffLatticePeak[] = [];
  for (let h = -4; h <= 4; h++)
    for (let k = -4; k <= 4; k++)
      for (let l = -4; l <= 4; l++) {
        if (!h && !k && !l) continue;
        const q = mv(R, mv(UB, [h, k, l]));
        if (Math.hypot(...q) > qmax) continue;
        out.push({ hkl: mv(ubInv, q), intensity: 1000 - Math.hypot(...q) * 50 + ((h * 7 + k * 3 + l) % 5) });
      }
  return out;
}

describe("grainCheck", () => {
  it("finds a second grain, and how far it is turned from the main one", () => {
    const g = grainCheck({ peaks: rotatedNodes(rot([1, 2, 3], 23), 4.5), ub: UB, ops: [I3] });
    expect(judge("grain", g).reasons).toEqual(["second grain"]);
    expect(g.rotated_copy!.indexed).toBeGreaterThan(g.judged / 2);
    expect(g.rotated_copy!.misorientation_deg).toBeCloseTo(23, 0);
  });

  it("reads Bragg peaks displaced by a UB 0.9° off as a UB error, not a grain", () => {
    const g = grainCheck({ peaks: rotatedNodes(rot([0, 1, 1], 0.9), 4.5), ub: UB, ops: [I3] });
    expect(judge("grain", g).reasons).toEqual(["UB off", "peaks beside nodes"]);
    expect(Math.round(g.rotated_copy!.misorientation_deg! * 100) / 100).toBe(0.9);
    expect(g.near_bragg_nodes).toBe(g.judged);
    // Each node moves by the angle times the sine of its angle to the axis: a lower bound.
    expect(g.near_offset_angle_deg!.median).toBeGreaterThan(0.5);
    expect(g.near_offset_angle_deg!.median).toBeLessThanOrEqual(0.9);
  });

  it("finds no grain among peaks at random directions", () => {
    let s = 3;
    const rnd = () => ((s = (s * 16807) % 2147483647) / 2147483647) - 0.5;
    const peaks: OffLatticePeak[] = Array.from({ length: 60 }, (_v, i) => ({ hkl: [rnd() * 8, rnd() * 8, rnd() * 6] as V3, intensity: 100 - i }));
    const g = grainCheck({ peaks, ub: UB, ops: [I3] });
    expect(judge("grain", g).reasons).toContain("no second grain");
    expect(g.rotated_copy!.indexed).toBeLessThan(g.judged / 2);
  });

  // A monoclinic cell with a long a axis (a = 20, b = 6, c = 16 Å; β = 120°, so a* and c* meet
  // at 60°). A lattice vector G = h·a* + l·c* is shortest for l ≈ −h·|a*| / (2·|c*|), where
  // |G| = h·|a*|·sin 60°: within |Q| ≤ 7.5 Å⁻¹ the index h reaches 7.5·a / 2π = 23, past
  // 7.5 / |a*| = 20.7 as it would end with a* ⟂ c*.
  describe("on a cell whose reciprocal axes are oblique", () => {
    const [a, b, c, beta] = [20, 6, 16, (120 * Math.PI) / 180];
    // Columns a*, b*, c*: 2π·(the direct basis' inverse transpose), direct a = (a, 0, 0),
    // b = (0, b, 0), c = (c·cos β, 0, c·sin β).
    const MONO: M3 = [
      [(2 * Math.PI) / a, 0, 0],
      [0, (2 * Math.PI) / b, 0],
      [(-2 * Math.PI * Math.cos(beta)) / (a * Math.sin(beta)), 0, (2 * Math.PI) / (c * Math.sin(beta))],
    ];
    const monoInv = inv(MONO);
    const q = (R: M3, n: V3) => mv(R, mv(MONO, n));

    it("finds a second grain whose strongest reflections are its highest orders along the oblique axis", () => {
      const R = rot([1, 2, 3], 23);
      // The grain's six strongest reflections, at h = ±23 (|Q| = 7.23 to 7.40 Å⁻¹) ...
      const strongest: V3[] = [[23, 0, -9], [23, 0, -10], [23, 1, -9], [-23, 1, 9], [23, -1, -10], [-23, 0, 10]];
      for (const n of strongest) expect(Math.hypot(...mv(MONO, n))).toBeLessThan(7.41);
      const peaks: OffLatticePeak[] = strongest.map((n, i) => ({ hkl: mv(monoInv, q(R, n)), intensity: 5000 - i }));
      // ... and its low orders, weaker.
      for (let h = -3; h <= 3; h++)
        for (let k = -1; k <= 1; k++)
          for (let l = -3; l <= 3; l++) {
            if (!h && !k && !l) continue;
            const len = Math.hypot(...mv(MONO, [h, k, l]));
            if (len > 1.2) continue;
            peaks.push({ hkl: mv(monoInv, q(R, [h, k, l])), intensity: 1000 - 50 * len + ((h * 7 + k * 3 + l) % 5) });
          }
      const g = grainCheck({ peaks, ub: MONO, ops: [I3] });
      expect(g.judged).toBe(40);
      expect(g.rotated_copy!.indexed).toBe(g.judged);
      expect(g.rotated_copy!.misorientation_deg).toBeCloseTo(23, 1);
      expect(judge("grain", g).reasons).toEqual(["second grain"]);
    });
  });

  it("groups a symmetrised volume's copies into one orbit each", () => {
    const six: M3[] = [I3, [[0, -1, 0], [1, -1, 0], [0, 0, 1]]];
    const p: OffLatticePeak = { hkl: [2, 1, 1], intensity: 10 };
    const copy: OffLatticePeak = { hkl: mv(six[1], p.hkl), intensity: 9 };
    expect(orbits([p, copy, { hkl: [3, 3, 3], intensity: 5 }], six)).toHaveLength(2);
  });
});
