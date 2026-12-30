// A fix put back without a second run (auto/controller.ts, putBack). Before a
// fix's run the backend sets aside the outputs it will overwrite; a fix that
// made its check worse gets them back in place of running the pipeline again,
// once the backend says a run would compute nothing and the stage's checks
// read exactly as before the fix. Anything less (refused, checks that differ,
// nothing set aside) and the pipeline runs as it did before; a fix kept, a
// stop, a failure and a new run delete what was set aside.
// The sensed settings judged against the defaults (judgeSensed) get their
// outputs back the same way when they are kept, in place of their second run.
// The backend here is a stand-in (as autoHarness.ts stubs the runs): what is
// "set aside" is the settings the outputs were last run with, which the
// stand-in evaluations follow. Synthetic only: no model, backend or API.

import { beforeEach, describe, expect, it, vi } from "vitest";

import { rememberConfig } from "../../state/configMemory";
import { formToParams, settingsOf, usePipelineStore, type PipelineConfig } from "../../state/pipelineStore";
import type { AgentStep } from "../agent";
import { reportDecisions, undoDecision } from "../apply/actions";
import { addProposals, readDecisions, restoreDecisions, useDecisionStore } from "../apply/decisions";
import { runProposal } from "../apply/proposals";
import { sinceLine } from "../apply/since";
import { autoLoop, endAuto, resumeAuto, startAuto, stopAuto, undoAutoRun } from "../auto/controller";
import { userOwnsTail, writeAutoSettings } from "../auto/settingsWrites";
import { useDatasetStore } from "../../state/datasetStore";
import { sameChecks } from "../auto/plan";
import { useAutoStore, type AutoRun } from "../auto/store";
import { isAppStep } from "../auto/transcript";
import { loadPipelineContext } from "../context/loadContext";
import { recomputedAt } from "../evidence";
import { isPutBackMark } from "../putBackMark";
import { activityNow } from "../auto/activity";
import { call, clock, CTX, fixWith, freshAuto, holdRuns, model, outputs, phaseOf, pipeline, say, SCRIPTED, scriptedStream } from "./autoHarness";
import { braggSense, braggSenseKeeping, installBackend } from "./syntheticCrystal";

const api = vi.hoisted(() => ({
  startTuningRun: vi.fn(),
  promoteTrial: vi.fn(),
  fetchBraggProfile: vi.fn(),
  fetchConsistencyCheck: vi.fn(),
  fetchDataset: vi.fn(),
  fetchDpdfFeatures: vi.fn(),
  fetchDpdfMeta: vi.fn(),
  fetchDpdfSlice: vi.fn(),
  fetchMeta: vi.fn(),
  fetchProtectedLabels: vi.fn(),
  fetchRingDiagnostics: vi.fn(),
  fetchRingSurvey: vi.fn(),
  fetchBraggSense: vi.fn(),
  fetchRingIsotropy: vi.fn(),
  fetchShellFloors: vi.fn(),
  fetchSlice: vi.fn(),
  fetchUbCheck: vi.fn(),
  compareLaueClasses: vi.fn(),
  fetchVolumeCoverage: vi.fn(),
  fetchVolumeTexture: vi.fn(),
  setAsideOutputs: vi.fn(),
  restoreSetAside: vi.fn(),
  discardSetAside: vi.fn(),
}));
vi.mock("../../api/client", () => api);

const stream = vi.hoisted(() => ({ fn: vi.fn(), complete: vi.fn() }));
vi.mock("../provider/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../provider/client")>()),
  streamChat: stream.fn,
  completeChat: stream.complete,
}));

// The evaluations follow the settings the outputs were last run with (autoHarness.ts, outputs).
vi.mock("../tune/evaluate", async (importOriginal) => {
  const original = await importOriginal<typeof import("../tune/evaluate")>();
  const { outputs: o } = await import("./autoOutputs");
  return {
    ...original,
    evaluateStage: async (...args: Parameters<typeof original.evaluateStage>) => o.tweak(args[0], await original.evaluateStage(...args), o.ranWith),
  };
});

// ---------------------------------------------------------------- the backend's stand-in

/** What the stand-in backend holds set aside (the settings the outputs were run with), and what it was asked. */
const backend = {
  held: null as null | { dataset: string; from: string; ranWith: typeof outputs.ranWith },
  calls: [] as string[],
  refuse: null as null | "set-aside" | "restore", // what it refuses
  restoreWrong: false, // it answers "restored" with the fix's outputs still in place
  onRestore: null as null | (() => void),
};

function installSetAside(): void {
  backend.held = null;
  backend.calls = [];
  backend.refuse = null;
  backend.restoreWrong = false;
  backend.onRestore = null;
  api.setAsideOutputs.mockImplementation(async (dataset: string, from: string) => {
    backend.calls.push(`set-aside ${from}`);
    backend.held = null; // one per dataset: a second replaces the first
    if (backend.refuse === "set-aside") return { set_aside: false, reason: "the disk has 1.0 GB free", files: [], bytes: 0 };
    backend.held = { dataset, from, ranWith: { ...outputs.ranWith } };
    return { set_aside: true, reason: null, files: ["x_braggpunched.h5"], bytes: 1 };
  });
  api.restoreSetAside.mockImplementation(async () => {
    backend.calls.push("restore");
    const held = backend.held;
    backend.held = null; // gone afterwards, whatever the answer
    backend.onRestore?.();
    if (!held || backend.refuse === "restore") return { restored: false, reason: "nothing was set aside", files: [] };
    if (backend.restoreWrong) return { restored: true, reason: null, files: [] };
    // Restored only when a run with the settings now in place would compute nothing: they are the ones set aside.
    const inputs = (s: Partial<PipelineConfig>) => JSON.stringify([s.flatten, formToParams(s as PipelineConfig)]);
    if (inputs(usePipelineStore.getState()) !== inputs(held.ranWith)) return { restored: false, reason: "a run would still compute punch", files: [] };
    outputs.ranWith = held.ranWith;
    return { restored: true, reason: null, files: ["x_braggpunched.h5"] };
  });
  api.discardSetAside.mockImplementation(async () => {
    backend.calls.push("discard");
    const had = !!backend.held;
    backend.held = null;
    return { discarded: had };
  });
}

const run = (): AutoRun => useAutoStore.getState().run!;
const decisions = () => useDecisionStore.getState().decisions.filter((d) => run().decisions.includes(d.id));
const cleanRings = (e: Record<string, unknown>) => ({ ...e, max_ring_left: 0, max_ring_dent: 0 });
const cleanPunch = (e: Record<string, unknown>) => ({ ...e, leftover_at_nodes: 0 });
const runsWith = () => pipeline.runs.map((r) => r.with.punchMinSig);
const runCards = () => useDecisionStore.getState().proposals.filter((p) => p.kind === "run");
const punchChecks = () => run().steps.filter((s) => isAppStep(s) && s.name === "assess_stage" && s.args?.stage === "punch");

async function start(limits = {}): Promise<void> {
  await startAuto({ ctx: CTX, settings: SCRIPTED, limits, now: clock.now });
  await (autoLoop() ?? Promise.resolve());
}

/** The punch needs attention; its first fix (punchMinSig 4) misses more nodes, so it is worse; no second change. */
function worseFix(): void {
  outputs.tweak = (stage, e, ranWith) => (stage === "rings" ? cleanRings(e) : stage === "punch" && ranWith.punchMinSig === "4" ? { ...e, leftover_at_nodes: 3 } : e);
  let fixes = 0;
  model.respond = (phase, round) => {
    if (phase.kind !== "fix") return say("The punch needs attention.");
    if (round === 0) fixes += 1;
    return fixWith("bragg-node-audit", fixes === 1 ? { punchMinSig: 4 } : null)(round);
  };
}

beforeEach(() => {
  installBackend(api);
  installSetAside();
  api.startTuningRun.mockResolvedValue({ run_id: "synthetic-tune", dataset_id: CTX.dataset.id });
  api.promoteTrial.mockResolvedValue({});
  stream.complete.mockReset();
  api.fetchBraggSense.mockImplementation(async (id: string) => braggSenseKeeping(id));
  freshAuto();
  stream.fn.mockImplementation(scriptedStream);
  usePipelineStore.getState().patch({ symmetryLaue: "4/mmm", pdfQMin: "0.25", pdfQMax: "4.4" });
});

// ---------------------------------------------------------------- put back by restoring

describe("a fix that made its check worse, its outputs set aside", () => {
  it("puts a worse fix back after switching to another temperature during its run", async () => {
    worseFix();
    backend.refuse = "set-aside"; // the undo needs a run
    const { setDataset, resetDataset } = useDatasetStore.getState();
    setDataset(CTX.dataset.id);
    const stop = rememberConfig();
    const off = usePipelineStore.subscribe((s) => {
      if (s.running && s.punchMinSig === "4") setDataset(CTX.dataset.id + "-150K-a");
    });
    try {
      await start({ fixesPerStage: 1 });
      expect(useDatasetStore.getState().datasetId).toBe(CTX.dataset.id + "-150K-a");
      expect(runsWith()).toEqual(["", "4", ""]);
      expect(settingsOf(CTX.dataset.id).punchMinSig).toBe("");
    } finally { off(); stop(); resetDataset(); }
  });

  it("is put back by restoring them: no second run, the checks as before the fix, no run owed", async () => {
    worseFix();
    await start();
    expect(run().state).toBe("done");
    expect(usePipelineStore.getState().punchMinSig).toBe("");
    // The first run and the fix's run: the outputs of before the fix were not made again.
    expect(runsWith()).toEqual(["", "4"]);
    expect(outputs.ranWith.punchMinSig).toBe("");
    // Set aside from the fix's stage before its run, restored after the undo, nothing left; the second fix changed nothing and set nothing aside.
    expect(backend.calls).toEqual(["discard", "set-aside punch", "restore"]);
    expect(backend.held).toBeNull();
    expect(run().pendingRun).toBeNull();
    // The punch's checks: before the fix, after it, and after the restore, which reads as the first did.
    const [before, after, back] = punchChecks();
    expect(punchChecks()).toHaveLength(3);
    expect(back.result).toBe(before.result);
    expect(after.result).not.toBe(before.result);
    const row = run().plan.find((r) => r.id === "punch")!;
    expect(row).toMatchObject({ status: "attention", tries: 2, outcome: "attention" });
    expect(row.evidence!.map((e) => e.text)).toEqual(row.before!.map((e) => e.text));
    expect(row.detail).toBe("still needs attention after two fixes (one adopted no change) (one put back: it made it worse)");
  });

  it("marks the put-back in the run's steps before the check that follows, as the run it stands for: no row, no decision", async () => {
    worseFix();
    await start();
    const steps = run().steps;
    const at = steps.findIndex(isPutBackMark);
    expect(steps.filter(isPutBackMark)).toHaveLength(1);
    // After the check on the fix's outputs, before the check on those put back.
    expect([steps[at - 1].name, steps[at - 1].args, steps[at + 1].name, steps[at + 1].args]).toEqual(["assess_stage", { stage: "punch" }, "assess_stage", { stage: "punch" }]);
    expect(JSON.parse(steps[at].result!)).toEqual({ stages: { punch: "computed", backfill: "computed", flatten: "computed", pdf: "computed", pdf_check: "computed" } });
    // The same boundary as the second run made: the fix's check is behind it, the re-check after it.
    const [, onFix, back] = punchChecks();
    expect(recomputedAt(steps).punch).toBe(at);
    expect(steps.indexOf(onFix)).toBeLessThan(at);
    expect(steps.indexOf(back)).toBeGreaterThan(at);
    // The record's alone: none of the app's own calls, so no row in the activity log, and no decision.
    expect(isAppStep(steps[at])).toBe(false);
    expect(activityNow()!.rows.some((r) => r.step === steps[at].id || /put.?back/i.test(r.title))).toBe(false);
    expect(decisions().map((d) => d.kind)).toEqual(["run", "setting", "run", "setting"]);
    // No request sent to the model names it.
    expect(JSON.stringify(model.sent)).not.toContain("outputs_put_back");
  });

  it("logs the undo as auto mode's and no run after it: the digest and the activity log have no run for the put-back", async () => {
    worseFix();
    await start();
    expect(decisions().map((d) => [d.kind, d.action, d.by])).toEqual([
      ["run", "apply", "auto"],
      ["setting", "apply", "auto"],
      ["run", "apply", "auto"],
      ["setting", "undo", "auto"],
    ]);
    expect(sinceLine(decisions(), useDecisionStore.getState().proposals, "in this auto run")).toBe(
      "- in this auto run, auto mode ran the pipeline from the start; applied punchMinSig 5 → 4; ran the pipeline from punch; undid punchMinSig 4 → 5",
    );
    // What the next reply read of it (the second fix's context): the same line, no word added.
    const texts = model.sent.filter((r) => phaseOf(r.messages).kind === "fix").map((r) => r.messages.map((m) => (typeof m.content === "string" ? m.content : JSON.stringify(m.content))).join("\n"));
    const second = texts.find((t) => t.includes("undid punchMinSig"))!;
    expect(second).toMatch(/ran the pipeline from punch; undid punchMinSig 4 → 5\n/);
    expect(second).not.toMatch(/undid punchMinSig 4 → 5; ran the pipeline/);
    const rows = activityNow()!.rows;
    expect(rows.filter((r) => r.title === "Ran the pipeline")).toHaveLength(2);
    expect(rows.find((r) => r.title === "Fix the Bragg punch, first of two")!.line).toMatch(/^Changed Punch min σ .* → 4 \(it made the check worse: put back\)$/);
  });

  it("leaves no Run card open: the one the undo offered has no run left to make", async () => {
    worseFix();
    await start();
    expect(runCards().filter((p) => p.status === "open")).toEqual([]);
    const offered = runCards().find((p) => /^undid Punch min σ/.test(p.shown.to))!;
    expect(offered.status).toBe("dismissed");
    // No decision stands on it: it was neither run nor declined by anyone.
    expect(useDecisionStore.getState().decisions.filter((d) => d.proposal === offered.id)).toEqual([]);
  });
});

// ---------------------------------------------------------------- falling back to a run

describe("a put-back that cannot be trusted falls back to a run, as before", () => {
  const asBefore = () => {
    expect(run().state).toBe("done");
    expect(usePipelineStore.getState().punchMinSig).toBe("");
    expect(runsWith()).toEqual(["", "4", ""]);
    expect(outputs.ranWith.punchMinSig).toBe("");
    expect(backend.held).toBeNull();
    expect(run().pendingRun).toBeNull();
    expect(decisions().map((d) => [d.kind, d.action])).toEqual([
      ["run", "apply"],
      ["setting", "apply"],
      ["run", "apply"],
      ["setting", "undo"],
      ["run", "apply"],
    ]);
    // The run the undo offered was made by auto mode.
    expect(runCards().filter((p) => p.status === "open")).toEqual([]);
    expect(run().plan.find((r) => r.id === "punch")).toMatchObject({ status: "attention", tries: 2 });
  };

  it("nothing set aside (space short): the pipeline runs again, and no restore is asked", async () => {
    worseFix();
    backend.refuse = "set-aside";
    await start();
    asBefore();
    expect(backend.calls.filter((c) => c === "restore")).toEqual([]);
    expect(punchChecks()).toHaveLength(3);
  });

  it("the restore refused: the pipeline runs again", async () => {
    worseFix();
    backend.refuse = "restore";
    await start();
    asBefore();
    expect(backend.calls).toContain("restore");
    expect(punchChecks()).toHaveLength(3);
    // Nothing was put back: no mark; the run is the boundary, as before.
    expect(run().steps.filter(isPutBackMark)).toEqual([]);
  });

  it("the restore failed (the request threw): the pipeline runs again", async () => {
    worseFix();
    api.restoreSetAside.mockImplementation(async () => {
      backend.held = null;
      throw new Error("500 Internal Server Error");
    });
    await start();
    asBefore();
  });

  it("the checks after the restore differ from those before the fix: the pipeline runs again", async () => {
    worseFix();
    backend.restoreWrong = true; // "restored", but the outputs are still the fix's
    await start();
    asBefore();
    // Checked after the restore (not as before the fix), then after the run.
    expect(punchChecks()).toHaveLength(4);
    // The outputs were moved: marked; and the run that followed is a boundary too.
    const names = run().steps.map((x) => (isPutBackMark(x) ? "mark" : x.name));
    const at = names.indexOf("mark");
    expect(names.slice(at, at + 4)).toEqual(["mark", "assess_stage", "run_pipeline", "assess_stage"]);
  });

  it("a backend without the calls (an older server): the pipeline runs again", async () => {
    worseFix();
    for (const f of [api.setAsideOutputs, api.restoreSetAside, api.discardSetAside]) f.mockRejectedValue(new Error("404 Not Found"));
    await start();
    asBefore();
  });
});

// ---------------------------------------------------------------- kept, stopped, failed, ended

describe("what was set aside is deleted on every other way out", () => {
  it("a fix kept: discarded, never restored", async () => {
    outputs.tweak = (stage, e, ranWith) => (stage === "rings" ? cleanRings(e) : stage === "punch" && ranWith.punchMinSig === "6" ? cleanPunch(e) : e);
    model.respond = (phase, round) => (phase.kind === "fix" ? fixWith("bragg-node-audit", { punchMinSig: 6 })(round) : say("Done."));
    await start();
    expect(run().plan.find((r) => r.id === "punch")!.status).toBe("fixed");
    expect(runsWith()).toEqual(["", "6"]);
    expect(backend.calls).toEqual(["discard", "set-aside punch", "discard"]);
    expect(backend.held).toBeNull();
    expect(usePipelineStore.getState().punchMinSig).toBe("6");
  });

  it("a fix that changed nothing sets nothing aside", async () => {
    outputs.tweak = (stage, e) => (stage === "rings" ? cleanRings(e) : e);
    model.respond = (phase, round) => (phase.kind === "fix" ? fixWith("bragg-node-audit", null)(round) : say("Done."));
    await start();
    expect(backend.calls).toEqual(["discard"]); // the start's
  });

  it("Stop in the fix's run: discarded, the run owed, and Resume runs it", async () => {
    outputs.tweak = (stage, e, ranWith) => (stage === "rings" ? cleanRings(e) : stage === "punch" && ranWith.punchMinSig === "6" ? cleanPunch(e) : e);
    model.respond = (phase, round) => {
      if (phase.kind === "fix" && round === 2) holdRuns();
      return phase.kind === "fix" ? fixWith("bragg-node-audit", { punchMinSig: 6 })(round) : say("Done.");
    };
    const started = startAuto({ ctx: CTX, settings: SCRIPTED, now: clock.now });
    await vi.waitFor(() => expect(usePipelineStore.getState().running && pipeline.hold).toBeTruthy());
    expect(backend.held).toMatchObject({ from: "punch" });
    stopAuto();
    await started;
    expect(run().state).toBe("stopped");
    expect(run().pendingRun).toBe("punch");
    expect(backend.held).toBeNull();
    expect(backend.calls.slice(-2)).toEqual(["set-aside punch", "discard"]);
    pipeline.hold = null;
    await resumeAuto();
    expect(run().state).toBe("done");
    expect(run().pendingRun).toBeNull();
    expect(backend.held).toBeNull();
  });

  it("Stop while the outputs are being put back: the run stays owed, and Resume makes it", async () => {
    worseFix();
    backend.onRestore = () => {
      backend.onRestore = null;
      stopAuto();
    };
    await start();
    expect(run().state).toBe("stopped");
    expect(usePipelineStore.getState().punchMinSig).toBe("");
    expect(run().pendingRun).toBe("punch");
    expect(backend.held).toBeNull();
    expect(runsWith()).toEqual(["", "4"]);
    await resumeAuto();
    await (autoLoop() ?? Promise.resolve());
    expect(run().state).toBe("done");
    expect(run().pendingRun).toBeNull();
    // The run owed was made, from the punch, with the settings put back.
    expect(runsWith()).toEqual(["", "4", ""]);
    expect(decisions()[decisions().length - 1]).toMatchObject({ kind: "run", by: "auto", runFrom: "punch" });
  });

  it("Stop for good in the fix's run: discarded, and the report says the run was owed", async () => {
    outputs.tweak = (stage, e) => (stage === "rings" ? cleanRings(e) : e);
    model.respond = (phase, round) => {
      if (phase.kind === "fix" && round === 2) holdRuns();
      return phase.kind === "fix" ? fixWith("bragg-node-audit", { punchMinSig: 6 })(round) : say("Done.");
    };
    void startAuto({ ctx: CTX, settings: SCRIPTED, now: clock.now });
    await vi.waitFor(() => expect(usePipelineStore.getState().running && pipeline.hold).toBeTruthy());
    await endAuto();
    await vi.waitFor(() => expect(backend.calls[backend.calls.length - 1]).toBe("discard"));
    expect(run()).toMatchObject({ state: "done", appReport: "stopped", pendingRun: "punch" });
    expect(run().ended).toContain("A change's run had not finished (punch on)");
    expect(backend.held).toBeNull();
  });

  it("the fix's run failed: discarded, the run paused; Retry runs it", async () => {
    outputs.tweak = (stage, e, ranWith) => (stage === "rings" ? cleanRings(e) : stage === "punch" && ranWith.punchMinSig === "6" ? cleanPunch(e) : e);
    model.respond = (phase, round) => {
      if (phase.kind === "fix" && round === 2) pipeline.fail = true;
      return phase.kind === "fix" ? fixWith("bragg-node-audit", { punchMinSig: 6 })(round) : say("Done.");
    };
    await start();
    expect(run()).toMatchObject({ state: "paused", pause: { kind: "failure", what: "run" }, pendingRun: "punch" });
    expect(backend.held).toBeNull();
    expect(backend.calls.slice(-2)).toEqual(["set-aside punch", "discard"]);
    await resumeAuto();
    expect(run().state).toBe("done");
    expect(backend.held).toBeNull();
  });

  it("the run after the put-back's restore was refused fails: paused with the run owed, nothing set aside", async () => {
    worseFix();
    backend.refuse = "restore";
    backend.onRestore = () => {
      pipeline.fail = true;
    };
    await start();
    expect(run()).toMatchObject({ state: "paused", pause: { kind: "failure", what: "run" }, pendingRun: "punch" });
    expect(backend.held).toBeNull();
    await resumeAuto();
    expect(run().state).toBe("done");
    expect(outputs.ranWith.punchMinSig).toBe("");
  });

  it("a limit that ends the fixes leaves nothing set aside", async () => {
    worseFix();
    await start({ replies: 2 }); // one fix, and one reply kept for the report
    expect(run().limit).toBe("replies");
    expect(runsWith()).toEqual(["", "4"]);
    expect(backend.held).toBeNull();
    expect(run().pendingRun).toBeNull();
  });

  it("a new run deletes what an earlier one (or an earlier page) left", async () => {
    outputs.tweak = (stage, e) => (stage === "rings" ? cleanRings(e) : stage === "punch" ? cleanPunch(e) : e);
    backend.held = { dataset: CTX.dataset.id, from: "rings", ranWith: {} };
    await start();
    expect(backend.calls).toEqual(["discard"]);
    expect(backend.held).toBeNull();
    expect(api.discardSetAside).toHaveBeenCalledWith(CTX.dataset.id);
  });
});

// ---------------------------------------------------------------- the sensed settings judged against the defaults

describe("the sensed settings judged against the defaults, their outputs set aside", () => {
  type W = Partial<{ punchFootprint: string; punchFitUnconstrained: boolean }>;
  const sensed = (w: W) => w.punchFootprint === "ellipsoid" && w.punchFitUnconstrained === true;
  const form = () => [usePipelineStore.getState().punchFootprint, usePipelineStore.getState().punchFitUnconstrained];
  const runsSensed = () => pipeline.runs.map((r) => sensed(r.with));
  const logged = () => decisions().map((d) => [d.kind, d.action, d.by, d.kind === "run" ? (d.runFrom ?? "start") : d.title]);
  const names = () => run().steps.map((x) => (isPutBackMark(x) ? "mark" : x.name));
  const fixTexts = () => model.sent.filter((r) => phaseOf(r.messages).kind === "fix").map((r) => r.messages.map((m) => (typeof m.content === "string" ? m.content : JSON.stringify(m.content))).join("\n"));

  // What the block logs up to the run the restore stands for, in either build.
  const UNTIL_SET_AGAIN = [
    ["setting", "apply", "auto", "Punch footprint"],
    ["setting", "apply", "auto", "Punch drop fit constraints"],
    ["run", "apply", "auto", "start"],
    ["setting", "undo", "auto", "Punch drop fit constraints"],
    ["setting", "undo", "auto", "Punch footprint"],
    ["run", "apply", "auto", "punch"],
    ["setting", "apply", "auto", "Punch footprint"],
    ["setting", "apply", "auto", "Punch drop fit constraints"],
  ];
  const SECOND_RUN = ["run", "apply", "auto", "punch"];

  /** The sensing recommends the ellipsoid; the punch needs attention either way, with `withSensed` / `withDefaults` nodes missed; no fix changes anything. */
  function judged(withSensed: number, withDefaults: number, onPunchCheck?: (w: W) => void): void {
    api.fetchBraggSense.mockImplementation(async (id: string) => braggSense(id));
    outputs.tweak = (stage, e, w) => {
      if (stage === "rings") return cleanRings(e);
      if (stage !== "punch") return e;
      onPunchCheck?.(w);
      return { ...e, leftover_at_nodes: sensed(w) ? withSensed : withDefaults };
    };
    model.respond = (phase, round) => (phase.kind === "fix" ? fixWith("bragg-node-audit", null)(round) : say("The punch needs attention."));
  }
  /** The sensed settings no worse than the defaults: kept. */
  const sensedWin = (onPunchCheck?: (w: W) => void) => judged(1, 3, onPunchCheck);

  it.each(["before sensing", "during comparison"])("sensing replaces auto's tail only before comparison: written %s", async (when) => {
    let written = false;
    sensedWin((w) => {
      if (when === "during comparison" && !sensed(w) && !written) {
        written = true;
        writeAutoSettings({ punchFootprint: "tail" });
      }
    });
    if (when === "before sensing") api.fetchBraggSense.mockImplementation(async (id: string) => {
      writeAutoSettings({ punchFootprint: "tail" });
      return braggSense(id);
    });
    await start();
    expect(form()).toEqual([when === "before sensing" ? "ellipsoid" : "tail", true]);
    expect(run().sensed?.tail).not.toBe(true);
  });

  it.each(["before undo", "after undo"])("respects a changed footprint %s even without superseded in the record", async (when) => {
    const footprint = when === "before undo" ? "" : "profile";
    let changed = false;
    sensedWin((w) => {
      if (changed || sensed(w) !== (when === "before undo")) return;
      changed = true;
      usePipelineStore.getState().patch({ punchFootprint: footprint });
      const record = useDecisionStore.getState();
      restoreDecisions(readDecisions(JSON.parse(JSON.stringify(record, (key, v) => key === "superseded" ? undefined : v))));
    });
    await start();
    expect(changed).toBe(true);
    expect(form()).toEqual([footprint, true]);
    expect(decisions().filter((d) => d.action === "undo" && "punchFootprint" in d.after)).toHaveLength(when === "before undo" ? 0 : 1);
  });

  it("kept: their outputs are restored in place of the second run, the checks as before the defaults' run", async () => {
    sensedWin();
    await start();
    expect(run().state).toBe("done");
    expect(form()).toEqual(["ellipsoid", true]);
    // The run with them and the defaults' run: theirs were not made again.
    expect(runsSensed()).toEqual([true, false]);
    expect(sensed(outputs.ranWith)).toBe(true);
    // Set aside from the punch before the defaults' run, restored once they were set again; the fixes changed nothing.
    expect(backend.calls).toEqual(["discard", "set-aside punch", "restore"]);
    expect(backend.held).toBeNull();
    expect(run().pendingRun).toBeNull();
    // The punch's checks: with them, with the defaults, and after the restore, which reads as the first did.
    const [before, defaults, back] = punchChecks();
    expect(punchChecks()).toHaveLength(3);
    expect(back.result).toBe(before.result);
    expect(sameChecks("punch", [before], [back])).toBe(true);
    expect(defaults.result).not.toBe(before.result);
    // The row is judged on the restored checks, as it was on the second run's.
    const row = run().plan.find((r) => r.id === "punch")!;
    expect(row).toMatchObject({ status: "attention", outcome: "attention", tries: 2, detail: "still needs attention after two fixes: no change adopted" });
    expect(row.before!.map((e) => e.step)).toEqual([back.id]);
    expect(row.before!.map((e) => e.text)).toEqual([before.summary]);
    // The decisions the run made on them stand, and are the record's.
    const standing = decisions().filter((d) => d.kind === "setting" && d.action === "apply" && !d.undoneBy);
    expect(run().sensed).toEqual({ decisions: standing.map((d) => d.id), judged: true });
  });

  it("kept: the same decisions as with the second run, less that run; no Run card left open", async () => {
    sensedWin();
    await start();
    expect(logged()).toEqual(UNTIL_SET_AGAIN);
    expect(runCards().filter((p) => p.status === "open")).toEqual([]);
    // What the first fix reply read of it: the digest's line ends at the settings set again.
    const line = fixTexts()[0].split("\n").find((l) => l.startsWith("- in this auto run"))!;
    expect(line).toMatch(/; ran the pipeline from punch; applied punchFootprint own → ellipsoid; .*punchFitUnconstrained[^;]*$/);
    expect(line.match(/ran the pipeline from punch/g)).toHaveLength(1);
    expect(activityNow()!.rows.filter((r) => r.title === "Ran the pipeline")).toHaveLength(2);
  });

  it("kept: the restore is marked in the run's steps before the re-check, as the run it stands for, and nothing a model reads names it", async () => {
    sensedWin();
    await start();
    const steps = run().steps;
    const at = steps.findIndex(isPutBackMark);
    expect(steps.filter(isPutBackMark)).toHaveLength(1);
    // The defaults' check, the settings set again, the mark, the re-check.
    expect(names().slice(at - 2, at + 2)).toEqual(["assess_stage", "update_settings", "mark", "assess_stage"]);
    expect(JSON.parse(steps[at].result!)).toEqual({ stages: { punch: "computed", backfill: "computed", flatten: "computed", pdf: "computed", pdf_check: "computed" } });
    const [, onDefaults, back] = punchChecks();
    expect(recomputedAt(steps).punch).toBe(at);
    expect(steps.indexOf(onDefaults)).toBeLessThan(at);
    expect(steps.indexOf(back)).toBeGreaterThan(at);
    expect(JSON.stringify(model.sent)).not.toContain("outputs_put_back");
  });

  it("puts worse sensed settings back while viewing another dataset throughout the comparison", async () => {
    judged(4, 2);
    api.fetchBraggSense.mockImplementation(async (id: string) => {
      useDatasetStore.getState().setDataset("demo~viewed");
      return braggSense(id);
    });
    try {
      await start();
      expect(runsSensed()).toEqual([true, false]);
      expect(form()).toEqual(["", false]);
      expect(run().sensed?.worse).toBe(true);
    } finally { useDatasetStore.getState().resetDataset(); }
  });

  it("the defaults better: what was set aside is deleted, never restored, and the run goes as before", async () => {
    judged(4, 2);
    await start();
    expect(run().state).toBe("done");
    expect(form()).toEqual(["", false]);
    expect(runsSensed()).toEqual([true, false]);
    expect(backend.calls).toEqual(["discard", "set-aside punch", "discard"]);
    expect(backend.held).toBeNull();
    expect(run().pendingRun).toBeNull();
    expect(run().steps.filter(isPutBackMark)).toEqual([]);
    expect(punchChecks()).toHaveLength(2);
    expect(logged()).toEqual(UNTIL_SET_AGAIN.slice(0, 6));
    expect(run().sensed?.judged).toBe(true);
    expect(activityNow()!.rows.find((r) => r.title.startsWith("Set "))!.line).toMatch(/\(it made the punch's check worse: put back\)$/);
  });

  // The Tail-following footprint is the user's own choice for a run (owner, D-159 B
  // and D-160 A): picked while the judging goes on, it is left alone as before the run (applySensed).
  describe("a Tail-following footprint the user picks meanwhile is left alone, though the sensed settings did better", () => {
    /** `tail` picked in the first punch check of a run `when` describes; the punch row's detail as the first fix reply finds it. */
    async function pickedIn(when: (w: W) => boolean): Promise<string | undefined> {
      let picked = false;
      let detail: string | undefined;
      sensedWin((w) => {
        if (picked || !when(w)) return;
        picked = true;
        usePipelineStore.getState().patch({ punchFootprint: "tail" });
      });
      const respond = model.respond;
      model.respond = (phase, round, request) => {
        if (phase.kind === "fix") detail ??= run().plan.find((r) => r.id === "punch")!.detail;
        return respond(phase, round, request);
      };
      await start();
      expect(picked).toBe(true);
      return detail;
    }
    const leftAlone = () => {
      expect(run().state).toBe("done");
      expect(form()).toEqual(["tail", false]);
      // Set once, before the run, and not again; nothing restored, nothing left set aside, no run owed.
      expect(run().steps.filter((x) => isAppStep(x) && x.name === "update_settings")).toHaveLength(1);
      expect(backend.calls).toEqual(["discard", "set-aside punch", "discard"]);
      expect(backend.held).toBeNull();
      expect(run().pendingRun).toBeNull();
      expect(run().sensed?.judged).toBe(true);
    };
    const KEPT = "the sensed settings not set again: the Tail-following footprint you picked is kept";

    it("picked before the comparison run, in the check of the sensed settings", async () => {
      const detail = await pickedIn(sensed);
      leftAlone();
      expect(pipeline.runs.map((r) => r.with.punchFootprint)).toEqual(["ellipsoid", "tail"]);
      expect(detail).toBe(KEPT);
      expect(activityNow()!.rows.find((r) => r.title.startsWith("Set "))!.line).toMatch(/\(not set again: you picked the Tail-following footprint\)$/);
    });

    it("picked during the comparison run's check", async () => {
      const detail = await pickedIn((w) => !sensed(w));
      leftAlone();
      expect(pipeline.runs.map((r) => r.with.punchFootprint)).toEqual(["ellipsoid", ""]);
      expect(detail).toBe(KEPT);
      expect(activityNow()!.rows.find((r) => r.title.startsWith("Set "))!.line).toMatch(/\(not set again: you picked the Tail-following footprint\)$/);
    });
  });

  describe("kept, but the restore cannot be trusted: the second run, as before", () => {
    const asBefore = () => {
      expect(run().state).toBe("done");
      expect(form()).toEqual(["ellipsoid", true]);
      expect(runsSensed()).toEqual([true, false, true]);
      expect(sensed(outputs.ranWith)).toBe(true);
      expect(backend.held).toBeNull();
      expect(run().pendingRun).toBeNull();
      expect(logged()).toEqual([...UNTIL_SET_AGAIN, SECOND_RUN]);
      expect(runCards().filter((p) => p.status === "open")).toEqual([]);
      const checks = punchChecks();
      expect(checks[checks.length - 1].result).toBe(checks[0].result);
    };

    it("nothing set aside (space short): no restore is asked", async () => {
      sensedWin();
      backend.refuse = "set-aside";
      await start();
      asBefore();
      expect(backend.calls.filter((c) => c === "restore")).toEqual([]);
      expect(run().steps.filter(isPutBackMark)).toEqual([]);
      expect(punchChecks()).toHaveLength(3);
    });

    it("a backend without the calls (an older server): the run's steps are those of before", async () => {
      sensedWin();
      for (const f of [api.setAsideOutputs, api.restoreSetAside, api.discardSetAside]) f.mockRejectedValue(new Error("404 Not Found"));
      await start();
      asBefore();
      const at = names().lastIndexOf("update_settings");
      expect(names().slice(at - 2, at + 3)).toEqual(["run_pipeline", "assess_stage", "update_settings", "run_pipeline", "assess_stage"]);
    });

    it("the restore refused", async () => {
      sensedWin();
      backend.refuse = "restore";
      await start();
      asBefore();
      expect(backend.calls).toContain("restore");
      expect(run().steps.filter(isPutBackMark)).toEqual([]);
      expect(punchChecks()).toHaveLength(3);
    });

    it("the checks after the restore differ from those before the defaults' run", async () => {
      sensedWin();
      backend.restoreWrong = true; // "restored", but the outputs are still the defaults'
      await start();
      asBefore();
      expect(punchChecks()).toHaveLength(4);
      const at = names().indexOf("mark");
      expect(names().slice(at, at + 4)).toEqual(["mark", "assess_stage", "run_pipeline", "assess_stage"]);
    });

    it("a Run card open that the second run would have made its own: no restore is asked, and the run applies it", async () => {
      let offered = false;
      sensedWin((w) => {
        if (sensed(w) || offered) return;
        offered = true;
        addProposals([runProposal("P900", 0, CTX.dataset.id, "pdf", "a change of yours", "apply")]);
      });
      await start();
      expect(backend.calls.filter((c) => c === "restore")).toEqual([]);
      expect(runsSensed()).toEqual([true, false, true]);
      expect(useDecisionStore.getState().proposals.find((p) => p.id === "P900")!.status).toBe("applied");
      expect(run().pendingRun).toBeNull();
      expect(backend.held).toBeNull();
    });
  });

  it("does not set a sensed field again over a user edit during the comparison", async () => {
    let changed = false;
    sensedWin((w) => {
      if (!sensed(w) && !changed) {
        changed = true;
        usePipelineStore.getState().patch({ punchFootprint: "profile", pdfQMax: "4.1" });
      }
    });
    await start();
    expect(form()[0]).toBe("profile");
    expect(decisions().some((d) => "pdfQMax" in d.after)).toBe(false);
    undoAutoRun();
    expect(usePipelineStore.getState()).toMatchObject({ punchFootprint: "profile", pdfQMax: "4.1" });
  });

  it("Stop while their outputs are being set aside: deleted, the defaults' run owed, and Resume makes it", async () => {
    sensedWin();
    const setAside = api.setAsideOutputs.getMockImplementation()!;
    api.setAsideOutputs.mockImplementation(async (...a: unknown[]) => {
      const out = await setAside(...a);
      stopAuto();
      return out;
    });
    await start();
    expect(run().state).toBe("stopped");
    expect(form()).toEqual(["", false]);
    expect(run().pendingRun).toBe("punch");
    expect(backend.held).toBeNull();
    expect(runsSensed()).toEqual([true]);
    await resumeAuto();
    await (autoLoop() ?? Promise.resolve());
    expect(run().state).toBe("done");
    expect(run().pendingRun).toBeNull();
    expect(runsSensed()).toEqual([true, false]);
    expect(backend.held).toBeNull();
  });

  it("Stop in the defaults' run: deleted, the run owed, and Resume makes it", async () => {
    sensedWin();
    const setAside = api.setAsideOutputs.getMockImplementation()!;
    api.setAsideOutputs.mockImplementation(async (...a: unknown[]) => {
      holdRuns();
      return setAside(...a);
    });
    const started = startAuto({ ctx: CTX, settings: SCRIPTED, now: clock.now });
    await vi.waitFor(() => expect(usePipelineStore.getState().running && pipeline.hold).toBeTruthy());
    expect(backend.held).toMatchObject({ from: "punch" });
    stopAuto();
    await started;
    expect(run().state).toBe("stopped");
    expect(form()).toEqual(["", false]);
    expect(run().pendingRun).toBe("punch");
    expect(backend.held).toBeNull();
    expect(backend.calls.slice(-2)).toEqual(["set-aside punch", "discard"]);
    pipeline.hold = null;
    await resumeAuto();
    await (autoLoop() ?? Promise.resolve());
    expect(run().state).toBe("done");
    expect(run().pendingRun).toBeNull();
    // As before: the run owed is made with the defaults, which stay (the judging is not made twice).
    expect(pipeline.runs.map((r) => [sensed(r.with), r.ended])).toEqual([[true, "done"], [false, "cancelled"], [false, "done"]]);
    expect(form()).toEqual(["", false]);
    expect(backend.calls.filter((c) => c === "restore")).toEqual([]);
  });

  it("the defaults' run failed: deleted, the run paused with it owed; Retry runs it", async () => {
    sensedWin();
    const setAside = api.setAsideOutputs.getMockImplementation()!;
    api.setAsideOutputs.mockImplementation(async (...a: unknown[]) => {
      pipeline.fail = true;
      return setAside(...a);
    });
    await start();
    expect(run()).toMatchObject({ state: "paused", pause: { kind: "failure", what: "run" }, pendingRun: "punch" });
    expect(backend.held).toBeNull();
    expect(backend.calls.slice(-2)).toEqual(["set-aside punch", "discard"]);
    api.setAsideOutputs.mockImplementation(setAside);
    await resumeAuto();
    await (autoLoop() ?? Promise.resolve());
    expect(run().state).toBe("done");
    expect(pipeline.runs.map((r) => [sensed(r.with), r.ended])).toEqual([[true, "done"], [false, "error"], [false, "done"]]);
    expect(backend.held).toBeNull();
  });

  it("Stop while their outputs are being put back: the run stays owed, and Resume makes it with them", async () => {
    sensedWin();
    backend.onRestore = () => {
      backend.onRestore = null;
      stopAuto();
    };
    await start();
    expect(run().state).toBe("stopped");
    expect(form()).toEqual(["ellipsoid", true]);
    expect(run().pendingRun).toBe("punch");
    expect(backend.held).toBeNull();
    expect(runsSensed()).toEqual([true, false]);
    await resumeAuto();
    await (autoLoop() ?? Promise.resolve());
    expect(run().state).toBe("done");
    expect(run().pendingRun).toBeNull();
    expect(runsSensed()).toEqual([true, false, true]);
    expect(form()).toEqual(["ellipsoid", true]);
  });

  it("Stop in the check after the restore: the run stays owed, and Resume makes it with them", async () => {
    let restored = false;
    sensedWin(() => {
      if (!restored) return;
      restored = false;
      stopAuto();
    });
    backend.onRestore = () => {
      backend.onRestore = null;
      restored = true;
    };
    await start();
    expect(run().state).toBe("stopped");
    expect(form()).toEqual(["ellipsoid", true]);
    expect(run().pendingRun).toBe("punch");
    expect(backend.held).toBeNull();
    expect(names()[names().length - 1]).toBe("mark");
    await resumeAuto();
    await (autoLoop() ?? Promise.resolve());
    expect(run().state).toBe("done");
    expect(run().pendingRun).toBeNull();
    expect(runsSensed()).toEqual([true, false, true]);
  });

  it("Stop for good while their outputs are being put back: the report says the run was owed", async () => {
    sensedWin();
    backend.onRestore = () => {
      backend.onRestore = null;
      void endAuto();
    };
    await start();
    await vi.waitFor(() => expect(run().state).toBe("done"));
    expect(run()).toMatchObject({ appReport: "stopped", pendingRun: "punch" });
    expect(run().ended).toContain("A change's run had not finished (punch on)");
    expect(backend.held).toBeNull();
  });
});

// ---------------------------------------------------------------- the checks compared

describe("sameChecks: the stage's checks read exactly as before", () => {
  const check = (leftover: number, extra: Partial<AgentStep> = {}): AgentStep => ({
    id: `s${leftover}`,
    name: "assess_stage",
    args: { stage: "punch" },
    status: "done",
    result: JSON.stringify({ punch: { leftover_at_nodes: leftover, verdict: leftover ? "needs attention: missed at nodes" : "pass" } }),
    ...extra,
  });

  it("is true for the same checks with the same results, whatever their ids", () => {
    expect(sameChecks("punch", [check(2)], [{ ...check(2), id: "later" }])).toBe(true);
  });

  it("is false when a number differs, a check failed, one is missing, or there are none", () => {
    expect(sameChecks("punch", [check(2)], [check(3)])).toBe(false);
    expect(sameChecks("punch", [check(2)], [check(2, { status: "error" })])).toBe(false);
    expect(sameChecks("punch", [check(2)], [])).toBe(false);
    expect(sameChecks("punch", [], [])).toBe(false);
    expect(sameChecks("punch", [check(2)], [check(2, { args: { stage: "rings" } })])).toBe(false);
  });

  it("takes no account of the ring verdict's mark of its output, which counts the console's runs", () => {
    const rings = (runs: number, left: number): AgentStep => ({
      id: `r${runs}`,
      name: "assess_stage",
      args: { stage: "rings" },
      status: "done",
      result: JSON.stringify({ rings: { max_ring_left: left, max_ring_dent: 0 } }),
      outcomes: [{ check: "rings", kind: "attention", reasons: ["ring left"], dataProblems: [], words: "needs attention", ringOutput: { dataset: "d", written: 10, runs } }],
    });
    expect(sameChecks("rings", [rings(1, 0.3)], [rings(2, 0.3)])).toBe(true);
    expect(sameChecks("rings", [rings(1, 0.3)], [rings(2, 0.4)])).toBe(false);
  });

  it("compares the whole result where the model read it fitted", () => {
    const whole = (n: number) => check(2, { full: JSON.stringify({ punch: { leftover_at_nodes: 2, leftover_bragg_tails: n } }) });
    expect(sameChecks("punch", [whole(1)], [whole(1)])).toBe(true);
    expect(sameChecks("punch", [whole(1)], [whole(2)])).toBe(false);
  });
});


describe("the user owns edits made during a fix", () => {
  const fixRow = () => activityNow()!.rows.find((r) => r.title.startsWith("Fix the Bragg punch, first of "))!;
  const settings = () => decisions().filter((d) => d.kind === "setting" && d.action === "apply");

  const editDuringFix = async (edit: (round: number) => void, expected = ["", "6"]) => {
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    model.respond = (phase, round) => {
      if (phase.kind !== "fix" || phase.stage !== "punch") return say("Done.");
      edit(round);
      return fixWith("bragg-node-audit", { punchMinSig: 6 })(round);
    };
    await start({ fixesPerStage: 1 });
    expect(runsWith()).toEqual(expected);
    return fixRow().line;
  };

  it.each(["", "0.3"])("reports only the net margin edit ending at %j", async (end) => {
    const line = await editDuringFix((round) => {
      if (round === 0) usePipelineStore.getState().patch({ punchMargin: "0.1" });
      if (round === 2) usePipelineStore.getState().patch({ punchMargin: end });
    });
    if (end) expect(line).toContain("You changed Punch margin 0.02 → 0.3 meanwhile: it stands");
    else {
      expect(line).not.toContain("meanwhile: it stands");
      expect(line).not.toContain("judged with your change in place");
    }
  });

  it.each([["", "5"], ["8", "8"]])("reports an override of auto's 6 ending at %j", async (end, shown) => {
    const line = await editDuringFix((round) => {
      if (round !== 2) return;
      usePipelineStore.getState().patch({ punchMinSig: "7" });
      usePipelineStore.getState().patch({ punchMinSig: end });
    }, [""]);
    expect(line).toContain(`You changed Punch min σ 6 → ${shown} meanwhile: it stands`);
  });

  it.each([
    [{ ringGlobalSubtraction: "diagnose_only" }, "mean → diagnose_only"],
    [{ pdfQMax: "." }, "4.1 → ."],
    [{ punchSearchFloor: "  " }, "30 → 27"],
  ] as const)("shows the form value or its cleared default for %j", async (edit, shown) => {
    usePipelineStore.getState().patch({ ringModel: "global_v2", ringGlobalSubtraction: "mean", pdfQMax: "4.1", punchSearchFloor: "30" });
    const line = await editDuringFix((round) => {
      if (round === 1) usePipelineStore.getState().patch(edit);
    });
    expect(line).toContain(`${shown} meanwhile: it stands`);
  });

  it("omits an unused modulation width with no wave vector", async () => {
    const line = await editDuringFix((round) => {
      if (round === 1) usePipelineStore.getState().patch({ modulationHalfWidth: "0.04" });
    });
    expect(line).not.toContain("You changed");
    expect(line).not.toContain("judged with your change in place");
    expect(settings().map((d) => Object.keys(d.after))).toEqual([["punchMinSig"]]);
    undoAutoRun();
    expect(usePipelineStore.getState().modulationHalfWidth).toBe("0.04");
  });

  it.each(["user", "auto"])("uses the settings' displayed defaults when cleared by %s", async (who) => {
    usePipelineStore.getState().patch({ pdfQMax: "4.1", flattenIon: "Mn2+", punchFootprint: "profile", punchSearchMaxWidth: "2", edgeTrim: "2", modulationK: "none" });
    const clear = who === "auto" ? writeAutoSettings : usePipelineStore.getState().patch;
    await editDuringFix((round) => {
      if (round === 1) clear({ pdfQMax: "", pdfQMin: "", symmetryLaue: "", flattenIon: "", punchFootprint: "", punchSearchMaxWidth: "", edgeTrim: "", modulationK: "" });
    });
    const changes = who === "auto" ? settings().map((d) => ({ title: d.title, ...d.shown })) : run().fixEdits![0].changes;
    expect(Object.fromEntries(changes.map((c) => [c.title, [c.from, c.to]]))).toMatchObject({
      pdfQMax: ["4.1", "full"], pdfQMin: ["0.25", "0"], "Laue class": ["4/mmm", "none"],
      "Magnetic ion": ["Mn2+", "none"], "Punch footprint": ["profile", "own"],
      "Edge trim": ["2", "1"], Modulation: ["none", "default"], "Punch search width ×Bragg": ["2", "0"],
    });
  });

  it("keeps an edit through mixed automatic writes and attributes only actual changes", async () => {
    const line = await editDuringFix((round) => {
      if (round === 0) usePipelineStore.getState().patch({ punchMargin: "0.3" });
      if (round === 1) writeAutoSettings({ punchMargin: "0.1", punchSearchFloor: "30" });
      if (round === 2) {
        expect(usePipelineStore.getState().punchMargin).toBe("0.3");
        writeAutoSettings({ punchMargin: "0.3" });
        usePipelineStore.getState().patch({ punchSearchFloor: "31" });
      }
    });
    expect(line).toContain("You changed Punch margin");
    expect(run().fixEdits![0].changes.map((c) => [c.from, c.to])).toEqual([["30", "31"], ["0.02", "0.3"]]);
    expect(settings().map((d) => Object.keys(d.after))).toEqual([["punchSearchFloor"], ["punchMinSig"]]);
  });

  it("does not attach edits from a stopped context load to the preceding fix", async () => {
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    model.respond = (phase, round) => phase.kind === "fix" ? fixWith("bragg-node-audit", { punchMinSig: 6 })(round) : say("Done.");
    await startAuto({ ctx: CTX, settings: SCRIPTED, now: clock.now, loadContext: async (dataset) => {
      if (run().plan.find((r) => r.id === "punch")?.tries === 2) {
        usePipelineStore.getState().patch({ punchMargin: "0.3" });
        stopAuto();
      }
      return (await loadPipelineContext(dataset)).context;
    } });
    await autoLoop();
    expect(run().state).toBe("stopped");
    expect(usePipelineStore.getState().punchMargin).toBe("0.3");
    expect(fixRow().line).not.toContain("meanwhile");
    expect(run().fixEdits ?? []).toEqual([]);
  });

  it.each([{ punchFootprint: "tail" }, { punchMargin: "0.3" }, { pdfQMax: "4.1" }])("puts back only the worse fix beside %j, and runs matching outputs", async (edit) => {
    worseFix();
    const respond = model.respond;
    let edited = false;
    model.respond = (phase, round, request) => {
      if (phase.kind === "fix" && round === 1 && !edited) {
        edited = true;
        usePipelineStore.getState().patch(edit);
      }
      return respond(phase, round, request);
    };
    await start();
    expect(usePipelineStore.getState()).toMatchObject(edit);
    expect(outputs.ranWith).toMatchObject(edit);
    expect(settings().map((d) => Object.keys(d.after))).toEqual([["punchMinSig"]]);
    expect(runsWith()).toEqual(["", "4", ""]);
    expect(fixRow().line).toContain("meanwhile: it stands");
    expect(fixRow().line).toContain("judged with your change in place");
  });

  it("keeps the user's change out of Undo auto changes and the report digest", async () => {
    outputs.tweak = (stage, e, w) => stage === "rings" ? cleanRings(e) : stage === "punch" && w.punchMinSig === "6" ? cleanPunch(e) : e;
    model.respond = (phase, round) => {
      if (phase.kind !== "fix") return say("Done.");
      if (round === 1) usePipelineStore.getState().patch({ punchFootprint: "tail" });
      return fixWith("bragg-node-audit", { punchMinSig: 6 })(round);
    };
    await start();
    expect(fixRow().line).toContain("You changed Punch footprint own → tail meanwhile: it stands");
    const report = model.sent.find((r) => phaseOf(r.messages).kind === "report")!;
    const digest = report.messages.map((m) => String(m.content)).join("\n").split("\n").find((l) => l.startsWith("- in this auto run"))!;
    expect(reportDecisions(CTX.dataset.id).filter((d) => d.by === "auto mode").map((d) => d.decision).join("\n")).not.toContain("footprint");
    expect(digest).not.toContain("applied punchFootprint");
    expect(digest).toContain("applied punchMinSig 5 → 6");
    expect(undoAutoRun()).toBe(1);
    expect(usePipelineStore.getState()).toMatchObject({ punchFootprint: "tail", punchMinSig: "" });
  });

  it("adopts no change and starts no run for a user edit alone", async () => {
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    model.respond = (phase, round) => {
      if (phase.kind === "fix" && round === 0) usePipelineStore.getState().patch({ punchMargin: "0.3" });
      return say("No change.");
    };
    await start();
    expect(pipeline.runs).toHaveLength(1);
    expect(settings()).toEqual([]);
    expect(fixRow().line).toContain("No change adopted");
    expect(fixRow().line).not.toContain("judged with your change in place");
  });

  it.each(["before", "between", "after", "away and back", "by hand"])("keeps the user's edit to the same field: %s", async (when) => {
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    model.respond = (phase, round) => {
      if (phase.kind !== "fix") return say("Done.");
      if (round === 0) return call("read_skill", { name: "bragg-node-audit" });
      if (round === 1) {
        if (when === "before") usePipelineStore.getState().patch({ punchMinSig: "7" });
        return call("update_settings", { changes: { punchMinSig: 6 } });
      }
      if (round === 2) {
        if (when === "between") {
          usePipelineStore.getState().patch({ punchMinSig: "7" });
          return call("update_settings", { changes: { punchMinSig: 8 } });
        }
        if (when === "after") usePipelineStore.getState().patch({ punchMinSig: "7" });
        if (when === "away and back") {
          usePipelineStore.getState().patch({ punchMinSig: "7" });
          usePipelineStore.getState().patch({ punchMinSig: "6" });
        }
        if (when === "by hand") usePipelineStore.getState().patch({ punchMinSig: "" });
      }
      return say("Done.");
    };
    await start({ fixesPerStage: 1 });
    expect(settings().map((d) => d.after)).toEqual(when === "before" ? [] : [{ punchMinSig: "6" }]);
    expect(runsWith()).toEqual([""]);
    if (when === "before" || when === "between") {
      expect(usePipelineStore.getState().punchMinSig).toBe("7");
      const calls = run().steps.filter((s) => s.name === "update_settings");
      expect(calls.map((s) => s.status)).toEqual(when === "before" ? ["error"] : ["done", "error"]);
    }
    undoAutoRun();
    expect(usePipelineStore.getState().punchMinSig).toBe(when === "away and back" ? "6" : when === "by hand" ? "" : "7");
  });

  it.each(["stopped", "failed", "limited"])("records only actual auto writes when a reply is %s; Resume preserves the user", async (ending) => {
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    let ended = false;
    model.respond = (phase, round) => {
      if (phase.kind !== "fix") return say("Done.");
      if (ending === "limited" && round === 2) return call("update_settings", { changes: { punchMinSig: 8 } });
      if (ended) return say("Done.");
      if (round === (ending === "limited" ? 1 : 2)) {
        usePipelineStore.getState().patch({ punchMargin: "0.3" });
        ended = true;
        if (ending === "stopped") stopAuto();
        if (ending === "failed") throw new Error("synthetic reply failed");
      }
      return fixWith("bragg-node-audit", { punchMinSig: 6 })(round);
    };
    await start(ending === "limited" ? { fixRounds: 2, fixesPerStage: 1 } : {});
    if (ending === "limited") {
      expect(fixRow().detail.join(" ")).toContain("Stopped after 2 rounds of tool calls");
      expect(usePipelineStore.getState().punchMinSig).toBe("6");
    }
    expect(ended).toBe(true);
    expect(fixRow().line).toContain("meanwhile: it stands");
    expect(settings().map((d) => Object.keys(d.after))).toEqual([["punchMinSig"]]);
    if (ending !== "limited") {
      await resumeAuto();
      await (autoLoop() ?? Promise.resolve());
      expect(outputs.ranWith.punchMargin).toBe("0.3");
    }
    undoAutoRun();
    expect(usePipelineStore.getState().punchMargin).toBe("0.3");
  });

  it("runs from the user's earlier changed stage when a fix adopts a change", async () => {
    await editDuringFix((round) => {
      if (round === 1) usePipelineStore.getState().patch({ ringGlobalMinSnr: "6" });
    });
    expect(run().steps.filter((s) => s.name === "run_pipeline")[1].args).toEqual({ from_stage: "rings" });
    expect(settings().map((d) => Object.keys(d.after))).toEqual([["punchMinSig"]]);
  });

  it("attributes setSensed at its write, even if a user edits synchronously afterwards", async () => {
    api.fetchBraggSense.mockImplementation(async (id: string) => braggSense(id));
    const unsubscribe = usePipelineStore.subscribe((s, prev) => {
      if (s.punchFootprint === "ellipsoid" && prev.punchFootprint !== "ellipsoid") s.patch({ pdfQMax: "4.1" });
    });
    try {
      await start({ fixesPerStage: 1 });
      expect(settings().some((d) => "pdfQMax" in d.after)).toBe(false);
      undoAutoRun();
      expect(usePipelineStore.getState().pdfQMax).toBe("4.1");
    } finally { unsubscribe(); }
  });

  it.each([1, 2])("attributes tune_pipeline's adopted trial only (best %s)", async (best) => {
    api.fetchDataset.mockResolvedValue(CTX.dataset);
    api.fetchBraggSense.mockImplementationOnce(async (id: string) => {
      usePipelineStore.getState().patch({ punchSearchFloor: "31" });
      return braggSenseKeeping(id);
    });
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    stream.complete.mockImplementationOnce(async () => {
      usePipelineStore.getState().patch({ punchMargin: "0.3" });
      return '{"candidates": [{"changes": {"punchMinSig": 6, "punchSearchFloor": 30}}]}';
    }).mockResolvedValueOnce(JSON.stringify({ best, why: "synthetic" }));
    model.respond = (phase, round) => phase.kind !== "fix" ? say("Done.") : round === 0 ? call("read_skill", { name: "bragg-node-audit" }) : round === 1 ? call("tune_pipeline", { stages: ["punch"], trials_per_stage: 2 }) : say("Done.");
    await start({ fixesPerStage: 1 });
    expect(run().state).toBe("done");
    expect(run().steps.find((s) => s.name === "tune_pipeline")?.status, run().steps.find((s) => s.name === "tune_pipeline")?.summary).toBe("done");
    expect(settings().map((d) => Object.keys(d.after))).toEqual(best === 1 ? [] : [["punchMinSig"]]);
    expect(usePipelineStore.getState().punchSearchFloor).toBe("31");
    expect(run().steps.filter((s) => s.name === "run_pipeline")).toHaveLength(best === 1 ? 1 : 2);
    expect(fixRow().line).toContain("meanwhile: it stands");
    undoAutoRun();
    expect(usePipelineStore.getState()).toMatchObject({ punchMargin: "0.3", punchMinSig: "" });
  });

  it("reports no tuning changes after the user picks tail during judging", async () => {
    api.fetchDataset.mockResolvedValue(CTX.dataset);
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    stream.complete.mockResolvedValueOnce('{"candidates": [{"changes": {"punchFootprint": "ellipsoid", "punchMinSig": 6}}]}')
      .mockImplementationOnce(async () => {
        usePipelineStore.getState().patch({ punchFootprint: "tail" });
        return '{"best": 2, "why": "synthetic"}';
      });
    model.respond = (phase, round) => phase.kind !== "fix" ? say("Done.") : round === 0 ? call("read_skill", { name: "bragg-node-audit" }) : round === 1 ? call("tune_pipeline", { stages: ["punch"], trials_per_stage: 2 }) : say("Done.");
    await start({ fixesPerStage: 1 });
    const result = JSON.parse(run().steps.find((s) => s.name === "tune_pipeline")!.result!);
    expect(result.stages[0].changes).toEqual({});
    expect(result.stages[0].why).toContain("punchFootprint stays at tail: the user picked it, and auto mode leaves it alone.");
    expect(usePipelineStore.getState().punchFootprint).toBe("tail");
  });

  it("Undo auto changes unwinds both fixes, or the first after an individual Undo", async () => {
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    let fixes = 0;
    model.respond = (phase, round) => {
      if (phase.kind !== "fix" || phase.stage !== "punch") return say("Done.");
      if (!round) fixes++;
      return fixWith("bragg-node-audit", { punchMinSig: fixes === 1 ? 6 : 8 })(round);
    };
    await start({ fixesPerStage: 2 });
    expect(runsWith()).toEqual(["", "6", "8"]);
    const saved = readDecisions(JSON.parse(JSON.stringify(useDecisionStore.getState())));
    expect(undoAutoRun()).toBe(2);
    expect(usePipelineStore.getState().punchMinSig).toBe("");
    writeAutoSettings({ punchMinSig: "8" });
    restoreDecisions(saved);
    expect(undoDecision(settings()[1])).toBe(true);
    expect(undoAutoRun()).toBe(1);
    expect(usePipelineStore.getState().punchMinSig).toBe("");
  });

  it("runs with the final threshold after tuning adopted 6 and the same reply set 5", async () => {
    usePipelineStore.getState().patch({ punchMinSig: "5" });
    api.fetchDataset.mockResolvedValue(CTX.dataset);
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    stream.complete.mockResolvedValueOnce('{"candidates":[{"changes":{"punchMinSig":6}}]}').mockResolvedValueOnce('{"best":2}');
    model.respond = (phase, round) => {
      if (phase.kind !== "fix" || phase.stage !== "punch") return say("Done.");
      if (round === 1) return call("tune_pipeline", { stages: ["punch"], trials_per_stage: 2 });
      if (round === 2) return call("update_settings", { changes: { punchMinSig: 5 } });
      return fixWith("bragg-node-audit", null)(round);
    };
    await start({ fixesPerStage: 1 });
    expect(settings().map((d) => d.after.punchMinSig)).toEqual(["6", "5"]);
    expect(usePipelineStore.getState().punchMinSig).toBe("5");
    expect(runsWith().slice(-1)).toEqual(["5"]);
  });

  it("keeps ownership after saving and restoring decisions", async () => {
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    model.respond = (phase, round) => phase.kind === "fix" ? fixWith("bragg-node-audit", { punchMinSig: 6 })(round) : say("Done.");
    await start({ fixesPerStage: 1 });
    usePipelineStore.getState().patch({ punchMinSig: "7" });
    usePipelineStore.getState().patch({ punchMinSig: "6" });
    restoreDecisions(readDecisions(JSON.parse(JSON.stringify(useDecisionStore.getState()))));
    expect(undoAutoRun()).toBe(0);
    expect(usePipelineStore.getState().punchMinSig).toBe("6");
  });

  it.each([true, false])("leaves a preselected tail alone, with other changes = %s", async (mixed) => {
    usePipelineStore.getState().patch({ punchFootprint: "tail" });
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    model.respond = (phase, round) => phase.kind === "fix" ? fixWith("bragg-node-audit", { punchFootprint: "own", ...(mixed ? { punchMinSig: 6 } : {}) })(round) : say("Done.");
    await start({ fixesPerStage: 1 });
    expect(usePipelineStore.getState().punchFootprint).toBe("tail");
    expect(usePipelineStore.getState().punchMinSig).toBe(mixed ? "6" : "");
    expect(JSON.stringify(model.sent)).toContain("punchFootprint stays at tail: the user picked it, and auto mode leaves it alone.");
    const step = run().steps.find((s) => s.name === "update_settings")!;
    expect(step.status).toBe(mixed ? "done" : "error");
  });
});


describe("auto's own tail can be replaced", () => {
  it.each(["one reply", "next fix", "Stop and Resume"])("update_settings replaces auto's tail in %s", async (when) => {
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    let fixes = 0, stoppedOnce = false;
    model.respond = (phase, round) => {
      if (phase.kind !== "fix" || phase.stage !== "punch") return say("Done.");
      if (round === 0) { fixes += 1; return call("read_skill", { name: "bragg-node-audit" }); }
      if (round === 1) return call("update_settings", { changes: { punchFootprint: fixes === 1 ? "tail" : "own" } });
      if (round === 2 && fixes === 1) {
        if (when === "one reply") return call("update_settings", { changes: { punchFootprint: "own" } });
        if (when === "Stop and Resume" && !stoppedOnce) { stoppedOnce = true; stopAuto(); }
      }
      return say("Done.");
    };
    await start({ fixesPerStage: when === "one reply" ? 1 : 2 });
    if (when === "Stop and Resume") { await resumeAuto(); await (autoLoop() ?? Promise.resolve()); }
    const steps = run().steps.filter((s) => s.name === "update_settings");
    expect(steps.map((s) => s.status)).toEqual(when === "Stop and Resume" ? ["done"] : ["done", "done"]);
    expect(usePipelineStore.getState().punchFootprint).toBe("");
    expect(JSON.stringify(model.sent)).not.toContain("punchFootprint stays at tail: the user picked it, and auto mode leaves it alone.");
    if (when === "one reply") {
      // An earlier run's auto provenance cannot override this run's starting form.
      writeAutoSettings({ punchFootprint: "tail" });
      await start({ fixesPerStage: 1 });
      expect(usePipelineStore.getState().punchFootprint).toBe("tail");
      expect(run().steps.find((s) => s.name === "update_settings")?.status).toBe("error");
    }

  });
});


it("another dataset's edit during a reply neither supersedes nor reports this fix", async () => {
  useDatasetStore.getState().setDataset(CTX.dataset.id);
  outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
  model.respond = (phase, round) => {
    if (phase.kind !== "fix") return say("Done.");
    if (round === 0) return call("read_skill", { name: "bragg-node-audit" });
    if (round === 1) return call("update_settings", { changes: { punchMinSig: 6 } });
    if (round === 2) {
      useDatasetStore.getState().setDataset("another-synthetic-dataset");
      usePipelineStore.getState().patch({ punchMinSig: "7" });
      usePipelineStore.getState().patch({ punchMinSig: "6" });
      useDatasetStore.getState().setDataset(CTX.dataset.id);
    }
    return say("Done.");
  };
  try {
    await start({ fixesPerStage: 1 });
    const d = decisions().find((d) => d.after.punchMinSig === "6")!;
    expect(d.superseded).toEqual([]);
    expect(run().fixEdits ?? []).toEqual([]);
    expect(undoAutoRun()).toBe(1);
    expect(usePipelineStore.getState().punchMinSig).toBe("");
  } finally { useDatasetStore.getState().resetDataset(); }
});


describe("auto writes while viewing another dataset", () => {
  it.each(["undo", "before logging", "after logging", "other dataset"])("keeps the run's decision and ownership: %s", async (edit) => {
    useDatasetStore.getState().setDataset(CTX.dataset.id);
    // Unequal counters make sampling the selected dataset's history detectable.
    usePipelineStore.getState().patch({ punchMinSig: "7" });
    usePipelineStore.getState().patch({ punchMinSig: "" });
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    const takeOver = () => {
      usePipelineStore.getState().patch({ punchMinSig: "7" });
      usePipelineStore.getState().patch({ punchMinSig: "6" });
    };
    model.respond = (phase, round) => {
      if (phase.kind !== "fix" || phase.stage !== "punch") return say("Done.");
      if (round === 0) {
        useDatasetStore.getState().setDataset("demo~viewed");
        return call("read_skill", { name: "bragg-node-audit" });
      }
      if (round === 1) return call("update_settings", { changes: { punchMinSig: 6 } });
      if (round === 2 && edit === "before logging") useDatasetStore.getState().setDataset(CTX.dataset.id);
      if (round === 2 && (edit === "before logging" || edit === "other dataset")) takeOver();
      return say("Done.");
    };
    try {
      await start({ fixesPerStage: 1 });
      const d = decisions().find((d) => d.kind === "setting" && d.after.punchMinSig === "6");
      expect(d).toBeDefined();
      expect(useDecisionStore.getState().proposals.find((p) => p.id === d!.proposal)?.dataset).toBe(CTX.dataset.id);
      expect(pipeline.runs).toHaveLength(edit === "before logging" ? 1 : 2);
      useDatasetStore.getState().setDataset(CTX.dataset.id);
      if (edit === "after logging") takeOver();
      const taken = edit === "before logging" || edit === "after logging";
      expect(decisions().find((x) => x.id === d!.id)?.superseded).toEqual(taken ? ["punchMinSig"] : []);
      expect(undoAutoRun()).toBe(taken ? 0 : 1);
      expect(usePipelineStore.getState().punchMinSig).toBe(taken ? "6" : "");
      if (edit === "other dataset") expect(run().fixEdits ?? []).toEqual([]);
    } finally { useDatasetStore.getState().resetDataset(); }
  });

  it("sensed writes use the run's user history before they are logged", async () => {
    useDatasetStore.getState().setDataset(CTX.dataset.id);
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : stage === "punch" ? cleanPunch(e) : e;
    api.fetchBraggSense.mockImplementation(async (id: string) => {
      useDatasetStore.getState().setDataset("demo~viewed");
      return braggSense(id);
    });
    let edited = false;
    const off = usePipelineStore.subscribe((s) => {
      if (edited || s.punchFootprint !== "ellipsoid") return;
      edited = true;
      useDatasetStore.getState().setDataset(CTX.dataset.id);
      s.patch({ punchFootprint: "profile" });
      s.patch({ punchFootprint: "ellipsoid" });
    });
    try {
      await start({ fixesPerStage: 1 });
      const d = decisions().find((d) => d.action === "apply" && d.after.punchFootprint === "ellipsoid")!;
      expect(d.superseded).toEqual(["punchFootprint"]);
      expect(useDecisionStore.getState().proposals.find((p) => p.id === d.proposal)?.dataset).toBe(CTX.dataset.id);
      expect(undoAutoRun()).toBe(1); // Only the fit constraints remain auto's.
      expect(usePipelineStore.getState()).toMatchObject({ punchFootprint: "ellipsoid", punchFitUnconstrained: false });
    } finally { off(); useDatasetStore.getState().resetDataset(); }
  });
});

it.each(["round trip", "first visit"])("the next fix can replace auto's tail after a dataset %s", async (visit) => {
  const saved = new Map<string, string>();
  vi.stubGlobal("localStorage", { getItem: (k: string) => saved.get(k) ?? null, setItem: (k: string, v: string) => saved.set(k, v) });
  useDatasetStore.getState().setDataset(CTX.dataset.id);
  const off = rememberConfig();
  outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
  let fixes = 0;
  model.respond = (phase, round) => {
    if (phase.kind !== "fix" || phase.stage !== "punch") return say("Done.");
    if (round === 0) { fixes += 1; return call("read_skill", { name: "bragg-node-audit" }); }
    if (round === 1) return call("update_settings", { changes: { punchFootprint: fixes === 1 ? "tail" : "own" } });
    if (round === 2 && fixes === 1) {
      if (visit === "first visit") useDatasetStore.getState().setDataset(CTX.dataset.id + "-150K-a");
      else {
        useDatasetStore.getState().setDataset("Other-150K-hex");
        useDatasetStore.getState().setDataset(CTX.dataset.id);
      }
    }
    return say("Done.");
  };
  try {
    await start({ fixesPerStage: 2 });
    expect(run().steps.filter((s) => s.name === "update_settings").map((s) => s.status)).toEqual(["done", "done"]);
    expect(settingsOf(CTX.dataset.id).punchFootprint).toBe("");
    expect(JSON.stringify(model.sent)).not.toContain("punchFootprint stays at tail: the user picked it, and auto mode leaves it alone.");
  } finally { off(); useDatasetStore.getState().resetDataset(); vi.unstubAllGlobals(); }
});

it("starts with user-owned tail on every remembered dataset", async () => {
  const memory = new Map<string, string>();
  vi.stubGlobal("localStorage", { getItem: (k: string) => memory.get(k) ?? null, setItem: (k: string, v: string) => memory.set(k, v) });
  const { setDataset, resetDataset } = useDatasetStore.getState();
  setDataset(CTX.dataset.id);
  const stop = rememberConfig();
  try {
    writeAutoSettings({ punchFootprint: "tail" });
    setDataset(CTX.dataset.id + "-150K-a");
    setDataset("Other-60K-a");
    writeAutoSettings({ punchFootprint: "tail" });
    outputs.tweak = (stage, e) => stage === "rings" ? cleanRings(e) : e;
    model.respond = (phase, round) => {
      if (phase.kind !== "fix") return say("Done.");
      if (round === 0) {
        expect(userOwnsTail()).toBe(true);
        setDataset(CTX.dataset.id);
      }
      return fixWith("bragg-node-audit", { punchFootprint: "own" })(round);
    };
    await start({ fixesPerStage: 1 });
    expect(run().steps.find((s) => s.name === "update_settings")?.status).toBe("error");
    expect(usePipelineStore.getState().punchFootprint).toBe("tail");
    setDataset("Other-60K-a");
    expect(userOwnsTail()).toBe(true);
    setDataset(CTX.dataset.id + "-150K-a");
    expect(userOwnsTail()).toBe(true);
  } finally { stop(); resetDataset(); vi.unstubAllGlobals(); }
});

it.each([{ punchCutH: 1, punchCutK: 2, punchCutL: 3 }, { force: true }])("%j does not move a PDF fix earlier or appear as an edit", async (edit) => {
  outputs.tweak = (stage, e) => {
    if (stage === "rings") return cleanRings(e);
    if (stage === "punch") return cleanPunch(e);
    return stage === "pdf" ? { ...e, window_weight_on_unmeasured: 0.05, back_fft_pearson_r_even: 0.5 } : e;
  };
  model.respond = (phase, round) => {
    if (phase.kind !== "fix" || phase.stage !== "pdf") return say("Done.");
    if (round === 1) usePipelineStore.getState().patch(edit);
    return fixWith("delta-pdf-interpretation", { pdfApod: "hann" })(round);
  };
  await start({ fixesPerStage: 1 });
  expect(run().steps.filter((s) => s.name === "run_pipeline")[1]?.args).toEqual({ from_stage: "pdf" });
  expect(run().fixEdits ?? []).toEqual([]);
});

it.each([{ punchCutK: 2 }, { force: true }])("%j still allows a worse fix to be put back", async (edit) => {
  worseFix();
  const respond = model.respond;
  model.respond = (phase, round, request) => {
    if (phase.kind === "fix" && round === 1) usePipelineStore.getState().patch(edit);
    return respond(phase, round, request);
  };
  backend.onRestore = () => usePipelineStore.getState().patch({ punchCutL: 3 });
  await start({ fixesPerStage: 1 });
  expect(backend.calls).toContain("restore");
  expect(runsWith()).toEqual(["", "4"]);
  expect(usePipelineStore.getState()).toMatchObject({ ...edit, punchCutL: 3 });
});
