// The Configure preview's overlay geometry: footprints map to the view's
// pixels through the same viewport the canvas draws by (so they stay on the
// peaks at any zoom), the nodes drawn are those in view on the slice's extent,
// and Auto's reference cut is the origin, or the range end nearest it.

import { describe, expect, it } from "vitest";

import { ellipseForNode, ellipseToPixels, originCut, qEllipseForPlane, qShapeMatrix, visibleNodes, type PunchGeom } from "../punchGeometry";
import { displayToPixel, type Viewport } from "../viewport";

const close = (a: number, b: number, eps = 1e-9) => expect(Math.abs(a - b)).toBeLessThan(eps);

describe("ellipseToPixels", () => {
  const v: Viewport = { cx: 0, cy: 0, half: 5 };

  it("maps the centre through the viewport and the half-axes at its one scale", () => {
    const p = ellipseToPixels({ cx: 1, cy: 2, rx: 0.5, ry: 0.25, angle: 0 }, v, 100, 100);
    expect(p).toEqual({ cx: 60, cy: 30, rx: 5, ry: 2.5, angle: 0 });
  });

  it("uses the shorter side for the scale in a wide view, as the canvas does", () => {
    const p = ellipseToPixels({ cx: 1, cy: 0, rx: 1, ry: 1, angle: 0 }, v, 200, 100);
    expect([p.cx, p.cy, p.rx]).toEqual([110, 50, 10]);
  });

  it("mirrors the tilt, so a point on the major axis lands where displayToPixel puts it", () => {
    const e = { cx: 1, cy: -1, rx: 2, ry: 0.5, angle: 30 };
    const p = ellipseToPixels(e, v, 160, 120);
    expect(p.angle).toBe(-30);
    const a = (e.angle * Math.PI) / 180;
    const [X, Y] = displayToPixel(v, e.cx + e.rx * Math.cos(a), e.cy + e.rx * Math.sin(a), 160, 120);
    // SVG rotate(θ) turns (1, 0) to (cos θ, sin θ) in pixels (y down).
    const t = (p.angle * Math.PI) / 180;
    close(p.cx + p.rx * Math.cos(t), X);
    close(p.cy + p.rx * Math.sin(t), Y);
  });

  it("follows a zoom: half the window, twice the size", () => {
    const e = { cx: 0.5, cy: 0.5, rx: 0.1, ry: 0.1, angle: 0 };
    const zoomed = ellipseToPixels(e, { cx: 0.5, cy: 0.5, half: 2.5 }, 100, 100);
    expect(zoomed).toMatchObject({ cx: 50, cy: 50, rx: 2 });
    expect(ellipseToPixels(e, v, 100, 100).rx).toBe(1);
  });
});

describe("visibleNodes", () => {
  const base = { w: 100, h: 100, qScaleX: 1, qScaleY: 1, extentX: [-4, 4] as [number, number], extentY: [-4, 4] as [number, number] };

  it("lists the integer nodes in view, a node past each edge included", () => {
    const nodes = visibleNodes({ ...base, viewport: { cx: 0, cy: 0, half: 2 } })!;
    expect(nodes.length).toBe(7 * 7);
    expect(Math.min(...nodes.map((n) => n.x))).toBe(-3);
    expect(Math.max(...nodes.map((n) => n.y))).toBe(3);
  });

  it("keeps to the slice's extent", () => {
    const nodes = visibleNodes({ ...base, viewport: { cx: 0, cy: 0, half: 10 }, extentX: [0, 1.5], extentY: [-1, 1] })!;
    expect(nodes.map((n) => `${n.x},${n.y}`).sort()).toEqual(["0,-1", "0,0", "0,1", "1,-1", "1,0", "1,1"]);
  });

  it("keeps the parent lattice's nodes for a supercell", () => {
    const nodes = visibleNodes({ ...base, viewport: { cx: 0, cy: 0, half: 4 }, cell: [2, 3] })!;
    expect([...new Set(nodes.map((n) => n.x))].sort((a, b) => a - b)).toEqual([-4, -2, 0, 2, 4]);
    expect([...new Set(nodes.map((n) => n.y))].sort((a, b) => a - b)).toEqual([-3, 0, 3]);
  });

  it("reads the view in Å⁻¹ and the nodes in r.l.u.", () => {
    // 2π/a = 2 Å⁻¹ per r.l.u.: a ±2 Å⁻¹ view spans ±1 r.l.u. (±2 with the margin).
    const nodes = visibleNodes({ ...base, viewport: { cx: 0, cy: 0, half: 2 }, qScaleX: 2, qScaleY: 2 })!;
    expect(nodes.length).toBe(5 * 5);
  });

  it("gives up when there would be too many to draw, and writes the origin as 0, never −0", () => {
    expect(visibleNodes({ ...base, viewport: { cx: 0, cy: 0, half: 4 }, max: 10 })).toBeNull();
    const nodes = visibleNodes({ ...base, viewport: { cx: 0, cy: 0, half: 0.4 }, pad: 0 })!;
    expect(nodes).toEqual([{ x: 0, y: 0 }]);
    expect(Object.is(nodes[0].x, -0)).toBe(false);
  });
});

describe("originCut", () => {
  it("is the origin when the range holds it, else the nearest end", () => {
    expect(originCut({ min: -2, max: 3 })).toBe(0);
    expect(originCut({ min: 1, max: 3 })).toBe(1);
    expect(originCut({ min: -3, max: -1 })).toBe(-1);
  });
});

describe("the footprint (moved unchanged from the page)", () => {
  const geom: PunchGeom = {
    r0: 0.1,
    r1: 0.2,
    r2: 0.3,
    frame: "q",
    sphRadii: [0.1, 0.2, 0.3],
    margin: 0,
    mode: "both",
    supercell: [1, 1, 1],
    isQ: true,
    unit: "Å⁻¹",
    ax: ["a*", "b*", "c*"],
    directBeamRadiiQ: [0.16, 0.3, 0.25],
    directBeamMargin: 0,
  };
  const cubic = { a: 4, b: 4, c: 4, alpha: 90, beta: 90, gamma: 90 };
  // The backend's UB carries the 2π (Q = UB·hkl in Å⁻¹): 2π/a on the diagonal of a cubic cell.
  const q = (2 * Math.PI) / 4;
  const ub = [
    [q, 0, 0],
    [0, q, 0],
    [0, 0, q],
  ];

  it("cuts the reciprocal-frame ellipsoid along the plane's axes", () => {
    const hk = qEllipseForPlane("hk", geom, cubic, ub);
    expect([Math.max(hk.rx, hk.ry), Math.min(hk.rx, hk.ry)].map((r) => Number(r.toFixed(9)))).toEqual([0.2, 0.1]);
    const kl = qEllipseForPlane("kl", geom, cubic, ub);
    expect([Math.max(kl.rx, kl.ry), Math.min(kl.rx, kl.ry)].map((r) => Number(r.toFixed(9)))).toEqual([0.3, 0.2]);
  });

  it("is the same at every node in the reciprocal frame, and turns with Q̂ in the spherical one", () => {
    const g = qEllipseForPlane("hk", geom, cubic, ub);
    expect(ellipseForNode("hk", geom, g, cubic, ub, 2, 1, 0)).toBe(g);
    const sph = { ...geom, frame: "spherical", sphRadii: [0.1, 0.3, 0.3] as [number, number, number] };
    const along = ellipseForNode("hk", sph, g, cubic, ub, 2, 0, 0); // Q̂ along a*
    const diag = ellipseForNode("hk", sph, g, cubic, ub, 1, 1, 0); // Q̂ along a* + b*
    // The short (radial) axis lies along Q̂: across a* at (2,0,0), at 45° at (1,1,0).
    const shortAxisAngle = (e: { rx: number; ry: number; angle: number }) => (e.rx < e.ry ? e.angle : e.angle + 90);
    const mod180 = (x: number) => ((x % 180) + 180) % 180;
    close(mod180(shortAxisAngle(along)), 0, 1e-6);
    close(mod180(shortAxisAngle(diag)), 45, 1e-6);
  });
});

// Radii "along a*, b*, c*" on a cell whose reciprocal axes are oblique: the punch's reach along
// each axis, as nebula3d.analysis.bragg.BraggRemover._shape_matrix_from_q_radii builds it
// (tests/test_oblique_cell_geometry.py pins the same on the punch's mask).
describe("the reciprocal-frame footprint on an oblique cell", () => {
  const geom = { r0: 0.2, r1: 0.12, r2: 0.16, frame: "q", sphRadii: [0.1, 0.1, 0.1], margin: 0, mode: "both", supercell: [1, 1, 1], isQ: true, unit: "Å⁻¹", ax: ["a*", "b*", "c*"], directBeamRadiiQ: [0.16, 0.3, 0.25], directBeamMargin: 0 } as PunchGeom;
  // Hexagonal, a = b = 4.5 Å, c = 4 Å, γ = 120°: |a*| = |b*| = 4π/(√3·a) at 60°, c* = 2π/c along z.
  const as = (4 * Math.PI) / (Math.sqrt(3) * 4.5);
  const cs = (2 * Math.PI) / 4;
  const hex = [
    [as, as * 0.5, 0],
    [0, as * Math.sin(Math.PI / 3), 0],
    [0, 0, cs],
  ];
  // Monoclinic, a = c = 4.5 Å, b = 4 Å, β = 120°: a* and c* at 60°.
  const mono = [
    [as, 0, as * 0.5],
    [0, cs, 0],
    [0, 0, as * Math.sin(Math.PI / 3)],
  ];

  // G* = UBᵀ·UB
  const metric = (ub: number[][]) => [0, 1, 2].map((i) => [0, 1, 2].map((j) => ub[0][i] * ub[0][j] + ub[1][i] * ub[1][j] + ub[2][i] * ub[2][j]));
  // How far (Å⁻¹) the punch δᵀ·A·δ ≤ 1 reaches from the node along the H K L direction d: |UB·d| / √(dᵀ·A·d).
  const reach = (a: number[][], ub: number[][], d: number[]) => {
    const quad = (m: number[][]) => d.reduce((t, di, i) => t + di * d.reduce((u, dj, j) => u + m[i][j] * dj, 0), 0);
    return Math.sqrt(quad(metric(ub)) / quad(a));
  };

  it("reaches each radius along its own axis: A_ij = G*_ij / (rᵢ·rⱼ)", () => {
    for (const ub of [hex, mono]) {
      const a = qShapeMatrix(geom, ub)!;
      const g = metric(ub);
      const radii = [geom.r0, geom.r1, geom.r2];
      for (let i = 0; i < 3; i++) {
        close(reach(a, ub, [0, 1, 2].map((j) => (j === i ? 1 : 0))), radii[i], 1e-12);
        for (let j = 0; j < 3; j++) close(a[i][j], g[i][j] / (radii[i] * radii[j]), 1e-9);
      }
    }
  });

  it("with equal radii is the sphere |δQ| ≤ r: as far between the axes as along them", () => {
    // a* − b* is as long as a* on the hexagonal cell, and a* + b* √3 times it. With the three
    // axes for conjugate diameters and nothing between them, diag(|a*ᵢ|²/r²), the punch reached
    // 0.71 r along the first and 1.22 r along the second.
    const round = { ...geom, r0: 0.16, r1: 0.16, r2: 0.16 };
    for (const [ub, between] of [[hex, [[1, -1, 0], [1, 1, 0]]], [mono, [[1, 0, -1], [1, 0, 1]]]] as [number[][], number[][]][]) {
      const a = qShapeMatrix(round, ub)!;
      const g = metric(ub);
      for (const d of [[1, 0, 0], [0, 1, 0], [0, 0, 1], ...between, [2, -1, 3]]) close(reach(a, ub, d), 0.16, 1e-12);
      // A = G* / r², what the Q-sphere of that radius is (BraggRemover._q_shape_matrix)
      for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) expect(a[i][j]).toBe(g[i][j] / (0.16 * 0.16));
    }
  });

  it("draws the a*–b* section of equal radii as the circle |δQ| = r in Q", () => {
    // In the preview's units (X = h·2π/a, Y = k·2π/b) a circle in Q on axes at 60° is an ellipse
    // at 45°: with s = 2π/a over |a*| = sin 60°, its half-axes are r·s/√(1 ∓ cos 60°).
    const lattice = { a: 4.5, b: 4.5, c: 4, alpha: 90, beta: 90, gamma: 120 };
    const e = qEllipseForPlane("hk", { ...geom, r0: 0.16, r1: 0.16, r2: 0.16 }, lattice, hex);
    const s = Math.sin(Math.PI / 3);
    close(e.rx, (0.16 * s) / Math.sqrt(0.5), 1e-12);
    close(e.ry, (0.16 * s) / Math.sqrt(1.5), 1e-12);
    close(Math.abs(e.angle), 45, 1e-9);
  });

  it("keeps the principal radii on a cell whose axes are at right angles", () => {
    const ortho = [
      [(2 * Math.PI) / 4.5, 0, 0],
      [0, (2 * Math.PI) / 4.2, 0],
      [0, 0, (2 * Math.PI) / 4],
    ];
    const a = qShapeMatrix(geom, ortho)!;
    close(a[0][0], ((2 * Math.PI) / 4.5) ** 2 / 0.04, 1e-9);
    close(a[1][1], ((2 * Math.PI) / 4.2) ** 2 / 0.0144, 1e-9);
    close(a[2][2], ((2 * Math.PI) / 4) ** 2 / 0.0256, 1e-9);
  });
});
