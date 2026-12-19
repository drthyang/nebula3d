// The punch ellipse drawn on a slice (braggView.ts fittedEllipse): the section
// of the recorded ellipsoid by a plane through its centre.  The expected
// answers here do not come from the function's own algebra:
//   - an ellipsoid whose principal axes are H, K and L has, on a plane, the
//     half-widths recorded for that plane's two axes, each along its own axis
//     on screen, whatever their order and however close to equal they are;
//   - any section is the set of points where the plain quadratic form
//     xᵀ M x = 1 holds, M = Σ vᵢ vᵢᵀ / rᵢ² written out in full here.

import { describe, expect, it } from "vitest";

import type { BraggPeakWidth } from "../../api/types";
import { inEllipse } from "../braggHit";
import { fittedEllipse, type Ellipse } from "../braggView";

const record = (radii: number[], dirs: number[][]): BraggPeakWidth => ({
  index: 0,
  source_node_hkl: [2, 2, 2],
  center_hkl: [2, 2, 2],
  q_abs: 3,
  intensity: 1,
  local_background: 0,
  width_hkl: [9, 9, 9], // not what the section reads
  width_q: [9, 9, 9],
  principal_width_hkl: radii as [number, number, number],
  principal_directions_hkl: dirs,
  fit_kind: "own",
});

/** A point of the drawn ellipse at parameter t, as an offset in r.l.u. with y up (the drawing's angle is in SVG space, y down). */
function drawnPoint(e: Ellipse, t: number): [number, number] {
  const a = ((e.angle ?? 0) * Math.PI) / 180;
  const X = e.rx * Math.cos(t) * Math.cos(a) - e.ry * Math.sin(t) * Math.sin(a);
  const Y = e.rx * Math.cos(t) * Math.sin(a) + e.ry * Math.sin(t) * Math.cos(a);
  return [X, -Y];
}
/** How far the drawn ellipse reaches along screen x and along screen y. */
function reach(e: Ellipse): [number, number] {
  let x = 0, y = 0;
  for (let k = 0; k < 3600; k++) {
    const [px, py] = drawnPoint(e, (k / 3600) * 2 * Math.PI);
    x = Math.max(x, Math.abs(px));
    y = Math.max(y, Math.abs(py));
  }
  return [x, y];
}

const AXES: number[][] = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
const ORDERS = [[0, 1, 2], [1, 0, 2], [2, 0, 1], [0, 2, 1], [1, 2, 0], [2, 1, 0]];

describe("the punch ellipse of an ellipsoid along H, K and L", () => {
  it("draws the reviewer's case with 0.064 along H and 0.140 along K", () => {
    // radii [0.140, 0.064, 0.011] along K, H, L: on the a*·b* plane H is screen x
    const e = fittedEllipse(record([0.14, 0.064, 0.011], [[0, 1, 0], [1, 0, 0], [0, 0, 1]]), 0, 1);
    const [x, y] = reach(e);
    expect(x).toBeCloseTo(0.064, 6);
    expect(y).toBeCloseTo(0.14, 6);
  });

  it("draws each half-width along its own axis, for every order of the axes and every aspect ratio down to 1.001", () => {
    const bad: string[] = [];
    for (const ratio of [1.001, 1.01, 1.03, 1.1, 1.3, 2, 2.1875, 5, 12.7]) {
      for (const base of [0.011, 0.064, 0.1, 0.137]) {
        // the half-width along H, K and L
        for (const along of [[base, base * ratio, 0.05], [base * ratio, base, 0.05], [0.05, base, base * ratio], [base * ratio, 0.05, base]]) {
          for (const order of ORDERS) {
            const p = record(order.map((ax) => along[ax]), order.map((ax) => AXES[ax]));
            for (const [xa, ya] of [[0, 1], [0, 2], [1, 2]]) {
              const [x, y] = reach(fittedEllipse(p, xa, ya));
              if (Math.abs(x - along[xa]) > 1e-6 * along[xa] || Math.abs(y - along[ya]) > 1e-6 * along[ya]) {
                bad.push(`along HKL ${along.join(", ")} order ${order.join("")} plane ${xa}${ya}: drew ${x.toFixed(4)} × ${y.toFixed(4)}`);
              }
            }
          }
        }
      }
    }
    expect(bad).toEqual([]);
  });

  it("keeps a click inside the drawn ellipse on the long axis and outside it on the short one", () => {
    const e = fittedEllipse(record([0.14, 0.064, 0.011], [[0, 1, 0], [1, 0, 0], [0, 0, 1]]), 0, 1);
    expect(inEllipse(e, 0, 0.13)).toBe(true); // along K, the long axis
    expect(inEllipse(e, 0.13, 0)).toBe(false); // along H, the short one
    expect(inEllipse(e, 0.06, 0)).toBe(true);
  });
});

describe("the punch ellipse of a tilted ellipsoid", () => {
  // A small deterministic generator, so a failure names its case.
  let seed = 12345;
  const rnd = () => {
    seed = (seed * 1664525 + 1013904223) % 4294967296;
    return seed / 4294967296;
  };
  /** Three orthonormal directions from two random vectors (Gram–Schmidt and a cross product). */
  function frame(): number[][] {
    const u = [rnd() - 0.5, rnd() - 0.5, rnd() - 0.5];
    const v = [rnd() - 0.5, rnd() - 0.5, rnd() - 0.5];
    const n = (a: number[]) => { const l = Math.hypot(...a); return a.map((x) => x / l); };
    const e1 = n(u);
    const d = v[0] * e1[0] + v[1] * e1[1] + v[2] * e1[2];
    const e2 = n(v.map((x, i) => x - d * e1[i]));
    const e3 = [e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]];
    return [e1, e2, e3];
  }

  it("lies on xᵀ M x = 1 at every drawn point, for 2,000 random ellipsoids on the three planes", () => {
    let worst = 0;
    for (let n = 0; n < 2000; n++) {
      const dirs = frame();
      const radii = [0.02 + 0.2 * rnd(), 0.02 + 0.2 * rnd(), 0.02 + 0.2 * rnd()];
      // M = Σ vᵢ vᵢᵀ / rᵢ², in full
      const M = [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
      for (let i = 0; i < 3; i++) for (let r = 0; r < 3; r++) for (let c = 0; c < 3; c++) M[r][c] += (dirs[i][r] * dirs[i][c]) / radii[i] ** 2;
      for (const [xa, ya] of [[0, 1], [0, 2], [1, 2]]) {
        const e = fittedEllipse(record(radii, dirs), xa, ya);
        for (let k = 0; k < 24; k++) {
          const [x, y] = drawnPoint(e, (k / 24) * 2 * Math.PI);
          const q = M[xa][xa] * x * x + 2 * M[xa][ya] * x * y + M[ya][ya] * y * y;
          worst = Math.max(worst, Math.abs(q - 1));
        }
      }
    }
    expect(worst).toBeLessThan(1e-9);
  });
});
