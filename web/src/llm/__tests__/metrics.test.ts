import { describe, expect, it } from "vitest";

import { qRadius } from "../context/pipelineContext";
import { backfillMetrics } from "../metrics/backfill";
import { dpdfMetrics } from "../metrics/dpdf";
import { FLATTEN_FLOOR_PERCENTILE, flattenJudging, flattenMetrics, pedestalLeft } from "../metrics/flatten";
import { ringEnergy, ringMetrics } from "../metrics/rings";
import { BEAM_Q, BRAGG_REACH_Q, NODE_TOL_VOXELS, scanLeftoverPeaks, summarizePeakProfile, TAIL_SHARE } from "../metrics/punch";
import { percentile, robustStats } from "../metrics/sliceStats";
import { sectionSymmetry } from "../metrics/symmetry";
import type { BraggProfile } from "../../api/types";
import { ORIGIN_EXCLUDED } from "../../components/dpdfLevels";
import { labelsOn, makeSlice, onTheThirds } from "./helpers";

describe("sliceStats", () => {
  it("robustStats ignores NaN and reports median/negative fraction", () => {
    const data = new Float32Array([1, 2, 3, 4, -1, NaN]);
    const s = robustStats(data)!;
    expect(s.n).toBe(5);
    expect(s.median).toBe(2);
    expect(s.negativeFraction).toBeCloseTo(0.2, 6);
  });

  it("percentile interpolates on the sorted values", () => {
    expect(percentile([0, 10], 0.5)).toBe(5);
    expect(percentile([1, 2, 3, 4, 5], 0)).toBe(1);
    expect(percentile([1, 2, 3, 4, 5], 1)).toBe(5);
  });
});

describe("section symmetry", () => {
  // On the oblique hexagonal grid, cos u + cos v + cos(u − v) is invariant under
  // the six-fold (u, v) → (u − v, u) and the mirror (u, v) → (v, u).
  const hex = (extra: (u: number, v: number) => number) => {
    const s = makeSlice(41, 41, (u, v) => Math.cos(0.7 * u) + Math.cos(0.7 * v) + Math.cos(0.7 * (u - v)) + extra(u, v));
    s.header.axes_angle = 120;
    return s;
  };
  const cell = { a: 8, b: 8 };

  it("finds a hexagonally symmetric section symmetric under every operation", () => {
    const sym = sectionSymmetry(hex(() => 0), cell)!;
    expect(sym.kind).toBe("hexagonal");
    expect(sym.ops.map((o) => o.op)).toEqual(["six-fold (60°)", "three-fold (120°)", "two-fold (180°)", "mirror (a ↔ b)"]);
    for (const o of sym.ops) expect(o.rms_difference).toBeLessThan(1e-9);
  });

  it("sees a break, and which operations it breaks", () => {
    // A term even under the two-fold but not under the six-fold or the mirror.
    const sym = sectionSymmetry(hex((u) => 0.3 * Math.cos(0.5 * u)), cell)!;
    const by = Object.fromEntries(sym.ops.map((o) => [o.op, o.rms_difference]));
    expect(by["two-fold (180°)"]).toBeLessThan(1e-9);
    expect(by["six-fold (60°)"]).toBeGreaterThan(1e-2);
    expect(by["mirror (a ↔ b)"]).toBeGreaterThan(1e-2);
  });

  it("tests the mirrors of an orthogonal cell, and nothing on a cell it cannot", () => {
    const ortho = makeSlice(21, 21, (x, y) => Math.cos(x) * Math.cos(2 * y));
    expect(sectionSymmetry(ortho, { a: 4, b: 6 })!.ops.map((o) => o.op)).toEqual(["mirror ⊥ a", "mirror ⊥ b", "two-fold (180°)"]);
    const oblique = makeSlice(21, 21, () => 1);
    oblique.header.axes_angle = 105;
    expect(sectionSymmetry(oblique, { a: 4, b: 6 })).toBeNull();
  });
});

describe("flatten trend", () => {
  // Diffuse on a level of 4; the flatten left a floor rising with r (a pedestal
  // the model missed) or took it all.
  const lumpy = (x: number, y: number) => 0.8 * Math.cos(1.3 * x) * Math.cos(1.1 * y);
  const before = makeSlice(81, 81, (x, y) => 4 + 0.15 * Math.hypot(x, y) ** 2 / 4 + lumpy(x, y), { half: 10 });
  const rising = makeSlice(81, 81, (x, y) => 0.15 * Math.hypot(x, y) ** 2 / 4 + lumpy(x, y), { half: 10 });
  const level = makeSlice(81, 81, (x, y) => lumpy(x, y), { half: 10 });

  it("sees a floor still rising with |Q|, however small it reads in σ", () => {
    const m = flattenMetrics(before, rising, undefined, [1, 6]);
    expect(m.floor_trend!).toBeGreaterThan(0.9);
    expect(m.floor_span_fraction!).toBeGreaterThan(0.5);
  });

  it("calls a level floor level", () => {
    const m = flattenMetrics(before, level, undefined, [1, 6]);
    expect(Math.abs(m.floor_trend!)).toBeLessThan(0.6);
    expect(m.floor_span_fraction!).toBeLessThan(0.2);
  });
});

describe("a pedestal left", () => {
  it("is a floor that follows |Q| over a span of the diffuse level, and nothing less", () => {
    expect(pedestalLeft(0.9, 1.1)).toBe(true);
    expect(pedestalLeft(-0.85, 0.9)).toBe(true); // a falling floor too
    expect(pedestalLeft(0.9, 0.5)).toBe(false); // follows |Q|, but small beside the diffuse
    expect(pedestalLeft(0.5, 1.5)).toBe(false); // wide, but it wanders: it does not follow |Q|
    expect(pedestalLeft(null, 1)).toBeNull();
    expect(pedestalLeft(0.9, undefined)).toBeNull();
  });

  // What the tools read on the validation's dev cases (synthetic, a known
  // answer), each by the default flatten, over the outer half of the shells
  // the counts reach (docs/pilot-review.md, finding 8).
  it("separates a planted Q² background from a clean one, as the planted truth does", () => {
    expect(pedestalLeft(0.97, 0.97)).toBe(true); // |Q|² background left by the constant flatten
    expect(pedestalLeft(0.31, 0.6)).toBe(false); // the control: only the demo's own floor
    expect(pedestalLeft(0.02, 0.33)).toBe(false); // the planted case with the Q² term on
    expect(pedestalLeft(0.93, 0.49)).toBe(false); // the cut coverage, whose truth has none
  });

  // The same cases over the whole volume's shells (plan 4.1, at 161³).
  it("separates them over the whole volume too", () => {
    expect(pedestalLeft(0.996, 1.3)).toBe(true); // |Q|² background left by the constant flatten
    expect(pedestalLeft(0.0384, 0.636)).toBe(false); // the control
    expect(pedestalLeft(0.756, 0.455)).toBe(false); // the planted case with the Q² term on: the corners past its fit range's end
    expect(pedestalLeft(0.158, 0.192)).toBe(false); // the cut coverage
  });

  it("is what the flattened floors give: rising floors are a pedestal, level floors are not", () => {
    const lumpy = (x: number, y: number) => 0.8 * Math.cos(1.3 * x) * Math.cos(1.1 * y);
    // A |Q|² floor spanning more than the diffuse level over the outer half.
    const before = makeSlice(81, 81, (x, y) => 4 + 0.25 * Math.hypot(x, y) ** 2 / 4 + lumpy(x, y), { half: 10 });
    const rising = makeSlice(81, 81, (x, y) => 0.25 * Math.hypot(x, y) ** 2 / 4 + lumpy(x, y), { half: 10 });
    const level = makeSlice(81, 81, (x, y) => lumpy(x, y), { half: 10 });
    const of = (after: typeof rising) => {
      const m = flattenMetrics(before, after, undefined, [1, 6]);
      return pedestalLeft(m.floor_trend == null ? null : Math.abs(m.floor_trend), m.floor_span_fraction);
    };
    expect(of(rising)).toBe(true);
    expect(of(level)).toBe(false);
  });

  // The dev cut-coverage case in miniature: the counts end at 4.4 of a box
  // whose face is at 6.4, and the floors after a constant flatten follow the
  // crystal's own diffuse level, a hump at 1.7 that falls past it, with no
  // background left. Over every shell from 0.8 out they fall (trend −0.8 on the
  // dev case, a pedestal by the old reading); over the outer half of the shells
  // the counts reach they span too little to be one.
  it("judges a volume cut short over the outer half of the shells its counts reach", () => {
    const hump = (r: number) => 0.9 * Math.exp(-((r - 1.7) ** 2) / 0.5);
    const lumpy = (x: number, y: number) => 0.3 * Math.cos(3.1 * x) * Math.cos(2.9 * y);
    const cut = (f: (x: number, y: number) => number) => (x: number, y: number) => (Math.hypot(x, y) <= 4.4 ? f(x, y) : NaN);
    const before = makeSlice(161, 161, cut((x, y) => 1 + hump(Math.hypot(x, y)) + lumpy(x, y)), { half: 6.4 });
    const after = makeSlice(161, 161, cut((x, y) => hump(Math.hypot(x, y)) + lumpy(x, y)), { half: 6.4 });
    const m = flattenMetrics(before, after, undefined, [0.8, 10]);
    expect(m.floor_judged_q![0]).toBeGreaterThan(2);
    expect(m.floor_judged_q![1]).toBeLessThan(4.4); // the partial shell at the edge is not judged
    expect(m.floor_trend!).toBeLessThan(-0.8); // it still falls there
    expect(pedestalLeft(Math.abs(m.floor_trend!), m.floor_span_fraction)).toBe(false); // but spans too little
    expect(m.floor_before).not.toBeNull(); // the thirds of the shells the counts reach
    // The same floor with a |Q|² background on it: a pedestal, cut or not.
    const withQ2 = makeSlice(161, 161, cut((x, y) => hump(Math.hypot(x, y)) + 0.12 * (x * x + y * y) + lumpy(x, y)), { half: 6.4 });
    const q = flattenMetrics(before, withQ2, undefined, [0.8, 10]);
    expect(pedestalLeft(Math.abs(q.floor_trend!), q.floor_span_fraction)).toBe(true);
  });
});

// Plan 4.11: the flatten is judged over the run's own fit range and at its
// own floor percentile, as its output records them, not the defaults'.
describe("the flatten judged over the run's own range (4.11)", () => {
  // Counts out to 8 (the box face at 10), so the shells judged are the outer
  // half of 0–8, from 4 out, unless the fit range starts later; the diffuse
  // level (the flatten's input) is 2.
  const lumpy = (x: number, y: number) => 0.15 * Math.cos(3.1 * x) * Math.cos(2.9 * y);
  const cut = (f: (x: number, y: number) => number) => (x: number, y: number) => (Math.hypot(x, y) <= 8 ? f(x, y) : NaN);
  const before = makeSlice(161, 161, cut((x, y) => 2 + lumpy(x, y)), { half: 10 });
  const ruled = (m: ReturnType<typeof flattenMetrics>) => pedestalLeft(m.floor_trend == null ? null : Math.abs(m.floor_trend), m.floor_span_fraction);

  it("reads its judging from the record, each field it lacks the default's", () => {
    expect(flattenJudging(undefined)).toEqual({ fitQ: [0.8, 10], percentile: 25, recorded: false });
    expect(flattenJudging(null)).toEqual({ fitQ: [0.8, 10], percentile: 25, recorded: false });
    expect(flattenJudging({ fit_q_range: [4.5, 10], floor_percentile: 10 })).toEqual({ fitQ: [4.5, 10], percentile: 10, recorded: true });
    // A run that fitted every shell with a level: no range.
    expect(flattenJudging({ fit_q_range: null, floor_percentile: 25 })).toEqual({ fitQ: null, percentile: 25, recorded: true });
    // Fields out of range, or not recorded by an older version: the defaults'.
    expect(flattenJudging({ fit_q_range: [6, 2] as [number, number], floor_percentile: 150 })).toEqual({ fitQ: [0.8, 10], percentile: 25, recorded: true });
    expect(flattenJudging({ q2_term: true })).toEqual({ fitQ: [0.8, 10], percentile: 25, recorded: true });
  });

  it("starts the judged shells at the run's fit range: floors below it are not the fit's", () => {
    // The run fitted 5.2–10 only (FlattenParams.fit_q_range): below 5.2 its
    // model, extrapolated, sits too high, and the floors climb 1.5 per unit
    // of |Q| up to it; from 5.2 out they are level, rising by 0.01 per unit.
    const below = (r: number) => (r < 5.2 ? -1.5 * (5.2 - r) : 0) + 0.01 * r;
    const after = makeSlice(161, 161, cut((x, y) => below(Math.hypot(x, y)) + lumpy(x, y)), { half: 10 });
    const defaults = flattenMetrics(before, after, undefined, [0.8, 10]);
    expect(defaults.floor_judged_q![0]).toBeLessThan(4.5); // the outer half of 0–8
    expect(ruled(defaults)).toBe(true); // the climb below 5.2 read as a pedestal
    const run = flattenMetrics(before, after, undefined, [5.2, 10]);
    expect(run.floor_judged_q![0]).toBeGreaterThanOrEqual(5.2);
    expect(run.floor_span_fraction!).toBeLessThan(0.1); // level there: 0.01 per unit, against a level of 2
    expect(ruled(run)).toBe(false);
  });

  it("takes each shell's floor at the run's percentile", () => {
    // A fifth of the voxels sit on a level floor (±0.005), the rest on a
    // |Q|² rise of 0.1·r² over the diffuse: the run's 10th percentile is the
    // level population, the default 25th the rising one.
    const low = (ix: number, iy: number) => (ix * 7 + iy * 13) % 5 === 0;
    const after = makeSlice(
      161,
      161,
      (x, y, ix, iy) => (Math.hypot(x, y) > 8 ? NaN : low(ix, iy) ? 0.005 * Math.sin(ix * 1.7 + iy * 2.3) : 0.1 * (x * x + y * y) + 0.3 + lumpy(x, y)),
      { half: 10 },
    );
    const p25 = flattenMetrics(before, after, undefined, [0.8, 10]);
    expect(ruled(p25)).toBe(true);
    const p10 = flattenMetrics(before, after, undefined, [0.8, 10], 10);
    expect(Math.abs(p10.floor_after![2])).toBeLessThan(0.01); // the level population's floor
    expect(p10.floor_span_fraction!).toBeLessThan(0.01);
    expect(ruled(p10)).toBe(false);
    // The default percentile is the flatten's own default, as before.
    expect(flattenMetrics(before, after, undefined, [0.8, 10], FLATTEN_FLOOR_PERCENTILE)).toEqual(p25);
  });
});

describe("ring removal metrics", () => {
  const ringR = 6;
  const withRing = makeSlice(41, 41, (x, y) => {
    const r = Math.sqrt(x * x + y * y);
    return 1 + 8 * Math.exp(-((r - ringR) ** 2) / 0.5); // sharp azimuthal ring
  });
  const flat = makeSlice(41, 41, () => 1);

  it("a ring has more ring energy than a flat field", () => {
    expect(ringEnergy(withRing)).toBeGreaterThan(ringEnergy(flat) + 0.05);
  });

  it("ringMetrics reports a low ratio when the ring is removed", () => {
    const m = ringMetrics(withRing, flat);
    expect(m.ring_energy_ratio).not.toBeNull();
    expect(m.ring_energy_ratio!).toBeLessThan(0.5);
    expect(m.after_negative_fraction).toBe(0);
  });

  describe("ring residuals, judged at the raw rings", () => {
    // A finer grid, so the 128 radial bins each hold enough voxels.
    const fine = (f: (r: number) => number) => makeSlice(161, 161, (x, y) => f(Math.hypot(x, y)), { half: 20 });
    const ring = (r: number) => Math.exp(-((r - ringR) ** 2) / 0.5);
    const raw = fine((r) => 1 + 8 * ring(r));

    it("finds the ring and calls a clean removal level", () => {
      const m = ringMetrics(raw, fine(() => 1));
      expect(m.ring_residuals!.map((x) => x.at)).toEqual([expect.closeTo(ringR, 0)]);
      expect(Math.abs(m.ring_residuals![0].residual_fraction)).toBeLessThan(0.01);
      expect(m.worst_ring_dent).toBeNull();
    });

    it("sees a dent where the removal over-shot, though nothing goes negative", () => {
      // 20 % too much subtracted at the ring: the diffuse dips to 0.8 there.
      const m = ringMetrics(raw, fine((r) => 1 - 0.2 * ring(r)));
      expect(m.over_subtraction_fraction).toBe(0);
      expect(m.worst_ring_dent!.at).toBeCloseTo(ringR, 0);
      expect(m.worst_ring_dent!.residual_fraction).toBeLessThan(-0.05);
      expect(m.worst_ring_left).toBeNull();
    });

    it("calls a dent within the diffuse's own wiggle noise", () => {
      // A 3 % dent where the diffuse beside the ring ripples by ±5 %.
      const m = ringMetrics(raw, fine((r) => 1 + 0.05 * Math.sin(7 * r) - 0.03 * ring(r)));
      const [res] = m.ring_residuals!;
      expect(res.noise_fraction).toBeGreaterThan(0.02);
      expect(res.significant).toBe(false);
      expect(m.worst_ring_dent).toBeNull();
    });

    it("sees a ring left over", () => {
      const m = ringMetrics(raw, fine((r) => 1 + 2 * ring(r)));
      expect(m.worst_ring_left!.residual_fraction).toBeGreaterThan(0.2);
      expect(m.worst_ring_dent).toBeNull();
    });

    it("takes neither a dip away from the rings nor the coverage edge for a dent", () => {
      // The removal is clean at the ring; the diffuse sags at r ≈ 12 and falls off
      // past r = 18, where the raw cut has no ring.
      const after = fine((r) => (r > 18 ? 0.5 : 1 - 0.3 * Math.exp(-((r - 12) ** 2) / 0.5)));
      const m = ringMetrics(raw, after);
      expect(m.ring_residuals).toHaveLength(1);
      expect(m.worst_ring_dent).toBeNull();
    });
  });

  it("sees the ring under Bragg peaks and an incident-beam spot the ring stage leaves in place", () => {
    // A cut before the punch: sharp peaks (150×) on every integer node, a beam
    // spot at the origin, and an Al-like ring at r = 4.3; step 0.1 like a real cut.
    const d = (a: number) => Math.abs(a - Math.round(a));
    const rest = (x: number, y: number) =>
      150 * Math.exp(-(d(x) ** 2 + d(y) ** 2) / (2 * 0.06 ** 2)) + 200 * Math.exp(-(x * x + y * y) / (2 * 0.3 ** 2)) + 1;
    const ring = (x: number, y: number) => 8 * Math.exp(-((Math.hypot(x, y) - 4.3) ** 2) / (2 * 0.08 ** 2));
    const raw = makeSlice(161, 161, (x, y) => rest(x, y) + ring(x, y), { half: 8 });
    const cleaned = makeSlice(161, 161, rest, { half: 8 });
    expect(ringMetrics(raw, cleaned).ring_energy_ratio!).toBeLessThan(0.3);
  });

  it("flags over-subtraction when positive voxels flip negative", () => {
    const after = makeSlice(41, 41, () => -1);
    const m = ringMetrics(flat, after);
    expect(m.over_subtraction_fraction).toBe(1);
  });
});

describe("bragg punch metrics", () => {
  // Deterministic noise in [-1, 1).
  const noise = (ix: number, iy: number) => (((ix * 7919 + iy * 104729) % 1000) / 500) - 1;
  // A peak a few voxels wide at (cx, cy) on a noisy field.
  const peakAt = (cx: number, cy: number, height: number) => (ix: number, iy: number) =>
    height * Math.exp(-((ix - cx) ** 2 + (iy - cy) ** 2) / 2);

  it("finds a resolved peak left unpunched, judged against its own neighbourhood", () => {
    const bump = peakAt(20, 20, 2);
    const slice = makeSlice(41, 41, (_x, _y, ix, iy) => 1 + 0.02 * noise(ix, iy) + bump(ix, iy));
    const scan = scanLeftoverPeaks(slice);
    expect(scan.n_suspicious).toBe(1);
    expect(scan.suspicious_peaks[0].sigma).toBeGreaterThan(8);
    expect(scan.suspicious_peaks[0].xy).toEqual([0, 0]);
  });

  it("takes a one-voxel spike for noise, and skips a noisy region", () => {
    const spike = makeSlice(41, 41, (_x, _y, ix, iy) => 1 + 0.02 * noise(ix, iy) + (ix === 20 && iy === 20 ? 5 : 0));
    expect(scanLeftoverPeaks(spike).n_suspicious).toBe(0);
    // A loud band (x > 30) with a resolved bump in it: skipped, not reported.
    const bump = peakAt(35, 20, 6);
    const edge = makeSlice(41, 41, (_x, _y, ix, iy) => 1 + (ix > 28 ? 0.6 : 0.02) * noise(ix, iy) + bump(ix, iy));
    const scan = scanLeftoverPeaks(edge);
    expect(scan.n_suspicious).toBe(0);
  });

  it("skips an event among sparse counts, where the local scatter is all but 0", () => {
    // Past x = 28 the counts are sparse: 30 % exact zeros, the rest ±0.002, so the
    // median is 0 and an event of 2 would read ~700 σ.
    const sparse = (ix: number, iy: number) => {
      const r = (ix + 3 * iy) % 10;
      return r < 3 ? 0 : r < 7 ? -0.002 : 0.002;
    };
    const blob = (ix: number, iy: number) => (Math.abs(ix - 35) <= 1 && Math.abs(iy - 20) <= 1 ? (ix === 35 && iy === 20 ? 2 : 1.5) : 0);
    const slice = makeSlice(41, 41, (_x, _y, ix, iy) => (ix > 28 ? sparse(ix, iy) + blob(ix, iy) : 1 + 0.02 * noise(ix, iy)));
    const scan = scanLeftoverPeaks(slice);
    expect(scan.n_suspicious).toBe(0);
    expect(scan.n_skipped_noisy).toBeGreaterThan(0);
    // Background-subtracted: the empty edge sits near, not at, zero.
    const subtracted = makeSlice(41, 41, (_x, _y, ix, iy) =>
      ix > 28 ? -0.003 + 0.001 * noise(ix, iy) + blob(ix, iy) : 1 + 0.02 * noise(ix, iy),
    );
    expect(scanLeftoverPeaks(subtracted).n_suspicious).toBe(0);
  });

  it("classes a peak at a lattice node or off-lattice when the cut is known", () => {
    // x, y span -2..2 r.l.u.: (1, 1) is a node, (0.5, -1) is not.
    const at = peakAt(30, 30, 2);
    const off = peakAt(25, 10, 2);
    const slice = makeSlice(41, 41, (_x, _y, ix, iy) => 1 + 0.02 * noise(ix, iy) + at(ix, iy) + off(ix, iy), { half: 2 });
    const scan = scanLeftoverPeaks(slice, { toHkl: (x, y) => [x, y, 0] });
    expect(scan.n_at_nodes).toBe(1);
    expect(scan.n_off_nodes).toBe(1);
    const byNode = Object.fromEntries(scan.suspicious_peaks.map((p) => [String(p.at_node), p.hkl]));
    expect(byNode.true).toEqual([1, 1, 0]);
    expect(byNode.false).toEqual([0.5, -1, 0]);
    // On a 2× supercell, (1, 1) is no longer a parent node.
    expect(scanLeftoverPeaks(slice, { toHkl: (x, y) => [x, y, 0], supercell: [2, 2, 1] }).n_at_nodes).toBe(0);
  });

  it("tells a broad diffuse maximum from a sharp off-lattice leftover", () => {
    // x, y span -2..2 r.l.u. (0.1 per voxel): a sharp peak at (0.5, -1) and,
    // at (-0.5, 0.5), a maximum broad along y (FWHM about 8 voxels).
    const sharp = peakAt(25, 10, 2);
    const broad = (ix: number, iy: number) => 2 * Math.exp(-((ix - 15) ** 2) / 1.2 - ((iy - 25) ** 2) / 24);
    const slice = makeSlice(41, 41, (_x, _y, ix, iy) => 1 + 0.02 * noise(ix, iy) + sharp(ix, iy) + broad(ix, iy), { half: 2 });
    const scan = scanLeftoverPeaks(slice, { toHkl: (x, y) => [x, y, 0] });
    const byHkl = Object.fromEntries(scan.suspicious_peaks.map((p) => [p.hkl!.slice(0, 2).join(","), p]));
    expect(byHkl["0.5,-1"].broad).toBe(false);
    expect(byHkl["-0.5,0.5"].broad).toBe(true);
    expect(byHkl["-0.5,0.5"].fwhm_voxels[1]).toBeGreaterThanOrEqual(5);
    expect(scan.n_broad_off_nodes).toBe(1);
  });

  it("tells off-lattice leftovers in the positions the run left alone from the rest, by the run's labels", () => {
    // (0.3, -1.5) lies on the H = 1/3 plane (± 0.08) the run's record protects; (0.5, -1) does not.
    const sat = peakAt(23, 5, 2);
    const off = peakAt(25, 10, 2);
    const slice = makeSlice(41, 41, (_x, _y, ix, iy) => 1 + 0.02 * noise(ix, iy) + sat(ix, iy) + off(ix, iy), { half: 2 });
    const thirds = labelsOn(slice, (x) => (onTheThirds(x) ? 1 : 0));
    const scan = scanLeftoverPeaks(slice, { toHkl: (x, y) => [x, y, 0], protectedLabels: thirds });
    expect(scan.n_off_nodes).toBe(2);
    expect(scan.n_on_protected).toBe(1);
    const onPlane = Object.fromEntries(scan.suspicious_peaks.map((p) => [String(p.on_protected_plane), p.hkl![0]]));
    expect(onPlane).toEqual({ true: 0.3, false: 0.5 });
    // A satellite as a point: only its own voxels are labelled, whatever its H.
    const point = labelsOn(slice, (x, y) => (Math.abs(x - 0.5) < 0.05 && Math.abs(y + 1) < 0.05 ? 1 : 0));
    const marked = scanLeftoverPeaks(slice, { toHkl: (x, y) => [x, y, 0], protectedLabels: point });
    expect(Object.fromEntries(marked.suspicious_peaks.map((p) => [String(p.on_protected_plane), p.hkl![0]]))).toEqual({ true: 0.5, false: 0.3 });
    // Nothing protected: none of them is.
    expect(scanLeftoverPeaks(slice, { toHkl: (x, y) => [x, y, 0], protectedLabels: labelsOn(slice, () => 0) }).n_on_protected).toBe(0);
    // No labels, or labels on another grid: nothing is marked, and nothing counted.
    for (const labels of [undefined, null, labelsOn(makeSlice(21, 21, () => 0, { half: 2 }), () => 1)]) {
      const none = scanLeftoverPeaks(slice, { toHkl: (x, y) => [x, y, 0], protectedLabels: labels });
      expect(none).not.toHaveProperty("n_on_protected");
      expect(none.suspicious_peaks.every((p) => p.on_protected_plane === undefined)).toBe(true);
    }
  });

  // THY-43: with the cut before the punch, the maxima beside a punch hole are judged.
  describe("beside the punch's holes (THY-43)", () => {
    // 41 × 41 voxels over ±2 r.l.u. (0.1 a voxel), a cubic cell with a* = 1 Å⁻¹:
    // |Q| of an offset in r.l.u. is its length.
    const qOf = (v: [number, number, number]) => Math.hypot(...v);
    const toHkl = (x: number, y: number): [number, number, number] => [x, y, 0];
    const field = (ix: number, iy: number) => 1 + 0.02 * noise(ix, iy);
    // A Bragg peak at the node (1, 1) (voxel 30, 30), its height `h`, and a lobe
    // of height `lobe` five voxels along x (a doublet the footprint misses).
    const doublet = (h: number, lobe: number) => (ix: number, iy: number) => peakAt(30, 30, h)(ix, iy) + peakAt(35, 30, lobe)(ix, iy);
    // The punch's hole: a disk of radius `r` voxels.
    const hole = (r: number, cx = 30, cy = 30) => (ix: number, iy: number) => (ix - cx) ** 2 + (iy - cy) ** 2 <= r * r;
    const cuts = (peak: (ix: number, iy: number) => number, punched: (ix: number, iy: number) => boolean) => ({
      before: makeSlice(41, 41, (_x, _y, ix, iy) => field(ix, iy) + peak(ix, iy), { half: 2 }),
      after: makeSlice(41, 41, (_x, _y, ix, iy) => (punched(ix, iy) ? NaN : field(ix, iy) + peak(ix, iy)), { half: 2 }),
    });

    it("counts a lobe left at the hole's rim as a Bragg tail, with its share of the peak", () => {
      const { before, after } = cuts(doublet(20, 4), hole(4.5));
      // Without the cut before the punch, as before THY-43: a maximum beside a hole is skipped.
      expect(scanLeftoverPeaks(after, { toHkl }).n_suspicious).toBe(0);
      const scan = scanLeftoverPeaks(after, { toHkl, before, qOf });
      expect([scan.n_at_nodes, scan.n_bragg_tails, scan.n_beside_holes, scan.n_faint, scan.n_off_nodes]).toEqual([0, 1, 1, 0, 0]);
      const tail = scan.suspicious_peaks[0];
      expect(tail).toMatchObject({ beside_hole: true, bragg_tail: true, at_node: false, hkl: [1.5, 1, 0] });
      // About 4 over the peak's 20 above the level.
      expect(tail.share).toBeGreaterThan(0.15);
      expect(tail.share).toBeLessThan(0.25);
    });

    it("counts a rim under TAIL_SHARE of its peak as faint, not a tail", () => {
      // A strong peak whose far lobe the hole leaves: under 3 % of it.
      const { before, after } = cuts(doublet(400, 6), hole(4.5));
      const scan = scanLeftoverPeaks(after, { toHkl, before, qOf });
      expect([scan.n_bragg_tails, scan.n_beside_holes, scan.n_faint, scan.n_off_nodes]).toEqual([0, 1, 1, 0]);
      expect(scan.suspicious_peaks[0]).toMatchObject({ faint: true, beside_hole: true });
      expect(scan.suspicious_peaks[0].share).toBeLessThan(TAIL_SHARE);
    });

    it("counts a lobe within BRAGG_REACH_Q of a punched peak, not touching its hole, as its tail", () => {
      // A narrow peak and its hole of 1.5 voxels; the lobe three voxels out, clear of it.
      const narrow = (cx: number, h: number) => (ix: number, iy: number) => h * Math.exp(-((ix - cx) ** 2 + (iy - 30) ** 2) / 0.5);
      const { before, after } = cuts((ix, iy) => narrow(30, 20)(ix, iy) + narrow(33, 4)(ix, iy), hole(1.5));
      // a* = 0.5 Å⁻¹: the lobe 0.3 r.l.u., 0.15 Å⁻¹, from the peak.
      const halfQ = (v: [number, number, number]) => 0.5 * qOf(v);
      const scan = scanLeftoverPeaks(after, { toHkl, before, qOf: halfQ });
      expect(scan.n_bragg_tails).toBe(1);
      expect(scan.suspicious_peaks[0]).toMatchObject({ bragg_tail: true, hkl: [1.3, 1, 0] });
      expect(scan.suspicious_peaks[0].beside_hole).toBeUndefined();
      // Without |Q| (no cell) the reach is not measured: off the lattice, as before.
      expect(scanLeftoverPeaks(after, { toHkl, before }).n_off_nodes).toBe(1);
      // Past the reach (a* = 1 Å⁻¹: 0.3 Å⁻¹), it is no peak's tail.
      expect(BRAGG_REACH_Q).toBe(0.25);
      expect(scanLeftoverPeaks(after, { toHkl, before, qOf }).n_off_nodes).toBe(1);
    });

    it("puts a peak at its node within NODE_TOL_VOXELS on each axis, whatever its r.l.u.", () => {
      // A missed peak two voxels (0.2 r.l.u.) off the node (1, 1): at the node now, off it under the old 0.12 r.l.u.
      const missed = peakAt(32, 30, 3);
      const slice = makeSlice(41, 41, (_x, _y, ix, iy) => field(ix, iy) + missed(ix, iy), { half: 2 });
      expect(NODE_TOL_VOXELS).toBe(2);
      expect(scanLeftoverPeaks(slice, { toHkl }).n_at_nodes).toBe(1);
      // Three voxels off: off the lattice.
      const off = makeSlice(41, 41, (_x, _y, ix, iy) => field(ix, iy) + peakAt(33, 30, 3)(ix, iy), { half: 2 });
      expect(scanLeftoverPeaks(off, { toHkl }).n_at_nodes).toBe(0);
    });

    it("leaves out the direct beam: a maximum beside the hole at the origin", () => {
      // The beam at the origin (voxel 20, 20) and a lobe 0.5 r.l.u. out, past BEAM_Q, beside its hole.
      const beam = (ix: number, iy: number) => peakAt(20, 20, 20)(ix, iy) + peakAt(25, 20, 4)(ix, iy);
      const { before, after } = cuts(beam, hole(4.5, 20, 20));
      expect(BEAM_Q).toBe(0.35);
      expect(scanLeftoverPeaks(after, { toHkl, before, qOf }).n_suspicious).toBe(0);
    });

    it("skips a maximum beside unmeasured space, the coverage edge, as before", () => {
      const { before, after } = cuts(doublet(20, 4), hole(4.5));
      // The voxels past the lobe never measured: NaN before the punch too.
      const unmeasured = (ix: number) => ix >= 36;
      const b = makeSlice(41, 41, (_x, _y, ix, iy) => (unmeasured(ix) ? NaN : before.data[iy * 41 + ix]), { half: 2 });
      const a = makeSlice(41, 41, (_x, _y, ix, iy) => (unmeasured(ix) ? NaN : after.data[iy * 41 + ix]), { half: 2 });
      expect(scanLeftoverPeaks(a, { toHkl, before: b, qOf }).n_suspicious).toBe(0);
    });

    it("keeps a maximum in a declared modulation's position out of the tails", () => {
      const { before, after } = cuts(doublet(20, 4), hole(4.5));
      const lobe = labelsOn(after, (x, y) => (Math.abs(x - 1.5) < 0.05 && Math.abs(y - 1) < 0.05 ? 1 : 0));
      const scan = scanLeftoverPeaks(after, { toHkl, before, qOf, protectedLabels: lobe });
      expect([scan.n_bragg_tails, scan.n_on_protected, scan.n_off_nodes]).toEqual([0, 1, 1]);
    });

    it("scans the backfilled cut against the punch's holes: a tail the fill carried", () => {
      const { before, after } = cuts(doublet(20, 4), hole(4.5));
      // The fill: the hole takes the level, the lobe stays.
      const filled = makeSlice(41, 41, (_x, _y, ix, iy) => (Number.isFinite(after.data[iy * 41 + ix]) ? after.data[iy * 41 + ix] : 1), { half: 2 });
      const scan = scanLeftoverPeaks(filled, { toHkl, before, punched: after, qOf });
      expect([scan.n_at_nodes, scan.n_bragg_tails]).toEqual([0, 1]);
      // A fill that took the lobe too: nothing left.
      const clean = makeSlice(41, 41, (_x, _y, ix, iy) => (hole(8)(ix, iy) ? 1 + 0.02 * noise(ix, iy) : filled.data[iy * 41 + ix]), { half: 2 });
      expect(scanLeftoverPeaks(clean, { toHkl, before, punched: after, qOf }).n_bragg_tails).toBe(0);
    });
  });

  it("finds nothing on a punched (NaN-holed) smooth field", () => {
    const slice = makeSlice(41, 41, (_x, _y, ix, iy) => {
      if (ix === 20 && iy === 20) return NaN; // punched hole
      return 1;
    });
    expect(scanLeftoverPeaks(slice).n_suspicious).toBe(0);
  });

  it("summarizes the fitted peak profile", () => {
    const profile = {
      peaks: [
        { fit_kind: "moment", resolution_limited: [true, true, false], measured_width_q: [0.02, 0.02, 0.06] },
        { fit_kind: "moment", resolution_limited: [true, true, true], measured_width_q: [0.02, 0.02, 0.02] },
      ],
      width_units: { q: "A^-1" },
    } as unknown as BraggProfile;
    const s = summarizePeakProfile(profile)!;
    expect(s.n_peaks).toBe(2);
    expect(s.resolution_limited_fraction).toBe(1);
    expect(s.median_anisotropy!).toBeGreaterThanOrEqual(1);
    expect(s.width_units).toBe("A^-1");
  });
});

describe("backfill metrics", () => {
  it("reports a seamless fill when holes match their surroundings", () => {
    const punched = makeSlice(31, 31, (_x, _y, ix, iy) => (ix === 15 && iy === 15 ? NaN : 5));
    const filled = makeSlice(31, 31, () => 5);
    const m = backfillMetrics(punched, filled);
    expect(m.n_filled).toBe(1);
    expect(m.median_seam_sigma).toBe(0);
    expect(m.bright_fill_fraction).toBe(0);
  });

  it("flags a bright residual plug where a peak was not removed", () => {
    const punched = makeSlice(31, 31, (_x, _y, ix, iy) => (ix === 15 && iy === 15 ? NaN : 1));
    const filled = makeSlice(31, 31, (_x, _y, ix, iy) => (ix === 15 && iy === 15 ? 50 : 1));
    const m = backfillMetrics(punched, filled);
    expect(m.bright_fill_fraction).toBe(1);
    expect(m.median_seam_sigma!).toBeGreaterThan(1);
  });
});

describe("delta pdf metrics", () => {
  it("measures feature SNR and anisotropy of a directional pattern", () => {
    // A horizontal ridge of strong features away from the origin.
    const slice = makeSlice(61, 61, (x, y) => {
      const noise = 0.05 * Math.sin(x * 3.1 + y * 2.7);
      if (Math.abs(y) < 1.2 && Math.abs(x) > 6) return 3 + noise;
      return noise;
    });
    const m = dpdfMetrics(slice)!;
    expect(m.feature_snr!).toBeGreaterThan(5);
    expect(m.strong_feature_fraction!).toBeGreaterThan(0);
    expect(m.anisotropy_ratio!).toBeGreaterThan(1.5);
    // Ridge runs along x → major axis near 0°.
    expect(Math.abs(m.anisotropy_angle_deg!)).toBeLessThan(20);
  });

  it("gives no radius, ratio of spreads or direction without a unit cell: the same map reads otherwise for every b/a", () => {
    // One pattern in fractions of the cell, drawn for b = a and for b = 3a.
    const ridge = (x: number, y: number) => (Math.abs(x - y) < 1.2 && Math.abs(x) > 6 ? 3 : 0) + 0.05 * Math.sin(x * 3.1 + y * 2.7);
    const at = (scale: number) => {
      const s = makeSlice(61, 61, ridge);
      s.header.y_axis = s.header.y_axis.map((y) => y * scale);
      return s;
    };
    const [one, three] = [dpdfMetrics(at(1))!, dpdfMetrics(at(3))!];
    expect(one.anisotropy_angle_deg!).toBeCloseTo(45, 0);
    expect(three.anisotropy_angle_deg!).toBeCloseTo(Math.atan(3) * (180 / Math.PI), 0);
    const none = dpdfMetrics(at(1), { noCell: true })!;
    expect(none).toEqual({ ...one, origin_excluded_radius: null, anisotropy_ratio: null, anisotropy_angle_deg: null });
  });

  it("measures directions in true Cartesian space on an oblique section", () => {
    // A ridge along the oblique diagonal h = v.  On a hexagonal ab-plane
    // (axes at 120°) a + b points at 60°, not the 45° a right angle would give.
    const ridge = (x: number, y: number) => {
      const noise = 0.05 * Math.sin(x * 3.1 + y * 2.7);
      return Math.abs(x - y) < 1.2 && Math.abs(x) > 6 ? 3 + noise : noise;
    };
    const square = dpdfMetrics(makeSlice(61, 61, ridge))!;
    expect(square.anisotropy_angle_deg!).toBeCloseTo(45, 0);
    const hex = makeSlice(61, 61, ridge);
    hex.header.axes_angle = 120;
    const m = dpdfMetrics(hex)!;
    expect(m.anisotropy_angle_deg!).toBeCloseTo(60, 0);
  });

  it("leaves out the origin's disk that the ΔPDF page and dpdf_peaks leave out: ORIGIN_EXCLUDED of the section's half-width", () => {
    // Half-width 40 Å: the disk is r < 2 Å. A peak inside it is the origin's;
    // one on its edge is a feature.
    const at = (x: number, y: number, px: number, py: number) => Math.abs(x - px) < 1e-9 && Math.abs(y - py) < 1e-9;
    const slice = makeSlice(81, 81, (x, y) => (at(x, y, 1, 0) ? 1e6 : at(x, y, 2, 0) ? 50 : Math.sin(3 * x + 1) * Math.cos(3 * y + 1)));
    const m = dpdfMetrics(slice)!;
    expect(m.origin_excluded_radius).toBe(ORIGIN_EXCLUDED * 40);
    expect(m.feature_snr!).toBeCloseTo(50 / m.background_sigma!, -1);
  });

  it("handles a full-resolution slice without overflowing the stack", () => {
    // 401×401 ≈ 160k voxels — a spread into Math.max(...) would overflow here.
    const big = makeSlice(401, 401, (x, y) => 0.01 * Math.sin(x + y) + (Math.abs(x) < 2 && Math.abs(y) > 8 ? 2 : 0));
    expect(() => dpdfMetrics(big)).not.toThrow();
    const m = dpdfMetrics(big)!;
    expect(m.feature_snr!).toBeGreaterThan(0);
  });

  it("passes through consistency metrics when no slice is given", () => {
    const m = dpdfMetrics(null, {
      consistency: {
        pearson_r: 0.97,
        normalized_rms: 0.04,
      } as never,
    })!;
    expect(m.consistency_pearson_r).toBe(0.97);
    expect(m.feature_snr).toBeNull();
  });
});

describe("ring metrics on a hexagonal cell", () => {
  // a = b = 4 Å, γ = 120°: on the H–K plane the r.l.u. axes meet at 60°, so a
  // powder ring (one |Q|) is an ellipse in (H, K), not a circle.
  const meta = { lattice: { a: 4, b: 4, c: 6, alpha: 90, beta: 90, gamma: 120 } };
  const q = qRadius("hk0", 0, meta)!;
  const R = 3; // Å⁻¹
  const ring = makeSlice(121, 121, (h, k) => 1 + 8 * Math.exp(-((q(h, k) - R) ** 2) / (2 * 0.03 ** 2)), { half: 3 });
  // What the context used before: |Q| as if a* ⊥ b*, |a*| = 2π/a.
  const s = (2 * Math.PI) / 4;
  const orthogonal = (h: number, k: number) => Math.hypot(h * s, k * s);

  it("|Q| follows the reciprocal metric", () => {
    // |a*| = 2π / (a sin γ), and a*, b* meet at γ* = 60°: |a* − b*| = |a*|,
    // |a* + b*| = √3·|a*|.
    const aStar = (2 * Math.PI) / (4 * Math.sin((120 * Math.PI) / 180));
    expect(q(1, 0)).toBeCloseTo(aStar, 10);
    expect(q(1, -1)).toBeCloseTo(aStar, 10);
    expect(q(1, 1)).toBeCloseTo(Math.sqrt(3) * aStar, 10);
  });

  it("keeps a ring in one radial shell, where orthogonal axes smear it", () => {
    const sharp = ringEnergy(ring, q);
    const smeared = ringEnergy(ring, orthogonal);
    expect(sharp).toBeGreaterThan(2 * smeared);
    const flat = makeSlice(121, 121, () => 1, { half: 3 });
    expect(ringMetrics(ring, flat, q).ring_energy_ratio!).toBeLessThan(0.05);
  });

  it("puts an off-zero cut's |Q| above the plane's distance from the origin", () => {
    const qc = qRadius("hk0", 0.5, meta)!;
    expect(qc(0, 0)).toBeCloseTo((2 * Math.PI) / 6 * 0.5, 10); // c* ⊥ the H–K plane here
  });
});

describe("flatten metrics", () => {
  const pedestal = (x: number, y: number) => 5 + 0.5 * Math.hypot(x, y);
  // Diffuse texture with its 25th percentile near 0 in every shell.
  const diffuse = (x: number, y: number) => Math.sin(3 * x) * Math.cos(2 * y);
  const before = makeSlice(81, 81, (x, y) => pedestal(x, y) + diffuse(x, y));
  const good = makeSlice(81, 81, (x, y) => diffuse(x, y));
  const partial = makeSlice(81, 81, (x, y) => 0.5 * (pedestal(x, y) - 5) + diffuse(x, y));

  it("a flatten that removes the pedestal leaves a flat floor", () => {
    const m = flattenMetrics(before, good);
    expect(m.after_floor_max_sigma!).toBeLessThan(1);
    expect(m.removed_fraction!).toBeGreaterThan(0.9);
    expect(m.floor_before![2]).toBeGreaterThan(m.floor_before![0]); // the pedestal rises with |Q|
  });

  it("a leftover |Q| trend shows up as a high floor", () => {
    const m = flattenMetrics(before, partial);
    expect(m.after_floor_max_sigma!).toBeGreaterThan(3);
    expect(m.floor_after![2]).toBeGreaterThan(m.floor_after![0]);
  });

  it("judges only the shells inside the fit range", () => {
    // A smooth offset in the direct-beam core (r < 6) is outside the 8–40 range.
    const core = makeSlice(81, 81, (x, y) => diffuse(x, y) + (Math.hypot(x, y) < 6 ? 6 : 0));
    expect(flattenMetrics(before, core).after_floor_max_sigma!).toBeGreaterThan(3);
    expect(flattenMetrics(before, core, undefined, [8, 40]).after_floor_max_sigma!).toBeLessThan(1);
    // A misfit inside the range still shows.
    expect(flattenMetrics(before, partial, undefined, [8, 40]).after_floor_max_sigma!).toBeGreaterThan(2);
  });
});
