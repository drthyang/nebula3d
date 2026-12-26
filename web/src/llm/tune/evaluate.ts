// Measures one stage's output for the tuning run: that stage's metrics on the
// three principal planes through the origin (plus the volume-wide records the
// stage writes, and for the flatten its shell floors over the whole volume,
// which its pedestal is judged on), so a trial is judged on more than one cut.
// The numbers are the same pure metrics the chat context uses.

import { fetchBraggProfile, fetchConsistencyCheck, fetchDpdfMeta, fetchMeta, fetchRingDiagnostics, fetchRingIsotropy, fetchShellFloors } from "../../api/client";
import type { Dataset, RingDiagnostics } from "../../api/types";
import { declaringMeta, dpdfVolumeId, loadPipelineContext, readCuts, readFlattenRecord, safe, hklVolumeId, stageVolumeId, type Cut } from "../context/loadContext";
import { PLANE_HKL_AXES } from "../context/pipelineContext";
import { metricFromUb, qNorm, reciprocalMetric } from "../../components/reciprocal";
import { offLatticeBunching } from "../metrics/bunching";
import { measuredOnce } from "../metrics/measuredOnce";
import { scanLeftoverPeaks } from "../metrics/punch";
import { OPEN_WEIGHT_OK } from "../metrics/coverage";
import { FLATTEN_UNRECORDED_NOTE, flattenJudging, pedestalLeft, volumePedestal } from "../metrics/flatten";
import { roundSig } from "../metrics/sliceStats";
import { unitFigure } from "../tools/shared/figures";
import { ubTurnFacts } from "../metrics/ubTurn";
import type { GridSlice } from "../metrics/sliceStats";
import { operationSymmetry, pointGroup, sectionSymmetry, transpose } from "../metrics/symmetry";
import { judge, pedestalOfVolume, shownWeight, UNROUNDED, WEIGHT_FIGURES, type Unrounded } from "../verdicts/rules";
import type { TuneStage } from "./catalog";
import { withOverlayData, type LeftoverPeak, type OverlayData } from "../examine/data";

const RECIP_CUTS: Cut[] = [
  { plane: "hk0", value: 0 },
  { plane: "h0l", value: 0 },
  { plane: "0kl", value: 0 },
];
const DPDF_CUTS: Cut[] = [
  { plane: "xy", value: 0 },
  { plane: "xz", value: 0 },
  { plane: "yz", value: 0 },
];

// A stage's numbers, as the tools and the tuning show them; the ΔPDF's keeps
// its window's raw weight beside the shown one (UNROUNDED, which JSON never
// writes), for the ΔPDF's rule.
// What its overlays draw rides beside it, out of every copy (examine/data.ts).
export type StageEvaluation = Record<string, unknown> & { [UNROUNDED]?: Unrounded };

/** What the ring stage's record gives the overlays (examine/data.ts): the shells left on its grid, and those it removed. */
function ringOverlay(atGrid: number[] | undefined, removed: RingDiagnostics["removed_shells"]): OverlayData | null {
  const data: OverlayData = {
    ...(atGrid?.length ? { ringsAtGrid: [...atGrid] } : {}),
    ...(removed ? { ringsRemoved: removed.map((s) => ({ q: s.q, al: s.al, code: s.code })) } : {}),
  };
  return Object.keys(data).length ? data : null;
}

// Bumps within this |Q| (Å⁻¹) on the planes are one shell, judged once.
const RING_MATCH_Q = 0.1;

/** The planes' bumps as shells: those within RING_MATCH_Q of the first of a run are one. */
function shellsOf(bumps: { at: number; fwhm?: number }[]): { q: number; fwhm: number; members: number[] }[] {
  const order = bumps.map((_b, i) => i).sort((i, j) => bumps[i].at - bumps[j].at);
  const shells: { q: number; fwhm: number; members: number[] }[] = [];
  for (const i of order) {
    const last = shells[shells.length - 1];
    if (last && bumps[i].at - bumps[last.members[0]].at <= RING_MATCH_Q) last.members.push(i);
    else shells.push({ q: 0, fwhm: 0, members: [i] });
  }
  for (const sh of shells) {
    sh.q = sh.members.reduce((t, i) => t + bumps[i].at, 0) / sh.members.length;
    sh.fwhm = Math.max(...sh.members.map((i) => bumps[i].fwhm ?? 0), 0.02);
  }
  return shells;
}

// Fraction of the voxels measured before the punch that the punch removed.
function punchedFraction(before: Float32Array | undefined, after: Float32Array | undefined): number | null {
  if (!before || !after || before.length !== after.length) return null;
  let measured = 0;
  let punched = 0;
  for (let i = 0; i < before.length; i++) {
    if (!Number.isFinite(before[i])) continue;
    measured += 1;
    if (!Number.isFinite(after[i])) punched += 1;
  }
  return measured ? roundSig(punched / measured) : null;
}

const mean = (xs: (number | null | undefined)[]): number | null => {
  const v = xs.filter((x): x is number => typeof x === "number" && Number.isFinite(x));
  return v.length ? roundSig(v.reduce((s, x) => s + x, 0) / v.length) : null;
};
const max = (xs: (number | null | undefined)[]): number | null => {
  const v = xs.filter((x): x is number => typeof x === "number" && Number.isFinite(x));
  return v.length ? roundSig(Math.max(...v)) : null;
};

/**
 * The worst of the x–y section through the origin's agreements with its
 * images: under each operation of the declared group (symmetry_ops, as
 * symmetry_check closes and pairs them) that maps the section onto itself;
 * with no operations declared, under the cell's in-plane ones (sectionSymmetry,
 * as before). Null when there is nothing to test.
 */
function worstSymmetryOp(
  slice: GridSlice | null,
  cell: { a: number | null; b: number | null } | null,
  declaredOps: number[][][] | null,
): { op: string; rms_difference: number } | null {
  if (!slice) return null;
  const group = declaredOps?.length ? pointGroup(declaredOps) : null;
  let ops: readonly { op: string; rms_difference: number }[] = [];
  if (group) {
    // Those whose image of the plane z = 0 is that plane: the third row (0, 0, ±1).
    const onto = group.map(transpose).filter((m) => m[2][0] === 0 && m[2][1] === 0 && Math.abs(m[2][2]) === 1);
    const { x_axis, y_axis } = slice.header;
    const step = (axis: number[], length: number | null) => Math.abs(axis.length > 1 ? (axis[axis.length - 1] - axis[0]) / (axis.length - 1) : 1) / (length || 1);
    const steps: [number, number, number] = [step(x_axis, cell?.a ?? null), step(y_axis, cell?.b ?? null), 1];
    ops = operationSymmetry([{ plane: "xy", at: 0, label: "xy", slice }], onto, steps)?.ops ?? [];
  } else if (cell?.a && cell?.b) {
    ops = sectionSymmetry(slice, { a: cell.a, b: cell.b })?.ops ?? [];
  }
  return ops.reduce<{ op: string; rms_difference: number } | null>((w, o) => (!w || o.rms_difference > w.rms_difference ? o : w), null);
}

export async function evaluateStage(stage: TuneStage, dataset: Dataset): Promise<StageEvaluation> {
  if (stage === "pdf") {
    const dId = dpdfVolumeId(dataset);
    // The three sections together: the ΔPDF is read once for them.
    const slices = readCuts(dataset, [], DPDF_CUTS);
    const dpdfMeta = dId ? safe(fetchDpdfMeta(dId)) : Promise.resolve(null);
    const [check, dmeta, rawMeta, ...sections] = await Promise.all([
      safe(fetchConsistencyCheck(dataset.id)),
      dpdfMeta,
      // the point group the data were declared symmetrised with
      declaringMeta(dataset, "delta_pdf"),
      ...DPDF_CUTS.map(async (dpdf) => loadPipelineContext(dataset, { recip: null, dpdf, records: false, slices, dpdfMeta: await dpdfMeta })),
    ]);
    // The x–y section through the origin against its images under the
    // operations of the group symmetry_check judges that map it onto itself
    // (each with its product with the inversion, one entry, as there); with
    // no operations declared, under the cell's in-plane ones, as before. The
    // worst one.
    const xy = sections[0];
    const [section, cell, declaredOps] = [xy?.slices.dpdf ?? null, xy?.lattice ?? null, rawMeta?.symmetry_ops ?? null];
    // Once for this section (metrics/measuredOnce.ts).
    const worstOp = measuredOnce("section symmetry", [section], { cell, declaredOps }, () => worstSymmetryOp(section, cell, declaredOps));
    const perPlane = Object.fromEntries(
      sections.map((s, i) => {
        const d = s.context.delta_pdf;
        return [
          DPDF_CUTS[i].plane,
          d && {
            feature_snr: d.feature_snr,
            strong_feature_fraction: d.strong_feature_fraction,
            positive_fraction: d.positive_fraction,
            anisotropy_ratio: d.anisotropy_ratio,
          },
        ];
      }),
    );
    const m = check?.has_check ? check.metrics : null;
    const open = dmeta?.window_open_weight;
    return {
      back_fft_pearson_r: m ? roundSig(m.pearson_r, 5) : null,
      // A share or a normalised figure at float roundoff reads 0 (unitFigure), not 7.94e-15.
      back_fft_normalized_rms: m ? unitFigure(m.normalized_rms, 4) : null,
      // Against the data's even part, which the real transform keeps (the
      // verdict's r): 1 when the transform is sound. The odd share is what r
      // against the data loses to counting noise on unsymmetrised data.
      back_fft_pearson_r_even: m?.pearson_r_even != null ? roundSig(m.pearson_r_even, 6) : null,
      back_fft_odd_share: m?.odd_share != null ? unitFigure(m.odd_share, 3) : null,
      // Each plane's r to the round trip's own figures (back_fft_pearson_r's), not float noise.
      back_fft_per_plane_r: m?.per_plane_r ? Object.fromEntries(Object.entries(m.per_plane_r).map(([k, r]) => [k, typeof r === "number" ? roundSig(r, 5) : r])) : null,
      mean_feature_snr: mean(Object.values(perPlane).map((p) => p?.feature_snr)),
      // The share of the window's weight on unmeasured reciprocal space
      // (qmax_coverage's verdict), shown to three figures, and the window's shape.
      window_weight_on_unmeasured: typeof open === "number" ? roundSig(open, WEIGHT_FIGURES) : null,
      window_shape: dmeta?.window_shape ?? null,
      max_symmetry_break: worstOp ? worstOp.rms_difference : null,
      worst_symmetry_op: worstOp?.op ?? null,
      // Whether the file declares a symmetry its data were symmetrised with, a
      // name or operations, as symmetry_check reads it. Without one the
      // section's asymmetry is the data's own (counting noise included), not a
      // stage's break; null when the volume was not read.
      symmetry_declared: rawMeta ? Boolean(rawMeta.symmetry) || Boolean(rawMeta.symmetry_ops?.length) : null,
      per_plane: perPlane,
      [UNROUNDED]: { window_weight_on_unmeasured: typeof open === "number" ? open : null },
    };
  }

  // Cuts outside the grid (an L range not containing 0) are skipped.
  const metaId = hklVolumeId(dataset);
  const meta = metaId ? await safe(fetchMeta(metaId)) : null;
  const ranges = meta ? [meta.h_range, meta.k_range, meta.l_range] : null;
  const fixed: Record<string, number> = { hk0: 2, h0l: 1, "0kl": 0 };
  const cuts = RECIP_CUTS.filter((c) => {
    const r = ranges?.[fixed[c.plane]];
    return !r || (c.value >= r[0] && c.value <= r[1]);
  });
  // The flatten's pedestal is judged on the whole volume's shell floors (plan
  // 4.1), measured on the run's own shells and at its percentile, with what the
  // flatten recorded (plan 4.11), which the three cuts read too: once for all of
  // them. Without the floors, the record from the volume's meta. The other
  // stages do not read the flatten's numbers.
  const flatId = stage === "flatten" ? stageVolumeId(dataset, "flattened") : undefined;
  const shellFloors = flatId ? await safe(fetchShellFloors(flatId)) : null;
  const flattenRecord = stage !== "flatten" ? { settings: undefined } : shellFloors ? { settings: shellFloors.flatten } : await readFlattenRecord(dataset);
  // Every leftover peak, marked, not only the strongest few the chat's context lists: the punch counts them by their marks.
  // The cuts' slices volume by volume: each stage's volume is read once for the three planes.
  const slices = readCuts(dataset, cuts, []);
  const contexts = await Promise.all(cuts.map((recip) => loadPipelineContext(dataset, { recip, dpdf: null, records: false, allLeftovers: true, flattenRecord, slices })));
  const per = (f: (i: number) => unknown) => Object.fromEntries(cuts.map((c, i) => [c.plane, f(i)]));

  if (stage === "rings") {
    const r = contexts.map((c) => c.context.ring_removal);
    const all = cuts.flatMap((c, i) => (r[i]?.ring_residuals ?? []).map((x) => ({ plane: c.plane, ...x })));
    const planesMeasured = r.filter((x) => x?.ring_residuals).length;
    // A powder ring rises at its |Q| in nearly every direction over the sphere;
    // the crystal's own scattering there (short-range order, thermal diffuse,
    // the Bragg nodes) rises in some directions only. The three planes cannot
    // tell them apart where symmetry makes them equivalent (all three on a cubic
    // cell; h0l and 0kl on a hexagonal or tetragonal one), so every bump is
    // judged in 3D on the raw volume, and only confirmed rings count.
    const shells = shellsOf(all);
    // The 3D test of each bump, and the grid's own limit, asked with no bump
    // too: on a grid too coarse for the test (too few voxels across a ring's
    // width, nebula3d.preprocessing.ring_isotropy), the planes' bumps, or
    // their absence, are no evidence either, and the rings are not judged.
    // And what the ring removal recorded of the ring candidates it detected and could not
    // confirm on its grid, which it did not subtract: its notice, said first.
    const [tested, record] = await Promise.all([
      metaId ? safe(fetchRingIsotropy(metaId, shells)) : Promise.resolve(null),
      safe(fetchRingDiagnostics(dataset.id)),
    ]);
    const notice = record?.unconfirmed_at_grid?.notice ?? null;
    const tooCoarse = typeof tested?.not_judged === "string" ? tested.not_judged : null;
    const judged = shells.length && !tooCoarse ? (tested ?? null) : null;
    const shellOf = new Map<number, number>();
    shells.forEach((sh, k) => sh.members.forEach((i) => shellOf.set(i, k)));
    const verdictOf = (i: number) => judged?.shells[shellOf.get(i) ?? -1] ?? null;
    const isRing = (i: number) => verdictOf(i)?.is_ring === true;
    const unjudged = (shells.length > 0 && !judged) || tooCoarse !== null;
    const rings = all.map((x, i) => ({ x, i })).filter(({ x, i }) => x.significant && isRing(i)).map(({ x }) => x);
    const worstOf = <T extends { at: number; residual_fraction: number }>(xs: T[], sign: 1 | -1) =>
      xs.reduce<T | null>(
        (best, x) =>
          sign * x.residual_fraction > 0 && (!best || sign * x.residual_fraction > sign * best.residual_fraction) ? x : best,
        null,
      );
    const worst = (sign: 1 | -1) => {
      const x = worstOf(rings, sign);
      return x && { plane: x.plane, at: x.at, residual_fraction: x.residual_fraction };
    };
    const dent = worst(-1);
    const left = worst(1);
    // Each plane's residuals marked ring or not, its extremes picked among the
    // rings alone, so the plane agrees with the totals.
    let offset = 0;
    const planeResiduals = cuts.map((_c, i) => {
      const xs = r[i]?.ring_residuals ?? null;
      const start = offset;
      offset += xs?.length ?? 0;
      // The width went to the 3D test; the residual reads without it. Judged,
      // a bump neither significant nor a ring is noise, and left out.
      return (
        xs?.flatMap((residual, k) => {
          const { fwhm, ...x } = residual;
          void fwhm;
          if (!judged) return [x];
          const ring = isRing(start + k);
          return ring || x.significant ? [{ ...x, ring }] : [];
        }) ?? null
      );
    });
    const planeWorst = (xs: (typeof planeResiduals)[number], sign: 1 | -1) =>
      worstOf((xs ?? []).filter((x) => x.significant && "ring" in x && x.ring), sign);
    const atGrid = record?.unconfirmed_at_grid?.q_centers;
    return withOverlayData({
      // The ring candidates the removal left unsubtracted, unconfirmed on its grid, said out
      // loud (verdicts/rules.ts, RING_NOTICE_REMEDY: arm C reads it without its remedy).
      ...(notice ? { notice } : {}),
      // The ring stage's own record of its shells: removed (on Al lines) and
      // left, each with why (the skill reads the codes).
      ...(record?.summary ? { stage_shells: record.summary } : {}),
      // The phase the rings the Al lines leave may be, a possibility with its
      // evidence (powder_phases.summary): only where a phase was named.
      ...(record?.phase_summary ? { stage_phases: record.phase_summary } : {}),
      mean_ring_energy_ratio: mean(r.map((x) => x?.ring_energy_ratio)),
      max_over_subtraction_fraction: max(r.map((x) => x?.over_subtraction_fraction)),
      // The deepest dent and largest leftover at the confirmed rings, over the
      // planes; not judged when the 3D test could not run, or the grid is too
      // coarse for it.
      max_ring_dent: planesMeasured && !unjudged ? roundSig(dent ? -dent.residual_fraction : 0) : null,
      max_ring_left: planesMeasured && !unjudged ? roundSig(left ? left.residual_fraction : 0) : null,
      worst_ring_dent: dent,
      worst_ring_left: left,
      // Each shell the planes' bumps make, judged in 3D: a ring rises by at least
      // height_share of its median height in direction_share of the directions
      // (isotropy: the height there over the median); the others are the
      // crystal's own scattering, which the removal must leave. The two shares
      // are the criterion's numbers (sharedLimits.replay.test.ts holds them to
      // the package's), so only a test that could not run is said here.
      ...(unjudged
        ? { ring_rule: `not judged: ${tooCoarse ?? "the test of each bump in 3D could not run"}` }
        : {
            // The rings, and the bumps significant on some plane (the rest are noise).
            shells_judged: shells.flatMap((sh, k) => {
              const v = judged?.shells[k];
              if (!v?.is_ring && !sh.members.some((i) => all[i].significant)) return [];
              return [{
                at: roundSig(sh.q, 3),
                ring: v?.is_ring ?? false,
                ...(v?.isotropy != null ? { isotropy: roundSig(v.isotropy, 2) } : {}),
                ...(v?.not_judged ? { not_judged: v.not_judged } : {}),
              }];
            }),
          }),
      per_plane: per((i) => {
        const residuals = planeResiduals[i];
        return r[i] && {
          ring_energy_ratio: r[i]!.ring_energy_ratio,
          after_ring_energy: r[i]!.after_ring_energy,
          over_subtraction_fraction: r[i]!.over_subtraction_fraction,
          after_negative_fraction: r[i]!.after_negative_fraction,
          worst_ring_dent: planeWorst(residuals, -1),
          worst_ring_left: planeWorst(residuals, 1),
          ring_residuals: residuals,
        };
      }),
    }, ringOverlay(atGrid, record?.removed_shells));
  }
  if (stage === "punch") {
    const rawId = hklVolumeId(dataset);
    const [profile, rawMeta] = await Promise.all([
      safe(fetchBraggProfile(dataset.id)),
      rawId ? safe(fetchMeta(rawId)) : null,
    ]);
    const leftovers = contexts.map((c) => c.context.bragg_punch?.leftover);
    const fractions = contexts.map((c) =>
      punchedFraction(c.slices.ringremoved?.data, c.slices.braggpunched?.data),
    );
    // The backfilled cuts scanned the same way, their holes the punch's
    // (THY-43): the Bragg peaks and tails the fill left in the data the 3D-ΔPDF
    // reads, missed at a node or beside a hole. Reported, not judged.
    const G = metricFromUb(meta?.ub_matrix) ?? reciprocalMetric(meta?.lattice);
    const qOf = G ? (v: [number, number, number]) => qNorm(G, v) : undefined;
    const afterFill = contexts.map((c, i) => {
      const { ringremoved, braggpunched, backfilled } = c.slices;
      if (!ringremoved || !braggpunched || !backfilled) return null;
      const axes = PLANE_HKL_AXES[cuts[i].plane];
      const toHkl = (x: number, y: number): [number, number, number] => {
        const hkl: [number, number, number] = [cuts[i].value, cuts[i].value, cuts[i].value];
        hkl[axes[0]] = x;
        hkl[axes[1]] = y;
        return hkl;
      };
      const supercell = c.scan?.supercell;
      const protectedLabels = c.scan?.protectedLabels ?? null;
      // Once for these cuts (metrics/measuredOnce.ts); toHkl and qOf named by what they are made from.
      const scan = measuredOnce(
        "leftovers after backfill",
        [backfilled, protectedLabels, ringremoved, braggpunched],
        { plane: cuts[i].plane, cutValue: cuts[i].value, ub: meta?.ub_matrix, lattice: meta?.lattice, supercell, topK: 0 },
        () => scanLeftoverPeaks(backfilled, { toHkl, supercell, protectedLabels, before: ringremoved, punched: braggpunched, qOf, topK: 0 }),
      );
      return (scan.n_at_nodes ?? 0) + (scan.n_bragg_tails ?? 0);
    });
    const total = (key: "n_at_nodes" | "n_off_nodes" | "n_on_protected" | "n_broad_off_nodes" | "n_bragg_tails" | "n_beside_holes") =>
      leftovers.reduce((s, l) => s + (l?.[key] ?? 0), 0);
    // Whether the scan judged the rims (the cut before the punch was read on every plane).
    const rimsJudged = leftovers.some((l) => l?.n_bragg_tails !== undefined);
    // The sharp off-lattice leftovers in the positions the run's search left
    // alone, from each peak's marks (the run's record, read as labels on each
    // cut: context/loadContext.ts): they stay by design.
    const sharpOnProtected = leftovers.reduce((s, l) => s + (l?.suspicious_peaks ?? []).filter((p) => p.on_protected_plane === true && !p.broad).length, 0);
    // The run's sharp peaks off the lattice bunched at one commensurate
    // fraction, as its record says: the facts and the question for the user.
    const bunching = offLatticeBunching(profile?.modulation);
    // A UB turned in the reduction, as the run's record has it: only when significant (metrics/ubTurn.ts).
    const ubTurn = ubTurnFacts(profile?.misorientation, profile?.tail_sweep);
    // The strongest leftover over the planes, with its plane, a faint rim
    // aside: where it is, how strong and wide, and its class.
    const strongest = cuts.reduce<Record<string, unknown> | null>((best, c, i) => {
      const p = leftovers[i]?.suspicious_peaks.find((q) => !q.faint);
      if (!p || (best && p.sigma <= (best.sigma as number))) return best;
      // Its place in H K L, not the slice's x y; its σ, not its raw intensity and level.
      const shown: Record<string, unknown> = { plane: c.plane, ...p };
      for (const k of ["xy", "intensity", "local_background", "contrast"]) delete shown[k];
      return shown;
    }, null);
    // Every leftover on each plane, and round 2's voxels, for the overlays (examine/data.ts).
    const drawn: LeftoverPeak[] = cuts.flatMap((c, i) =>
      (leftovers[i]?.suspicious_peaks ?? []).map((p) => ({
        plane: c.plane,
        cut: c.value,
        x: p.xy[0],
        y: p.xy[1],
        sigma: p.sigma,
        broad: p.broad,
        ...(p.at_node !== undefined ? { at_node: p.at_node } : {}),
        ...(p.on_protected_plane !== undefined ? { on_protected_plane: p.on_protected_plane } : {}),
        ...(p.bragg_tail ? { bragg_tail: true } : {}),
        ...(p.faint ? { faint: true } : {}),
        ...(p.hkl ? { hkl: p.hkl } : {}),
      })),
    );
    const sweep = profile?.tail_sweep?.voxels_hkl;
    const filled = afterFill.filter((n): n is number => n !== null);
    return withOverlayData({
      // The significance test counts σ: say so when σ is √|I| of normalized data.
      ...(rawMeta?.sigma_note ? { sigma_note: rawMeta.sigma_note } : {}),
      leftover_at_nodes: total("n_at_nodes"),
      // Beside a punched Bragg peak (or within reach of it), holding 3 % or
      // more of its height: what a footprint that does not follow the peak's
      // shape leaves (THY-43). With the cut before the punch only.
      ...(rimsJudged ? { leftover_bragg_tails: total("n_bragg_tails"), leftover_beside_holes: total("n_beside_holes") } : {}),
      // Off the lattice, in the positions the run's search left alone (the
      // declared modulation's planes or satellites), sharp: they stay by design.
      leftover_on_protected_planes_sharp: sharpOnProtected,
      leftover_off_lattice_broad: total("n_broad_off_nodes"),
      leftover_off_lattice_sharp: total("n_off_nodes") - total("n_broad_off_nodes"),
      ...(filled.length ? { left_after_backfill: filled.reduce((a, b) => a + b, 0) } : {}),
      strongest_leftover: strongest,
      mean_punched_fraction: mean(fractions),
      fitted_peaks: profile?.has_profile ? profile.n_peaks : null,
      // How the run cut the holes, as its record says: what an answer cites, not the form's settings now.
      ...(profile?.punch_footprint ? { footprint: `${profile.punch_footprint}${profile.fit_unconstrained ? ", fit constraints dropped" : ""}` } : {}),
      // Only when the run's record says so (metrics/bunching.ts).
      ...(bunching ? { off_lattice_bunching: bunching } : {}),
      ...(ubTurn ? { ub_turn: ubTurn } : {}),
      per_plane: per((i) => ({
        leftover_peaks: leftovers[i]?.n_suspicious ?? null,
        at_nodes: leftovers[i]?.n_at_nodes ?? null,
        ...(leftovers[i]?.n_bragg_tails !== undefined ? { bragg_tails: leftovers[i]!.n_bragg_tails, beside_holes: leftovers[i]!.n_beside_holes } : {}),
        off_lattice: leftovers[i]?.n_off_nodes ?? null,
        on_protected_planes: leftovers[i]?.n_on_protected ?? null,
        off_lattice_broad: leftovers[i]?.n_broad_off_nodes ?? null,
        ...(afterFill[i] !== null ? { left_after_backfill: afterFill[i] } : {}),
        strongest_leftover: leftovers[i]?.suspicious_peaks[0] ?? null,
        punched_fraction: fractions[i],
      })),
    }, { leftovers: drawn, ...(sweep?.length ? { round2: sweep.flat() } : {}) });
  }
  if (stage === "backfill") {
    const b = contexts.map((c) => c.context.backfill);
    return {
      mean_median_seam_sigma: mean(b.map((x) => x?.median_seam_sigma)),
      max_bright_fill_fraction: max(b.map((x) => x?.bright_fill_fraction)),
      per_plane: per((i) => b[i] ?? null),
    };
  }
  // flatten
  const f = contexts.map((c) => c.context.flatten);
  // The pedestal over the whole volume's shells (metrics/flatten.ts,
  // volumePedestal): the floors' rank trend with |Q| and their span over the
  // diffuse level, on the outer half of the shells the counts reach, from the
  // run's fit range. Not measured when the floors could not be read.
  const volume = shellFloors ? volumePedestal(shellFloors, flattenJudging(flattenRecord.settings).fitQ) : { floor_trend: null, floor_span_fraction: null, floor_judged_q: null };
  return {
    // A file from before the flatten recorded its settings: judged with the defaults, said so.
    ...(flattenRecord.settings === null ? { settings_note: FLATTEN_UNRECORDED_NOTE } : {}),
    // The largest floor in σ over the planes: reported, not judged.
    max_after_floor_sigma: max(f.map((x) => x?.after_floor_max_sigma)),
    floor_trend: volume.floor_trend,
    floor_span_fraction: volume.floor_span_fraction,
    floor_judged_q: volume.floor_judged_q,
    // Whether that trend and span make a pedestal left (metrics/flatten.ts):
    // the flatten's Q² term is for a pedestal, so this is the answer to
    // "does it want flattenQ2", stated, not left to the model to read off two numbers.
    pedestal_left: pedestalLeft(volume.floor_trend, volume.floor_span_fraction),
    // Each plane's own numbers, the pedestal's among them, as the chat's context gives its cut's.
    per_plane: per((i) => f[i] ?? null),
  };
}

/** A one-line headline of an evaluation, for the trial table. */
export function headline(stage: TuneStage, e: StageEvaluation | undefined): string {
  if (!e) return "—";
  const v = (k: string) => (e[k] == null ? "–" : String(e[k]));
  // " (<plane>, <|Q|> Å⁻¹)" for a residual that names its plane and |Q|.
  const where = (k: string) => {
    const w = e[k] as { plane?: string; at?: number } | null | undefined;
    return w?.plane ? ` (${w.plane}, ${w.at} Å⁻¹)` : "";
  };
  switch (stage) {
    case "rings":
      return `ring ratio ${v("mean_ring_energy_ratio")} · over-sub ≤ ${v("max_over_subtraction_fraction")} · ring dent ≤ ${v("max_ring_dent")}${where("worst_ring_dent")} · left ≤ ${v("max_ring_left")}${where("worst_ring_left")}`;
    case "punch": {
      // The sharp ones on the protected planes stay by design (D5), so the
      // headline counts them apart, and names them whenever there are any.
      const sharp = e.leftover_off_lattice_sharp;
      const kept = e.leftover_on_protected_planes_sharp;
      const off = typeof sharp === "number" && typeof kept === "number" ? sharp - kept : v("leftover_off_lattice_sharp");
      const onProtected = typeof kept === "number" && kept > 0 ? ` (${kept} more on protected planes, kept)` : "";
      // A turn the punch acted on, named (metrics/ubTurn.ts).
      const turn = e.ub_turn as { verdict?: string; deg?: number | null; sd?: number | null } | undefined;
      const turned = turn?.verdict?.startsWith("acted on") ? ` · UB turned ${turn.deg}° ± ${turn.sd}°` : "";
      // The Bragg tails, where the evaluation judged the rims (THY-43).
      const tails = typeof e.leftover_bragg_tails === "number" ? ` · ${e.leftover_bragg_tails} Bragg tails` : "";
      return `${v("leftover_at_nodes")} missed at nodes${tails} · ${off} sharp off-lattice${onProtected} · ${v("leftover_off_lattice_broad")} broad maxima kept · punched ${v("mean_punched_fraction")}${turned}`;
    }
    case "backfill":
      return `seam ${v("mean_median_seam_sigma")}σ · bright ≤ ${v("max_bright_fill_fraction")}`;
    case "flatten":
      // The whole volume's trend and span (plan 4.1), or the planes' largest in an evaluation from before it.
      return (
        (pedestalOfVolume(e)
          ? `floor ≤ ${v("max_after_floor_sigma")}σ · trend ${v("floor_trend")} · span ${v("floor_span_fraction")}`
          : `floor ≤ ${v("max_after_floor_sigma")}σ · trend ≤ ${v("max_floor_trend")} · span ≤ ${v("max_floor_span_fraction")}`) +
        (typeof e.pedestal_left === "boolean" ? (e.pedestal_left ? " · pedestal left" : " · no pedestal") : "")
      );
    case "pdf": {
      const open = e.window_weight_on_unmeasured;
      const broken = e.max_symmetry_break;
      return (
        `r ${v("back_fft_pearson_r")}` +
        (typeof e.back_fft_pearson_r_even === "number" ? ` (even part ${v("back_fft_pearson_r_even")})` : "") +
        ` · RMS ${v("back_fft_normalized_rms")} · SNR ${v("mean_feature_snr")}` +
        (typeof open === "number" ? ` · unmeasured ${shownWeight(open)}` : "") +
        (typeof broken === "number"
          ? e.symmetry_declared === false
            ? ` · no symmetry declared (asymmetry ${tiny(broken)})`
            : ` · symmetry off ≤ ${tiny(broken)}`
          : "")
      );
    }
  }
}

// A share in exponent form when it is tiny (1.5e-6, not 0.0000015).
const tiny = (x: number): string => (x !== 0 && Math.abs(x) < 1e-3 ? x.toExponential(1) : String(x));

/** Why a trial's output breaks a hard limit of its stage, or null.  The tuning
 * run does not choose such a trial while the user's settings keep the limit:
 * the ΔPDF's window past the limit, by the ΔPDF's rule (verdicts/rules.ts, D6),
 * which reads the raw weight; the reason gives that weight, not the rounded one. */
export function outOfBounds(stage: TuneStage, e: StageEvaluation | undefined): string | null {
  const shown = e?.window_weight_on_unmeasured;
  if (stage === "pdf" && typeof shown === "number" && judge("pdf", e ?? {}).reasons.includes("window past limit")) {
    const raw = e?.[UNROUNDED]?.window_weight_on_unmeasured;
    return `its window puts ${shownWeight(typeof raw === "number" ? raw : shown)} of its weight on unmeasured reciprocal space, past the ${OPEN_WEIGHT_OK} the backend's own window allows`;
  }
  return null;
}
