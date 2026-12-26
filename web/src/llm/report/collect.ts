// Gathers a report for one finished reply: a fresh measurement pass with the
// agent's own tools (the same numbers the agent reads, run again so the report
// never depends on which tools the model happened to call), figures of the
// cleanup stages and the ΔPDF sections, the run's settings, the tuning record,
// and the reply itself.

import { isPutBackMark } from "../putBackMark";
import { fetchDpdfMeta } from "../../api/client";
import { readDpdfSlices, readSlices } from "../../api/sliceBatch";
import type { Dataset, Slice } from "../../api/types";
import { autoLevels } from "../../components/colorScale";
import { DPDF_AUTO_PERCENTILE, withoutOrigin } from "../../components/dpdfLevels";
import { axisUnit, pageLength, pdfHasNoCell, type RealAxis } from "../../components/lengthUnit";
import { tunedDataset } from "../../state/datasetSettings";
import type { AgentStep } from "../agent";
import { useAutoStore } from "../auto/store";
import { useChatStore, type ChatTurn } from "../chatStore";
import { datasetLabel, dpdfVolumeId, hklVolumeId, safe } from "../context/loadContext";
import { isLocalUrl, providerForUrl } from "../provider/presets";
import type { LlmSettings } from "../settings";
import { CHAT_TOOLS, toolsWhere, type ToolContext } from "../tools";
import { headline } from "../tune/evaluate";
import { useTuneStore } from "../tune/tuner";
import type { Outcome } from "../verdicts";
import { fullHalf, pngDataUrl, rasterize } from "./figures";
import { buildReport, type Measured, type Report, type ReportAuto, type ReportDecision, type ReportFigure, type ReportTuningStage } from "./report";
import { settingsUsed } from "./settingsUsed";

// The tools whose replies make a reply an analysis worth a report: those whose
// facts say it (`reportable`, in the registry).
export const REPORT_TOOLS = new Set(toolsWhere((f) => f.reportable));
export const reportable = (turn: ChatTurn): boolean =>
  turn.role === "assistant" && Boolean(turn.steps?.some((s) => REPORT_TOOLS.has(s.name) && s.status === "done"));

const STAGE_FIGURES = [
  ["raw", "Raw"],
  ["ringremoved", "Ring-removed"],
  ["braggpunched", "Bragg-punched"],
  ["backfilled", "Backfilled"],
  ["flattened", "Background-corrected"],
] as const;
const DPDF_SECTIONS = [
  ["xy", "x–y section at z = 0"],
  ["xz", "x–z section at y = 0"],
  ["yz", "y–z section at x = 0"],
] as const;
const FIGURE_PX = 360;
const DPDF_HALF = 25; // Å (without a cell the same picture, pageLength): the near-origin correlations

/** The extent a ΔPDF figure shows; without a unit cell each axis in its own unit, and no angle is known. Null: the metadata could not be read, nor the unit. */
function sizeText(half: number, plane: string, noCell: boolean | null): string {
  const size = `±${Number(half.toPrecision(3))}`;
  if (noCell === null) return `${size} in the file's own units`;
  if (!noCell) return `${size} Å, axes at their real angle`;
  const [u, v] = [...plane] as RealAxis[];
  return `${size} ${axisUnit(u, true)}, ${size} ${axisUnit(v, true)}, axes drawn at right angles`;
}

type Obj = Record<string, unknown>;

interface Run {
  result: Obj | null;
  outcomes: Outcome[]; // the checks' outcomes the tool judged (verdicts/)
}

async function measure(ctx: ToolContext): Promise<Measured> {
  const none: Run = { result: null, outcomes: [] };
  const run = async (name: string, args: Obj = {}): Promise<Run> => {
    const tool = CHAT_TOOLS.find((t) => t.name === name);
    if (!tool) return none;
    try {
      const out = await tool.run(args, ctx, {});
      const result = out.result && typeof out.result === "object" ? (out.result as Obj) : null;
      return result ? { result, outcomes: out.outcomes ?? [] } : none;
    } catch {
      return none;
    }
  };
  const punched = ctx.dataset.stages.some((s) => s.name === "braggpunched" && s.exists);
  const [describe, all, texture, coverage, symmetry, grains, ub] = await Promise.all([
    run("describe_dataset"),
    run("assess_stage", { stage: "all" }),
    run("texture_check"),
    run("qmax_coverage"),
    dpdfVolumeId(ctx.dataset) ? run("symmetry_check") : Promise.resolve(none),
    punched ? run("grain_check") : Promise.resolve(none),
    // The UB, on the raw volume, so the report's goal names a turned UB as {{achieved}} does (Q11).
    hklVolumeId(ctx.dataset) ? run("ub_check") : Promise.resolve(none),
  ]);
  const stage = (k: string): Obj | null => {
    const s = all.result?.[k];
    return s && typeof s === "object" && !("missing" in (s as Obj)) ? (s as Obj) : null;
  };
  return {
    describe: describe.result,
    rings: stage("rings"),
    punch: stage("punch"),
    backfill: stage("backfill"),
    flatten: stage("flatten"),
    pdf: stage("pdf"),
    texture: texture.result,
    coverage: coverage.result,
    symmetry: symmetry.result,
    grains: grains.result,
    ub: ub.result,
    // What the tools judged, which the report's verdicts read (verdicts/readers.ts).
    outcomes: [all, texture, coverage, symmetry, grains, ub].flatMap((r) => r.outcomes),
  };
}

async function figures(dataset: Dataset): Promise<ReportFigure[]> {
  const out: ReportFigure[] = [];
  const stageId = (name: string) => dataset.stages.find((s) => s.name === name && s.exists)?.volume_id;
  const stageSlices = await Promise.all(
    STAGE_FIGURES.map(async ([name, title]) => {
      const id = stageId(name);
      const slice = id ? await safe(readSlices(id, [{ plane: "hk0", value: 0, interp: false }])[0]) : null;
      return slice ? { title: title as string, slice } : null;
    }),
  );
  const present = stageSlices.filter((x): x is { title: string; slice: Slice } => x != null);
  if (present.length) {
    // One colour scale for every stage, from the first (the raw cut): the
    // stages are compared, not each stretched to its own range.
    const levels = autoLevels([present[0].slice.data], { scale: "asinh" });
    const half = fullHalf(present[0].slice);
    for (const { title, slice } of present) {
      const url = pngDataUrl(rasterize(slice, { n: FIGURE_PX, half, colormap: "inferno", scale: "asinh", levels, diverging: false }), FIGURE_PX);
      if (url) out.push({ title: `${title}, H–K plane at L = 0`, caption: "Shared asinh colour scale (the raw cut's Auto); grey is masked.", dataUrl: url });
    }
  }
  const dId = dpdfVolumeId(dataset);
  if (dId) {
    // Together: the ΔPDF is read once for its sections (api/sliceBatch.ts).
    const [dmeta, ...sections] = await Promise.all([safe(fetchDpdfMeta(dId)), ...readDpdfSlices(dId, DPDF_SECTIONS.map(([plane]) => ({ plane, value: 0 }))).map(safe)]);
    const noCell = dmeta && pdfHasNoCell(dmeta);
    const have = sections.filter((s): s is Slice => s != null);
    if (have.length) {
      const levels = autoLevels(have.map(withoutOrigin), { signed: true, percentile: DPDF_AUTO_PERCENTILE });
      sections.forEach((slice, i) => {
        if (!slice) return;
        const half = Math.min(pageLength(DPDF_HALF, noCell === true), fullHalf(slice));
        const url = pngDataUrl(
          rasterize(slice, { n: FIGURE_PX, half, colormap: "RdBu_r", scale: "lin", levels, diverging: true }),
          FIGURE_PX,
        );
        if (url) {
          out.push({
            title: `3D-ΔPDF, ${DPDF_SECTIONS[i][1]}`,
            caption: `±${levels.hi.toPrecision(3)} (the 99.9th percentile of |ΔPDF|, origin left out); ${sizeText(half, DPDF_SECTIONS[i][0], noCell)}.`,
            dataUrl: url,
          });
        }
      });
    }
  }
  return out;
}

// A tuning call that ran trials: one refused before it started left the last tuning's in place.
const ranTuning = (s: AgentStep): boolean => s.name === "tune_pipeline" && (s.status !== "error" || !!s.result?.includes("tuning stopped: "));

/** The page's record of trials is the last tuning's: `turn`'s only while that tuning is its own, of the report's dataset. */
function tuningRecord(turn: ChatTurn, dataset: string, auto: boolean): ReportTuningStage[] | null {
  const { stages, run } = useTuneStore.getState();
  if (!stages.length || !run || (run.dataset_id !== dataset && tunedDataset(run.dataset_id) !== dataset)) return null;
  const { turns, live } = useChatStore.getState();
  // A call's id can come again in another reply (some model servers count from 0), a reply's own id never:
  // the last reply that tuned is this one, or, for an auto run's report, one of the run's.
  const last = live?.steps.some(ranTuning) ? undefined : [...turns].reverse().find((t) => t.steps?.some(ranTuning));
  if (!last || !turn.steps?.some(ranTuning)) return null;
  if (last.id !== turn.id && !(auto && useAutoStore.getState().run?.turns.includes(last.id))) return null;
  return stages.map((st) => ({
    stage: st.stage,
    why: st.why ?? "",
    trials: st.trials.map((t) => ({
      n: t.n,
      changes: Object.keys(t.changes).length ? Object.entries(t.changes).map(([k, v]) => `${k}=${v}`).join(", ") : "your settings",
      headline: t.status === "done" ? headline(st.stage, t.evaluation) : t.status === "error" ? `failed: ${t.error ?? ""}` : t.status,
      chosen: st.best === t.n,
    })),
  }));
}

export interface ReportRequest {
  dataset: Dataset;
  datasets: Dataset[];
  turn: ChatTurn;
  question: string;
  llm: LlmSettings;
  decisions?: ReportDecision[]; // the Apply cards' decisions on the dataset (apply/decisions.ts)
  auto?: ReportAuto; // the auto run whose report reply this is (auto/report.ts)
}

export async function collectReport({ dataset, datasets, turn, question, llm, decisions, auto }: ReportRequest): Promise<Report> {
  const ctx: ToolContext = { dataset, datasets };
  const [measured, figs, { settings, sampleFacts }] = await Promise.all([measure(ctx), figures(dataset), settingsUsed(dataset)]);
  const preset = providerForUrl(llm.baseUrl);
  return buildReport({
    created: new Date(),
    question,
    answer: turn.content,
    // An auto run's mark of outputs put back (putBackMark.ts) is no call: not listed.
    steps: (turn.steps ?? []).filter((st) => !isPutBackMark(st)).map((st) => ({ tool: st.name, summary: st.summary ?? "", ok: st.status !== "error" })),
    model: { provider: preset?.label ?? (isLocalUrl(llm.baseUrl) ? "Local server" : "Custom provider"), model: llm.model, local: isLocalUrl(llm.baseUrl) },
    dataset: { label: datasetLabel(dataset, datasets), rawName: dataset.raw_name, temperature: dataset.temperature },
    settings,
    sampleFacts,
    tuning: tuningRecord(turn, dataset.id, !!auto),
    measured,
    figures: figs,
    ...(decisions?.length ? { decisions } : {}),
    ...(auto ? { auto } : {}),
  });
}
