// Auto mode with another dataset opened while it works: every run, fix, fact
// and Undo is on the settings of the run's own dataset, and the other's form
// stays as its user left it. The values are typed by hand, all different.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { rememberConfig } from "../../state/configMemory";
import { useDatasetStore } from "../../state/datasetStore";
import { captureSession, parseSession, restoreSession } from "../../state/session";
import { configOf, settingsOf, usePipelineStore, type PipelineConfig } from "../../state/pipelineStore";
import { applyOnClick, undoAll, undoDecision } from "../apply/actions";
import { addProposals, clearDecisions, nextProposalNumber, useDecisionStore } from "../apply/decisions";
import { buildProposals } from "../apply/proposals";
import { applyFact, autoLoop, endAuto, resumable, resumeAuto, startAuto, stopAuto, undoAutoRun } from "../auto/controller";
import { readAutoRun, restoreAutoRun, useAutoStore } from "../auto/store";
import { useChatStore } from "../chatStore";
import { clock, CTX, fixWith, freshAuto, model, outputs, pipeline, say, SCRIPTED, scriptedStream } from "./autoHarness";
import { braggSense, braggSenseKeeping, installBackend } from "./syntheticCrystal";

const api = vi.hoisted(() => ({
  startTuningRun: vi.fn(), promoteTrial: vi.fn(), fetchBraggProfile: vi.fn(), fetchConsistencyCheck: vi.fn(),
  fetchDataset: vi.fn(), fetchDpdfFeatures: vi.fn(), fetchDpdfMeta: vi.fn(), fetchDpdfSlice: vi.fn(), fetchMeta: vi.fn(),
  fetchProtectedLabels: vi.fn(), fetchRingDiagnostics: vi.fn(), fetchRingSurvey: vi.fn(), fetchBraggSense: vi.fn(),
  fetchRingIsotropy: vi.fn(), fetchShellFloors: vi.fn(), fetchSlice: vi.fn(), fetchUbCheck: vi.fn(), compareLaueClasses: vi.fn(),
  fetchVolumeCoverage: vi.fn(), fetchVolumeTexture: vi.fn(), setAsideOutputs: vi.fn(), restoreSetAside: vi.fn(), discardSetAside: vi.fn(),
}));
vi.mock("../../api/client", () => api);
const stream = vi.hoisted(() => ({ fn: vi.fn() }));
vi.mock("../provider/client", async (original) => ({ ...(await original<typeof import("../provider/client")>()), streamChat: stream.fn }));
vi.mock("../tune/evaluate", async (importOriginal) => {
  const original = await importOriginal<typeof import("../tune/evaluate")>();
  const { outputs: o } = await import("./autoOutputs");
  return { ...original, evaluateStage: async (...args: Parameters<typeof original.evaluateStage>) => o.tweak(args[0], await original.evaluateStage(...args), o.ranWith) };
});

const A = CTX.dataset.id;
const B = "Other-60K-b";
const TYPED_A: Partial<PipelineConfig> = { symmetryLaue: "4/mmm", pdfQMin: "0.25", pdfQMax: "4.4", punchMinSig: "7", ringSliceAxis: "K" };
const TYPED_B: Partial<PipelineConfig> = { symmetryLaue: "mmm", pdfQMin: "0.5", pdfQMax: "3.1", punchMinSig: "11", punchFootprint: "tail", ringSliceAxis: "L" };
const open = (id: string) => useDatasetStore.getState().setDataset(id);
const live = () => usePipelineStore.getState();
const start = async (limits = {}, ctx = CTX) => {
  await startAuto({ ctx, settings: SCRIPTED, limits, now: clock.now });
  await (autoLoop() ?? Promise.resolve());
};
let stop = () => {};

beforeEach(() => {
  installBackend(api);
  api.setAsideOutputs.mockResolvedValue({ set_aside: false, reason: "", files: [], bytes: 0 });
  api.restoreSetAside.mockResolvedValue({ restored: false, reason: "", files: [] });
  api.discardSetAside.mockResolvedValue({ discarded: false });
  api.fetchBraggSense.mockImplementation(async (id: string) => braggSenseKeeping(id));
  freshAuto();
  stream.fn.mockImplementation(scriptedStream);
  open(B);
  stop = rememberConfig();
  live().patch(TYPED_B);
  open(A);
  live().patch(TYPED_A);
  outputs.tweak = (stage, e) => (stage === "rings" ? { ...e, max_ring_left: 0, max_ring_dent: 0 } : e);
  model.respond = (phase, round) => (phase.kind === "fix" && phase.stage === "punch" ? fixWith("bragg-node-audit", { punchMinSig: 6 })(round) : say("Done."));
});
afterEach(() => {
  stop();
  useDatasetStore.getState().resetDataset();
});

/** The first run on A's typed values, the fix's with its one change; B's form as typed. */
function holdsForBoth(): void {
  expect(pipeline.runs.map((r) => r.with)).toMatchObject([TYPED_A, { ...TYPED_A, punchMinSig: "6" }]);
  expect(settingsOf(B)).toMatchObject(TYPED_B);
  expect(settingsOf(A)).toMatchObject({ ...TYPED_A, punchMinSig: "6" });
}

describe("another sample opened while auto mode works", () => {
  it("nowhere: the reference", async () => {
    await start({ fixesPerStage: 1 });
    holdsForBoth();
  });

  it.each([A, B])("an edit on %s during sensing protects only that field on that dataset", async (edited) => {
    api.fetchBraggSense.mockImplementationOnce(async (id: string) => {
      open(edited);
      live().patch({ punchMinSig: "9" });
      open(B);
      return braggSenseKeeping(id);
    });
    const changes = { punchMinSig: 6, punchMargin: 0.1 };
    model.respond = (phase, round) => phase.kind === "fix" && phase.stage === "punch" ? fixWith("bragg-node-audit", changes)(round) : say("Done.");
    await start({ fixesPerStage: 1 });
    expect(useDatasetStore.getState().datasetId).toBe(B);
    const first = edited === A ? "9" : "7";
    const last = edited === A ? "9" : "6";
    expect(pipeline.runs.map((r) => r.with)).toMatchObject([
      { ...TYPED_A, punchMinSig: first },
      { ...TYPED_A, punchMinSig: last, punchMargin: "0.1" },
    ]);
    expect(settingsOf(A)).toMatchObject({ ...TYPED_A, punchMinSig: last, punchMargin: "0.1" });
    expect(settingsOf(B)).toMatchObject({ ...TYPED_B, punchMinSig: edited === B ? "9" : "11" });
    const step = useAutoStore.getState().run!.steps.find((s) => s.name === "update_settings")!;
    const result = JSON.parse(step.result!);
    expect(result.changed.map((c: { setting: string }) => c.setting)).toEqual(edited === A ? ["punchMargin"] : ["punchMinSig", "punchMargin"]);
    if (edited === A) expect(result.refused).toMatchObject([{ setting: "punchMinSig" }]);
    expect(undoAutoRun()).toBe(edited === A ? 1 : 2);
    expect(settingsOf(A)).toMatchObject({ punchMinSig: first, punchMargin: "" });
  });

  it.each([false, true])("sensing's own change with B open, footprint edited on A = %s", async (edited) => {
    api.fetchBraggSense.mockImplementation(async (id: string) => {
      if (edited) live().patch({ punchFootprint: "profile" });
      open(B);
      return braggSense(id);
    });
    await start({ fixesPerStage: 1 });
    expect(pipeline.runs[0].with).toMatchObject({ ...TYPED_A, punchFootprint: edited ? "profile" : "ellipsoid" });
    expect(settingsOf(B)).toMatchObject(TYPED_B);
  });

  it("during the first run", async () => {
    const off = usePipelineStore.subscribe((s) => { if (s.running) open(B); });
    await start({ fixesPerStage: 1 }).finally(off);
    holdsForBoth();
  });

  it("between a fix's write and its run, edited there", async () => {
    const fix = model.respond;
    model.respond = (phase, round, req) => {
      if (phase.kind === "fix" && round === 2) {
        open(B);
        live().patch({ backfillMethod: "edited-on-b" });
      }
      return fix(phase, round, req);
    };
    await start({ fixesPerStage: 1 });
    holdsForBoth();
    expect(pipeline.runs.map((r) => r.with.backfillMethod)).toEqual(["", ""]);
    expect(settingsOf(B).backfillMethod).toBe("edited-on-b");
  });

  it("an edit on the run's own dataset reaches its next run, from there and back", async () => {
    const fix = model.respond;
    model.respond = (phase, round, req) => {
      if (phase.kind === "fix" && round === 2) {
        open(B);
        open(A);
        live().patch({ ringSliceAxis: "H" });
        open(B);
      }
      return fix(phase, round, req);
    };
    await start({ fixesPerStage: 1 });
    expect(pipeline.runs[1].with).toMatchObject({ ...TYPED_A, punchMinSig: "6", ringSliceAxis: "H" });
    expect(settingsOf(B)).toMatchObject(TYPED_B);
  });

  it("Undo auto changes puts back the run's dataset, B in view and left alone", async () => {
    await start({ fixesPerStage: 1 });
    open(B);
    expect(undoAutoRun()).toBe(1);
    expect(live()).toMatchObject(TYPED_B);
    expect(settingsOf(A)).toMatchObject(TYPED_A);
    open(A);
    expect(live()).toMatchObject(TYPED_A);
  });

  it("Undo all with B in view leaves A's changes alone, and says nothing of them", async () => {
    await start({ fixesPerStage: 1 });
    open(B);
    undoAll();
    expect(settingsOf(A).punchMinSig).toBe("6");
    expect(useDecisionStore.getState().notes).toEqual({});
  });

  it("Undo refuses still where the value really changed since", async () => {
    await start({ fixesPerStage: 1 });
    live().patch({ punchMinSig: "5" });
    open(B);
    const d = useDecisionStore.getState().decisions.find((x) => x.after.punchMinSig === "6")!;
    expect(undoDecision(d)).toBe(false);
    expect(undoAutoRun()).toBe(0);
    expect(settingsOf(A).punchMinSig).toBe("5");
    expect(settingsOf(B)).toMatchObject(TYPED_B);
  });

  // Another temperature of the same sample, first opened while a fix (punchMinSig 6) is on trial.
  const A2 = `${A}-150K-a`;
  const openA2DuringTheFix = () => usePipelineStore.subscribe((s) => { if (s.running && s.punchMinSig === "6") open(A2); });

  it("a temperature first opened during a fix that is put back: both have the values from before it", async () => {
    const clean = outputs.tweak;
    outputs.tweak = (stage, e, ranWith) => (stage === "punch" && ranWith.punchMinSig === "6" ? { ...e, leftover_at_nodes: 3 } : clean(stage, e, ranWith));
    const off = openA2DuringTheFix();
    await start({ fixesPerStage: 1 }).finally(off);
    expect(pipeline.runs.map((r) => r.with.punchMinSig).slice(0, 2)).toEqual(["7", "6"]);
    expect(useDatasetStore.getState().datasetId).toBe(A2);
    expect(settingsOf(A)).toMatchObject(TYPED_A);
    expect(live()).toMatchObject(TYPED_A);
  });

  it("a fix put back asks for the outputs of its own sample's settings, B open and edited meanwhile", async () => {
    const clean = outputs.tweak;
    outputs.tweak = (stage, e, ranWith) => (stage === "punch" && ranWith.punchMinSig === "6" ? { ...e, leftover_at_nodes: 3 } : clean(stage, e, ranWith));
    api.setAsideOutputs.mockClear().mockResolvedValue({ set_aside: true, reason: null, files: ["x.h5"], bytes: 1 });
    // What a server that keeps the outputs of before the fix would answer: they are put back.
    api.restoreSetAside.mockClear().mockImplementation(async () => {
      outputs.ranWith = pipeline.runs[0].with;
      return { restored: true, reason: null, files: ["x.h5"] };
    });
    const off = usePipelineStore.subscribe((s) => {
      if (!s.running || s.punchMinSig !== "6" || useDatasetStore.getState().datasetId !== A) return;
      open(B);
      live().patch({ flatten: false, punchMargin: "0.2" });
    });
    await start({ fixesPerStage: 1 }).finally(off);
    expect(useDatasetStore.getState().datasetId).toBe(B);
    expect(api.setAsideOutputs.mock.calls).toEqual([[A, "punch"]]);
    expect(api.restoreSetAside).toHaveBeenCalledTimes(1);
    const [req] = api.restoreSetAside.mock.calls[0] as [{ dataset_id: string; flatten_enabled: boolean; params: Record<string, unknown> }];
    expect(req).toMatchObject({ dataset_id: A, flatten_enabled: true, params: { punch_min_significance: 7, pdf_q_min: 0.25, pdf_q_max: 4.4 } });
    expect(req.params.punch_margin).not.toBe(0.2);
    // Put back: no second run.
    expect(pipeline.runs.map((r) => r.with.punchMinSig)).toEqual(["7", "6"]);
    expect(settingsOf(A)).toMatchObject(TYPED_A);
    expect(settingsOf(B)).toMatchObject({ ...TYPED_B, flatten: false, punchMargin: "0.2" });
  });

  it("a temperature first opened during a fix that is kept: it has the values from before it, the user's own edit with them", async () => {
    const off = usePipelineStore.subscribe((s) => {
      if (!s.running || s.punchMinSig !== "6" || useDatasetStore.getState().datasetId !== A) return;
      if (s.ringSliceAxis !== "H") return live().patch({ ringSliceAxis: "H" });
      open(A2);
    });
    await start({ fixesPerStage: 1 }).finally(off);
    expect(settingsOf(A)).toMatchObject({ ...TYPED_A, punchMinSig: "6", ringSliceAxis: "H" });
    expect(live()).toMatchObject({ ...TYPED_A, ringSliceAxis: "H" });
  });

  it("a temperature first opened during a fix whose value the user has replaced: it has the user's", async () => {
    const off = usePipelineStore.subscribe((s) => {
      if (!s.running || pipeline.runs.length !== 1 || useDatasetStore.getState().datasetId !== A) return;
      if (s.punchMinSig === "6") return live().patch({ punchMinSig: "8" });
      if (s.punchMinSig === "8") open(A2);
    });
    await start({ fixesPerStage: 1 }).finally(off);
    expect(live()).toMatchObject({ ...TYPED_A, punchMinSig: "8" });
    expect(settingsOf(A).punchMinSig).toBe("8");
  });

  it("a temperature first opened after a fix was kept copies the form as it stands", async () => {
    await start({ fixesPerStage: 1 });
    open(A2);
    expect(live()).toMatchObject({ ...TYPED_A, punchMinSig: "6" });
  });

  it("the other sample's form does not dismiss a fact the run waits for", async () => {
    live().patch({ symmetryLaue: "" });
    const meta = api.fetchMeta.getMockImplementation()!;
    api.fetchMeta.mockImplementation(async (id: string) => ({ ...(await meta(id)), ...(id.endsWith(".raw") ? { symmetry: null, symmetry_ops: null } : {}) }));
    await start();
    const pause = useAutoStore.getState().run!.pause;
    expect(pause).toMatchObject({ kind: "fact" });
    const card = () => useDecisionStore.getState().proposals.find((p) => pause?.kind === "fact" && p.id === pause.proposal);
    open(B);
    live().patch({ symmetryLaue: "6/mmm" });
    expect(card()?.status).toBe("open");
    expect(useAutoStore.getState().run!.state).toBe("paused");
  });

  it("the sensed settings that did better than the defaults are set again, B open since the sensing", async () => {
    api.fetchBraggSense.mockImplementation(async (id: string) => {
      open(B);
      return braggSense(id);
    });
    const clean = outputs.tweak;
    outputs.tweak = (stage, e, ranWith) => (stage === "punch" ? { ...e, leftover_at_nodes: ranWith.punchFootprint === "ellipsoid" ? 1 : 3 } : clean(stage, e, ranWith));
    model.respond = (phase, round) => (phase.kind === "fix" ? fixWith("bragg-node-audit", null)(round) : say("Done."));
    await start({ fixesPerStage: 1 });
    expect(pipeline.runs.map((r) => r.with.punchFootprint).slice(0, 3)).toEqual(["ellipsoid", "", "ellipsoid"]);
    expect(settingsOf(A)).toMatchObject({ ...TYPED_A, punchFootprint: "ellipsoid" });
    expect(settingsOf(B)).toMatchObject(TYPED_B);
  });

  it("a fact the run asks shows its own sample's value, B open since the sensing", async () => {
    live().patch({ symmetryLaue: "" });
    const meta = api.fetchMeta.getMockImplementation()!;
    api.fetchMeta.mockImplementation(async (id: string) => ({ ...(await meta(id)), ...(id.endsWith(".raw") ? { symmetry: null, symmetry_ops: null } : {}) }));
    api.fetchBraggSense.mockImplementation(async (id: string) => {
      open(B);
      return braggSenseKeeping(id);
    });
    await start();
    const pause = useAutoStore.getState().run!.pause;
    const card = useDecisionStore.getState().proposals.find((p) => pause?.kind === "fact" && p.id === pause.proposal);
    expect(card).toMatchObject({ dataset: A, status: "open", from: { symmetryLaue: "" } });
  });

  // A class counts only with the symmetry average on.
  it.each([
    [true, false, "calls for a new run"],
    [false, true, "calls for none"],
  ])("a class answered after the run, the average on: %s here, %s on B, which is open: %s", async (here, there) => {
    live().patch({ symmetryLaue: "mmm", symmetryAverageEnabled: here });
    open(B);
    live().patch({ symmetryAverageEnabled: there });
    open(A);
    model.respond = (phase, round) => (phase.kind === "fix" && phase.stage === "punch" ? fixWith("bragg-node-audit", { symmetryLaue: "4/mmm" })(round) : say("Done."));
    await start({ fixesPerStage: 1 });
    const { run } = useAutoStore.getState();
    expect(run!.pause).toMatchObject({ kind: "fact" });
    expect(run!.plan.find((r) => r.id === "run")!.status).toBe("done");
    expect(pipeline.runs.map((r) => r.with.symmetryLaue)).toEqual(["mmm"]);
    open(B);
    await applyFact({ isTrusted: true });
    await (autoLoop() ?? Promise.resolve());
    expect(useAutoStore.getState().run!.facts.map((f) => f.status)).toEqual(["applied"]);
    expect(settingsOf(A)).toMatchObject({ symmetryLaue: "4/mmm", symmetryAverageEnabled: here });
    expect(pipeline.runs.map((r) => r.with.symmetryLaue)).toEqual(here ? ["mmm", "4/mmm"] : ["mmm"]);
    expect(settingsOf(B)).toMatchObject({ ...TYPED_B, symmetryAverageEnabled: there });
  });

  // A session saved in the first run and loaded later: the run's record alone, no run under way.
  const other = { ...CTX.dataset, id: B, stem: B } as typeof CTX.dataset;
  const loaded = async (initial = TYPED_A, fixesPerStage = 1) => {
    let saved = "";
    const off = usePipelineStore.subscribe((s) => { if (s.running && !saved) saved = JSON.stringify(useAutoStore.getState().run); });
    await start({ fixesPerStage }).finally(off);
    live().patch(initial);
    pipeline.runs = [];
    restoreAutoRun(readAutoRun(JSON.parse(saved), { fromFile: false }));
    expect(useAutoStore.getState().run).toMatchObject({ state: "stopped", dataset: A });
    open(B);
  };

  it.each([false, true])("keeps the user's value through saved Resume and retries, replacement approved = %s", async (approved) => {
    const edited = { ...TYPED_A, punchMinSig: "9" };
    api.fetchBraggSense.mockImplementationOnce(async (id: string) => {
      live().patch(edited);
      return braggSenseKeeping(id);
    });
    await loaded(edited, 2);
    if (approved) {
      open(A);
      const [card] = buildProposals({ turn: 1, steps: [], answer: "Try punchMinSig 8.", config: live(), dataset: A, firstId: nextProposalNumber() });
      addProposals([card]);
      await applyOnClick(card, CTX, { isTrusted: true });
      expect(live().punchMinSig).toBe("8");
      open(B);
    }
    await resumeAuto({ ctx: CTX, settings: SCRIPTED, now: clock.now });
    const attempts = useAutoStore.getState().run!.steps.filter((s) => s.name === "update_settings");
    expect(attempts.map((s) => s.status)).toEqual(["error", "error"]);
    const kept = approved ? "8" : "9";
    expect(pipeline.runs.map((r) => r.with.punchMinSig)).toEqual([kept]);
    expect(settingsOf(A)).toMatchObject({ ...edited, punchMinSig: kept });
    expect(undoAutoRun()).toBe(0);
    await start({ fixesPerStage: 1 });
    expect(settingsOf(A).punchMinSig).toBe("6");
  });

  it("Resume after a saved session is loaded, with B open, goes on with the run's own dataset", async () => {
    await loaded();
    const ctx = { dataset: other, datasets: [other, CTX.dataset] };
    expect(resumable(ctx)).toBe(true);
    api.fetchBraggSense.mockClear();
    await resumeAuto({ ctx, settings: SCRIPTED, now: clock.now });
    expect(useAutoStore.getState().run!.state).toBe("done");
    expect(useAutoStore.getState().work!.id).toBe(A);
    holdsForBoth();
  });

  it("Resume after a saved session is loaded, the run's dataset not there: refused, nothing run or changed", async () => {
    await loaded();
    const ctx = { dataset: other, datasets: [other] };
    expect(resumable(ctx)).toBe(false);
    await expect(resumeAuto({ ctx, settings: SCRIPTED, now: clock.now })).rejects.toThrow("resume needs the dataset after a reload");
    expect(useAutoStore.getState().run!.state).toBe("stopped");
    expect(pipeline.runs).toEqual([]);
    expect(settingsOf(B)).toMatchObject(TYPED_B);
  });

  // The page still holds a run that was paused, and a saved session with another sample's unfinished run is loaded over it.
  const savedDuringTheFirstRun = async (ctx: typeof CTX) => {
    let saved = "";
    const off = usePipelineStore.subscribe((s) => { if (s.running && !saved) saved = JSON.stringify(useAutoStore.getState().run); });
    await start({ fixesPerStage: 1 }, ctx).finally(off);
    return readAutoRun(JSON.parse(saved), { fromFile: true });
  };
  const pausedDuringTheFirstRun = async (ctx: typeof CTX) => {
    const off = usePipelineStore.subscribe((s) => { if (s.running && useAutoStore.getState().run?.state === "running") stopAuto(); });
    await start({ fixesPerStage: 1 }, ctx).finally(off);
    expect(useAutoStore.getState().run!.state).toBe("stopped");
  };
  const ofB = { dataset: other, datasets: [other, CTX.dataset] };
  it.each([
    ["B's over A's", ofB, CTX, TYPED_B],
    ["A's over B's", CTX, ofB, TYPED_A],
  ])("Resume after a saved session is loaded over a paused run, %s: the saved one's dataset is worked on", async (_, saved, paused, typed) => {
    const [mine, theirs] = [saved.dataset.id, paused.dataset.id];
    open(mine);
    const record = await savedDuringTheFirstRun(saved);
    live().patch(typed);
    clock.t += 60_000; // another run, another id
    open(theirs);
    await pausedDuringTheFirstRun(paused);
    const before = configOf(settingsOf(theirs));
    pipeline.runs = [];
    restoreAutoRun(record);
    open(mine);
    expect(resumable({ dataset: paused.dataset, datasets: [paused.dataset] })).toBe(false);
    await expect(resumeAuto()).rejects.toThrow("resume needs the dataset after a reload");
    expect(pipeline.runs).toEqual([]);
    await resumeAuto({ ctx: { dataset: paused.dataset, datasets: [other, CTX.dataset] }, settings: SCRIPTED, now: clock.now });
    expect(useAutoStore.getState().run).toMatchObject({ dataset: mine });
    expect(useAutoStore.getState().work!.id).toBe(mine);
    expect(pipeline.runs[0].with).toMatchObject(typed);
    expect(configOf(settingsOf(theirs))).toEqual(before);
  });
  it("Resume of an earlier run on the same dataset, loaded over a paused one: from its record, not the paused run's session", async () => {
    const record = await savedDuringTheFirstRun(CTX);
    clock.t += 60_000;
    await pausedDuringTheFirstRun(CTX);
    restoreAutoRun(record);
    await expect(resumeAuto()).rejects.toThrow("resume needs the dataset after a reload");
    // Paused once more, it goes on in the session it was given.
    const off = usePipelineStore.subscribe((s) => { if (s.running && useAutoStore.getState().run?.state === "running") stopAuto(); });
    await resumeAuto({ ctx: CTX, settings: SCRIPTED, now: clock.now }).finally(off);
    expect(useAutoStore.getState().run).toMatchObject({ id: record!.id, state: "stopped" });
    await resumeAuto();
    expect(useAutoStore.getState().run).toMatchObject({ id: record!.id, state: "done" });
  });
  it.each([
    ["of another dataset", { id: "A1", dataset: B }],
    ["of another dataset, under the same id", { dataset: B }],
    ["of the same dataset", { id: "A1" }],
  ])("an answer to a card does not wake a loaded run %s in the session of the one it took the place of", async (_, loadedRun) => {
    live().patch({ symmetryLaue: "mmm", symmetryAverageEnabled: true });
    model.respond = (phase, round) => (phase.kind === "fix" && phase.stage === "punch" ? fixWith("bragg-node-audit", { symmetryLaue: "4/mmm" })(round) : say("Done."));
    await start({ fixesPerStage: 1 });
    const paused = useAutoStore.getState().run!;
    expect(paused.pause).toMatchObject({ kind: "fact" });
    pipeline.runs = [];
    restoreAutoRun({ ...paused, ...loadedRun });
    await applyFact({ isTrusted: true });
    await (autoLoop() ?? Promise.resolve());
    expect(pipeline.runs).toEqual([]);
    expect(useAutoStore.getState().run).toMatchObject({ ...loadedRun, state: "stopped" });
  });

  // A session file, written and read as the page does, loaded while an earlier run waits for an answer: its cards have the same numbers.
  describe.each([["another dataset", B], ["the same dataset", A]])("a session file of %s loaded while a run waits for an answer", (_, of) => {
    const saved = of === B ? ofB : CTX;
    const TYPED = { ...(of === B ? TYPED_B : TYPED_A), symmetryLaue: "m-3m", symmetryAverageEnabled: true };
    const proposes = () => (model.respond = (phase, round) => (phase.kind === "fix" && phase.stage === "punch" ? fixWith("bragg-node-audit", { symmetryLaue: "4/mmm" })(round) : say("Done.")));
    const file = () => JSON.stringify(captureSession(saved.dataset));
    const settle = async () => { await new Promise((r) => setTimeout(r, 20)); await (autoLoop() ?? Promise.resolve()); };
    const pausesOn = async (ctx: typeof CTX) => {
      await start({ fixesPerStage: 1 }, ctx);
      const pause = useAutoStore.getState().run!.pause;
      expect(pause).toMatchObject({ kind: "fact" });
      return (pause as { proposal: string }).proposal;
    };
    const FILES: Record<string, () => Promise<string>> = {
      "applied, its run unfinished": async () => {
        let text = "";
        const off = usePipelineStore.subscribe((s) => { if (s.running && !text) text = file(); });
        await applyFact({ isTrusted: true });
        await settle();
        off();
        return text;
      },
      "applied, the run finished": async () => (await applyFact({ isTrusted: true }), await settle(), file()),
      "open": async () => file(),
      "open, no auto run in the file": async () => (useAutoStore.setState({ run: null }), file()),
    };
    it.each(Object.keys(FILES))("its card %s", async (kind) => {
      open(of);
      live().patch(TYPED);
      proposes();
      const card = await pausesOn(saved);
      const text = await FILES[kind]();
      const session = parseSession(text);
      const theirs = session.decisions!.proposals.find((p) => p.id === card)!;
      expect(theirs.status).toBe(kind.startsWith("applied") ? "applied" : "open");
      // A new conversation, its run on A waiting for its own card of that number.
      useAutoStore.setState({ run: null });
      useChatStore.getState().clear();
      clearDecisions();
      clock.t += 60_000;
      open(A);
      live().patch({ ...TYPED_A, symmetryLaue: "mmm", symmetryAverageEnabled: true });
      expect(await pausesOn(CTX)).toBe(card);
      const before = configOf(settingsOf(A));
      pipeline.runs = [];

      restoreSession(session, [CTX.dataset, saved.dataset]);
      await settle();
      const loadedRun = useAutoStore.getState().run;
      expect(pipeline.runs).toEqual([]);
      expect(useDecisionStore.getState()).toMatchObject({ proposals: session.decisions!.proposals, decisions: session.decisions!.decisions });
      expect(loadedRun?.steps).toEqual(session.auto?.steps);
      expect(loadedRun?.facts).toEqual(session.auto?.facts);
      expect(loadedRun?.pendingRun).toEqual(session.auto?.pendingRun);
      expect(settingsOf(of).symmetryLaue).toBe(kind.startsWith("applied") ? "4/mmm" : "m-3m");
      if (of !== A) expect(configOf(settingsOf(A))).toEqual(before);

      await resumeAuto({ ctx: { dataset: CTX.dataset, datasets: [CTX.dataset, saved.dataset] }, settings: SCRIPTED, now: clock.now });
      if (kind === "applied, its run unfinished") {
        expect(useAutoStore.getState().run).toMatchObject({ id: session.auto!.id, dataset: of, state: "done", pendingRun: null });
        expect(useAutoStore.getState().work!.id).toBe(of);
        expect(pipeline.runs.map((r) => r.with)).toMatchObject([{ ...TYPED, symmetryLaue: "4/mmm" }]);
      } else expect(pipeline.runs).toEqual([]);
      expect(useDecisionStore.getState().proposals.find((p) => p.id === card)).toEqual(theirs);
      if (of !== A) expect(configOf(settingsOf(A))).toEqual(before);
    });
  });
  it("a session file whose dataset is not there changes nothing: the waiting run still takes its answer", async () => {
    live().patch({ symmetryLaue: "mmm", symmetryAverageEnabled: true });
    model.respond = (phase, round) => (phase.kind === "fix" && phase.stage === "punch" ? fixWith("bragg-node-audit", { symmetryLaue: "4/mmm" })(round) : say("Done."));
    await start({ fixesPerStage: 1 });
    expect(restoreSession(parseSession(JSON.stringify(captureSession(CTX.dataset))), [other]).datasetFound).toBe(false);
    await applyFact({ isTrusted: true });
    await (autoLoop() ?? Promise.resolve());
    expect(useAutoStore.getState().run!.state).toBe("done");
    expect(pipeline.runs.map((r) => r.with.symmetryLaue)).toEqual(["mmm", "4/mmm"]);
  });

  it("a question left open on another sample does not keep the run from asking its own", async () => {
    const meta = api.fetchMeta.getMockImplementation()!;
    api.fetchMeta.mockImplementation(async (id: string) => ({ ...(await meta(id)), ...(id.endsWith(".raw") ? { symmetry: null, symmetry_ops: null } : {}) }));
    open(B);
    live().patch({ symmetryLaue: "" });
    await start({}, { dataset: other, datasets: [other, CTX.dataset] });
    expect(useAutoStore.getState().run!.pause).toMatchObject({ kind: "fact" });
    await endAuto();
    expect(useDecisionStore.getState().proposals.map((p) => [p.dataset, p.status])).toEqual([[B, "open"]]);
    open(A);
    live().patch({ symmetryLaue: "" });
    await start();
    expect(useAutoStore.getState().run!.pause).toMatchObject({ kind: "fact" });
    expect(pipeline.runs).toEqual([]);
    expect(useDecisionStore.getState().proposals.map((p) => p.dataset)).toEqual([B, A]);
  });
});
