// tune_pipeline: searches for the best settings, one stage at a time, in a
// tuning folder. It waits for the skill of each stage it tunes (its facts' gate).

import { useNavStore } from "../../../state/navStore";
import { loadSettings } from "../../settings";
import { skillsOn } from "../../skills";
import { TUNE_STAGE_LABELS, TUNE_STAGES, type TuneStage } from "../../tune/catalog";
import { headline, type StageEvaluation } from "../../tune/evaluate";
import { stageTimeLeft, startTuning, stopTuning, useTuneStore, type StageRun } from "../../tune/tuner";
import { ALL_STAGES, keysOf } from "../facts";
import { num, oneOf } from "../shared/args";
import { checkIdle, unique } from "../shared/pipeline";
import { namesRingTuning, ringEvidenceRefusal, ringVerdictAllowsChange } from "../shared/ringGate";
import { judge, STAGE_NAMES, type Outcome } from "../../verdicts/rules";
import { ToolArgError, type ChatTool } from "../types";

// Two evaluations with the same numbers: the change had no measurable effect.
const sameNumbers = (a: StageEvaluation | undefined, b: StageEvaluation | undefined): boolean =>
  !!a && !!b && JSON.stringify(a) === JSON.stringify(b);

// A tuning run's state as one live line: "2/5 Bragg punch · trial 3/4 running".
const tuneLine = (stages: StageRun[]): string => {
  const i = stages.findIndex((r) => !["waiting", "done", "skipped", "failed"].includes(r.status));
  if (i < 0) return "";
  const r = stages[i];
  const t = r.trials.find((x) => x.status === "running");
  const what = t ? `trial ${t.n}/${r.trials.length} running` : r.status;
  return `${i + 1}/${stages.length} ${TUNE_STAGE_LABELS[r.stage]} · ${what}`;
};

export const tune_pipeline: ChatTool = {
  name: "tune_pipeline",
  facts: {
    label: "Tuned the pipeline",
    runningLabel: "Tuning the pipeline",
    acts: "tune",
    // Its trials run in a tuning folder: the chosen settings end up on the
    // Configure page, the dataset's outputs stay as they were. It moves the
    // console to the Execution page.
    invalidates: ["settings", "view"],
    reportable: true,
    highlights: (args) => (args.stages === undefined ? ALL_STAGES : keysOf(args.stages)),
    gate: {
      doing: "tuning",
      stages: (args) => {
        const stages = Array.isArray(args.stages) && args.stages.length ? args.stages : TUNE_STAGES;
        return unique(stages.filter((s): s is TuneStage => (TUNE_STAGES as readonly unknown[]).includes(s)));
      },
    },
  },
  description:
    "Search for the best settings, one stage at a time: the current settings run, you propose alternatives, each runs and is judged against the stage's goal, the best is kept, and later stages build on it. Trials run in a tuning folder: the dataset's outputs stay, and the chosen settings land on the Configure page. Minutes (one run per trial). Returns each trial's changes and numbers (no_effect: the current settings' numbers exactly) and each stage's choice and why: quote these, nothing else.",
  parameters: {
    type: "object",
    properties: {
      stages: {
        type: "array",
        items: { type: "string", enum: TUNE_STAGES },
        description: "Stages to tune (default all); stages between are re-run once as set",
      },
      trials_per_stage: {
        type: "integer",
        minimum: 2,
        maximum: 5,
        description: "Trials per tuned stage, the current settings included (default 3)",
      },
    },
  },
  run: async (args, ctx, io) => {
    checkIdle();
    let stages: TuneStage[] = [...TUNE_STAGES];
    if (args.stages !== undefined) {
      if (!Array.isArray(args.stages) || !args.stages.length) throw new ToolArgError("stages must be a non-empty list");
      stages = args.stages.map((st) => oneOf({ stage: st }, "stage", TUNE_STAGES));
    }
    // The ring removal is tuned only once the 3D ring verdict finds a ring left
    // or dented, or the user asks for it (shared/ringGate.ts); the other stages go ahead.
    const ringsHeld = stages.includes("rings") && !namesRingTuning(ctx.userMessage) && !ringVerdictAllowsChange(ctx);
    const heldOut = ringsHeld ? [{ stage: "rings", why: ringEvidenceRefusal("A tuning of the powder-ring subtraction") }] : [];
    if (ringsHeld) stages = stages.filter((st) => st !== "rings");
    // Auto mode's budget (ctx.tuneBudget): a stage whose tuning time in the run is spent is not tuned again.
    const budget = ctx.tuneBudget;
    const spent = stages.filter((st) => stageTimeLeft(budget, st) <= 0);
    for (const st of spent) heldOut.push({ stage: st, why: `auto mode's ${Math.round(budget!.stageMs / 60000)} min for tuning ${STAGE_NAMES[st]} in this run are spent; its settings stand` });
    stages = stages.filter((st) => !spent.includes(st));
    if (!stages.length) throw new Error(heldOut.map((h) => h.why).join("; "));
    const asked = Math.round(num(args, "trials_per_stage", 3));
    if (asked < 2 || asked > 5) throw new ToolArgError("trials_per_stage must be within [2, 5]");
    const trials = budget ? Math.min(asked, budget.trials) : asked;

    useNavStore.getState().setTab("execution");
    let last = "";
    const unsubscribe = useTuneStore.subscribe(({ stages: runs }) => {
      const line = tuneLine(runs);
      if (line && line !== last) io.progress?.((last = line));
    });
    io.signal?.addEventListener("abort", stopTuning);
    const t0 = performance.now();
    try {
      // The tuning prompts read the skills' switch too: off, a stage's goal and settings without a skill's step.
      // Its requests go to a validation run's own model, and their counts to
      // the run (ctx.model); in the app, to the model on the console's settings.
      await startTuning({
        dataset: ctx.dataset,
        auto: ctx.auto,
        stages,
        trialsPerStage: trials,
        llm: ctx.model?.settings ?? loadSettings(),
        ...(ctx.model && { onUsage: ctx.model.usage, maxTokens: ctx.model.maxTokens }),
        skills: skillsOn(ctx),
        ...(budget && { budget }),
      });
    } finally {
      unsubscribe();
      io.signal?.removeEventListener("abort", stopTuning);
    }
    const minutes = Math.round((performance.now() - t0) / 6000) / 10;
    const tune = useTuneStore.getState();
    if (tune.error) throw new Error(`tuning stopped: ${tune.error}`);
    const result = {
      minutes,
      stages: tune.stages.map((r) => {
        const best = r.trials.find((t) => t.n === r.best);
        return {
          stage: r.stage,
          status: r.status,
          tuned: r.tuned,
          ...(best && {
            chosen_trial: best.n,
            of: r.trials.length,
            changes: r.adopted ?? best.changes,
            result: headline(r.stage, best.evaluation),
          }),
          // Every trial, so the comparison can be quoted rather than recalled.
          ...(r.tuned && r.trials.length > 1 && {
            trials: r.trials.map((t) => ({
              n: t.n,
              changes: t.changes,
              ...(t.evaluation
                ? {
                    result: headline(r.stage, t.evaluation),
                    ...(t.n !== 1 && sameNumbers(t.evaluation, r.trials[0].evaluation) && { no_effect: true }),
                  }
                : { status: t.status, ...(t.error && { error: t.error }) }),
            })),
          }),
          ...(r.why && { why: r.why }),
          ...(r.message && { message: r.message }),
        };
      }),
      note: tune.finishedNote,
      ...(heldOut.length ? { held_out: heldOut } : {}),
    };
    // Each tuned stage's verdict on the trial it kept, by the checks' own rule
    // (judge), beside the result: the answer checks hold a claim about the
    // stage to it, not to a check from before the tuning (THY-82,
    // verdicts/recorded.ts: TRIAL_VERDICT_TOOLS). The outputs on disk are not
    // the trial's until the pipeline runs again, so nothing else reads it.
    const skills = skillsOn(ctx);
    const outcomes: Outcome[] = tune.stages.flatMap((r) => {
      const best = r.trials.find((t) => t.n === r.best);
      return best?.evaluation ? [judge(r.stage, best.evaluation, { skills })] : [];
    });
    const changed = result.stages.filter((r) => r.changes && Object.keys(r.changes).length).length;
    // Writing the dataset's outputs is worth it only when a stage's settings changed.
    if (changed) {
      Object.assign(result, { write_outputs_with: { tool: "run_pipeline", from_stage: TUNE_STAGES.find((st) => stages.includes(st)) } });
    }
    return { result, summary: `${minutes} min · settings changed on ${changed} of ${stages.length} stages`, outcomes };
  },
};
