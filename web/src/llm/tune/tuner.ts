// The tuning run: the pipeline, one stage at a time.  For each stage the app
// runs the user's settings first, asks the model for a few alternatives (checked
// against the catalog), runs each, asks the model which trial best meets the
// stage's goal and keeps that trial's output for the next stage. Each finished
// stage puts its winner on Configure, leaving the user's edits in place.
//
// Every trial runs into its own folder, tuning/<run>/trials/<stage>-<n>/, and
// is measured through the server's view of it; keeping a trial copies it into
// the run's own chain, tuning/<run>/processed/, which the next stage reads.
// The dataset's processed/ files are never written (nebula3d.server.tuning).
// State lives in a module-scoped store so the run survives the panel closing.

import { create } from "zustand";

import { resetsWithVolume } from "../../state/volumeReset";
import { fetchDataset, promoteTrial, startTuningRun } from "../../api/client";
import { queryClient } from "../../api/queryClient";
import type { Dataset, TuningRun } from "../../api/types";
import { stageInfo, stageMs } from "../../pages/executionLog";
import { noteAgentEdit } from "../../state/agentEdits";
import { autoSettings, patchSettingsOf, userOwnsTail, userWrite, writeAutoSettings } from "../../state/configWrites";
import { tailHeld, TAIL_REFUSAL } from "../auto/settingsWrites";
import { formToParams, pipelineBusy, settingsOf, usePipelineStore, type PipelineConfig } from "../../state/pipelineStore";
import { completeChat, type ChatMessage, type TokenUsage, type UsageReport } from "../provider/client";
import { baseTokens, estimateTokens, PROSE_CHARS_PER_TOKEN } from "../provider/tokens";
import { estimated, measured, notCounted, ranNothing, recordUsage } from "../usage";
import type { LlmSettings } from "../settings";
import {
  currentStageSettings,
  proposalToPatch,
  ProposalError,
  sameValue,
  stageEnabled,
  stageParams,
  TRIAL_STAGES,
  TUNE_STAGES,
  TUNE_STAGE_TITLES,
  type ParamValue,
  type TuneStage,
} from "./catalog";
import { evaluateStage, outOfBounds, type StageEvaluation } from "./evaluate";
import { buildJudgeMessages, buildProposeMessages, parseJsonReply, type TrialRecord } from "./prompts";

export interface Trial {
  n: number; // 1 = the user's settings
  changes: Record<string, ParamValue>; // vs trial 1, as the model named them
  settings: Record<string, ParamValue>; // the stage's full settings
  why?: string;
  // "stopped": running when the tuning run ended; "skipped": queued, never run.
  status: "pending" | "running" | "done" | "error" | "stopped" | "skipped";
  evaluation?: StageEvaluation;
  error?: string;
  seconds?: number;
  // Trial 1 only: its run computed nothing, the server took the stage's existing
  // output for it (nebula3d.server.tuning). Its seconds say nothing of a trial's length.
  reused?: boolean;
}

export type StageStatus =
  | "waiting"
  | "running"
  | "proposing"
  | "judging"
  | "applying"
  | "done"
  | "skipped"
  | "failed";

export interface StageRun {
  stage: TuneStage;
  tuned: boolean; // false: re-run once with the user's settings, between tuned stages
  status: StageStatus;
  trials: Trial[];
  best?: number;
  adopted?: Record<string, ParamValue>; // actual changes put on Configure, distinct from a trial
  why?: string;
  message?: string;
}

interface TuneState {
  active: boolean;
  datasetLabel: string | null;
  run: TuningRun | null; // run.dataset_id views the run's kept outputs
  stages: StageRun[];
  error: string | null;
  finishedNote: string | null;
}

export const useTuneStore = create<TuneState>(() => ({
  active: false,
  datasetLabel: null,
  run: null,
  stages: [],
  error: null,
  finishedNote: null,
}));

const trialKey = (stage: TuneStage, n: number) => `${stage}-${n}`;

const setStage = (stage: TuneStage, patch: Partial<StageRun>) =>
  useTuneStore.setState((s) => ({ stages: s.stages.map((r) => (r.stage === stage ? { ...r, ...patch } : r)) }));

const setTrial = (stage: TuneStage, n: number, patch: Partial<Trial>) =>
  useTuneStore.setState((s) => ({
    stages: s.stages.map((r) =>
      r.stage === stage ? { ...r, trials: r.trials.map((t) => (t.n === n ? { ...t, ...patch } : t)) } : r,
    ),
  }));

const getStage = (stage: TuneStage): StageRun => useTuneStore.getState().stages.find((r) => r.stage === stage)!;

let controller: AbortController | null = null;

class Stopped extends Error {}
const checkStop = (signal: AbortSignal) => {
  if (signal.aborted) throw new Stopped();
};

// The runs and their log; the settings are the tuned dataset's own (settingsOf), whichever is in view.
const pipeline = () => usePipelineStore.getState();

/** The model the tuning asks, the output cap it asks for, and where each request's token counts go (TuneOptions). */
type TuneModel = Pick<TuneOptions, "llm" | "onUsage" | "maxTokens" | "auto">;

/**
 * A cap on the tuning's time, stage by stage, over a whole auto run (auto
 * mode's AUTO_TUNING): `stageMs` of tuning a stage may take in all, and
 * `spentMs` what its tunings took so far, which each tuning adds to. A trial
 * is not started once its stage's time is spent: the trials that ran are
 * judged, the current settings among them.
 */
export interface TuneBudget {
  trials: number; // the most trials a tuned stage runs, the current settings included
  stageMs: number;
  spentMs: Partial<Record<TuneStage, number>>;
  longestMs?: Partial<Record<TuneStage, number>>; // the longest trial of each stage so far
}

/**
 * The time a stage's tuning has left under `budget` (Infinity without one),
 * less its longest trial so far: a tuning that could not end one more trial
 * within it has none left.
 */
export const stageTimeLeft = (budget: TuneBudget | undefined, stage: TuneStage): number =>
  budget ? budget.stageMs - (budget.spentMs[stage] ?? 0) - (budget.longestMs?.[stage] ?? 0) : Infinity;

// What the pipeline store's job (the last run, or the trial that just ran) says
// of a tuning stage: `reused` when every pipeline stage of it ended on its skip
// line (the output was there already), and `ms`, the time of those it computed
// (pages/executionLog.ts stageMs: from the end of the stage before, or the
// job's start, to its done line).
function jobOf(stage: TuneStage): { reused: boolean; ms?: number } {
  const { events, times, startedAt } = pipeline();
  const info = stageInfo(events, times, startedAt);
  const ran = TRIAL_STAGES[stage].flatMap((st) => (info[st] ? [info[st]] : []));
  const computed = ran.filter((i) => i.endedAs === "done");
  return {
    reused: ran.length > 0 && ran.every((i) => i.endedAs === "skip"),
    ...(computed.length ? { ms: computed.reduce((sum, i) => sum + stageMs(i), 0) } : {}),
  };
}

// How long each stage last took to compute on the dataset in this session: in
// the pipeline run the tuning starts from (startTuning), then in its computed
// trials. The budget's estimate of a trial's length while a tuning has only a
// reused trial 1 (trialMs).
const lastComputed: { dataset: string | null; ms: Partial<Record<TuneStage, number>> } = { dataset: null, ms: {} };

const noteComputed = (dataset: string, stage: TuneStage, ms: number | undefined) => {
  if (lastComputed.dataset !== dataset) Object.assign(lastComputed, { dataset, ms: {} });
  if (ms !== undefined && ms > 0) lastComputed.ms[stage] = ms;
};

/**
 * The budget's estimate of how long one more trial of the stage takes: its
 * longest computed trial in this tuning; before any (trial 1 was taken from
 * the existing output, in about a second), how long the stage last took to
 * compute in this session; 0 when that is not known either.
 */
const trialMs = (stage: TuneStage, dataset: string): number => {
  const longest = Math.max(0, ...getStage(stage).trials.filter((t) => !t.reused).map((t) => (t.seconds ?? 0) * 1000));
  return longest > 0 ? longest : ((lastComputed.dataset === dataset && lastComputed.ms[stage]) || 0);
};

// The model's reply as JSON, from one request read whole, as the validation
// frozen at 812e686 runs its tuning (docs/evals.md, "The freeze"): only the
// user's Stop ends it. Its tokens count into the reply that runs the tuning
// and the conversation (usage.ts): as the server gave them, else estimated;
// and the request's counts go to the caller's `onUsage` with its stop reason
// (a validation run's, UsageReport).
async function ask(messages: ChatMessage[], { llm, onUsage, maxTokens }: TuneModel, signal: AbortSignal): Promise<Record<string, unknown> | null> {
  let reported: TokenUsage | null = null;
  let text: string;
  try {
    text = await completeChat({
      baseUrl: llm.baseUrl,
      model: llm.model,
      messages,
      temperature: llm.temperature,
      apiKey: llm.apiKey || undefined,
      signal,
      onUsage: (u, stopReason) => {
        reported = u;
        onUsage?.(u, stopReason);
      },
      ...(maxTokens !== undefined ? { maxTokens } : {}),
    });
  } catch (e) {
    if (!ranNothing(e)) recordUsage(notCounted()); // sent, never completed: said apart
    throw e;
  }
  recordUsage(
    reported
      ? measured(reported)
      : estimated(estimateTokens(baseTokens(messages), `${llm.baseUrl}|${llm.model}`), text.length / PROSE_CHARS_PER_TOKEN),
  );
  return parseJsonReply(text);
}

// Run the stage as trial n of the run, with `form` (else the settings as they
// stand), into the trial's own folder; measure it through the server's view of that trial.
async function runTrial(
  stage: TuneStage,
  n: number,
  dataset: Dataset,
  run: TuningRun,
  signal: AbortSignal,
  form = settingsOf(dataset.id),
): Promise<boolean> {
  checkStop(signal);
  setTrial(stage, n, { status: "running" });
  const t0 = performance.now();
  const trial = trialKey(stage, n);
  const end = await pipeline().runStages(TRIAL_STAGES[stage], {
    datasetId: dataset.id,
    tuning: { run_id: run.run_id, trial },
    params: formToParams(form),
    flattenEnabled: form.flatten,
  });
  checkStop(signal);
  const seconds = Math.round((performance.now() - t0) / 100) / 10;
  if (end !== "done") {
    setTrial(stage, n, { status: "error", error: `the run ended: ${end}`, seconds });
    return false;
  }
  // Trial 1 taken from the existing output: no measure of a trial's length.
  const reused = n === 1 && jobOf(stage).reused;
  if (reused) setTrial(stage, n, { reused });
  else noteComputed(dataset.id, stage, seconds * 1000);
  try {
    const view = await fetchDataset(`${run.dataset_id}~${trial}`);
    const evaluation = await evaluateStage(stage, view);
    setTrial(stage, n, { status: "done", evaluation, seconds });
    return true;
  } catch (e) {
    setTrial(stage, n, { status: "error", error: `measuring the output failed: ${(e as Error).message}`, seconds });
    return false;
  }
}

const records = (run: StageRun): TrialRecord[] =>
  run.trials
    .filter((t) => t.status === "done" || t.status === "error")
    .map((t) => ({ trial: t.n, settings: t.settings, metrics: t.evaluation, error: t.error }));

const sameSettings = (a: Record<string, ParamValue>, b: Record<string, ParamValue>) =>
  Object.keys({ ...a, ...b }).every((k) => a[k] === b[k]);

// Keep trial n: copy it into the run's chain, where the next stage reads it.
async function keep(stage: TuneStage, n: number, run: TuningRun, signal: AbortSignal): Promise<void> {
  await promoteTrial(run.run_id, trialKey(stage, n));
  checkStop(signal);
  await queryClient.invalidateQueries();
}

// Chat protects edits since tuning began. Auto also excludes earlier edits from its proposals.
const userWrites = (form: Partial<PipelineConfig>, dataset: string) =>
  new Map(Object.keys(form).map((k) => [k, userWrite(k, dataset)]));

async function tuneStage(
  stage: TuneStage,
  dataset: Dataset,
  run: TuningRun,
  trialsPerStage: number,
  earlier: Record<string, Record<string, ParamValue>>,
  model: TuneModel,
  skills: boolean,
  signal: AbortSignal,
  deadline: number | undefined,
  chatEdits: Map<string, number> | undefined,
): Promise<string | undefined> {
  const initial = settingsOf(dataset.id);
  const base = Object.fromEntries(stageParams(stage).map((p) => [p.key, initial[p.key]])) as Partial<PipelineConfig>;
  const trialBase = () => model.auto ? { ...settingsOf(dataset.id), ...base } : initial;
  const baseSettings = currentStageSettings(stage, initial);
  const edits = chatEdits ?? userWrites(base, dataset.id);
  const edited = (k: string) => userWrite(k, dataset.id) !== edits.get(k);
  const protectedFields = model.auto ? autoSettings.protectedFields(dataset.id) : [];
  let refusedTail = false;
  let proposed = false;
  setStage(stage, {
    status: "running",
    trials: [{ n: 1, changes: {}, settings: baseSettings, status: "pending" }],
  });
  if (!(await runTrial(stage, 1, dataset, run, signal))) {
    setStage(stage, { status: "failed", message: "The run with your settings failed; tuning stopped here." });
    throw new Error(`${stage}: the run with the current settings failed`);
  }

  // Ask for alternatives; a reply that fails the catalog gets one retry with the reasons.
  if (trialsPerStage > 1) {
    setStage(stage, { status: "proposing" });
    let messages = buildProposeMessages({
      stage,
      current: baseSettings,
      earlier,
      trials: records(getStage(stage)),
      count: trialsPerStage - 1,
      skills,
    });
    const accepted: { patch: Partial<PipelineConfig>; changes: Record<string, ParamValue>; settings: Record<string, ParamValue>; why?: string }[] = [];
    for (let attempt = 0; attempt < 2 && !accepted.length; attempt++) {
      const reply = await ask(messages, model, signal);
      checkStop(signal);
      const candidates = Array.isArray(reply?.candidates) ? (reply!.candidates as unknown[]) : null;
      if (!candidates) {
        if (attempt === 0) {
          messages = [...messages, { role: "user", content: 'That was not the JSON asked for. Reply only with {"candidates": [...]}.' }];
          continue;
        }
        break;
      }
      if (!candidates.length) break; // the model is content with the current settings
      proposed = true;
      const problems: string[] = [];
      for (const c of candidates.slice(0, trialsPerStage - 1)) {
        const candidate = (c as { changes?: unknown })?.changes;
        if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) {
          problems.push("a candidate had no changes object");
          continue;
        }
        const tail = tailHeld(model.auto, candidate as Record<string, unknown>, dataset.id);
        if (tail) refusedTail = true;
        const changes = Object.fromEntries(Object.entries(candidate).filter(([k]) => !protectedFields.includes(k) && !(tail && k === "punchFootprint")));
        if (tail && !Object.keys(changes).length) {
          if (!problems.includes(TAIL_REFUSAL)) problems.push(TAIL_REFUSAL);
          continue;
        }
        try {
          const patch = proposalToPatch(stage, changes);
          const form = { ...trialBase(), ...patch };
          if (model.auto && userOwnsTail(dataset.id) && Object.keys(changes).length) form.punchFootprint = "tail";
          const settings = currentStageSettings(stage, form);
          const seen = [baseSettings, ...accepted.map((a) => a.settings)];
          if (seen.some((s) => sameSettings(s, settings))) {
            problems.push(`${JSON.stringify(changes)} repeats a trial`);
            continue;
          }
          const why = (c as { why?: unknown }).why;
          accepted.push({ patch, changes: changes as Record<string, ParamValue>, settings, why: typeof why === "string" ? why : undefined });
        } catch (e) {
          if (!(e instanceof ProposalError)) throw e;
          problems.push(e.message);
        }
      }
      if (!accepted.length && problems.length && attempt === 0) {
        const reasons = problems.join("; ");
        messages = [...messages, { role: "user", content: `None of those can run: ${reasons}${model.auto && reasons.endsWith(TAIL_REFUSAL) ? "" : "."} Propose again.` }];
      }
    }

    for (const [i, { changes, settings, why }] of accepted.entries()) {
      const trial: Trial = { n: i + 2, changes, settings, why, status: "pending" };
      setStage(stage, { status: "running", trials: [...getStage(stage).trials, trial] });
    }
    let outOfTime = 0;
    for (const [i, cand] of accepted.entries()) {
      // Past its time (auto mode's budget), or a trial as long as the longest so far
      // (trialMs) would end past it: the trials not started stay out; those that ran are judged.
      const longest = trialMs(stage, dataset.id);
      if (deadline !== undefined && performance.now() + longest > deadline) {
        setTrial(stage, i + 2, { status: "skipped", error: "not run: the stage's tuning time was spent" });
        outOfTime += 1;
        continue;
      }
      if (model.auto && tailHeld(true, cand.settings, dataset.id)) {
        setTrial(stage, i + 2, { status: "skipped", error: TAIL_REFUSAL });
        continue;
      }
      // Only auto mode takes live edits outside the stage's settings.
      const form = { ...trialBase(), ...cand.patch };
      if (model.auto) {
        if (userOwnsTail(dataset.id)) form.punchFootprint = "tail";
        setTrial(stage, i + 2, { settings: currentStageSettings(stage, form) });
      }
      await runTrial(stage, i + 2, dataset, run, signal, form);
    }
    if (outOfTime) {
      setStage(stage, { message: `${outOfTime} of the ${accepted.length} proposed trials not run: auto mode's time for tuning this stage was spent` });
    }

    // Pick the best trial.  A trial past a hard limit of its stage (a ΔPDF
    // window on unmeasured space) is no candidate while your settings keep it.
    const done = getStage(stage).trials.filter((t) => t.status === "done");
    const baseOut = outOfBounds(stage, done.find((t) => t.n === 1)?.evaluation);
    const barred = new Map(
      baseOut ? [] : done.flatMap((t) => {
        const reason = outOfBounds(stage, t.evaluation);
        return reason ? [[t.n, reason] as const] : [];
      }),
    );
    const eligible = done.filter((t) => !barred.has(t.n));
    let best = 1;
    let why = "Only your settings ran, so they are kept.";
    if (eligible.length > 1) {
      setStage(stage, { status: "judging" });
      const trials = records(getStage(stage)).filter((r) => !barred.has(r.trial));
      const reply = await ask(buildJudgeMessages({ stage, trials, skills }), model, signal);
      checkStop(signal);
      const pick = Number(reply?.best);
      if (eligible.some((t) => t.n === pick)) {
        best = pick;
        why = typeof reply?.why === "string" ? reply.why : "";
      } else {
        why = "The model's choice could not be read, so your settings are kept.";
      }
    } else if (barred.size || (model.auto && proposed && !accepted.length)) {
      why = "Your settings are kept.";
    } else if (!accepted.length) {
      why = "The model proposed nothing it judged better, so your settings are kept.";
    }
    for (const [n, reason] of barred) why += ` Trial ${n} was not a candidate: ${reason}.`;

    // Keep the best trial's output in the run's chain and its settings in Configure.
    const chosen = best === 1 ? {} : accepted[best - 2].patch;
    const before = settingsOf(dataset.id);
    let fields = (Object.keys(chosen) as (keyof PipelineConfig)[]).filter(
      (k) => chosen[k] !== before[k] && (model.auto || !sameValue(k, chosen[k], base[k])),
    );
    const winner = getStage(stage).trials[best - 1];
    const tail = best !== 1 && tailHeld(model.auto, winner.settings, dataset.id);
    const conflict = !tail && fields.some(edited)
      ? `The model chose trial ${best} for ${TUNE_STAGE_TITLES[stage]}, but your edit during tuning blocked the change.`
      : undefined;
    if (tail || conflict) {
      why = conflict ?? "Your settings are kept.";
      best = 1;
      fields = [];
      refusedTail = tail;
    }
    const adopt = () => {
      if (!model.auto) checkStop(signal);
      // Edits during promotion stay on Configure. Later stages read the kept output.
      const keys = model.auto ? fields : fields.filter((k) => !edited(k));
      if (!keys.length) return {};
      const patch = Object.fromEntries(keys.map((k) => [k, chosen[k]]));
      if (model.auto) writeAutoSettings(patch, dataset.id);
      else patchSettingsOf(dataset.id, patch);
      noteAgentEdit(keys, dataset.id);
      return Object.fromEntries(keys.map((k) => [k, winner.changes[k]]));
    };
    let adopted = model.auto ? adopt() : undefined;
    if (refusedTail && userOwnsTail(dataset.id)) why += ` ${TAIL_REFUSAL}`;
    setStage(stage, { status: "applying", ...(model.auto && { best, why, adopted }) });
    await keep(stage, best, run, signal);
    if (!model.auto) adopted = adopt();
    setStage(stage, { status: "done", best, why, adopted });
    return conflict;
  }
  await keep(stage, 1, run, signal);
  setStage(stage, { status: "done", best: 1, ...(model.auto && { adopted: {} }), why: "One trial per stage: your settings were run and kept." });
}

export interface TuneOptions {
  auto?: boolean; // auto mode writes the winner before promotion, chat after
  dataset: Dataset;
  stages: TuneStage[];
  trialsPerStage: number; // including the user's settings
  // The model the proposals and the judgements ask: in the app the console's
  // settings (settings.ts); in a validation run the run's own model
  // (tune_pipeline, ToolContext.model).
  llm: Pick<LlmSettings, "baseUrl" | "model" | "apiKey" | "temperature">;
  // Each request's token counts, once the server answered (null: it reported
  // none): a validation run adds them to its own. Left out in the app.
  onUsage?: UsageReport;
  // The output cap each request asks for: a validation run's (its run
  // policy's, RunModel.maxTokens). Left out in the app, where each transport
  // asks its own (Claude's COMPLETE_MAX_TOKENS; the others none).
  maxTokens?: number;
  // The skills' switch of the conversation that asked (skills.ts): on unless
  // false. Off, the prompts give each stage's goal and settings without a skill's step.
  skills?: boolean;
  // Auto mode's cap on the tuning's trials and time (TuneBudget); none in the chat.
  budget?: TuneBudget;
}

export async function startTuning({ dataset, stages, trialsPerStage, llm, onUsage, maxTokens, skills = true, budget, auto }: TuneOptions): Promise<void> {
  if (useTuneStore.getState().active || pipelineBusy(pipeline())) return;
  const abort = new AbortController();
  controller = abort;
  const cfg = settingsOf(dataset.id);
  const chatEdits = auto ? undefined : userWrites(cfg, dataset.id);
  const { lastRun } = pipeline();
  // From the first stage to tune onwards: tune the chosen stages, and re-run the
  // others in between once, so each tuned stage reads up-to-date inputs.
  const first = TUNE_STAGES.findIndex((s) => stages.includes(s));
  const order = first < 0 ? [] : TUNE_STAGES.slice(first);
  // The stages after the last tuned one are re-run only if a tuned stage changed
  // its settings: otherwise they would only reproduce the processed outputs.
  const lastTuned = order.reduce((at, s, i) => (stages.includes(s) ? i : at), -1);
  let changed = false;
  const notes: string[] = [];
  // The run the tuning starts from, while its log is still the store's: how long each stage took in it.
  if (lastRun?.datasetId === dataset.id) for (const stage of TUNE_STAGES) noteComputed(dataset.id, stage, jobOf(stage).ms);
  useTuneStore.setState({
    active: true,
    datasetLabel: dataset.temperature ?? dataset.stem,
    run: null,
    error: null,
    finishedNote: null,
    stages: order.map((stage) => ({
      stage,
      tuned: stages.includes(stage),
      status: stageEnabled(stage, cfg) ? "waiting" : "skipped",
      trials: [],
      message: stageEnabled(stage, cfg) ? undefined : "Switched off on the Configure page.",
    })),
  });
  const earlier: Record<string, Record<string, ParamValue>> = {};
  try {
    const firstRun = order.find((s) => stageEnabled(s, cfg));
    if (!firstRun) throw new Error("none of the chosen stages is switched on");
    const run = await startTuningRun(dataset.id, firstRun);
    useTuneStore.setState({ run });
    for (const [i, stage] of order.entries()) {
      if (!stageEnabled(stage, settingsOf(dataset.id))) continue;
      if (i > lastTuned && !changed) {
        setStage(stage, {
          status: "skipped",
          message: "Not re-run: the tuned stages kept your settings, so your processed output stands.",
        });
        continue;
      }
      if (stages.includes(stage)) {
        const t0 = performance.now();
        const deadline = budget && t0 + budget.stageMs - (budget.spentMs[stage] ?? 0);
        try {
          const note = await tuneStage(stage, dataset, run, trialsPerStage, earlier, { llm, onUsage, maxTokens, auto }, skills, abort.signal, deadline, chatEdits);
          if (note) notes.push(note);
        } finally {
          if (budget) {
            budget.spentMs[stage] = (budget.spentMs[stage] ?? 0) + (performance.now() - t0);
            budget.longestMs = { ...budget.longestMs, [stage]: Math.max(budget.longestMs?.[stage] ?? 0, trialMs(stage, dataset.id)) };
          }
        }
      } else {
        setStage(stage, {
          status: "running",
          message: "Re-run with your settings (not tuned), on the stages kept before it.",
          trials: [{ n: 1, changes: {}, settings: currentStageSettings(stage, settingsOf(dataset.id)), status: "pending" }],
        });
        if (!(await runTrial(stage, 1, dataset, run, abort.signal))) {
          throw new Error(`${stage}: the run with your settings failed`);
        }
        await keep(stage, 1, run, abort.signal);
        setStage(stage, { status: "done", best: 1 });
      }
      const kept = useTuneStore.getState().stages.find((r) => r.stage === stage);
      const best = kept?.best ?? 1;
      if (best !== 1) changed = true;
      earlier[stage] = kept ? kept.trials[best - 1].settings : currentStageSettings(stage, settingsOf(dataset.id));
    }
    if (changed) {
      notes.push("Done. Your processed files are unchanged. Configure keeps each stage's winning settings except where you made edits. Later stages used the winning outputs, which you can open below.");
    } else if (notes.length) notes.push("Your processed files are unchanged.");
    const unchanged = "Done. Your settings won every tuned stage, so nothing changed: your processed files and settings stand, and the later stages were not re-run.";
    useTuneStore.setState({ finishedNote: notes.join(" ") || unchanged });
  } catch (e) {
    if (e instanceof Stopped || (e as Error).name === "AbortError") {
      if (pipeline().running) await pipeline().cancel();
      useTuneStore.setState({
        finishedNote: "Stopped. Your processed files are unchanged. This run's folder holds the finished stages' outputs. Configure keeps their settings and your edits.",
      });
    } else {
      useTuneStore.setState({ error: (e as Error).message });
    }
    // Nothing is left running or queued: a trial that was running stopped,
    // one still queued never ran.
    useTuneStore.setState((s) => ({
      stages: s.stages.map((r) => ({
        ...(["waiting", "done", "skipped", "failed"].includes(r.status) ? r : { ...r, status: "failed" as const }),
        trials: r.trials.map((t) =>
          t.status === "running" ? { ...t, status: "stopped" as const } : t.status === "pending" ? { ...t, status: "skipped" as const } : t,
        ),
      })),
    }));
  } finally {
    if (controller === abort) controller = null;
    useTuneStore.setState({ active: false });
  }
}

export function stopTuning(): void {
  controller?.abort();
  if (pipeline().running) void pipeline().cancel();
}

resetsWithVolume(useTuneStore);
