// The analysis report: what NEBULA Pilot did, and how the reduction measures.
// Every number in it comes from the same deterministic measurements the agent's
// tools run (collect.ts runs them again for the report), never from the model's
// text; the model's own answer goes in as a clearly labelled narrative.  This
// module only assembles: each card's verdict and the goal are the check-verdict
// module's (verdicts/, the report's reader), and this one writes the headlines
// and details around them. It is pure, so the report can be tested end to end.

import { NO_CELL_LATTICE } from "../../components/lengthUnit";
import { isTooCoarse } from "../metrics/coarse";
import type { ParamValue } from "../tune/catalog";
import { pedestalOfVolume, verdicts, WORDS, type Kind, type Outcome } from "../verdicts";

/** A check's verdict: its outcome's kind (verdicts/). */
export type Verdict = Kind;

export interface ReportCheck {
  title: string;
  verdict: Verdict;
  headline: string; // one line of numbers
  criterion?: string; // what the verdict is judged by, in words
  details: [string, string][];
}

export interface ReportFigure {
  title: string;
  caption: string;
  dataUrl: string; // image/png
}

export interface ReportTrial {
  n: number;
  changes: string; // "your settings" or key=value pairs
  headline: string;
  chosen: boolean;
}

export interface ReportTuningStage {
  stage: string;
  why: string;
  trials: ReportTrial[];
}

/** A decision on an Apply card (apply/decisions.ts), as the report lists it. */
export interface ReportDecision {
  time: string; // "10:42"
  by: string; // "you" | "auto"
  decision: string; // "Applied punchMinSig 8 → 6"
}

/** What an auto run adds to its report (auto/report.ts). */
export interface ReportAuto {
  plan: { row: string; outcome: string; evidence: string }[]; // each row, its outcome, the checks' own lines
  problems?: string[]; // the problems the checks found, computed (auto/problems.ts): one line each, or the line that there are none
  facts: { fact: string; answer: string }[]; // the facts asked, and how you answered
  held: string[]; // the ring changes the ring gate held
  ended: string; // how the run ended
  limit: string | null; // the limit that ended the fixes
  replies: string; // "3 of 12 model replies"
  tokens: string | null; // the replies' requests (usage.ts)
  cost: string | null; // on a priced model: "$0.42 of $2.00"
  time: string; // the run's clock: worked, paused, total
}

export interface ReportStep {
  tool: string;
  summary: string;
  ok: boolean;
}

export interface ReportDataset {
  label: string;
  rawName: string;
  temperature: string | null;
  stages: string[];
  grid: string | null;
  ranges: string | null;
  cell: string | null;
  dpdfGrid: string | null;
}

export interface Report {
  title: string;
  created: string; // ISO time
  kind: string; // Assessment, Tuning, Pipeline run, Analysis
  question: string;
  model: { provider: string; model: string; local: boolean };
  dataset: ReportDataset;
  settings: { stage: string; values: [string, string][]; note?: string }[]; // `note`: why the values are not given (settingsUsed.ts)
  sampleFacts: [string, string][];
  steps: ReportStep[];
  tuning: ReportTuningStage[] | null;
  checks: ReportCheck[];
  // Whether the reduction met its goal, computed from the checks above (every
  // stage meets its goal), never from the model's words (verdicts/readers.ts).
  achieved: { met: boolean | null; text: string };
  figures: ReportFigure[];
  narrative: string;
  caveats: string[];
  // The decisions on the Apply cards, oldest first; none: left out.
  decisions?: ReportDecision[];
  // The auto run the report closes (auto/report.ts); none: left out.
  auto?: ReportAuto;
}

// ---------------------------------------------------------------- inputs

// The measured results the report is built from: each tool's own result
// object, as the agent would read it.  Any may be missing (the stage did not
// run, or the measurement failed); the report then says so.
export interface Measured {
  describe?: Record<string, unknown> | null;
  rings?: Record<string, unknown> | null;
  punch?: Record<string, unknown> | null;
  backfill?: Record<string, unknown> | null;
  flatten?: Record<string, unknown> | null;
  pdf?: Record<string, unknown> | null;
  texture?: Record<string, unknown> | null;
  coverage?: Record<string, unknown> | null;
  symmetry?: Record<string, unknown> | null;
  grains?: Record<string, unknown> | null;
  ub?: Record<string, unknown> | null; // ub_check's result (Q11): the UB's data problems in the goal
  // The checks' outcomes the tools judged in the measurement pass (collect.ts):
  // the report's verdicts read them, else judge the results above.
  outcomes?: Outcome[];
}

export interface ReportInput {
  created: Date;
  question: string;
  answer: string;
  steps: ReportStep[];
  model: { provider: string; model: string; local: boolean };
  dataset: { label: string; rawName: string; temperature: string | null };
  settings: { stage: string; values: Record<string, ParamValue>; note?: string }[];
  sampleFacts: Record<string, ParamValue>;
  tuning: ReportTuningStage[] | null;
  measured: Measured;
  figures: ReportFigure[];
  decisions?: ReportDecision[];
  auto?: ReportAuto;
}

// ---------------------------------------------------------------- helpers

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj | null => (v && typeof v === "object" && !Array.isArray(v) ? (v as Obj) : null);
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** A number as the tools print it: exponent form when tiny or huge. */
export const fmt = (v: unknown): string => {
  const x = num(v);
  if (x == null) return v == null ? "–" : String(v);
  if (Number.isInteger(x) && Math.abs(x) < 1e6) return String(x); // counts stay exact
  if (x !== 0 && (Math.abs(x) < 1e-3 || Math.abs(x) >= 1e6)) return x.toExponential(2).replace(/\.?0+e/, "e");
  return String(Number(x.toPrecision(4)));
};

const where = (v: unknown): string => {
  const w = obj(v);
  return w?.plane ? ` (${w.plane}, ${fmt(w.at)} Å⁻¹)` : "";
};

const cellText = (c: Obj | null): string | null => {
  if (!c) return null;
  const a = num(c.a), b = num(c.b), cc = num(c.c);
  if (a == null || b == null || cc == null) return null;
  const ang = [c.alpha, c.beta, c.gamma].map((x) => fmt(x)).join("°, ");
  return `a = ${fmt(a)} Å, b = ${fmt(b)} Å, c = ${fmt(cc)} Å; α, β, γ = ${ang}°`;
};

/** The ΔPDF's grid and ranges: in Å, or each axis in its own unit without a unit cell (describe_dataset's no_cell). */
const dpdfGridText = (d: Obj | null, noCell: boolean): string | null => {
  if (!d || !Array.isArray(d.grid)) return null;
  const [x, y, z] = [d.x, d.y, d.z].map(rangeText);
  return `${(d.grid as number[]).join(" × ")}; ${noCell ? `x ${x} a, y ${y} b, z ${z} c` : `x ${x}, y ${y}, z ${z} Å`}`;
};

const rangeText = (v: unknown): string => (Array.isArray(v) && v.length === 2 ? `${fmt(v[0])} … ${fmt(v[1])}` : "–");

// ---------------------------------------------------------------- checks

// What each check's verdict is judged by: its rule (verdicts/rules.ts), in words.
const CRITERIA = WORDS.criterion;

// Each card's verdict is the report's reading of its check (verdicts/readers.ts):
// no verdict, no card.

/**
 * What the ring removal said of the ring candidates it detected and could not confirm on
 * its grid, which it did not subtract (the evaluation's notice, from the stage's
 * diagnostics), or null: on the ring card, and among the caveats.
 */
const ringNotice = (m: Obj | null | undefined): string | null => (typeof m?.notice === "string" && m.notice ? m.notice : null);

/**
 * The question the punch's evaluation puts to the user when its sharp peaks
 * off the lattice bunch at one commensurate fraction (off_lattice_bunching's
 * ask_user, metrics/bunching.ts), or null: among the caveats.
 */
const bunchingQuestion = (m: Obj | null | undefined): string | null => {
  const ask = obj(m?.off_lattice_bunching)?.ask_user;
  return typeof ask === "string" && ask ? ask : null;
};

function ringsCheck(measured: Obj | null | undefined, verdict: Verdict | undefined, criterion?: string): ReportCheck | null {
  if (verdict === undefined) return null;
  const m = measured ?? {};
  const left = num(m.max_ring_left);
  const dent = num(m.max_ring_dent);
  // The shells judged not to be rings; runs recorded before the 3D test
  // (2026-10-11) counted the bumps seen on one plane only.
  const notRings = Array.isArray(m.shells_judged)
    ? (m.shells_judged as Obj[]).filter((x) => x?.ring === false)
    : Array.isArray(m.single_plane_bumps) ? m.single_plane_bumps : [];
  const notice = ringNotice(m);
  return {
    title: "Ring removal",
    verdict,
    headline: `ring ratio ${fmt(m.mean_ring_energy_ratio)} · over-sub ≤ ${fmt(m.max_over_subtraction_fraction)} · dent ≤ ${fmt(dent)}${where(m.worst_ring_dent)} · left ≤ ${fmt(left)}${where(m.worst_ring_left)}`,
    criterion,
    details: [
      // The ring candidates the removal detected and could not confirm on its grid, and left: said first (ringNotice).
      ...(notice ? ([["Not subtracted", notice]] as [string, string][]) : []),
      ["Mean ring-energy ratio", fmt(m.mean_ring_energy_ratio)],
      ["Largest over-subtraction fraction", fmt(m.max_over_subtraction_fraction)],
      ["Deepest ring dent", `${fmt(dent)}${where(m.worst_ring_dent)}`],
      ["Largest ring left", `${fmt(left)}${where(m.worst_ring_left)}`],
      // The check's own 3D judgement: an Al line a doublet left fails it as the
      // crystal's own scattering does, so the row claims neither (the ring
      // stage's record names them, stage_shells).
      ["Bumps the 3D test judged not rings (kept)", String(notRings.length)],
      // A grid too coarse for the 3D test: the rings are not judged, and why.
      ...(isTooCoarse(m.ring_rule) ? ([["Not judged", String(m.ring_rule).replace(/^not judged: /, "")]] as [string, string][]) : []),
    ],
  };
}

function punchCheck(measured: Obj | null | undefined, verdict: Verdict | undefined, criterion?: string): ReportCheck | null {
  if (verdict === undefined) return null;
  const m = measured ?? {};
  const atNodes = num(m.leftover_at_nodes);
  const sharp = num(m.leftover_off_lattice_sharp);
  // The sharp ones on the protected planes stay by design, out of the verdict
  // (verdicts/rules.ts, D5): the count leaves them out, and they get their own
  // line. An evaluation without them split out counts every sharp one.
  const protectedSharp = num(m.leftover_on_protected_planes_sharp);
  const counted = sharp != null && protectedSharp != null ? sharp - protectedSharp : sharp;
  // The Bragg tails beside the holes, where the evaluation judged the rims (THY-43).
  const tails = num(m.leftover_bragg_tails);
  return {
    title: "Bragg punch",
    verdict,
    headline: `${fmt(atNodes)} missed at nodes${tails != null ? ` · ${fmt(tails)} Bragg tails` : ""} · ${fmt(counted)} sharp off-lattice${protectedSharp ? ` (${fmt(protectedSharp)} more on protected planes, kept)` : ""} · ${fmt(m.leftover_off_lattice_broad)} broad maxima kept · punched ${fmt(m.mean_punched_fraction)}`,
    criterion,
    details: [
      ["Missed lattice peaks (at nodes)", fmt(atNodes)],
      ...(tails != null
        ? ([
            ["Bragg tails beside the holes (3 % or more of the peak)", fmt(tails)],
            ["Maxima beside the holes (faint rims included)", fmt(m.leftover_beside_holes)],
          ] as [string, string][])
        : []),
      ...(protectedSharp != null
        ? ([
            ["Sharp off-lattice leftovers (outside the protected planes)", fmt(counted)],
            ["Sharp leftovers on protected planes (kept by design)", fmt(protectedSharp)],
          ] as [string, string][])
        : ([["Sharp off-lattice leftovers", fmt(sharp)]] as [string, string][])),
      ["Broad maxima kept (diffuse, by width)", fmt(m.leftover_off_lattice_broad)],
      // An evaluation from before THY-43 counted those on protected planes, broad ones included.
      ...(m.leftover_on_protected_planes !== undefined ? ([["On protected planes (kept by design)", fmt(m.leftover_on_protected_planes)]] as [string, string][]) : []),
      ...(m.left_after_backfill !== undefined ? ([["Missed at nodes or tails on the backfilled planes", fmt(m.left_after_backfill)]] as [string, string][]) : []),
      ["Mean punched fraction", fmt(m.mean_punched_fraction)],
      ["Fitted Bragg peaks", fmt(m.fitted_peaks)],
      // How the run cut the holes, from its record.
      ...(typeof m.footprint === "string" ? ([["Punch footprint", m.footprint]] as [string, string][]) : []),
    ],
  };
}

// The second-grain test on the punch's off-lattice peaks (grain_check's result).
function grainsCheck(m: Obj | null | undefined, kind: Verdict | undefined, criterion?: string): ReportCheck | null {
  if (kind === undefined || !m || typeof m.verdict !== "string") return null;
  const verdict = m.verdict as string;
  const judged = num(m.judged) ?? 0;
  const near = num(m.near_bragg_nodes) ?? 0;
  const copy = obj(m.rotated_copy);
  const angle = obj(m.near_offset_angle_deg);
  const far = Array.isArray(m.far) ? (m.far as Obj[]) : [];
  const grain = verdict.startsWith("a second grain");
  const ubOff = verdict.includes("with the UB off") || (judged > 0 && near >= judged / 2);
  const state = !judged ? "no off-lattice peaks" : grain ? "a second grain" : ubOff ? "one grain, UB off" : "one grain";
  const details: [string, string][] = [
    ["Off-lattice peaks the punch's search found", fmt(m.off_lattice_peaks)],
    ["Their symmetry orbits", fmt(m.off_lattice_orbits)],
    ["Strongest orbits tested", fmt(judged)],
    ["Beside a Bragg node (within ¼ of the node spacing)", angle ? `${fmt(near)}, offset by a median ${fmt(angle.median)}° of rotation (a lower bound)` : fmt(near)],
    ["Indexed by one rotation of the Bragg lattice", copy ? `${fmt(copy.indexed)}${copy.misorientation_deg != null ? `, turned ${fmt(copy.misorientation_deg)}°` : ""}` : "–"],
    ["The same search at random directions", fmt(m.random_control)],
  ];
  if (far.length) details.push(["Farther from any node (strongest, |Q| in Å⁻¹)", far.slice(0, 5).map((f) => fmt(f.q)).join(", ")]);
  details.push(["Verdict", verdict]);
  return {
    title: "Second grain",
    verdict: kind,
    headline: judged
      ? `${state} · ${fmt(near)} of ${fmt(judged)} orbits beside Bragg nodes${angle ? ` (≥ ${fmt(angle.median)}°)` : ""} · one rotation indexes ${fmt(copy?.indexed ?? 0)}, random ${fmt(m.random_control)}`
      : state,
    criterion,
    details,
  };
}

/**
 * What the Backfill card says of texture_check's fill bias: its headline's
 * words and its line. Since plan 4.2 over every punch hole in 3-D
 * (metrics/texture.ts, volumeFillBias); a result recorded before it, by cut.
 */
function fillBiasWords(texture: Obj): { headline: string; detail: [string, string] } {
  if ("systematic_fill_bias" in texture) {
    const holes = fmt(texture.n_judged ?? texture.n_holes);
    const bias = texture.systematic_fill_bias;
    const headline =
      bias === true
        ? `systematic fill bias over ${holes} holes`
        : bias === false
          ? `no fill bias over ${holes} holes`
          : `fill bias not judged${isTooCoarse(texture.not_judged) ? " (grid too coarse)" : ""}`;
    const detail =
      bias === true
        ? `yes, over ${holes} holes judged (median ${fmt(texture.median_fill_bias_level)} of the level)`
        : bias === false
          ? `no, over ${holes} holes judged`
          : `not judged: ${typeof texture.not_judged === "string" ? texture.not_judged : "nothing to judge"}`;
    return { headline, detail: ["Systematic fill bias, every hole in 3-D", detail] };
  }
  const cuts = Array.isArray(texture.per_cut) ? (texture.per_cut as Obj[]) : [];
  const biased = cuts.filter((c) => c.systematic_fill_bias === true).length;
  // Cuts whose grid is too coarse to judge their fills (texture.ts, roomForRims).
  const coarse = cuts.filter((c) => isTooCoarse(c.not_judged)).length;
  const notJudged = coarse ? `, ${coarse} not judged (grid too coarse)` : "";
  return { headline: `fill bias on ${biased} of ${cuts.length} cuts${notJudged}`, detail: ["Cuts with a systematic fill bias", `${biased} of ${cuts.length}${notJudged}`] };
}

function backfillCheck(measured: Obj | null | undefined, texture: Obj | null | undefined, verdict: Verdict | undefined, criterion?: string): ReportCheck | null {
  if (verdict === undefined) return null;
  const m = measured ?? {};
  const seam = num(m.mean_median_seam_sigma);
  const fill = texture ? fillBiasWords(texture) : null;
  const details: [string, string][] = [
    ["Mean median seam", `${fmt(seam)} σ`],
    ["Largest bright-fill fraction", fmt(m.max_bright_fill_fraction)],
  ];
  if (fill) details.push(fill.detail);
  return {
    title: "Backfill",
    verdict,
    headline: `seam ${fmt(seam)}σ · bright ≤ ${fmt(m.max_bright_fill_fraction)}${fill ? ` · ${fill.headline}` : ""}`,
    criterion,
    details,
  };
}

function flattenCheck(measured: Obj | null | undefined, verdict: Verdict | undefined, criterion?: string): ReportCheck | null {
  if (verdict === undefined) return null;
  const m = measured ?? {};
  const floor = num(m.max_after_floor_sigma);
  // The whole volume's pedestal (plan 4.1), or the planes' largest in an evaluation recorded before it.
  const volume = pedestalOfVolume(m);
  const trend = num(volume ? m.floor_trend : m.max_floor_trend);
  const span = num(volume ? m.floor_span_fraction : m.max_floor_span_fraction);
  return {
    title: "Background correction",
    // The pedestal rule; the floor in σ is reported, not judged (verdicts/rules.ts, FLATTEN_FLOOR_SIGMA_NOTE).
    verdict,
    headline: volume ? `floor ≤ ${fmt(floor)}σ · trend ${fmt(trend)} · span ${fmt(span)}` : `floor ≤ ${fmt(floor)}σ · trend ≤ ${fmt(trend)} · span ≤ ${fmt(span)}`,
    criterion,
    details: volume
      ? [
          ["Largest leftover floor (reported, not judged)", `${fmt(floor)} σ`],
          ["Floor trend with |Q| (the whole volume)", fmt(trend)],
          ["Floor span (share of the diffuse, the whole volume)", fmt(span)],
          ["|Q| judged (Å⁻¹)", Array.isArray(m.floor_judged_q) ? (m.floor_judged_q as unknown[]).map(fmt).join("–") : fmt(null)],
        ]
      : [
          ["Largest leftover floor (reported, not judged)", `${fmt(floor)} σ`],
          ["Largest floor trend with |Q|", fmt(trend)],
          ["Largest floor span (share of the diffuse)", fmt(span)],
        ],
  };
}

function pdfCheck(m: Obj | null | undefined, cov: Obj | null | undefined, sym: Obj | null | undefined, verdict: Verdict | undefined, criterion?: string): ReportCheck | null {
  if (verdict === undefined) return null;
  const r = num(m?.back_fft_pearson_r);
  const rEven = num(m?.back_fft_pearson_r_even);
  const odd = num(m?.back_fft_odd_share);
  const rms = num(m?.back_fft_normalized_rms);
  const open = num(m?.window_weight_on_unmeasured) ?? num(cov?.window_weight_on_unmeasured);
  const symVerdict = typeof sym?.verdict === "string" ? (sym.verdict as string) : null;
  const covVerdict = typeof cov?.verdict === "string" ? (cov.verdict as string) : null;
  const details: [string, string][] = [
    ["Back-FFT Pearson r", fmt(r)],
    ["Back-FFT r against the data's even part (what the transform keeps)", fmt(rEven)],
    ["Odd share of the data (no real transform keeps it)", fmt(odd)],
    ["Back-FFT normalised RMS", fmt(rms)],
    ["Mean feature SNR", fmt(m?.mean_feature_snr)],
    ["Window weight on unmeasured space", fmt(open)],
    ["Window shape", fmt(m?.window_shape ?? cov?.window_shape)],
  ];
  if (covVerdict) details.push(["Coverage", covVerdict]);
  const raw = obj(cov?.raw_counts);
  if (raw) details.push(["Raw counts in |Q|", `${fmt(raw.q_min_edge)} … ${fmt(raw.q_max_edge)} Å⁻¹ (box face ${fmt(raw.box_face_q)} Å⁻¹)`]);
  if (typeof cov?.band_check === "string") details.push(["|Q| band", cov.band_check as string]);
  if (symVerdict) details.push(["Symmetry", symVerdict]);
  return {
    title: "3D-ΔPDF",
    verdict,
    // The round trip's fit as the tuner reads it (r, its even part, RMS); the odd share is what
    // reads r below 1 on unsymmetrised data (r² ≈ 1 − odd share, docs/algorithms/delta_pdf.md).
    headline: `r ${fmt(r)}${rEven != null ? ` (even part ${fmt(rEven)}${odd != null ? `, odd share ${fmt(odd)}` : ""})` : ""}${rms != null ? ` · RMS ${fmt(rms)}` : ""} · SNR ${fmt(m?.mean_feature_snr)} · unmeasured ${fmt(open)}${symVerdict ? ` · symmetry ${symVerdict.startsWith("kept") ? "kept" : symVerdict.startsWith("not judged") ? "not judged" : "broken"}` : ""}`,
    criterion,
    details,
  };
}

// ---------------------------------------------------------------- assemble

/** The notes every report carries, the same in each (render.ts keeps them with the provenance). */
export const STANDING_CAVEATS: readonly string[] = [
  "Sample facts (the punch cell, the modulation, the magnetic ion and the |Q| band) are the user's: the agent changes them only when asked, and the tuning never does.",
  "The tables and figures are measured by nebula3d's deterministic metrics; the summary is written by the model and may be wrong where it departs from them.",
];

const SETTING_STAGE_LABELS: Record<string, string> = {
  rings: "Ring removal",
  punch: "Bragg punch",
  backfill: "Backfill",
  flatten: "Background correction",
  pdf: "3D-ΔPDF",
};

const kindOf = (steps: ReportStep[]): string => {
  const names = new Set(steps.map((s) => s.tool));
  if (names.has("tune_pipeline")) return "Tuning";
  if (names.has("run_pipeline")) return "Pipeline run";
  if (names.has("assess_stage")) return "Assessment";
  return "Analysis";
};

export function buildReport(input: ReportInput): Report {
  const m = input.measured;
  const d = m.describe ?? null;
  const recip = obj(d?.reciprocal);
  const dpdf = obj(d?.delta_pdf);
  // The verdicts, as the report reads its measurements (verdicts/readers.ts).
  const v = verdicts({ report: m });
  const checks = [
    ringsCheck(m.rings, v.checks.rings, CRITERIA.rings),
    punchCheck(m.punch, v.checks.punch, CRITERIA.punch),
    grainsCheck(m.grains, v.checks.grain, CRITERIA.grains),
    backfillCheck(m.backfill, m.texture, v.checks.backfill, CRITERIA.backfill),
    flattenCheck(m.flatten, v.checks.flatten, CRITERIA.flatten),
    pdfCheck(m.pdf, m.coverage, m.symmetry, v.checks.pdf, CRITERIA.pdf),
  ].filter((c): c is ReportCheck => c != null);

  const caveats: string[] = [];
  // Out loud: the ring candidates the removal left, unconfirmed on its grid, whatever the card's verdict.
  const left = ringNotice(m.rings);
  if (left) caveats.push(`Ring removal: ${left}`);
  // Out loud too: the punch's sharp peaks off the lattice bunched at one
  // fraction, and the question only the user can answer (metrics/bunching.ts).
  const asked = bunchingQuestion(m.punch);
  if (asked) caveats.push(`Bragg punch, a question for you: ${asked} None is declared, so the search punched them; only you can say whether the sample has it.`);
  for (const c of checks) if (c.verdict === "attention") caveats.push(`${c.title}: ${c.headline}.`);
  // A failed tool call drops what it would have measured from the cards (a texture_check,
  // grain_check, qmax_coverage or symmetry_check that failed leaves its part out): said here,
  // not only in the collapsed steps table.
  for (const s of input.steps) {
    if (s.ok !== false) continue;
    const why = s.summary.trim().replace(/\.$/, "");
    const text = `The agent's ${s.tool} call failed${why ? `: ${why}` : ""}.`;
    if (!caveats.includes(text)) caveats.push(text);
  }
  const missing = ["rings", "punch", "backfill", "flatten", "pdf"].filter((k) => !m[k as keyof Measured]);
  if (missing.length) caveats.push(`Not measured (no output, or the measurement failed): ${missing.map((k) => SETTING_STAGE_LABELS[k]).join(", ")}.`);
  for (const t of input.tuning ?? []) {
    if (/not a candidate/.test(t.why)) caveats.push(`Tuning, ${SETTING_STAGE_LABELS[t.stage] ?? t.stage}: ${t.why}`);
    const chosen = t.trials.find((x) => x.chosen);
    if (chosen && chosen.n !== 1) caveats.push(`Tuning, ${SETTING_STAGE_LABELS[t.stage] ?? t.stage}: the model's proposal ${chosen.changes} replaced your settings; review it before relying on it.`);
  }
  caveats.push(...STANDING_CAVEATS);

  return {
    title: `NEBULA Pilot report — ${input.dataset.label}`,
    created: input.created.toISOString(),
    kind: kindOf(input.steps),
    question: input.question,
    model: input.model,
    dataset: {
      label: input.dataset.label,
      rawName: input.dataset.rawName,
      temperature: input.dataset.temperature,
      stages: Array.isArray(d?.stages) ? (d!.stages as string[]) : [],
      grid: Array.isArray(recip?.grid) ? (recip!.grid as number[]).join(" × ") : null,
      ranges: recip ? `H ${rangeText(recip.H)}, K ${rangeText(recip.K)}, L ${rangeText(recip.L)} r.l.u.` : null,
      cell: cellText(obj(d?.cell)) ?? (d?.no_cell !== undefined ? NO_CELL_LATTICE : null),
      dpdfGrid: dpdfGridText(dpdf, d?.no_cell !== undefined),
    },
    settings: input.settings.map((s) => ({
      stage: SETTING_STAGE_LABELS[s.stage] ?? s.stage,
      values: Object.entries(s.values).map(([k, v]) => [k, String(v)] as [string, string]),
      ...(s.note ? { note: s.note } : {}),
    })),
    sampleFacts: Object.entries(input.sampleFacts).map(([k, v]) => [k, String(v)] as [string, string]),
    steps: input.steps,
    tuning: input.tuning,
    checks,
    // A report's goal is always judged, met or not (verdicts/readers.ts).
    achieved: { met: v.achieved!.achieved, text: v.achieved!.text },
    figures: input.figures,
    narrative: input.answer.trim(),
    caveats,
    ...(input.decisions?.length ? { decisions: input.decisions } : {}),
    ...(input.auto ? { auto: input.auto } : {}),
  };
}
