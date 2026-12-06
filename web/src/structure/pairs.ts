// Interatomic (pair) vectors for the 3D-ΔPDF structure overlay.
//
// A 3D-ΔPDF is a map of interatomic vectors, not of atoms: its peaks sit at
// u = r_j − r_i + R for atom pairs (i, j) and lattice vectors R.  Its axes are
// those vectors along the data's a, b, c in Å (x_H = u_a·a, …), so a vector
// with fractional components (u_a, u_b, u_c) is drawn at (u_a·a, u_b·b, u_c·c)
// on the ΔPDF's own oblique grid — using the ΔPDF's cell, not the CIF's, so a
// slightly different cell (another temperature) does not shift the markers.
// A CIF cell outside CELL_TOLERANCE (a sub- or supercell, another setting) is
// drawn at its own lengths instead, so each pair keeps its real distance
// (useStructure.ts drawLat), with a warning.
//
// The pair differences r_j − r_i are found once per structure, modulo the
// lattice; a slice then places every lattice translation of them that lies
// within `depth` of the cut plane and inside the slice.

import type { Cell, Site } from "./cif";
import { applyOp, wrap01, type SymOp, type Vec3 } from "./symops";

export interface Atom {
  label: string; // the asymmetric-unit site it was generated from
  element: string;
  frac: Vec3; // in [0, 1)
}

/**
 * Two images of one site closer than this (Å) are the same atom.  A CIF that
 * writes a special position to 3 decimals (0.333, 0.667 for ⅓, ⅔) puts its
 * images up to ~1.5e-3 of the cell apart — 0.005 Å in a 3 Å cell, 0.04 Å in a
 * 25 Å one — while the closest images of one site that are really distinct,
 * the halves of a split (disordered) site, are ≳ 0.1 Å apart, and real
 * interatomic distances start near 0.7 Å (H–H).  0.05 Å sits between, and
 * well under a ΔPDF voxel (≳ 0.1 Å), so merging below it changes no marker.
 * Only images of the same site are compared: two sites stay two atoms however
 * close they are.
 */
export const DUPLICATE_TOLERANCE = 0.05;

/** Atoms in one cell: every site under every operation, duplicates removed. */
export function expandSites(sites: Site[], ops: SymOp[], cell: Cell | null = null): Atom[] {
  // Squared length of a small fractional difference on the cell's metric; with
  // no cell (nothing can be drawn then, only the atoms counted), 5e-3 of the
  // cell along each axis — DUPLICATE_TOLERANCE in a 10 Å cell.
  const g = cell ? metric(cell) : null;
  const tol2 = g ? DUPLICATE_TOLERANCE ** 2 : 25e-6;
  // |d|² = Σᵢⱼ dᵢ·Gᵢⱼ·dⱼ (Å²) for a fractional d:
  // G₁₁d₁² + G₂₂d₂² + G₃₃d₃² + 2·(G₁₂d₁d₂ + G₁₃d₁d₃ + G₂₃d₂d₃)
  const len2 = (d: Vec3) =>
    g
      ? g[0] * d[0] * d[0] + g[1] * d[1] * d[1] + g[2] * d[2] * d[2] +
        2 * (g[3] * d[0] * d[1] + g[4] * d[0] * d[2] + g[5] * d[1] * d[2])
      : Math.max(d[0] * d[0], d[1] * d[1], d[2] * d[2]);
  const atoms: Atom[] = [];
  for (const s of sites) {
    const mine: Vec3[] = [];
    for (const op of ops) {
      const p = applyOp(op, [s.x, s.y, s.z]).map(wrap01) as Vec3;
      const dup = mine.some((q) => {
        // the nearest image: each fractional difference Δ − round(Δ), in [−½, ½]
        const d = q.map((v, k) => v - p[k] - Math.round(v - p[k])) as Vec3;
        return len2(d) < tol2;
      });
      if (dup) continue;
      mine.push(p);
      atoms.push({ label: s.label, element: s.element, frac: p });
    }
  }
  return atoms;
}

/** The metric tensor's (G11, G22, G33, G12, G13, G23), Å². */
function metric(c: Cell): number[] {
  const cos = (x: number) => (Math.abs(x - 90) < 1e-9 ? 0 : Math.cos((x * Math.PI) / 180));
  // Gᵢⱼ = aᵢ·aⱼ: (a², b², c², a·b·cos γ, a·c·cos β, b·c·cos α)
  return [c.a * c.a, c.b * c.b, c.c * c.c, c.a * c.b * cos(c.gamma), c.a * c.c * cos(c.beta), c.b * c.c * cos(c.alpha)];
}

/** Axis permutations: data axis i is the CIF's axis perm[i]. */
export const PERMUTATIONS: readonly (readonly [number, number, number])[] = [
  [0, 1, 2],
  [0, 2, 1],
  [1, 0, 2],
  [1, 2, 0],
  [2, 0, 1],
  [2, 1, 0],
];

/** "abc", "acb", …: which CIF axes become the data's a, b, c. */
export function permLabel(perm: readonly number[]): string {
  return perm.map((k) => "abc"[k]).join("");
}

export function permuteAtoms(atoms: Atom[], perm: readonly number[]): Atom[] {
  if (perm[0] === 0 && perm[1] === 1 && perm[2] === 2) return atoms;
  return atoms.map((a) => ({ ...a, frac: [a.frac[perm[0]], a.frac[perm[1]], a.frac[perm[2]]] }));
}

export interface CellFit {
  length: number; // largest relative length difference
  angle: number; // largest angle difference, degrees
}

const lengths = (c: Cell): Vec3 => [c.a, c.b, c.c];
const angles = (c: Cell): Vec3 => [c.alpha, c.beta, c.gamma];

/**
 * How far the CIF cell, with its axes permuted, is from the data's.  The angle
 * opposite data axis i (α for a, …) is the CIF angle opposite axis perm[i].
 */
export function cellFit(cif: Cell, data: Cell, perm: readonly number[]): CellFit {
  const lc = lengths(cif), ld = lengths(data), ac = angles(cif), ad = angles(data);
  let length = 0, angle = 0;
  for (let i = 0; i < 3; i++) {
    length = Math.max(length, Math.abs(lc[perm[i]] - ld[i]) / ld[i]);
    angle = Math.max(angle, Math.abs(ac[perm[i]] - ad[i]));
  }
  return { length, angle };
}

/** Cells agree when lengths are within 3 % and angles within 1°. */
export const CELL_TOLERANCE: CellFit = { length: 0.03, angle: 1 };

export function cellMatches(f: CellFit): boolean {
  return f.length <= CELL_TOLERANCE.length && f.angle <= CELL_TOLERANCE.angle;
}

/** The permutation that best matches the data's cell, if any matches. */
export function bestPermutation(cif: Cell, data: Cell): number | null {
  let best: number | null = null;
  let bestScore = Infinity;
  PERMUTATIONS.forEach((p, i) => {
    const f = cellFit(cif, data, p);
    const score = f.length + f.angle / 100;
    if (cellMatches(f) && score < bestScore - 1e-12) {
      best = i;
      bestScore = score;
    }
  });
  return best;
}

/** One pair difference r_to − r_from (mod the lattice) and how many pairs per cell give it. */
export interface PairDiff {
  d: Vec3; // fractional, in [0, 1)
  from: string; // site labels
  to: string;
  key: string; // unordered element pair, e.g. "Na–Cl"
  count: number;
  // Which of the structure's distinct differences this is (pairVectors): pairs
  // of different sites that give one difference share it, and its ΔPDF value.
  vec: number;
}

/** Elements in the order their sites first appear. */
export function elementOrder(atoms: readonly { element: string }[]): string[] {
  const out: string[] = [];
  for (const a of atoms) if (!out.includes(a.element)) out.push(a.element);
  return out;
}

/** The unordered pair key of two elements, ordered as in `order`. */
export function pairKey(e1: string, e2: string, order: string[]): string {
  return order.indexOf(e1) <= order.indexOf(e2) ? `${e1}–${e2}` : `${e2}–${e1}`;
}

/**
 * All pair differences of the cell's atoms, grouped by (from, to, difference).
 * There are N² pairs, so the work is kept to the grouping that can merge
 * anything: pairs are taken site pair by site pair, a site pair with one atom
 * at each end (every pair of a P1 supercell) is one difference as it stands,
 * and the others are grouped on a number key (the difference to 1e-5 of the
 * cell), not a string.  Each difference also gets the index of its vector
 * among the distinct ones of the whole structure (`vec`), in order of first
 * appearance.
 */
export function pairDifferences(atoms: Atom[]): PairDiff[] {
  const order = elementOrder(atoms);
  const S = 1e5;
  const bySite = new Map<string, { atom: Atom; g: number[] }[]>();
  for (const a of atoms) {
    let list = bySite.get(a.label);
    if (!list) bySite.set(a.label, (list = []));
    list.push({ atom: a, g: a.frac.map((v) => Math.round(v * S)) });
  }
  const sites = [...bySite.values()];
  const out: PairDiff[] = [];
  const vecs = new Map<number, number>();
  for (const from of sites) {
    for (const to of sites) {
      const key = pairKey(from[0].atom.element, to[0].atom.element, order);
      const groups = from.length * to.length > 1 ? new Map<number, PairDiff>() : null;
      for (const ai of from) {
        for (const aj of to) {
          // r_j − r_i mod the lattice on the 1e-5 grid: n = (g_j − g_i) mod S in [0, S), d = n/S
          const n0 = (((aj.g[0] - ai.g[0]) % S) + S) % S;
          const n1 = (((aj.g[1] - ai.g[1]) % S) + S) % S;
          const n2 = (((aj.g[2] - ai.g[2]) % S) + S) % S;
          const k = (n0 * S + n1) * S + n2;
          const hit = groups?.get(k);
          if (hit) {
            hit.count++;
            continue;
          }
          let vec = vecs.get(k);
          if (vec === undefined) vecs.set(k, (vec = vecs.size));
          const p: PairDiff = { d: [n0 / S, n1 / S, n2 / S], from: ai.atom.label, to: aj.atom.label, key, count: 1, vec };
          groups?.set(k, p);
          out.push(p);
        }
      }
    }
  }
  return out;
}

/**
 * The structure's distinct pair differences, three fractions of the cell each
 * (along the ΔPDF's a, b, c), at the index its PairDiffs carry as `vec`: what
 * the ΔPDF is read at, once for the whole volume (api/client fetchPairSignal).
 */
export function pairVectors(diffs: readonly PairDiff[]): Float64Array {
  let n = 0;
  for (const p of diffs) n = Math.max(n, p.vec + 1);
  const out = new Float64Array(3 * n);
  for (const p of diffs) out.set(p.d, 3 * p.vec);
  return out;
}

/** A marker on one ΔPDF slice: one vector of one element pair. */
export interface Marker {
  h: number; // in-plane coordinates on the slice's oblique grid (Å)
  v: number;
  off: number; // distance from the cut plane along the cut axis (Å)
  u: Vec3; // the vector along a, b, c (Å)
  vec: number; // its pair difference (PairDiff.vec) and the lattice translation
  n: Vec3; // added to it along a, b, c: where the ΔPDF's value for it is kept
  key: string; // element pair
  mult: number; // pairs per cell at this vector
  pairs: { from: string; to: string; count: number }[];
}

export interface SliceSpec {
  lat: Vec3; // the ΔPDF's a, b, c (Å)
  axes: [number, number, number]; // horizontal, vertical, cut axis (0 = a, 1 = b, 2 = c)
  cut: number; // the cut plane along the cut axis (Å)
  depth: number; // half-thickness of the slab around the cut (Å)
  hRange: [number, number]; // slice extent along the in-plane axes (Å)
  vRange: [number, number];
  origin?: string | null; // only pairs starting on this site
  hidden?: ReadonlySet<string>; // element pairs not drawn
}

/** Every pair vector within the slab around one cut, merged per (vector, element pair). */
export function sliceMarkers(diffs: PairDiff[], s: SliceSpec): Marker[] {
  const [ih, iv, ic] = s.axes;
  const Lh = s.lat[ih], Lv = s.lat[iv], Lc = s.lat[ic];
  if (!(Lh > 0 && Lv > 0 && Lc > 0)) return [];
  const eps = 1e-9;
  const out = new Map<string, Marker>();
  for (const p of diffs) {
    if (s.origin && p.from !== s.origin) continue;
    if (s.hidden?.has(p.key)) continue;
    const dc = p.d[ic], dh = p.d[ih], dv = p.d[iv];
    // u = (d + n)·L along each axis (Å): the difference d plus n whole cells.  lo ≤ (d + n)·L ≤ hi
    // gives the integers n from ⌈lo/L − d⌉ to ⌊hi/L − d⌋ (cut: the slab; in-plane: the slice).
    for (let nc = Math.ceil((s.cut - s.depth) / Lc - dc - eps); nc <= Math.floor((s.cut + s.depth) / Lc - dc + eps); nc++) {
      const c = (dc + nc) * Lc;
      for (let nh = Math.ceil(s.hRange[0] / Lh - dh - eps); nh <= Math.floor(s.hRange[1] / Lh - dh + eps); nh++) {
        const h = (dh + nh) * Lh;
        for (let nv = Math.ceil(s.vRange[0] / Lv - dv - eps); nv <= Math.floor(s.vRange[1] / Lv - dv + eps); nv++) {
          const v = (dv + nv) * Lv;
          if (Math.abs(h) < 1e-6 && Math.abs(v) < 1e-6 && Math.abs(c) < 1e-6) continue; // u = 0
          const k = `${p.key}|${h.toFixed(3)}|${v.toFixed(3)}|${c.toFixed(3)}`;
          let m = out.get(k);
          if (!m) {
            const u: Vec3 = [0, 0, 0];
            u[ih] = h;
            u[iv] = v;
            u[ic] = c;
            const n: Vec3 = [0, 0, 0];
            n[ih] = nh;
            n[iv] = nv;
            n[ic] = nc;
            m = { h, v, off: c - s.cut, u, vec: p.vec, n, key: p.key, mult: 0, pairs: [] };
            out.set(k, m);
          }
          m.mult += p.count;
          const pr = m.pairs.find((q) => q.from === p.from && q.to === p.to);
          if (pr) pr.count += p.count;
          else m.pairs.push({ from: p.from, to: p.to, count: p.count });
        }
      }
    }
  }
  return [...out.values()];
}

/** True length (Å) of a vector given along a, b, c in Å, for cell angles in degrees. */
export function vectorLength(u: Vec3, angles: Vec3): number {
  const [ca, cb, cg] = angles.map((x) => (Math.abs(x - 90) < 1e-9 ? 0 : Math.cos((x * Math.PI) / 180)));
  // |u|² = u_a² + u_b² + u_c² + 2·(u_a·u_b·cos γ + u_a·u_c·cos β + u_b·u_c·cos α), Å²
  const q = u[0] ** 2 + u[1] ** 2 + u[2] ** 2 + 2 * (u[0] * u[1] * cg + u[0] * u[2] * cb + u[1] * u[2] * ca);
  return Math.sqrt(Math.max(0, q));
}
