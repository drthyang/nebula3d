// The punch + backfill texture check on synthetic slices: fills at the level of
// their surroundings add nothing; fills systematically brighter are flagged; a
// diffuse that peaks at the nodes, filled as a smooth interpolation does, is
// not (docs/pilot-review.md, finding 4). And on a grid too coarse to leave a
// hole's rim on its own side of the midpoint to the next node, a cut is not
// judged, and says why. Last, why texture_check reads the fills in 3-D since
// plan 4.2: on a cut, a hole crossed at its pole reads under the floor, a
// satellite beside a node as much as the node itself.

import { describe, expect, it } from "vitest";

import { GRID_TOO_COARSE } from "../metrics/coarse";
import { azimuthalTexture, FILL_BIAS_FLOOR, holeReach, nodeSpacing, RIM, roomForRims, textureMetrics } from "../metrics/texture";
import { qAzimuth, qRadius } from "../context/pipelineContext";
import { planarAzimuth } from "../metrics/sliceStats";
import { makeSlice } from "./helpers";

// Deterministic noise in [-1, 1).
const noise = (ix: number, iy: number) => (((ix * 7919 + iy * 104729) % 1000) / 500) - 1;
const N = 61;
// The cut spans ±3 r.l.u., 0.1 r.l.u. a voxel: the nodes, at integer h and k, are 10 voxels apart.
const HALF = 3;
const slice = (f: (x: number, y: number, ix: number, iy: number) => number, half = HALF) => makeSlice(N, N, f, { half });
// Holes: 3×3 squares on the nodes, away from the edge.
const isHole = (ix: number, iy: number) =>
  ix > 3 && iy > 3 && ix < N - 4 && iy < N - 4 && Math.abs(((ix + 5) % 10) - 5) <= 1 && Math.abs(((iy + 5) % 10) - 5) <= 1;
const diffuse = (ix: number, iy: number) => 100 + 4 * noise(ix, iy);

const before = slice((_x, _y, ix, iy) => diffuse(ix, iy) + (isHole(ix, iy) ? 500 : 0));
const punched = slice((_x, _y, ix, iy) => (isHole(ix, iy) ? NaN : diffuse(ix, iy)));

describe("textureMetrics", () => {
  it("finds no texture when the fills match their surroundings", () => {
    const filled = slice((_x, _y, ix, iy) => diffuse(ix, iy));
    const m = textureMetrics(before, punched, filled)!;
    expect(m.n_holes).toBe(25);
    expect(m.not_judged).toBeUndefined();
    expect(Math.abs(m.median_fill_bias_sigma!)).toBeLessThan(0.5);
    expect(m.systematic_fill_bias).toBe(false);
    expect(m.azimuthal_ratio!).toBeGreaterThan(0.8);
    expect(m.azimuthal_ratio!).toBeLessThan(1.25);
  });

  it("flags fills that sit brighter than their rims at every node", () => {
    const filled = slice((_x, _y, ix, iy) => diffuse(ix, iy) + (isHole(ix, iy) ? 30 : 0));
    const m = textureMetrics(before, punched, filled)!;
    expect(m.median_fill_bias_sigma!).toBeGreaterThan(3);
    expect(m.median_fill_bias_level!).toBeCloseTo(0.3, 1);
    expect(m.above_fraction).toBe(1);
    expect(m.systematic_fill_bias).toBe(true);
    expect(m.azimuthal_ratio!).toBeGreaterThan(1.25);
  });

  // A diffuse peaked at every node (thermal diffuse scattering), rising toward
  // it by 0.15 of the level per voxel, as the rims of the dev control do.
  const cheb = (ix: number, iy: number) => Math.max(Math.abs(((ix + 5) % 10) - 5), Math.abs(((iy + 5) % 10) - 5));
  const peaked = (ix: number, iy: number) => 100 + 15 * Math.max(0, 6 - cheb(ix, iy)) + 2 * noise(ix, iy);
  const punchedPeaked = slice((_x, _y, ix, iy) => (isHole(ix, iy) ? NaN : peaked(ix, iy)));
  // Fills anywhere from the diffuse at the hole's edge carried in (what a
  // harmonic fill gives) to its rise continued to the node (the truth here).
  const fillPeaked = (fill: (ix: number, iy: number) => number) =>
    slice((_x, _y, ix, iy) => (isHole(ix, iy) ? fill(ix, iy) : peaked(ix, iy)));
  const atEdge = (offset: number) => fillPeaked((ix, iy) => 100 + 15 * 4 + noise(ix, iy) + offset);
  const risen = fillPeaked((ix, iy) => 100 + 15 * (6 - cheb(ix, iy)) + noise(ix, iy));

  it("does not flag a smooth fill of a diffuse that peaks at the nodes, which sits above its rim's median", () => {
    for (const filled of [atEdge(0), risen]) {
      const m = textureMetrics(punchedPeaked, punchedPeaked, filled)!;
      expect(m.n_holes).toBe(25);
      expect(Math.abs(m.median_fill_bias_level!)).toBeLessThan(0.02); // inside the range the rim allows
      expect(m.systematic_fill_bias).toBe(false);
    }
  });

  it("flags such fills darker than the diffuse at their edge, or brighter than its rise allows", () => {
    const dark = textureMetrics(punchedPeaked, punchedPeaked, atEdge(-40))!;
    expect(dark.median_fill_bias_level!).toBeLessThan(-0.2);
    expect(dark.below_fraction).toBe(1);
    expect(dark.systematic_fill_bias).toBe(true);
    const bright = textureMetrics(punchedPeaked, punchedPeaked, fillPeaked((ix, iy) => 100 + 15 * (6 - cheb(ix, iy)) + 40))!;
    expect(bright.median_fill_bias_level!).toBeGreaterThan(0.2);
    expect(bright.above_fraction).toBe(1);
    expect(bright.systematic_fill_bias).toBe(true);
  });

  it("does not count a bias that is many σ on good statistics but a small share of the diffuse level", () => {
    // Noise of 0.1 on a level of 100: fills 5 above (5 % of the level) are 50σ off.
    const quiet = (ix: number, iy: number) => 100 + 0.1 * noise(ix, iy);
    const p = slice((_x, _y, ix, iy) => (isHole(ix, iy) ? NaN : quiet(ix, iy)));
    const f = slice((_x, _y, ix, iy) => quiet(ix, iy) + (isHole(ix, iy) ? 5 : 0));
    const m = textureMetrics(p, p, f)!;
    expect(m.median_fill_bias_sigma!).toBeGreaterThan(10);
    expect(m.median_fill_bias_level!).toBeCloseTo(0.05, 2);
    expect(m.systematic_fill_bias).toBe(false);
  });

  it("needs the punched and backfilled slices", () => {
    expect(textureMetrics(before, null, punched)).toBeNull();
  });
});

describe("room for the rims", () => {
  // The same 3×3 holes reach one voxel from their centres: with their rims of
  // RIM voxels they need the nodes 2·(1 + RIM) = 10 voxels apart, as they are.
  it("reads the nodes off the cut's grid, and each hole's reach off its box", () => {
    expect(nodeSpacing(punched)).toBeCloseTo(10, 9);
    expect(nodeSpacing(slice(() => 0, 6))).toBeCloseTo(5, 9); // 0.2 r.l.u. a voxel
    // A 2×2 square and one more voxel to its side: centre (x, y) = (5.8, 5.6), its box x 5–7, y 5–6.
    const hole = [5 * N + 5, 5 * N + 6, 6 * N + 5, 6 * N + 6, 6 * N + 7];
    expect(holeReach(hole, N)).toBeCloseTo(1.2, 9);
    expect(holeReach([3 * N + 3], N)).toBe(0);
  });

  it("judges a cut whose median hole keeps its rim on its own side of the midpoint, and only that", () => {
    const at = (spacing: number) => slice(() => 0, (N - 1) / 2 / spacing); // the nodes `spacing` voxels apart
    // Every limit from the rule's own constant, RIM: room for the rim at 2·(r + RIM), none a voxel short.
    for (const r of [0, 1, 2.5]) {
      expect(roomForRims(at(2 * (r + RIM)), [r, r, r])).toBeNull();
      expect(roomForRims(at(2 * (r + RIM) - 1), [r, r, r])).toMatch(new RegExp(`^${GRID_TOO_COARSE}: `));
    }
    // The median hole decides: the larger holes of a minority do not.
    expect(roomForRims(at(10), [1, 1, 1, 4, 4])).toBeNull();
    expect(roomForRims(at(10), [1, 1, 4, 4, 4])).toBe(`${GRID_TOO_COARSE}: the nodes are 10 voxels apart, under 16: a hole reaches 4 voxels and its rim ${RIM} more`);
    expect(roomForRims(at(10), [])).toBeNull(); // no hole: nothing to judge, not too coarse
  });

  it("does not judge a cut whose nodes are too close for its holes' rims, and says why", () => {
    // The same holes and fills, on a grid twice as coarse: 0.2 r.l.u. a voxel puts the nodes 5 voxels apart.
    const coarse = (f: (x: number, y: number, ix: number, iy: number) => number) => slice(f, 6);
    const bright = textureMetrics(
      coarse((_x, _y, ix, iy) => diffuse(ix, iy) + (isHole(ix, iy) ? 500 : 0)),
      coarse((_x, _y, ix, iy) => (isHole(ix, iy) ? NaN : diffuse(ix, iy))),
      coarse((_x, _y, ix, iy) => diffuse(ix, iy) + (isHole(ix, iy) ? 30 : 0)),
    )!;
    expect(bright).toMatchObject({
      n_holes: 25,
      not_judged: `${GRID_TOO_COARSE}: the nodes are 5 voxels apart, under 10: a hole reaches 1 voxel and its rim ${RIM} more`,
      median_fill_bias_sigma: null,
      median_fill_bias_level: null,
      above_fraction: null,
      below_fraction: null,
      systematic_fill_bias: null, // not "false": no verdict either way
    });
    // The azimuthal texture is no hole's measure: it is still read.
    expect(bright.azimuthal_ratio!).toBeGreaterThan(1.25);
  });
});

describe("the azimuthal texture, on its own", () => {
  it("is textureMetrics' azimuthal part, and needs the punched and backfilled cuts", () => {
    const filled = slice((_x, _y, ix, iy) => diffuse(ix, iy) + (isHole(ix, iy) ? 30 : 0));
    const { azimuthal_variation_before, azimuthal_variation_after, azimuthal_ratio } = textureMetrics(before, punched, filled)!;
    expect(azimuthalTexture(before, punched, filled)).toEqual({ azimuthal_variation_before, azimuthal_variation_after, azimuthal_ratio });
    expect(azimuthal_ratio!).toBeGreaterThan(1.25);
    expect(azimuthalTexture(before, null, filled)).toEqual({ azimuthal_variation_before: null, azimuthal_variation_after: null, azimuthal_ratio: null });
  });
});

// The case texture_check reads in 3-D since plan 4.2 (docs/pipeline.md, the
// fills' texture): tests/test_fill_texture.py's lattice with satellites, built
// here as it builds it, its noise deterministic. An 81³ grid at 0.05 r.l.u. a
// voxel; a diffuse sharply peaked (a Gaussian of 4 voxels, as high as the
// level) at every node, 20 voxels apart, and at a satellite beside each, at
// (½, ½, 0.15) r.l.u.; each punched as a ball of 3 voxels and filled 12 % too
// high, the gap band a voxel deep filled with the diffuse. In 3-D every node
// and every whole satellite reads 0.28 to 0.30 of its level outside its range
// (the server's read of the same lattice: tools.test.ts, texture_check).
describe("the per-cut rule on satellites beside the nodes", () => {
  const n = 81;
  const half = (n - 1) / 2; // voxels each side of the centre
  const ks = [-40, -20, 0, 20, 40];
  const peaks = ks.flatMap((a) => ks.flatMap((b) => ks.flatMap((c) => [[a, b, c], [a + 10, b + 10, c + 3]])));
  const r2 = (p: number[], h: number, k: number, l: number) => (h - p[0]) ** 2 + (k - p[1]) ** 2 + (l - p[2]) ** 2;
  const truth = (h: number, k: number, l: number) =>
    1 + 0.05 * Math.cos((2 * Math.PI * h) / 97) * Math.cos((2 * Math.PI * k) / 89) + peaks.reduce((s, p) => s + Math.exp((-0.5 * r2(p, h, k, l)) / 16), 0);
  const inHole = (h: number, k: number, l: number) => peaks.some((p) => r2(p, h, k, l) <= 9);
  const inBand = (h: number, k: number, l: number) =>
    !inHole(h, k, l) &&
    [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]].some(([a, b, c]) => inHole(h + a, k + b, l + c));
  const measured = (h: number, k: number, l: number) =>
    truth(h, k, l) + 0.01 * (((((h + 41) * 7919 + (k + 41) * 104729 + (l + 41) * 1299709) % 1009) / 504.5) - 1);
  /** The H–K cut l voxels from the centre, as the slice endpoint gives its three stages. */
  const cutAt = (l: number) => {
    const at = (f: (h: number, k: number) => number) => makeSlice(n, n, (_x, _y, ix, iy) => f(ix - half, iy - half), { half: 2 });
    const fill = (h: number, k: number) => (inHole(h, k, l) ? 1.12 * truth(h, k, l) : inBand(h, k, l) ? truth(h, k, l) : measured(h, k, l));
    return [at((h, k) => measured(h, k, l)), at((h, k) => (inHole(h, k, l) ? NaN : measured(h, k, l))), at(fill)] as const;
  };

  it("reads holes crossed at their poles under the floor, and nodes crossed at their centres past it", () => {
    // Three voxels above the satellites' centres: their upper poles alone, a voxel each (16 inside the box).
    const satellitePoles = textureMetrics(...cutAt(6))!;
    expect(satellitePoles.n_holes).toBe(16);
    // Three below the nodes' centres: their lower poles alone.
    const nodePoles = textureMetrics(...cutAt(-3))!;
    expect(nodePoles.n_holes).toBe(25);
    for (const m of [satellitePoles, nodePoles]) {
      expect(m.above_fraction).toBe(1); // every one above its range ...
      expect(m.median_fill_bias_level!).toBeLessThan(FILL_BIAS_FLOOR); // ... and under the floor
      expect(m.systematic_fill_bias).toBe(false);
    }
    // The nodes' plane, l = 0: 25 nodes crossed at their centres carry the cut, their satellites' lower poles beside them.
    const nodes = textureMetrics(...cutAt(0))!;
    expect(nodes.n_holes).toBe(25 + 16);
    expect(nodes.median_fill_bias_level!).toBeGreaterThan(FILL_BIAS_FLOOR);
    expect(nodes.systematic_fill_bias).toBe(true);
  });
});

// The sectors around a |Q| shell are equal in the true azimuth of Q on the cut, whatever the
// cell: 24 of 15° each. Taken from atan2(k, h) of the r.l.u. values they are equal only where
// the cut's two axes are at right angles and of one length.
describe("the azimuthal texture's sectors", () => {
  const DEG = Math.PI / 180;
  const hexagonal = { lattice: { a: 4.5, b: 4.5, c: 4, alpha: 90, beta: 90, gamma: 120 } };
  const orthorhombic = { lattice: { a: 4.5, b: 6.5, c: 4, alpha: 90, beta: 90, gamma: 90 } };
  const monoclinic = { lattice: { a: 4.5, b: 4, c: 4.5, alpha: 90, beta: 120, gamma: 90 } };
  const tetragonal = { lattice: { a: 4.5, b: 4.5, c: 6, alpha: 90, beta: 90, gamma: 90 } };
  const cubic = { lattice: { a: 4, b: 4, c: 4, alpha: 90, beta: 90, gamma: 90 } };

  it("the azimuth of Q on a hexagonal a*–b* cut: b* at 60° from a*", () => {
    const az = qAzimuth("hk0", 0, hexagonal)!;
    expect(az(1, 0) / DEG).toBeCloseTo(0, 10);
    expect(az(0, 1) / DEG).toBeCloseTo(60, 10);
    expect(az(1, 1) / DEG).toBeCloseTo(30, 10);
    expect(az(-1, 2) / DEG).toBeCloseTo(90, 10);
    expect(Math.abs(az(-1, 0)) / DEG).toBeCloseTo(180, 10); // ±180° is one direction
    expect(az(0, -1) / DEG).toBeCloseTo(-120, 10);
  });

  it("on an orthorhombic cut with a ≠ b: the angle of (h·|a*|, k·|b*|)", () => {
    const az = qAzimuth("hk0", 0, orthorhombic)!;
    // |a*| / |b*| = b / a = 6.5 / 4.5
    expect(az(1, 1)).toBeCloseTo(Math.atan2(4.5, 6.5), 12);
    expect(az(0, 1) / DEG).toBeCloseTo(90, 10);
  });

  it("about the shells' centre on a cut whose third axis leans into it", () => {
    // Monoclinic (b unique, β = 120°): on H–K at L = 1 the point nearest the origin is at
    // h = −c*·a* / |a*|² = −½ (|a*| = |c*|, at 60°), and the |Q| shells are circles about it.
    const az = qAzimuth("hk0", 1, monoclinic)!;
    expect(az(-0.5 + 0.3, 0) / DEG).toBeCloseTo(0, 10);
    expect(az(-0.5, 0.3) / DEG).toBeCloseTo(90, 10);
    expect(Math.abs(az(-0.5 - 0.3, 0)) / DEG).toBeCloseTo(180, 10);
  });

  it("is atan2(k, h) itself where the cut's axes are at right angles and of one length", () => {
    for (const plane of ["hk0", "h0l", "0kl"]) for (const cut of [0, 0.5]) expect(qAzimuth(plane, cut, cubic)).toBe(planarAzimuth);
    for (const cut of [0, 0.5]) expect(qAzimuth("hk0", cut, tetragonal)).toBe(planarAzimuth);
    expect(qAzimuth("h0l", 0, tetragonal)).not.toBe(planarAzimuth);
    expect(qAzimuth("hk0", 0, hexagonal)).not.toBe(planarAzimuth);
    expect(qAzimuth("hk0", 0, null)).toBeUndefined();
  });

  // A diffuse that varies as cos(nφ) of the true azimuth, on a cut over ±4 r.l.u.
  const variation = (meta: typeof hexagonal, n: number) => {
    const az = qAzimuth("hk0", 0, meta)!;
    const s = makeSlice(161, 161, (h, k) => 1 + 0.3 * Math.cos(n * az(h, k)), { half: 4 });
    return {
      true: azimuthalTexture(null, s, s, qRadius("hk0", 0, meta), az).azimuthal_variation_after!,
      rlu: azimuthalTexture(null, s, s, qRadius("hk0", 0, meta)).azimuthal_variation_after!,
    };
  };

  it.each([["hexagonal", hexagonal], ["orthorhombic a ≠ b", orthorhombic]] as const)("%s: twelve-fold variation averages out over 15° sectors", (_name, meta) => {
    // cos(12φ) has a period of 30°, two sectors: each sector's mean is that of the shell.
    const v = variation(meta, 12);
    expect(v.true).toBeLessThan(0.03);
    // Sectors of atan2(k, h) span 9° to 25° of the true azimuth and do not average it out.
    expect(v.rlu).toBeGreaterThan(0.1);
  });

  it.each([["hexagonal", hexagonal], ["orthorhombic a ≠ b", orthorhombic]] as const)("%s: six-fold variation of 0.3 reads 0.19", (_name, meta) => {
    // A sector's mean of cos(6φ) is ±cos 45°·sin 45°/(π/4): the spread over the sectors is
    // 0.3 × 0.9003 × 0.7071 = 0.191.
    expect(variation(meta, 6).true).toBeCloseTo(0.191, 2);
  });
});
