// Auto mode's controller (docs/pilot-auto-mode-design.md §2): an app-side
// loop that works through a fixed, visible plan (plan.ts): preflight, a run,
// check and fix each stage, then the report.
//
//  - The app runs the checks and the pipeline itself, and moves on by the
//    verdicts the checks computed (verdicts/), never by the model's words.
//  - The model is asked only to fix a stage whose checks need attention (at
//    most limits.fixesPerStage tries) and to write the report. Each of those
//    is an ordinary Pilot reply (session.ts, askAssistant) with no chat
//    history: the dataset's summary, a digest of the run with no measured
//    number, and a fixed phase prompt (prompts.ts), its checks seeded as the
//    reply's first steps (agent.ts, tools/round.ts: seedRound), as a round of
//    calls or in the prompt's message on a transport that refuses that
//    (transport.ts). Its user words are "": it names no fact about the
//    sample, whatever its message holds.
//  - The controller never changes a setting on its own. Settings change only
//    through the model's own calls under every guard (the skill gate, the
//    ring gate, the sample-fact guard, update_settings' checks) or through
//    your click on a card. Two exceptions. Accepted 2026-11-07 (design §8,
//    question 3): a fix that made its stage's check worse (plan.ts,
//    madeWorse) is put back, exactly as an Undo puts it back, logged as auto
//    mode's, and never a change a click made. Accepted 2026-11-08 (THY-43):
//    the method settings the pre-run Bragg sensing recommends (bragg_sense's
//    `recommend`: the punch footprint and its fit's constraints) are applied
//    before the run, through update_settings' own checks, logged as auto
//    mode's with the sensing's line as their evidence; the punch's row then
//    judges them against the defaults and puts them back if they made its
//    check worse (applySensed, judgeSensed). A fact the sensing finds (a
//    symmetry to declare) still pauses for your click.
//  - A sample fact pauses the run just before the row it holds back
//    (plan.ts, factRow); it applies on your own click alone (a click grant,
//    llm/consent.ts, through the card's own Apply), which the run never
//    makes; Skip declines it. The time it waits for you is not counted.
//  - Every change and run is logged in the decision log as auto mode's
//    (apply/decisions.ts), so the next reply's "since the last reply" line
//    says so; Undo of auto changes (undoAutoRun) puts back the run's changes,
//    a click-made one only on your own click.
//  - Limits (plan.ts, AUTO_LIMITS) end the fixes and send the run to its
//    report, which names the limit. Pause (stopAuto) aborts the reply or the
//    pipeline run under way; Resume restarts the row it stopped in, running
//    first a change whose run had not finished. Stop (endAuto) ends the run
//    there with the app's report from what exists: no model reply, no cost.
//  - Before a fix's run, the outputs it will overwrite are set aside by the
//    backend (nebula3d.server.setaside). A fix put back gets them back in
//    place of a second run (putBack), once the backend says a run with the
//    settings put back would compute nothing and the stage's checks read
//    exactly as before the fix; anything less, or nothing set aside (the
//    disk or the browser's memory short), and the pipeline runs as before.
//    They are deleted when the fix is kept, and on every other way out of
//    the fix (a stop, a failure, the volume closed, a reload). The sensed
//    settings judged against the defaults (judgeSensed) get their outputs
//    back the same way when they are kept: set aside before the defaults'
//    run, put back on the same two conditions, else the pipeline runs.
//
// The record (store.ts) is what the Auto panel (components/AutoPanel.tsx)
// renders; the app's own step under way is published whole (store.ts, `live`)
// for the Highlights to follow.

import { discardSetAside, fetchDataset, restoreSetAside, setAsideOutputs } from "../../api/client";
import { queryClient } from "../../api/queryClient";
import type { Dataset } from "../../api/types";
import { configOf } from "../../state/configMemory";
import { enabledStages, formToParams, settingsOf, STAGES as PIPELINE_ORDER, usePipelineStore, type PipelineConfig } from "../../state/pipelineStore";
import { endTrial, startTrial } from "../../state/datasetSettings";
import { clearsWithVolume } from "../../state/volumeReset";
import { toolStepsIn, type AgentStep } from "../agent";
import { changeText, dismissCard, applyOnClick, mergeIntoTwin, sameChange, undoable, undoDecision, withdrawRunReasons } from "../apply/actions";
import { addProposals, logDecision, nextProposalNumber, updateProposal, useDecisionStore, type Decision } from "../apply/decisions";
import { buildProposals, cardSetting, runProposal, runStageFor, SETTING_KEYS, type Proposal } from "../apply/proposals";
import { marksMade } from "../answerChecks";
import { found } from "../readings";
import { useChatStore } from "../chatStore";
import { overLimit, pauseClock, resumeClock, startClock, stopClock } from "../clock";
import type { ClickEvent } from "../consent";
import { hklVolumeId, loadPipelineContext, safe, stageVolumeId } from "../context/loadContext";
import type { PipelineContext } from "../context/pipelineContext";
import { putBackMark, putBackMarkId } from "../putBackMark";
import { askAssistant, type ReplyOutcome } from "../session";
import type { UsageReport } from "../provider/client";
import { autoPolicyOf, type RunPolicy } from "../runPolicy";
import { loadSettings, type LlmSettings } from "../settings";
import { callTool, CHAT_TOOLS, factsOf, type AgentTool, type ToolContext } from "../tools";
import { startLaueComparison } from "../tools/shared/laueRequest";
import { openView } from "../tools/openView";
import { BRAGG, DPDF, examining } from "../examine/overlays";
import { useNavStore } from "../../state/navStore";
import { USER_SETTINGS } from "../tune/userSettings";
import { useTuneStore, type TuneBudget } from "../tune/tuner";
import { RUN_STAGES, type ParamValue, type RunStage } from "../tune/catalog";
import { addUsage, measured, notCounted, type Usage } from "../usage";
import { costOf, priceOf, type Price } from "./cost";
import {
  AUTO_TUNING,
  factRow,
  holdsBack,
  isFactCard,
  isStage,
  LIMIT_WORDS,
  limitsOf,
  madeWorse,
  ordinal,
  countWord,
  rowIndex,
  ROW_IDS,
  sameChecks,
  stageKind,
  STAGE_CHECKS,
  type AutoLimits,
  type Call,
  type LimitHit,
  type PlanRow,
  type RowId,
  type RowStatus,
  type Stage,
} from "./plan";
import { problemsFound } from "./problems";
import { autoMessages, digest, fixLabel, fixPrompt, REPORT_LABEL, REPORT_PROMPT } from "./prompts";
import { keptStep, newRun, onReplaced, patchRow, patchRun, rowOf, useAutoStore, type AutoFact, type AutoRun } from "./store";
import { beginAutoSettings, userOwnsTail, userWrite, watchSettings, type SettingsWrite } from "./settingsWrites";
import { seedFormFor } from "./transport";

/** What a run starts from. */
export interface AutoStart {
  ctx: Pick<ToolContext, "dataset" | "datasets">;
  settings?: LlmSettings; // the console's unless given
  limits?: Partial<AutoLimits>;
  // The dataset's summary for each reply's context (loadContext.ts unless given).
  loadContext?: (dataset: Dataset) => Promise<PipelineContext>;
  now?: () => number; // the clock (tests give a fake one)
  // Each request cut at the output cap (autoPolicyOf): a reply's (agent.ts,
  // onTruncated) and a tuning run's in it (its stop reason); the eval records them.
  truncations?: Truncations;
}

/** Where the requests cut at the output cap are told (evals/validationRun.ts, TruncationTracker, takes these). */
export interface Truncations {
  loop: (cut: { request: number; reason: string }) => void;
  tuning: UsageReport;
}

interface Session {
  run: string; // the id of the run it works on: a saved session loaded meanwhile brings another
  abort: AbortController;
  reply: AbortController | null; // the reply under way: the spend limit stops it alone
  settings: LlmSettings;
  policy: RunPolicy; // the replies' (autoPolicyOf): the output cap where the transport ships none
  truncations: Truncations | null;
  price: Price | null;
  loadContext: (dataset: Dataset) => Promise<PipelineContext>;
  now: () => number;
  work: { dataset: Dataset; datasets: Dataset[] }; // the dataset as the run's last call left it
  ranWith: Partial<PipelineConfig> | null;
  dearestReply: number; // the most one reply has cost so far, US dollars
  unwatch: (() => void) | null; // the pause's watch of the fact's card
  tuneBudget: (TuneBudget & { run: string }) | null; // the run's cap on its tunings (AUTO_TUNING)
}

let session: Session | null = null;
let loop: Promise<void> | null = null;

/** Thrown inside a row once the run has paused or stopped: the loop returns. */
class Halt extends Error {}

const run = (): AutoRun => {
  const r = useAutoStore.getState().run;
  if (!r) throw new Halt("no run");
  return r;
};

// Preview planes and the whole-run Force switch do not affect a fix from a stage.
const formOnly = new Set(["punchCutH", "punchCutK", "punchCutL", "force"]);
function runSettings(form: PipelineConfig): Partial<PipelineConfig> {
  const settings = configOf(form);
  for (const key of formOnly) delete settings[key as keyof PipelineConfig];
  return settings;
}
// The settings of the dataset the run works on, whichever is in view.
const runForm = () => settingsOf(session!.work.dataset.id);
const settingsNow = () => runSettings(runForm());

// The tools a fix reply holds: all but the run (the app runs from the change)
// and the regrid (only the user asks for one). The report's: the reading
// ones, and the console's view.
// Every reply comes after the run: the pre-run tools (preRun: ring_survey, bragg_sense) are none of theirs.
const AFTER_RUN: AgentTool[] = CHAT_TOOLS.filter((t) => !factsOf(t.name).preRun);
export const FIX_TOOLS: AgentTool[] = AFTER_RUN.filter((t) => !factsOf(t.name).startsRuns || t.name === "tune_pipeline").filter((t) => factsOf(t.name).acts !== "dataset");
export const REPORT_TOOLS: AgentTool[] = AFTER_RUN.filter((t) => !factsOf(t.name).actsOnPipeline && factsOf(t.name).acts !== "dataset");

/** The checks the report rests on (as report/collect.ts measures them), on the outputs as they are. */
export function finalChecks(dataset: Dataset): Call[] {
  return [
    { name: "assess_stage", args: { stage: "all" } },
    { name: "texture_check", args: {} },
    { name: "qmax_coverage", args: {} },
    ...(dataset.stages.some((s) => s.kind === "delta_pdf" && s.exists) ? [{ name: "symmetry_check", args: {} }] : []),
    ...(stageVolumeId(dataset, "braggpunched") ? [{ name: "grain_check", args: {} }] : []),
    ...(hklVolumeId(dataset) ? [{ name: "ub_check", args: {} }] : []),
  ];
}

// ---------------------------------------------------------------- the API

/**
 * Start an auto run on `ctx`'s dataset; resolves when it pauses, stops or
 * ends. Refused while a reply, a tuning run or a pipeline run is under way,
 * or an auto run is open (Resume it, or End it).
 */
export async function startAuto(start: AutoStart): Promise<void> {
  const blocked = startBlocked();
  if (blocked) throw new Error(blocked);
  beginAutoSettings();
  const s = openSession(start);
  // Nothing an earlier run set aside outlives it.
  void dropAside(start.ctx.dataset.id);
  const limits = limitsOf(start.limits);
  s.run = `A${s.now()}`;
  useAutoStore.setState({
    run: newRun({
      id: s.run,
      dataset: start.ctx.dataset.id,
      clock: startClock(s.now(), limits.minutes * 60_000),
      limits,
      snapshot: settingsNow(),
      costUsd: s.price ? 0 : null,
    }),
  });
  return go();
}

/**
 * Why a run cannot start now, or null: an auto run open, a reply, a tuning run
 * or a pipeline run under way. Read again whenever it is shown: a start
 * refused while the demo's run went on is said only while that run goes on
 * (refusalNote).
 */
export function startBlocked(): string | null {
  const open = useAutoStore.getState().run;
  if (open && open.state !== "done") return "an auto run is open: resume it or end it first";
  if (useChatStore.getState().busy) return "wait for the reply to end";
  if (useTuneStore.getState().active || usePipelineStore.getState().running) return "wait for the run under way to end";
  return null;
}

/**
 * The note under the chip after a refused start (`refused`): the reason that
 * holds now, and none once it no longer does. The note once kept the reason
 * of the moment it was refused until the next click: in the Pyodide build,
 * where a reload empties the engine and the demo is loaded and run again, a
 * click during that run left "wait for the run under way to end" standing
 * long after the run had ended (THY-65 PR 7's browser check).
 */
export const refusalNote = (refused: boolean, blocked: string | null): string | null => (refused && blocked ? `Not started: ${blocked}.` : null);

// The dataset an open run is of, as `ctx` lists it; another may be in view.
const runsDataset = ({ dataset, datasets }: AutoStart["ctx"]): Dataset | undefined => [dataset, ...datasets].find((d) => d.id === useAutoStore.getState().run?.dataset);

function unwatchFact(): void {
  session?.unwatch?.();
  if (session) session.unwatch = null;
}
// A card of the loaded conversation can have the number of the one waited for.
onReplaced(unwatchFact);

// Whether the session at hand is the open run's own, and not one left by the run a loaded record took the place of.
const ownSession = (): boolean => {
  const r = useAutoStore.getState().run;
  return !!session && !!r && session.run === r.id && session.work.dataset.id === r.dataset;
};

/** Whether Resume can go on: always in the page the run started in; for a run loaded from its record, only where its dataset is there. */
export const resumable = (ctx: AutoStart["ctx"]): boolean => ownSession() || !!runsDataset(ctx);

/** Resume a paused or stopped run (Retry after a failure): it restarts the row it stopped in. `start`: for a run loaded from its record, the datasets there are and the settings. */
export async function resumeAuto(start?: AutoStart): Promise<void> {
  const r = useAutoStore.getState().run;
  if (!r || r.state === "done" || r.state === "running") return;
  if (r.pause?.kind === "fact") return; // it waits for your Apply or Skip
  // The loop a stop or a pause ended unwinds first: one loop at a time.
  if (loop) await loop;
  if (!ownSession()) {
    const dataset = start && runsDataset(start.ctx);
    if (!dataset) throw new Error("resume needs the dataset after a reload");
    openSession({ ...start, ctx: { ...start.ctx, dataset } }).run = r.id;
    stepNumber = r.steps.reduce((max, { id }) => {
      const [kind, owner, n] = id.split(":");
      if (owner !== r.id || (kind !== "auto" && kind !== "put-back")) return max;
      return Number.isSafeInteger(Number(n)) ? Math.max(max, Number(n)) : max;
    }, 0);
  }
  // Resume restarts the row: what a fix under way had set aside (before a reload, too) is no longer its.
  void dropAside(r.dataset);
  wake();
  return go();
}

/** Stop the run: the reply or the pipeline run under way is aborted, and the row it was in marked stopped. Resume restarts that row. */
export function stopAuto(): void {
  const r = useAutoStore.getState().run;
  if (!r || r.state === "done") return;
  unwatchFact();
  const at = r.at;
  patchRun((x) => ({
    state: "stopped",
    pause: null,
    now: "Stopped by you.",
    clock: pauseClock(x.clock, now()),
    plan: x.plan.map((row) => (row.id === at && !finished(row.status) ? { ...row, status: "stopped" as const } : row)),
  }));
  session?.abort.abort();
}

/**
 * Stop the run for good (the panel's Stop; Pause is stopAuto): the step under
 * way is aborted and unwinds first (what a fix reply changed is logged, its
 * run owed), then the run ends with the app's report from what exists (its
 * plan, its checks' own lines, the facts, the decisions; the report measures
 * the outputs afresh when opened, report/collect.ts): no model reply, no
 * cost. The rows it did not reach are marked not checked. `by`: who stopped
 * it, as the report says ("you"; the eval's run limit).
 */
export async function endAuto(by = "you"): Promise<void> {
  const r = useAutoStore.getState().run;
  if (!r || r.state === "done") return;
  if (r.state === "running") stopAuto();
  unwatchFact();
  // One loop at a time: the one the stop ended unwinds before the run ends.
  if (loop) await loop;
  void dropAside(r.dataset);
  const x = useAutoStore.getState().run;
  if (!x || x.id !== r.id || x.state === "done") return;
  const owed = x.pendingRun ? ` A change's run had not finished (${x.pendingRun} on): the outputs are those from before it.` : "";
  const ended = `Stopped by ${by}: the app's report, from what the run checked, with no model reply.${owed}`;
  const at = x.at;
  patchRun((y) => ({
    state: "done",
    pause: null,
    appReport: "stopped",
    // What the run's checks found so far, as the final checks' list would (auto/problems.ts).
    problems: y.problems !== undefined ? y.problems : problemsFound(y.steps),
    ended,
    now: `Stopped by ${by}.`,
    clock: stopClock(y.clock, now()),
    plan: y.plan.map((row): PlanRow => {
      if (row.id === "report") return { ...row, status: "done", detail: `the app's alone: stopped by ${by}, no model reply` };
      if (finished(row.status)) return row;
      if (row.id === at) return { ...row, status: "stopped" };
      return { ...row, status: "skipped", detail: `not checked: stopped by ${by}` };
    }),
  }));
  session = null;
}

/**
 * Apply the fact the run waits for, on the user's own click or key press
 * (`event`, the DOM's: a click grant is made only from a trusted one,
 * apply/actions.ts), with edited values (Edit) or the card's. The run goes
 * on once the card is applied, by this or by the card's own Apply.
 */
export async function applyFact(event: ClickEvent, edited?: Record<string, unknown>): Promise<void> {
  const r = useAutoStore.getState().run;
  if (r?.pause?.kind !== "fact" || !session) return;
  const p = useDecisionStore.getState().proposals.find((x) => x.id === (r.pause as { proposal: string }).proposal);
  if (!p) return;
  await applyOnClick(p, { ...session.work }, event, edited);
}

/** Skip the fact the run waits for: declined, and the run goes on; the report lists it as an open question. */
export function skipFact(): void {
  const r = useAutoStore.getState().run;
  if (r?.pause?.kind !== "fact") return;
  const p = useDecisionStore.getState().proposals.find((x) => x.id === (r.pause as { proposal: string }).proposal);
  if (p) dismissCard(p);
}

/**
 * Undo the run's changes: each change it made, newest first, put back while
 * its fields still hold it (apply/actions.ts, undoDecision); a change your
 * click made only on your own click (`event`). A Run card follows. Returns
 * how many were put back.
 */
export function undoAutoRun(event?: ClickEvent): number {
  const r = useAutoStore.getState().run;
  if (!r || r.state === "running") return 0;
  let n = 0;
  for (const id of [...r.decisions].reverse()) {
    const d = useDecisionStore.getState().decisions.find((x) => x.id === id);
    if (d && undoable(d) && undoDecision(d, event)) n += 1;
  }
  return n;
}

/**
 * How many of a run's changes Undo auto changes would put back: those still
 * standing (not undone already, by the run itself or by you). A run whose
 * changes are all back already offers no Undo.
 */
export function standingAutoChanges(run: { decisions: string[] } | null, decisions: readonly Decision[]): number {
  if (!run) return 0;
  return run.decisions.filter((id) => {
    const d = decisions.find((x) => x.id === id);
    return !!d && undoable(d);
  }).length;
}

/** The promise of the loop under way, if any (tests wait on it). */
export const autoLoop = (): Promise<void> | null => loop;

// ---------------------------------------------------------------- the loop

function openSession(start: AutoStart): Session {
  const settings = start.settings ?? loadSettings();
  session?.unwatch?.();
  session = {
    run: "",
    abort: new AbortController(),
    reply: null,
    settings,
    policy: autoPolicyOf(settings),
    truncations: start.truncations ?? null,
    price: priceOf(settings),
    loadContext: start.loadContext ?? (async (d) => (await loadPipelineContext(d)).context),
    now: start.now ?? Date.now,
    work: { dataset: start.ctx.dataset, datasets: start.ctx.datasets },
    ranWith: null,
    dearestReply: 0,
    unwatch: null,
    tuneBudget: null,
  };
  return session;
}

const now = (): number => (session ? session.now() : Date.now());

const FINISHED: readonly RowStatus[] = ["passed", "fixed", "attention", "not judged", "done", "skipped"];
const finished = (s: RowStatus): boolean => FINISHED.includes(s);

// Back to work after a pause or a stop: the clock goes again, and the row it stopped in restarts.
function wake(): void {
  if (session) session.abort = new AbortController();
  settleFacts();
  patchRun((r) => ({
    state: "running",
    pause: null,
    clock: resumeClock(r.clock, now()),
    plan: r.plan.map((row) => (row.status === "stopped" || row.status === "failed" || row.status === "needs you" ? { ...row, status: "pending" as const } : row)),
  }));
}

function go(): Promise<void> {
  loop = drive().finally(() => {
    loop = null;
  });
  return loop;
}

async function drive(): Promise<void> {
  for (;;) {
    const r = useAutoStore.getState().run;
    if (!r || r.state !== "running" || !session || session.abort.signal.aborted) return;
    const row = r.plan.find((x) => !finished(x.status));
    if (!row) return finish();
    try {
      holdFor(row.id);
      patchRun({ at: row.id });
      if (row.id === "preflight") await preflight();
      else if (row.id === "run") await runRow();
      else if (row.id === "report") await reportRow();
      else {
        const { id } = session!.work.dataset;
        await stageRow(row.id).finally(() => endTrial(id));
      }
    } catch (e) {
      // Paused, stopped or ended already (a stop unwinds what was under way): nothing more to record.
      const now = useAutoStore.getState().run;
      if (e instanceof Halt || !now || now.state !== "running" || !session || session.abort.signal.aborted || (e as Error)?.name === "AbortError") return;
      try {
        fail("run", (e as Error)?.message ?? String(e));
      } catch {
        // fail halts
      }
      return;
    }
  }
}

function finish(): void {
  const r = run();
  const ended = r.limit ? `Ended at ${LIMIT_WORDS[r.limit]}, with its report.` : "Done, with its report.";
  patchRun((x) => ({ state: "done", at: null, now: ended, ended, clock: stopClock(x.clock, now()) }));
  session?.unwatch?.();
  session = null;
}

// A failure pauses the run (§2.5): Retry (resumeAuto) restarts the row.
function fail(what: "model" | "run", message: string): never {
  if (run().state !== "running") throw new Halt(message);
  const at = run().at;
  patchRun((x) => ({
    state: "paused",
    pause: { kind: "failure", what, message },
    now: what === "model" ? `The model server failed: ${message}` : `The pipeline run failed: ${message}`,
    clock: pauseClock(x.clock, now()),
    plan: x.plan.map((row) => (row.id === at ? { ...row, status: "failed" as const } : row)),
  }));
  throw new Halt(message);
}

const stopped = (): boolean => !session || session.abort.signal.aborted;
const halt = (): never => {
  throw new Halt("stopped");
};

// ---------------------------------------------------------------- facts

/**
 * A fact's card that can no longer be applied as it stands, set aside so the
 * run never waits on a disabled Apply: one whose change holds already (applied
 * with another card, the Laue class two tools offer) is covered; one whose
 * settings moved since some other way is stale, and dismissed.
 */
function retireStale(): void {
  // A card under way (its own Apply moves the form first) is never set aside.
  const r = useAutoStore.getState().run;
  if (!session || !r || useDecisionStore.getState().working) return;
  const form = runForm();
  const holds = (fields: Partial<PipelineConfig>) => Object.entries(fields).every(([k, v]) => form[k as keyof PipelineConfig] === v);
  for (const f of r.facts) {
    const p = useDecisionStore.getState().proposals.find((x) => x.id === f.proposal);
    if (f.status !== "open" || p?.status !== "open" || holds(p.from)) continue;
    updateProposal(p.id, { status: Object.keys(p.fields).length && holds(p.fields) ? "covered" : "dismissed" });
  }
}

/** The open facts, in the order they were found, and the row each holds back. */
const openFacts = (r: AutoRun): { fact: AutoFact; row: RowId }[] => {
  retireStale();
  const proposals = useDecisionStore.getState().proposals;
  return r.facts.flatMap((f) => {
    const p = proposals.find((x) => x.id === f.proposal);
    return f.status === "open" && p?.status === "open" ? [{ fact: f, row: factRow(p) }] : [];
  });
};

/** Pause before `row` for the first open fact that holds it back. */
function holdFor(row: RowId): void {
  const r = run();
  const ran = rowOf(r, "run").status === "done";
  const hold = openFacts(r).find((f) => holdsBack(f.row, row, ran));
  if (hold) pauseForFact(hold.fact, row);
}

function pauseForFact(fact: AutoFact, before: RowId): never {
  patchRun((x) => ({
    state: "paused",
    pause: { kind: "fact", proposal: fact.proposal, before },
    at: before,
    now: `Needs you: ${fact.title} ${fact.shown}.`,
    clock: pauseClock(x.clock, now()),
    plan: x.plan.map((row) => (row.id === before ? { ...row, status: "needs you" as const } : row)),
  }));
  watchFact(fact.proposal);
  throw new Halt("needs you");
}

// The card's Apply or Dismiss, by any path (the pinned card, the card under
// a reply, applyFact, skipFact): the run records your answer and goes on.
function watchFact(id: string): void {
  if (!session) return;
  session.unwatch?.();
  const settled = (): Proposal | null => {
    const p = useDecisionStore.getState().proposals.find((x) => x.id === id);
    return p && p.status !== "open" ? p : null;
  };
  let done = false; // answered once: setting a card aside re-enters this listener
  const answer = () => {
    if (!session || done) return;
    // Another card's Apply, or a change of the form, can leave this one covered or stale: set aside, never waited on.
    retireStale();
    const p = settled();
    if (!p || !session || done) return;
    done = true;
    session.unwatch?.();
    session.unwatch = null;
    answered(p);
  };
  const stops = [useDecisionStore.subscribe(answer), usePipelineStore.subscribe(answer)];
  session.unwatch = () => stops.forEach((f) => f());
}

function answered(p: Proposal): void {
  const r = run();
  if (r.pause?.kind !== "fact" || r.pause.proposal !== p.id || !ownSession()) return;
  void (async () => {
    if (loop) await loop;
    wake();
    await go();
  })();
}

/**
 * Your answers to the run's facts, by any path (also while the run was
 * stopped): each recorded, applied or declined, with its decision. What an
 * applied fact changes is computed again from its stage on (§2.4): once the
 * run is done, its rows from there are checked afresh after a run from it.
 */
function settleFacts(): void {
  const r = run();
  const { proposals, decisions } = useDecisionStore.getState();
  const ran = rowOf(r, "run").status === "done";
  let from: RunStage | null = r.pendingRun;
  const ids: string[] = [];
  const facts = r.facts.map((f) => {
    const p = proposals.find((x) => x.id === f.proposal);
    if (f.status !== "open" || !p || p.status === "open") return f;
    const d = [...decisions].reverse().find((x) => x.proposal === p.id && x.action !== "undo");
    if (d && !r.decisions.includes(d.id)) ids.push(d.id);
    // Covered: applied with another card, whose own decision and run stand for it.
    if (p.status === "covered") return { ...f, status: "applied" as const };
    const applied = p.status === "applied";
    // A fact that changes nothing a run reads (no setting the run sends) owes no run: run
    // again, it would reuse every output (a Laue class set with the symmetry average off).
    if (applied && ran && changesTheRun(d?.before ?? p.from, d?.after ?? p.fields, runForm())) {
      const at = d?.runFrom ?? p.runFrom ?? stageOfFact(p);
      if (!from || RUN_STAGES.indexOf(at) < RUN_STAGES.indexOf(from)) from = at;
    }
    return { ...f, status: applied ? ("applied" as const) : ("declined" as const) };
  });
  const first: Stage | null = from ? (from === "symmetry_average" ? "rings" : from) : null;
  patchRun((x) => ({
    facts,
    decisions: [...x.decisions, ...ids],
    pendingRun: from,
    plan: first ? x.plan.map((row) => (isStage(row.id) && rowIndex(row.id) >= rowIndex(first) ? { ...row, status: "pending" as const, detail: undefined } : row)) : x.plan,
  }));
}

/** Whether settings `before` → `after` change what a run sends (formToParams, the flatten's switch), on the form `form`. */
export function changesTheRun(before: Partial<PipelineConfig>, after: Partial<PipelineConfig>, form: PipelineConfig): boolean {
  const sent = (s: PipelineConfig) => JSON.stringify([s.flatten, formToParams(s)]);
  return sent({ ...form, ...before }) !== sent({ ...form, ...after });
}

const stageOfFact = (p: Proposal): RunStage => {
  const row = factRow(p);
  return row === "run" || !isStage(row) ? "rings" : row;
};

/** Keep the cards a phase's steps lead to: facts to ask before the row they hold back, ring changes the gate held logged, never asked. */
function takeCards(ps: readonly Proposal[]): void {
  const facts = ps.filter(isFactCard);
  const held = ps.filter((p) => p.held === "ring");
  if (!facts.length && !held.length) return;
  patchRun((x) => ({
    facts: [...x.facts, ...facts.filter((p) => !x.facts.some((f) => f.proposal === p.id)).map((p) => ({ proposal: p.id, title: p.title, shown: p.shown.from ? `${p.shown.from} → ${p.shown.to}` : p.shown.to, status: "open" as const, at: x.steps.length }))],
    held: [...x.held, ...held.map((p) => ({ proposal: p.id, title: p.title }))],
  }));
}

/** The cards an app phase's steps lead to (no reply: turn 0, shown where the run pins them). */
function cardsFrom(steps: readonly AgentStep[]): void {
  const ps = buildProposals({
    turn: 0,
    steps,
    answer: "",
    config: runForm(),
    dataset: session!.work.dataset.id,
    firstId: nextProposalNumber(),
  }).filter((p) => !(p.kind !== "run" && mergeIntoTwin(p)) && !alreadyAsked(p));
  addProposals(ps);
  takeCards(ps);
}

// A card the run asked already, answered or not, or one open still on its dataset: not asked twice.
function alreadyAsked(p: Proposal): boolean {
  const r = run();
  const asked = new Set([...r.facts.map((f) => f.proposal), ...r.held.map((h) => h.proposal)]);
  return useDecisionStore.getState().proposals.some((q) => q.id !== p.id && (q.status === "open" || asked.has(q.id)) && q.dataset === p.dataset && sameChange(p, q));
}

// ---------------------------------------------------------------- the app's own steps

let stepNumber = 0;

/** One call the app makes itself, kept as the run's step. */
async function appStep(call: Call): Promise<AgentStep> {
  const s = session!;
  // The app's own call: no reply's steps, no user words naming anything.
  const ctx: ToolContext = { auto: true, dataset: s.work.dataset, datasets: s.work.datasets, userMessage: "" };
  stepNumber += 1;
  const id = `auto:${run().id}:${stepNumber}`;
  patchRun({ now: `${factsOf(call.name).runningLabel}…` });
  useAutoStore.setState({ live: { id, name: call.name, args: call.args, status: "running" } });
  // Follow: the console goes to the page the check examines as it starts, so the
  // "Now examining" bar and the overlays follow the step under way.
  if (s.settings.followViews) followTo(call);
  let out: Awaited<ReturnType<typeof callTool>>;
  try {
    out = await callTool(ctx, call.name, call.args, { signal: s.abort.signal });
  } finally {
    if (useAutoStore.getState().live?.id === id && useAutoStore.getState().live?.status === "running") useAutoStore.setState({ live: null });
  }
  if (ctx.dataset !== s.work.dataset) s.work.dataset = ctx.dataset;
  if (stopped()) halt();
  const step: AgentStep = {
    id,
    name: call.name,
    args: out.args,
    status: out.ok ? "done" : "error",
    summary: out.summary,
    result: out.text,
    ...(out.full !== undefined ? { full: out.full } : {}),
    ...(out.view ? { view: out.view } : {}),
    ...(out.outcomes ? { outcomes: out.outcomes } : {}),
  };
  patchRun((x) => ({ steps: [...x.steps, keptStep(step)] }));
  const whole = out.overlay ? { ...step, overlay: out.overlay } : step;
  useAutoStore.setState({ live: whole, work: s.work.dataset });
  // Follow, as a reply's steps do (agent.ts): the console goes to the figure the step looked at.
  if (step.status === "done" && step.view && s.settings.followViews) openView(step.view);
  // Whole, its overlay data with it, for the cards it leads to (a symmetry to
  // declare rides there: apply/proposals.ts); the record keeps it without.
  return whole;
}

/** The page a check examines (examine/overlays.ts, examining): the Bragg page, the ΔPDF's, or the cleanup page; none for a run. */
function followTo(call: Call): void {
  const views = Object.keys(examining({ name: call.name, args: call.args })?.views ?? {});
  if (!views.length) return;
  useNavStore.getState().setTab(views.includes(BRAGG) ? "bragg" : views.includes(DPDF) ? "dpdf" : "reciprocal");
}

const evidenceOf = (steps: readonly AgentStep[]): PlanRow["evidence"] =>
  steps.map((s) => ({ step: s.id, label: factsOf(s.name).label, text: s.summary ?? "" }));

async function preflight(): Promise<void> {
  patchRow("preflight", { status: "running" });
  const d = session!.work.dataset;
  const context = await safe(session!.loadContext(d));
  const calls: Call[] = [
    { name: "qmax_coverage", args: {} },
    // The raw volume's powder rings, nothing removed (THY-43): the Al lines,
    // the phase their neighbours may be, the rings no line explains.
    ...(hklVolumeId(d) ? [{ name: "ring_survey", args: {} }] : []),
    // The raw volume's Bragg peaks, nothing punched (THY-43): their shapes and
    // what each punch footprint would leave; a card declares a symmetry the
    // data were averaged with but do not declare.
    ...(hklVolumeId(d) ? [{ name: "bragg_sense", args: {} }] : []),
    ...(hklVolumeId(d) ? [{ name: "ub_check", args: {} }] : []),
    ...(stageVolumeId(d, "braggpunched") ? [{ name: "grain_check", args: {} }] : []),
    // The Laue classes compared on the raw volume, only where it is not symmetrised already.
    ...(hklVolumeId(d) && context?.summary?.symmetry == null ? [{ name: "compare_laue_classes", args: {} }] : []),
  ];
  const steps: AgentStep[] = [];
  const comparesLaue = calls.some((c) => c.name === "compare_laue_classes");
  for (const c of calls) {
    // The UB check and the Laue comparison compute side by side (natively): the
    // comparison starts as the UB check does, and is asked for, shown and kept
    // in its own step, in this order, as before (tools/shared/laueRequest.ts).
    if (c.name === "ub_check" && comparesLaue) startLaueComparison(d);
    steps.push(await appStep(c));
  }
  cardsFrom(steps);
  // The method settings the sensing recommends, before the run (THY-43).
  const set = await applySensed(steps);
  patchRow("preflight", {
    status: "done",
    detail: `${countWord(steps.filter((s) => s.status === "done").length)} checks ran${set ? `; ${set}` : ""}`,
    evidence: evidenceOf(steps),
  });
}

// ---------------------------------------------------------------- the sensed settings (THY-43)

const lowerFirst = (t: string): string => (/^[A-Z][a-z]/.test(t) ? t[0].toLowerCase() + t.slice(1) : t);

/** The settings of bragg_sense's `recommend` auto mode applies: method settings, never a fact. */
export const SENSED_KEYS: readonly string[] = ["punchFootprint", "punchFitUnconstrained"];

/** What the pre-run sensing recommends, as update_settings' changes (only SENSED_KEYS), and the line it rests on. */
export function sensedChanges(step: AgentStep | undefined): { changes: Record<string, unknown>; why: string } | null {
  const r = step && step.status === "done" ? found(step) : null;
  const rec = r?.recommend;
  if (!r || !rec || typeof rec !== "object" || Array.isArray(rec)) return null;
  const changes = Object.fromEntries(Object.entries(rec as Record<string, unknown>).filter(([k]) => SENSED_KEYS.includes(k)));
  if (!Object.keys(changes).length) return null;
  const why = [r.footprint, r.constraints].filter((x): x is string => typeof x === "string").join("; ");
  return { changes, why };
}

/**
 * Apply what the sensing recommends, through update_settings (its checks: a
 * method setting it can set, at a value it takes), as the app's own step;
 * each setting logged as auto mode's decision, the sensing's line its
 * evidence, so Undo of auto changes puts it back. Returns the preflight's
 * words for it, or null when the sensing recommends keeping the defaults,
 * or the user picked the Tail-following footprint (nothing is set then).
 */
async function applySensed(steps: readonly AgentStep[]): Promise<string | null> {
  // The Tail-following footprint is the user's own choice for a run (owner,
  // D-159 B and D-160 A): the sensing recommends own or the ellipsoid only
  // (nebula3d.analysis.bragg_sense), so it leaves a picked one alone, and the
  // fit's constraints with it (they act only with the ellipsoid).
  if (userOwnsTail(session!.work.dataset.id)) return null;
  const sense = steps.find((x) => x.name === "bragg_sense");
  const want = sensedChanges(sense);
  if (!sense || !want) return null;
  const ds = await setSensed(sense, want);
  if (!ds.length) return null;
  patchRun({ sensed: { decisions: ds.map((d) => d.id), judged: false } });
  return `set ${ds.map((d) => `${lowerFirst(d.title)} to ${d.shown.to}`).join(", ")} from the sensing`;
}

// Auto changes are logged on the run's dataset even while another is viewed.
// Sample its user history at the write, before a later edit can take ownership.
function writeForRun(write: SettingsWrite): SettingsWrite {
  const dataset = session!.work.dataset.id;
  if (!write.auto || write.dataset === undefined || write.dataset === dataset) return write;
  return { ...write, dataset, users: Object.fromEntries(write.fields.map((k) => [k, userWrite(k, dataset)])) };
}

/** The sensed changes, made and logged: the decisions, none when nothing changed. */
async function setSensed(sense: AgentStep, want: { changes: Record<string, unknown>; why: string }): Promise<Decision[]> {
  const writes: SettingsWrite[] = [];
  const unwatch = watchSettings((w) => { if (w.auto) writes.push(writeForRun(w)); });
  let step: AgentStep | undefined;
  let decisions: Decision[] = [];
  try {
    step = await appStep({ name: "update_settings", args: { changes: want.changes } });
  } finally {
    unwatch();
    const n = run().steps.findIndex((x) => x.id === sense.id) + 1;
    decisions = writes.flatMap((w) => logChanges(w, 0, { step: step?.id ?? `auto:${run().id}:${stepNumber}`, evidence: [{ step: sense.id, n, label: factsOf("bragg_sense").label, text: want.why }] }));
  }
  return decisions;
}

/**
 * The punch's row, its check with the sensed settings needing attention:
 * judge them against the defaults, once. They are put back (as an Undo puts
 * them back, logged as auto mode's) and the punch run again from its stage;
 * when the defaults' check is better (madeWorse: the sensed settings made it
 * worse), they stay put back; else the sensed settings are set again, and
 * their outputs, set aside before the defaults' run, are put back in place of
 * a second run (putBack: the backend's answer and the same checks as before,
 * `checks`), or the pipeline runs when they cannot be. A Tail-following
 * footprint the user picked meanwhile stays: nothing is set again then.
 * Returns the punch's checks as they then stand.
 */
async function judgeSensed(checks: AgentStep[]): Promise<AgentStep[]> {
  const sensed = run().sensed;
  if (!sensed || sensed.judged) return checks;
  patchRun({ sensed: { ...sensed, judged: true } });
  const { decisions } = useDecisionStore.getState();
  const mine = sensed.decisions.flatMap((id) => decisions.filter((d) => d.id === id && !d.undoneBy));
  if (!mine.length) return checks;
  // The settings the outputs now in place were made with: only these get them back.
  const withSensed = JSON.stringify(settingsNow());
  const undone: Decision[] = [];
  for (const d of [...mine].reverse()) {
    if (undoDecision(d, undefined, "auto")) {
      const undo = useDecisionStore.getState().decisions.find((x) => x.undoes === d.id);
      if (undo) {
        undone.push(undo);
        patchRun((x) => ({ decisions: [...x.decisions, undo.id] }));
      }
    }
  }
  // The defaults' run is owed from here: a stop while the outputs are set aside leaves it so.
  patchRun({ pendingRun: "punch" });
  try {
    // The sensed settings' outputs, which the defaults' run will overwrite, set aside: kept, they come back without a second run.
    const held = await setAside("punch");
    await appRun("punch");
    const defaults = await checkStage("punch");
    if (madeWorse("punch", defaults, checks)) {
      patchRun({ sensed: { ...run().sensed!, worse: true } });
      patchRow("punch", { detail: "the sensed settings made its check worse: put back" });
      return defaults;
    }
    // The sensing's step as the run keeps it: its result is all the changes need.
    const sense = run().steps.find((x) => x.name === "bragg_sense");
    const want = sensedChanges(sense);
    if (!sense || !want) return defaults;
    // A Tail-following footprint the user picked meanwhile is left alone, and the fit's constraints with it, as before the run (applySensed).
    if (userOwnsTail(session!.work.dataset.id)) {
      patchRun({ sensed: { ...run().sensed!, tail: true } });
      patchRow("punch", { detail: "the sensed settings not set again: the Tail-following footprint you picked is kept" });
      return defaults;
    }
    // The outputs are the defaults' until the sensed settings' are back: a stop meanwhile owes the run.
    patchRun({ pendingRun: "punch" });
    const form = runForm();
    const { decisions: current } = useDecisionStore.getState();
    const changes = Object.fromEntries(Object.entries(want.changes).filter(([key]) =>
      cardSetting(key)?.fields.every((field) => undone.some((undo) =>
        field in undo.after && form[field] === undo.after[field] &&
        !current.find((d) => d.id === undo.undoes)?.superseded?.includes(field),
      )),
    ));
    const ds = Object.keys(changes).length ? await setSensed(sense, { ...want, changes }) : [];
    patchRun({ sensed: { decisions: ds.map((d) => d.id), judged: true } });
    // Only with every setting as it was before the undo, and no Run card open that the run would have made its own.
    const dataset = session!.work.dataset.id;
    const runCard = useDecisionStore.getState().proposals.some((p) => p.kind === "run" && p.status === "open" && p.dataset === dataset);
    const back = held && !runCard && JSON.stringify(settingsNow()) === withSensed ? await putBack("punch", "punch", [], checks) : null;
    if (back) return back;
    await appRun("punch");
    return await checkStage("punch");
  } finally {
    // Kept, put back, stopped or failed: nothing stays set aside.
    await dropAside();
  }
}

// ---------------------------------------------------------------- outputs set aside for a fix
//
// One set at a time: the outputs the run of the fix under way (or the run that
// judges the sensed settings against the defaults, judgeSensed) will overwrite,
// kept by the backend (nebula3d.server.setaside). `aside` names the dataset
// while they are held, whatever becomes of the session.

let aside: string | null = null;

/** A call that may fail: null then (an older server, a refusal, the engine gone). */
async function attempt<T>(call: () => Promise<T>): Promise<T | null> {
  try {
    return await call();
  } catch {
    return null;
  }
}

// The backend's set-aside calls go one at a time, in the order asked: a
// delete not waited for (a new run, a stop) never lands after a later set-aside.
let asideCalls: Promise<unknown> = Promise.resolve();
function inTurn<T>(call: () => Promise<T>): Promise<T | null> {
  const next = asideCalls.then(() => attempt(call));
  asideCalls = next;
  return next;
}

/** Set aside the outputs a run from `from` will overwrite; whether they were (not: the pipeline runs again, as before). */
async function setAside(from: RunStage): Promise<boolean> {
  const dataset = session!.work.dataset.id;
  aside = dataset; // a refusal leaves none; a call that failed may have: either way it is deleted on the way out
  const out = await inTurn(() => setAsideOutputs(dataset, from));
  if (stopped()) halt();
  return !!out?.set_aside;
}

/** Delete what is set aside (for `dataset`: whatever an earlier run or page left for it). */
async function dropAside(dataset: string | null = null): Promise<void> {
  const held = aside ?? dataset;
  aside = null;
  if (held) await inTurn(() => discardSetAside(held));
}

// Closing the volume: what a fix under way had set aside goes with it.
clearsWithVolume(() => void dropAside());

// A run the page reloaded in (store.ts brings it back stopped): what its fix had set aside is no longer its.
{
  const left = useAutoStore.getState().run;
  if (left && left.state !== "done") void dropAside(left.dataset);
}

/**
 * Put a fix's outputs back: the ones set aside before its run, in place of
 * running the pipeline again, once the fix's changes are undone (`undone`;
 * none for the sensed settings set again, judgeSensed). The backend
 * moves them back and answers "restored" only when a run with the settings
 * now in place would compute nothing; the stage's checks then run again and
 * must read exactly as `before`, the checks before the fix (plan.ts,
 * sameChecks). Returns those checks, the run owed no more; or null, and the
 * caller runs the pipeline from the fix's stage, which makes every output again.
 */
async function putBack(stage: Stage, from: RunStage, undone: readonly Decision[], before: readonly AgentStep[]): Promise<AgentStep[] | null> {
  const s = session!;
  const dataset = s.work.dataset.id;
  const form = runForm();
  const out = await inTurn(() => restoreSetAside({ dataset_id: dataset, flatten_enabled: form.flatten, params: formToParams(form) }));
  aside = null; // the backend keeps none of it, whatever it answered
  // The outputs changed under every view, as after a run (pipelineStore.ts, runStages).
  await attempt(() => queryClient.invalidateQueries());
  const fresh = await safe(fetchDataset(dataset));
  if (fresh) {
    s.work.dataset = fresh;
    useAutoStore.setState({ work: fresh });
  }
  if (stopped()) halt();
  if (!out?.restored || JSON.stringify(settingsNow()) !== JSON.stringify(runSettings(form))) return null;
  // The outputs changed, as a run from the fix's stage would have changed them: marked in the run's steps
  // before the check that follows, so a check made before it is no evidence of them (putBackMark.ts).
  // The record's alone: no row, no decision, nothing a model reads.
  const order: readonly string[] = PIPELINE_ORDER;
  const changed = enabledStages(form).filter((st) => order.indexOf(st) >= order.indexOf(from));
  stepNumber += 1;
  const mark = putBackMark(putBackMarkId(run().id, stepNumber), changed);
  patchRun((x) => ({ steps: [...x.steps, mark] }));
  const again = await checkStage(stage);
  if (!sameChecks(stage, before, again) || JSON.stringify(settingsNow()) !== JSON.stringify(runSettings(form))) return null;
  s.ranWith = runSettings(form);
  patchRun({ pendingRun: null });
  // The Run card each undo offered (apply/actions.ts, undoDecision) has no run left to make.
  withdrawRunReasons(dataset, undone.map((d) => `undid ${changeText(d.title, d.shown)}`));
  return again;
}

/** A run of the pipeline by the app: from `from`, or (null) what is missing or stale; logged as auto mode's. */
async function appRun(from: RunStage | null): Promise<AgentStep> {
  if (from) from = runFromForm(from);
  const ranWith = settingsNow();
  if (from) patchRun({ pendingRun: from });
  // From the symmetry average, which run_pipeline does not name: a run of everything missing or stale, which recomputes it.
  const step = await appStep({ name: "run_pipeline", args: from && from !== "symmetry_average" ? { from_stage: from } : {} });
  if (step.status !== "done") fail("run", step.summary ?? "the run did not finish");
  patchRun({ pendingRun: null });
  session!.ranWith = ranWith;
  logRun(from);
  cardsFrom([step]);
  return step;
}

// A run adopted by auto must also cover user edits since the outputs were made.
function runFromForm(from: RunStage): RunStage {
  const form = settingsNow();
  const baseline = session!.ranWith ?? run().snapshot;
  const keys = Object.keys(form).filter((k) => form[k as keyof PipelineConfig] !== baseline[k as keyof PipelineConfig]);
  const candidates: RunStage[] = [from];
  for (const key of [...SETTING_KEYS, ...USER_SETTINGS.map((s) => s.key)]) {
    const c = cardSetting(key)!;
    if (c.stage && c.fields.some((k) => keys.includes(k))) candidates.push(c.stage);
  }
  // Switches and settings outside the method catalog may change earlier inputs.
  if (keys.some((k) => k.startsWith("ring") || k === "edgeTrim")) candidates.push("rings");
  if (keys.some((k) => k.startsWith("punch") || k.startsWith("modulation") || k.startsWith("incidentBeam"))) candidates.push("punch");
  if (keys.some((k) => k.startsWith("backfill"))) candidates.push("backfill");
  if (keys.some((k) => k.startsWith("flatten"))) candidates.push("flatten");
  if (keys.some((k) => k.startsWith("pdf"))) candidates.push("pdf");
  const earliest = candidates.sort((a, b) => RUN_STAGES.indexOf(a) - RUN_STAGES.indexOf(b))[0];
  return runStageFor(keys, earliest, form as PipelineConfig) ?? earliest;
}

function logRun(from: RunStage | null): void {
  const s = session!;
  // An open Run card the run covers is the run's: applied by it. A run of
  // what is missing or stale (from null) covers any.
  const open = useDecisionStore
    .getState()
    .proposals.find((p) => p.kind === "run" && p.status === "open" && p.dataset === s.work.dataset.id && (!from || RUN_STAGES.indexOf(p.runFrom ?? "rings") >= RUN_STAGES.indexOf(from)));
  const p = open ?? runProposal(`P${nextProposalNumber()}`, lastTurn(), s.work.dataset.id, from ?? "rings", "auto mode's run", "auto");
  if (open) updateProposal(open.id, { status: "applied" });
  else addProposals([{ ...p, status: "applied" }]);
  const title = from ? p.title : "Run of what is missing or stale";
  const d = logDecision({ proposal: p.id, kind: "run", title, shown: p.shown, action: "apply", by: "auto", at: now(), before: {}, after: {}, ...(from ? { runFrom: from } : {}) });
  patchRun((x) => ({ decisions: [...x.decisions, d.id] }));
}

const lastTurn = (): number => {
  const turns = useChatStore.getState().turns;
  return turns[turns.length - 1]?.id ?? 0;
};

async function runRow(): Promise<void> {
  patchRow("run", { status: "running" });
  const step = await appRun(null);
  patchRow("run", { status: "done", detail: step.summary, evidence: evidenceOf([step]) });
}

async function checkStage(stage: Stage): Promise<AgentStep[]> {
  const steps: AgentStep[] = [];
  for (const c of STAGE_CHECKS[stage]) steps.push(await appStep(c));
  cardsFrom(steps);
  return steps;
}

const STATUS_OF: Record<"pass" | "attention" | "info", RowStatus> = { pass: "passed", attention: "attention", info: "not judged" };

async function stageRow(stage: Stage): Promise<void> {
  patchRow(stage, { status: "running" });
  // A change applied whose run did not finish (a stop, a failure, a fact applied): run it first.
  const pending = run().pendingRun;
  if (pending) await appRun(pending);
  let checks = await checkStage(stage);
  let kind = stageKind(stage, checks);
  // The sensed settings, needing attention: judged against the defaults once (THY-43).
  if (stage === "punch" && kind === "attention" && run().sensed && !run().sensed!.judged) {
    checks = await judgeSensed(checks);
    kind = stageKind(stage, checks);
  }
  // The checks before any fix, kept beside the latest for the report (auto/report.ts).
  patchRow(stage, { outcome: kind, evidence: evidenceOf(checks), before: evidenceOf(checks) });
  if (kind !== "attention") {
    patchRow(stage, { status: STATUS_OF[kind], detail: kind === "pass" ? "passed" : "not judged" });
    return;
  }
  const limits = run().limits;
  let putBackN = 0; // fixes put back for making it worse
  let unchanged = 0; // fixes that adopted no change (a tuning that kept the settings, a reply that changed none)
  while (rowOf(run(), stage).tries < limits.fixesPerStage) {
    holdFor(stage);
    const hit = limitBeforeFix();
    if (hit) return endFixes(hit, stage);
    const tries = rowOf(run(), stage).tries + 1;
    patchRow(stage, { status: "fixing", tries });
    const before = session!.ranWith ?? settingsNow();
    const writes: SettingsWrite[] = [];
    const unwatch = watchSettings((w) => { if (w.auto || w.dataset === undefined || w.dataset === session!.work.dataset.id) writes.push(writeForRun(w)); });
    // On trial until the next fix or the row's end: what the fix wrote, but where the user has changed it since.
    const { id } = session!.work.dataset;
    startTrial(id, () => Object.fromEntries([...writes].reverse().filter((w) => w.auto).flatMap((w) => w.fields.filter((k) => userWrite(k, id) === w.users[k]).map((k) => [k, w.before[k as keyof PipelineConfig]]))));
    const turnAt = run().steps.length;
    const previousTurn = lastTurn();
    let fixTurn = previousTurn;
    let reply: ReplyOutcome | null = null;
    let changes: Decision[] = [];
    let from: RunStage = stage;
    try {
      reply = await modelReply({ label: fixLabel(stage, tries, limits.fixesPerStage), prompt: fixPrompt(stage), seed: checks, rounds: limits.fixRounds });
    } finally {
      // What the reply changed is logged however it ended (a stop, a failure,
      // the spend limit), and its run is owed: Resume, or the report, runs it first.
      unwatch();
      fixTurn = reply?.turn ?? lastTurn();
      if (fixTurn !== previousTurn && !run().turns.includes(fixTurn)) {
        patchRun((r) => ({ turns: [...r.turns, fixTurn], turnAt: [...r.turnAt, turnAt] }));
      }
      changes = writes.filter((w) => w.auto).flatMap((w) => logChanges(w, fixTurn));
      const userChanges = fixTurn !== previousTurn ? standingEdits(writes) : [];
      if (userChanges.length) patchRun((r) => ({ fixEdits: [...(r.fixEdits ?? []), { turn: fixTurn, changes: userChanges, judged: false }] }));
      // Historical writes stay in the log; a value the user already replaced is no adopted fix.
      const form = settingsNow();
      const adopted = changes.some((d) => Object.keys(d.after).some((k) => !d.superseded?.includes(k) && d.after[k as keyof PipelineConfig] === form[k as keyof PipelineConfig]));
      if (adopted) {
        from = runStageFor(changes.flatMap((d) => Object.keys(d.after)), stage, runForm()) ?? stage;
        from = runFromForm(from);
        patchRun((x) => ({ pendingRun: x.pendingRun && RUN_STAGES.indexOf(x.pendingRun) < RUN_STAGES.indexOf(from) ? x.pendingRun : from }));
      } else changes = [];
    }
    if (!reply) return endFixes("cost", stage);
    if (!changes.length) unchanged += 1;
    if (changes.length) {
      from = run().pendingRun ?? from;
      try {
        // The outputs the run will overwrite, set aside: a fix put back gets them back without a second run.
        const held = await setAside(from);
        await appRun(from);
        const after = await checkStage(stage);
        patchRun((r) => ({ fixEdits: r.fixEdits?.map((f) => f.turn === fixTurn ? { ...f, judged: stageKind(stage, after) !== "info" } : f) }));
        if (madeWorse(stage, checks, after)) {
          // Put back exactly what the fix changed, while it stands (§8, question 3).
          const undone: Decision[] = [];
          for (const d of [...changes].reverse()) {
            const now = useDecisionStore.getState().decisions.find((x) => x.id === d.id);
            if (now && undoDecision(now, undefined, "auto")) {
              undone.push(now);
              const undo = useDecisionStore.getState().decisions.find((x) => x.undoes === d.id);
              if (undo) patchRun((x) => ({ decisions: [...x.decisions, undo.id] }));
            }
          }
          // Only when every change went back: the outputs set aside are those of the settings before the fix.
          let back: AgentStep[] | null = null;
          if (held && undone.length === changes.length && JSON.stringify(settingsNow()) === JSON.stringify(before)) {
            // The outputs are the fix's until they are put back: a stop meanwhile owes the run.
            patchRun({ pendingRun: from });
            back = await putBack(stage, from, undone, checks);
          }
          if (back) {
            checks = back;
          } else {
            await appRun(from);
            checks = await checkStage(stage);
          }
          putBackN += 1;
          patchRow(stage, { detail: `its ${ordinal(tries)} fix made it worse: put back` });
        } else {
          checks = after;
        }
      } finally {
        // Kept, put back, stopped or failed: nothing stays set aside.
        await dropAside();
      }
      kind = stageKind(stage, checks);
      patchRow(stage, { outcome: kind, evidence: evidenceOf(checks) });
      if (kind !== "attention") {
        patchRow(stage, { status: kind === "pass" ? "fixed" : "not judged", detail: kind === "pass" ? `passed after its ${ordinal(tries)} fix` : "not judged after a fix" });
        return;
      }
    }
  }
  const tries = rowOf(run(), stage).tries;
  const back = putBackN ? ` (${countWord(putBackN)} put back: ${putBackN === 1 ? "it" : "they"} made it worse)` : "";
  const kept = !unchanged ? "" : unchanged === tries ? ": no change adopted" : ` (${countWord(unchanged)} adopted no change)`;
  patchRow(stage, { status: "attention", detail: `still needs attention after ${countWord(tries)} fix${tries === 1 ? "" : "es"}${kept}${back}` });
}

/** A limit ends the fixes: the stage stays as its checks found it, the stages after it are not checked, and the run goes to its report. */
function endFixes(hit: LimitHit, stage: Stage): void {
  patchRun((x) => ({
    limit: x.limit ?? hit,
    plan: x.plan.map((row) =>
      row.id === stage
        ? { ...row, status: "attention" as const, detail: `still needs attention: ${LIMIT_WORDS[hit]} ended its fixes` }
        : isStage(row.id) && !finished(row.status)
          ? { ...row, status: "skipped" as const, detail: `not checked: ${LIMIT_WORDS[hit]}` }
          : row,
    ),
  }));
}

/** The limit a fix would pass: the time, the replies (one kept for the report), or the spend (room kept for the report). */
function limitBeforeFix(): LimitHit | null {
  const r = run();
  const s = session!;
  if (overLimit(r.clock, now())) return "time";
  if (r.replies + 2 > r.limits.replies) return "replies";
  if (r.costUsd !== null && r.costUsd + 2 * s.dearestReply > r.limits.costUsd) return "cost";
  return null;
}

// Only the user's uninterrupted edits after the last auto write to each field stand.
function standingEdits(writes: SettingsWrite[]) {
  const after = settingsNow();
  const before = { ...after };
  const edits = new Map<string, { from: unknown; to: unknown }>();
  for (const w of writes) {
    for (const k of w.fields) {
      const key = k as keyof PipelineConfig;
      if (w.auto) edits.delete(k);
      else edits.set(k, { from: edits.get(k)?.from ?? w.before[key], to: w.after[key] });
    }
  }
  const fields: string[] = [];
  for (const [k, { from, to }] of edits) {
    if (from === to || to !== after[k as keyof PipelineConfig]) continue;
    Object.assign(before, { [k]: from });
    fields.push(k);
  }
  return describeWrite({ auto: false, before, after, fields })
    .filter((g) => g.shown.from !== g.shown.to)
    .map((g) => ({ title: g.title, ...g.shown }));
}

function describeWrite(write: Pick<SettingsWrite, "auto" | "before" | "after" | "fields">) {
  const { before, after } = write;
  const changed = new Set(write.fields.filter((k) => !formOnly.has(k)));
  const groups: { key: string | null; fields: string[] }[] = [];
  for (const key of [...SETTING_KEYS, ...USER_SETTINGS.map((s) => s.key)]) {
    const c = cardSetting(key)!;
    const mine = c.fields.filter((f) => changed.delete(f));
    if (mine.length) groups.push({ key, fields: mine });
  }
  if (changed.size) groups.push({ key: null, fields: [...changed] });
  return groups.map((g) => {
    const c = g.key ? cardSetting(g.key) : undefined;
    const show = (form: Partial<PipelineConfig>): string => {
      if (!c) return g.fields.map((f) => `${f} ${form[f as keyof PipelineConfig]}`).join(", ");
      const [field] = c.fields;
      const raw = form[field];
      // User edits are UI only. Auto decisions also feed the model's digest.
      if (!write.auto && c.fields.length === 1 && typeof raw === "string") {
        if (raw.trim()) return raw;
        form = { ...form, [field]: "" };
      }
      const value = c.read(form as PipelineConfig);
      return typeof value === "string" ? value : JSON.stringify(value);
    };
    return { ...g, title: c?.title ?? "Settings", shown: { from: show(before), to: show(after) } };
  });
}

function logChanges(write: SettingsWrite, turn: number, by: { step?: string; evidence?: Proposal["evidence"] } = {}): Decision[] {
  const { before, after } = write;
  const s = session!;
  const pick = (from: Partial<PipelineConfig>, keys: readonly string[]) => Object.fromEntries(keys.map((k) => [k, from[k as keyof PipelineConfig]])) as Partial<PipelineConfig>;
  const groups = describeWrite(write);
  const out: Decision[] = [];
  for (const g of groups) {
    const c = g.key ? cardSetting(g.key) : undefined;
    const shown = g.shown;
    const runFrom = runStageFor(g.key ? [g.key] : g.fields, c?.stage ?? null, after as PipelineConfig);
    const p: Proposal = {
      id: `P${nextProposalNumber()}`,
      turn,
      kind: "setting",
      title: c?.title ?? "Settings",
      change: g.key && c ? { [g.key]: c.read(after as PipelineConfig) as ParamValue } : {},
      fields: pick(after, g.fields),
      from: pick(before, g.fields),
      shown,
      ...(runFrom ? { runFrom } : {}),
      source: { ...(by.step ? { step: by.step } : {}), via: "auto" },
      evidence: by.evidence ?? [],
      dataset: s.work.dataset.id,
      status: "applied",
    };
    addProposals([p]);
    const d = logDecision({ proposal: p.id, kind: "setting", title: p.title, shown, action: "apply", by: "auto", at: now(), before: p.from, after: p.fields, superseded: g.fields.filter((k) => write.users[k] !== userWrite(k, write.dataset)), ...(runFrom ? { runFrom } : {}) });
    out.push(d);
  }
  patchRun((x) => ({ decisions: [...x.decisions, ...out.map((d) => d.id)] }));
  return out;
}

// ---------------------------------------------------------------- the model's replies

/**
 * The checks the chat ran before the run (its turns not the run's own), by
 * their step labels, once each: those that read the data, less those the
 * report's seeded checks run again and the pre-run tools (preRun: the ring
 * survey and the Bragg sensing), whose stages the run itself checks.
 */
export function checksBeforeRun(runTurns: readonly number[], seed: readonly Pick<AgentStep, "name">[]): string[] {
  const again = new Set(seed.map((x) => x.name));
  const chat = toolStepsIn(useChatStore.getState().turns.filter((t) => !runTurns.includes(t.id)));
  const labels = chat.filter((x) => x.status === "done" && factsOf(x.name).measures && !factsOf(x.name).preRun && !again.has(x.name)).map((x) => factsOf(x.name).label);
  return [...new Set(labels)];
}

/**
 * One model reply of the run (a fix, the report), with no chat history and
 * its checks seeded. Null when the spend limit stopped it. A stop halts the
 * run; a failure of the model server pauses it (Retry restarts the row).
 */
async function modelReply({ label, prompt, seed, rounds }: { label: string; prompt: string; seed: readonly AgentStep[]; rounds: number }): Promise<ReplyOutcome | null> {
  const s = session!;
  const r = run();
  const proposals = useDecisionStore.getState().proposals;
  const decisions = useDecisionStore.getState().decisions.filter((d) => r.decisions.includes(d.id));
  const context = await s.loadContext(s.work.dataset);
  if (stopped()) halt();
  // The report names what the chat checked before the run, which it does not see (digest).
  const chatChecks = prompt === REPORT_PROMPT ? checksBeforeRun(r.turns, seed) : [];
  const messages = autoMessages(context, digest({ plan: r.plan, fixesPerStage: r.limits.fixesPerStage, limit: r.limit, decisions, proposals, chatChecks }), prompt, rounds);
  // The run's earlier steps are this reply's evidence besides its own, the seeded ones its own.
  const seeded = new Set(seed.map((x) => x.id));
  const earlier = r.steps.filter((x) => !seeded.has(x.id));
  const reply = new AbortController();
  s.reply = reply;
  const stopReply = () => reply.abort();
  s.abort.signal.addEventListener("abort", stopReply, { once: true });
  let spent = 0;
  let capped = false;
  patchRun((x) => ({ replies: x.replies + 1, now: `${label}…` }));
  const onUsage = (u: Usage) => {
    patchRun((x) => {
      const usage = addUsage(x.usage, u);
      const cost = s.price ? costOf(usage, s.price) : null;
      if (s.price) spent += costOf(u, s.price);
      if (cost !== null && cost >= x.limits.costUsd && !capped) {
        capped = true;
        reply.abort();
      }
      return { usage, costUsd: cost };
    });
  };
  // A tuning run in the reply asks the run's model, and its requests count in
  // the run's spend as the reply's do (tune_pipeline reads ctx.model).
  // The run's cap on a tuning's trials and time (AUTO_TUNING), its spent time kept in the run's record.
  if (!s.tuneBudget || s.tuneBudget.run !== r.id) {
    s.tuneBudget = { run: r.id, trials: AUTO_TUNING.trials, stageMs: AUTO_TUNING.stageMinutes * 60_000, spentMs: { ...(r.tuneSpentMs ?? {}) } };
  }
  const tuneBudget = s.tuneBudget;
  const ctx: ToolContext = {
    auto: true,
    tuneBudget,
    dataset: s.work.dataset,
    datasets: s.work.datasets,
    skillsRead: new Set(),
    skillsReadEarlier: new Set(),
    earlierSteps: toolStepsIn([{ steps: earlier }]),
    marksEarlier: new Set(marksMade(earlier)),
    model: {
      settings: s.settings,
      usage: (u, stopReason) => {
        onUsage(u ? measured(u) : notCounted());
        s.truncations?.tuning(u, stopReason);
      },
      ...(s.policy.outputCap.tuning != null ? { maxTokens: s.policy.outputCap.tuning } : {}),
    },
  };
  let out: ReplyOutcome | null;
  try {
    out = await askAssistant({
      label,
      messages,
      tools: prompt === REPORT_PROMPT ? REPORT_TOOLS : FIX_TOOLS,
      ctx,
      settings: s.settings,
      signal: reply.signal,
      onUsage,
      agent: {
        seed: { steps: seed, form: seedFormFor(s.settings, r.seedForm) },
        userMessage: "",
        maxRounds: rounds,
        policy: { ...s.policy, maxRounds: rounds },
        ...(s.truncations ? { onTruncated: s.truncations.loop } : {}),
        onSeedForm: (form) => patchRun({ seedForm: form }),
      },
    });
  } finally {
    s.abort.signal.removeEventListener("abort", stopReply);
    s.reply = null;
    s.dearestReply = Math.max(s.dearestReply, spent);
    patchRun({ tuneSpentMs: { ...tuneBudget.spentMs } });
  }
  if (stopped()) halt();
  if (!out) fail("model", "a reply was under way in the chat");
  // The chat's own Stop on the reply stops the run.
  if (out.stopped && !capped) {
    keepReplySteps(out);
    stopAuto();
    halt();
  }
  if (out.turn !== null) patchRun((x) => ({ turns: [...x.turns, out!.turn!], turnAt: [...x.turnAt, x.steps.length] }));
  if (capped) {
    keepReplySteps(out);
    patchRun((x) => ({ limit: x.limit ?? "cost" }));
    return null;
  }
  if (out.error) fail("model", out.error);
  if (out.result?.failure) {
    keepReplySteps(out);
    fail("model", out.result.failure.message);
  }
  keepReplySteps(out);
  // The cards the reply led to (session.ts made them): facts to ask, held ring changes logged.
  if (out.turn !== null) takeCards(useDecisionStore.getState().proposals.filter((p) => p.turn === out!.turn && p.status === "open" && !alreadyAsked(p)));
  // A run in the reply (a tuning run's kept trial) may have changed the outputs.
  const fresh = await safe(fetchDataset(s.work.dataset.id));
  if (fresh) s.work.dataset = fresh;
  return out;
}

/** The reply's own steps join the run's (the seeded ones are the run's already). */
function keepReplySteps(out: ReplyOutcome): void {
  const turn = out.turn === null ? null : useChatStore.getState().turns.find((t) => t.id === out.turn);
  const steps = (out.result?.steps ?? turn?.steps ?? []).filter((x) => !/:seed_\d+$/.test(x.id));
  if (steps.length) patchRun((x) => ({ steps: [...x.steps, ...steps.map(keptStep)] }));
}

async function reportRow(): Promise<void> {
  patchRow("report", { status: "running" });
  // A change whose run is owed (the spend limit stopped its reply): the report measures the outputs of the settings in place.
  const pending = run().pendingRun;
  if (pending) await appRun(pending);
  const checks: AgentStep[] = [];
  for (const c of finalChecks(session!.work.dataset)) checks.push(await appStep(c));
  // The problems they found, computed from their outcomes: the report's list, never the model's.
  patchRun({ problems: problemsFound(checks) });
  const r = run();
  // The report is the model's while a reply and the spend allow it; else the app's alone, which names the limit.
  const noModel: LimitHit | null = r.replies + 1 > r.limits.replies ? "replies" : r.costUsd !== null && r.costUsd >= r.limits.costUsd ? "cost" : null;
  if (noModel) {
    patchRun((x) => ({ limit: x.limit ?? noModel, appReport: "limit" }));
    patchRow("report", { status: "done", detail: `written without the model: ${LIMIT_WORDS[noModel]}`, evidence: evidenceOf(checks) });
    return;
  }
  const reply = await modelReply({ label: REPORT_LABEL, prompt: REPORT_PROMPT, seed: checks, rounds: r.limits.reportRounds });
  // Cut short by the spend limit with no turn kept: the report is the app's alone.
  patchRun({ reportTurn: reply?.turn ?? null, ...(reply?.turn == null ? { appReport: "limit" as const } : {}) });
  patchRow("report", { status: "done", detail: reply ? "written" : `cut short: ${LIMIT_WORDS.cost}`, evidence: evidenceOf(checks) });
}

// The plan's rows in order, for the panel and the tests.
export const PLAN_ROWS: readonly RowId[] = ROW_IDS;
