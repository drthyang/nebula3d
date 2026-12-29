// The tuning run: proposals are checked against the catalog, replies parse
// through reasoning-model noise, and the driver tries, picks, keeps the chosen
// settings and leaves the chosen trial's output on disk — stage by stage.

import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Dataset } from "../../api/types";
import { useAgentEdits } from "../../state/agentEdits";
import { formToParams, usePipelineStore, type RunOptions } from "../../state/pipelineStore";
import { writeAutoSettings } from "../auto/settingsWrites";
import { DEFAULT_SETTINGS } from "../settings";
import { tune_pipeline } from "../tools/defs/tune_pipeline";
import { allowedValues, currentStageSettings, describeStageParams, displayValue, proposalToPatch, ProposalError, sampleParam, toFormValue, TUNE_PARAMS } from "../tune/catalog";
import { parseJsonReply, STAGE_GOALS, STAGE_GOALS_WITHOUT_SKILLS } from "../tune/prompts";
import { stageTimeLeft, startTuning, stopTuning, useTuneStore } from "../tune/tuner";

const llm = vi.hoisted(() => ({ completeChat: vi.fn() }));
vi.mock("../provider/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../provider/client")>()),
  completeChat: llm.completeChat,
}));
const evaluate = vi.hoisted(() => ({ evaluateStage: vi.fn() }));
const api = vi.hoisted(() => ({ startTuningRun: vi.fn(), promoteTrial: vi.fn(), fetchDataset: vi.fn() }));
vi.mock("../../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api/client")>()),
  ...api,
}));
vi.mock("../tune/evaluate", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../tune/evaluate")>()),
  evaluateStage: evaluate.evaluateStage,
}));

describe("catalog", () => {
  it("maps enum names to form values and checks ranges", () => {
    expect(toFormValue("backfillMethod", "laplace", "backfill")).toBe("");
    expect(toFormValue("backfillMethod", "q_shell", "backfill")).toBe("q_shell");
    expect(toFormValue("punchMinSig", 6, "punch")).toBe("6");
    expect(toFormValue("pdfWindowSupport", "false", "pdf")).toBe(false);
    expect(() => toFormValue("punchMinSig", 1, "punch")).toThrow(/within \[3, 12\]/);
    expect(() => toFormValue("ringPooledSectors", 7.5, "rings")).toThrow(/integer/);
    expect(() => toFormValue("backfillMethod", "kriging", "backfill")).toThrow(/one of laplace, local, q_shell/);
  });

  it("refuses settings outside the stage and outside the catalog", () => {
    expect(() => proposalToPatch("punch", { backfillMethod: "local" })).toThrow(ProposalError);
    // Physical facts about the sample are not tunable.
    expect(() => proposalToPatch("flatten", { flattenIon: "Mn2+" })).toThrow(/not a flatten setting/);
    // Facts about the sample are never tuned, though the user may set them.
    expect(() => proposalToPatch("punch", { modulation: "none" })).toThrow(/not a punch setting/);
    expect(() => toFormValue("modulation", "none", "punch")).toThrow(/not a punch setting/);
    expect(sampleParam("modulation")!.write("none")).toEqual({ modulationK: "none", modulationOrder: "", modulationForm: "", modulationHalfWidth: "" });
    expect(() => sampleParam("modulation")!.write({ k: "thirds" })).toThrow(ProposalError);
    expect(() => proposalToPatch("punch", { punchSupercellH: 3 })).toThrow(ProposalError);
  });

  it("shows blank fields as their defaults and only the settings that apply", () => {
    const s = usePipelineStore.getState();
    expect(currentStageSettings("punch", s)).toMatchObject({ punchMinSig: 5, punchMode: "both", punchHGuard: 0.12 });
    const pooled = currentStageSettings("rings", { ...s, ringModel: "pooled" });
    expect(pooled).toHaveProperty("ringPooledSectors", 72);
    expect(pooled).not.toHaveProperty("ringNFourier");
    // The covariance-fit bounds only shape the ellipsoid footprint's punches.
    expect(currentStageSettings("punch", { ...s, punchFootprint: "" })).not.toHaveProperty("punchFitUnconstrained");
    expect(currentStageSettings("punch", { ...s, punchFootprint: "ellipsoid" })).toHaveProperty("punchFitUnconstrained", false);
  });
});

describe("the Tail-following footprint in the catalog (D-159 B, D-160 A)", () => {
  const footprint = TUNE_PARAMS.find((p) => p.key === "punchFootprint")!;
  const s = () => usePipelineStore.getInitialState();

  it("is a value the Pilot can name, set and read back", () => {
    expect(allowedValues(footprint)).toBe("own|tail|profile|ellipsoid");
    expect(toFormValue("punchFootprint", "tail", "punch")).toBe("tail");
    expect(proposalToPatch("punch", { punchFootprint: "tail" })).toEqual({ punchFootprint: "tail" });
    // Shown as itself: a form value the catalog did not list read as the default, "own".
    expect(displayValue(footprint, "tail")).toBe("tail");
    for (const name of ["own", "tail", "profile", "ellipsoid"]) expect(displayValue(footprint, toFormValue("punchFootprint", name, "punch"))).toBe(name);
    expect(currentStageSettings("punch", { ...s(), punchFootprint: "tail" })).toHaveProperty("punchFootprint", "tail");
    expect(() => toFormValue("punchFootprint", "skirt", "punch")).toThrow(/one of own, tail, profile, ellipsoid/);
  });

  it("leaves the H guard out of the current settings where it does nothing", () => {
    expect(currentStageSettings("punch", { ...s(), punchFootprint: "tail" })).not.toHaveProperty("punchHGuard");
    expect(currentStageSettings("punch", { ...s(), punchFootprint: "tail", modulationK: "none" })).not.toHaveProperty("punchHGuard");
    // With a modulation declared the guard holds as set: blank is 0.12.
    expect(currentStageSettings("punch", { ...s(), punchFootprint: "tail", modulationK: "1/3, 0, 0" })).toHaveProperty("punchHGuard", 0.12);
    expect(currentStageSettings("punch", { ...s(), punchFootprint: "tail", modulationK: "1/3, 0, 0", punchHGuard: "0.2" })).toHaveProperty("punchHGuard", 0.2);
    for (const punchFootprint of ["", "profile", "ellipsoid"]) expect(currentStageSettings("punch", { ...s(), punchFootprint })).toHaveProperty("punchHGuard", 0.12);
    // The reach setting applies to it as to own and profile; the fit's constraints do not.
    const tail = currentStageSettings("punch", { ...s(), punchFootprint: "tail" });
    expect(tail).toHaveProperty("punchProfileNSigma", 0.5);
    expect(tail).not.toHaveProperty("punchFitUnconstrained");
  });

  it("is described to the model in the words the owner approved", () => {
    const text = describeStageParams("punch");
    expect(text).toContain("- punchFootprint (one of own | tail | profile | ellipsoid; default own): ");
    expect(text).toContain(
      "get wide punches. tail: the profile hole with the H guard off unless a modulation is declared, for peaks with a skirt in every direction; the user's choice: set it only when the user asks. ellipsoid: ",
    );
    expect(text).toContain(", a fact about the sample. With punchFootprint tail and no modulation declared the guard is off and this does nothing.\n");
    expect(text).toContain("default 0.5): own, profile and tail footprints: punch out to where");
    expect(text).toContain("Acts only with the ellipsoid footprint: with own, profile or tail it changes nothing.");
  });
});

describe("parseJsonReply", () => {
  it("finds the object inside fences and after a <think> block", () => {
    expect(parseJsonReply('<think>maybe {"best": 9}</think>\n```json\n{"best": 2, "why": "lower"}\n```')).toEqual({
      best: 2,
      why: "lower",
    });
    expect(parseJsonReply("no json here")).toBeNull();
    expect(parseJsonReply("[1, 2]")).toBeNull();
  });
});

describe("startTuning", () => {
  const dataset = { id: "demo", temperature: "T1", stem: "demo", raw_name: "demo.nxs", stages: [] } as Dataset;
  const RUN = { run_id: "20261009T120000-abcd", dataset_id: "demo~tune~20261009T120000-abcd" };
  const runs: { stages: string[]; trial: string | undefined; minSig: string; method: string; onForm: string }[] = [];
  const initial = usePipelineStore.getState();

  beforeEach(() => {
    runs.length = 0;
    llm.completeChat.mockReset();
    evaluate.evaluateStage.mockReset();
    api.startTuningRun.mockReset().mockResolvedValue(RUN);
    api.promoteTrial.mockReset().mockResolvedValue({ ...RUN, trial: "", files: [] });
    api.fetchDataset.mockReset().mockImplementation(async (id: string) => ({ ...dataset, id }));
    usePipelineStore.setState({
      ...initial,
      ringsEnabled: false,
      punchEnabled: true,
      backfillEnabled: true,
      flatten: false,
      pdfEnabled: false,
      punchMinSig: "",
      backfillMethod: "",
      running: false,
      runStages: vi.fn(async (stages: string[], opts?: RunOptions) => {
        const params = opts?.params ?? formToParams(usePipelineStore.getState());
        expect(opts?.datasetId).toBe("demo");
        runs.push({
          stages, trial: opts?.tuning?.trial,
          minSig: String(params.punch_min_significance ?? ""), method: params.backfill_method ?? "",
          onForm: usePipelineStore.getState().punchMinSig,
        });
        return "done";
      }),
    });
    useTuneStore.setState({ active: false, run: null, stages: [], error: null, finishedNote: null });
    // Leftover peaks fall as the significance gate drops; the punched fraction rises.
    evaluate.evaluateStage.mockImplementation(async (stage: string) => {
      const run = runs[runs.length - 1];
      if (stage === "punch") {
        const sig = Number(run?.minSig || 5);
        return { total_leftover_peaks: Math.max(0, sig - 4), mean_punched_fraction: 0.1 / sig };
      }
      return { mean_median_seam_sigma: run?.method === "local" ? 0.6 : 0.9 };
    });
  });

  const trialOptions = () => vi.mocked(usePipelineStore.getState().runStages).mock.calls.map(([, opts]) => opts!);

  it("auto tuning tries and adopts a replacement for its own tail", async () => {
    writeAutoSettings({ punchFootprint: "tail" });
    llm.completeChat.mockResolvedValueOnce('{"candidates": [{"changes": {"punchFootprint": "own"}}]}').mockResolvedValueOnce('{"best": 2, "why": "synthetic"}');
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 2, llm: DEFAULT_SETTINGS, auto: true });
    expect(usePipelineStore.getState().punchFootprint).toBe("");
    expect(trialOptions()[1].params).not.toHaveProperty("punch_footprint", "tail");
    const stage = useTuneStore.getState().stages[0];
    expect(stage.trials[1].settings.punchFootprint).toBe("own");
    expect(stage.adopted).toEqual({ punchFootprint: "own" });
    expect(stage.why).not.toContain("punchFootprint stays at tail: the user picked it, and auto mode leaves it alone.");
  });

  const promoted = () => api.promoteTrial.mock.calls.map(([, trial]) => trial);
  const tunePunch = (auto: boolean) => tune_pipeline.run({ stages: ["punch"], trials_per_stage: 2 }, { dataset, datasets: [dataset], auto }, {});

  it.each([[true, false], [true, true], [false, false], [false, true]])("keeps the winner when the user matches its threshold (auto %s, another edit %s)", async (auto, more) => {
    const patch = vi.fn(initial.patch);
    usePipelineStore.setState({ patch });
    useAgentEdits.setState({ last: null });
    const changes = { punchMinSig: 4, ...(more && { punchMargin: 0.1 }) };
    llm.completeChat.mockResolvedValueOnce(JSON.stringify({ candidates: [{ changes }] })).mockImplementationOnce(async () => {
      initial.patch({ punchMinSig: "4" });
      return '{"best":2,"why":"fewer peaks"}';
    }).mockResolvedValueOnce('{"candidates":[]}');
    await startTuning({ dataset, stages: ["punch", "backfill"], trialsPerStage: 2, llm: DEFAULT_SETTINGS, auto });
    const punch = useTuneStore.getState().stages[0];
    expect(promoted()).toEqual(["punch-2", "backfill-1"]);
    expect(punch).toMatchObject({ best: 2, why: "fewer peaks" });
    if (auto) expect(punch.adopted).toEqual(more ? { punchMargin: 0.1 } : {});
    expect(llm.completeChat.mock.calls[2][0].messages[1].content).toContain(JSON.stringify({ punch: punch.trials[1].settings }));
    expect(useAgentEdits.getState().last?.fields ?? []).toEqual(more ? ["punchMargin"] : []);
    expect(patch.mock.calls).toEqual(more ? [[{ punchMargin: "0.1" }]] : []);
  });

  it("skips the whole ellipsoid trial when the user picks tail during trial 2", async () => {
    usePipelineStore.setState({ runStages: vi.fn(async (_stages, opts?: RunOptions) => {
      if (opts?.tuning?.trial === "punch-2") initial.patch({ punchFootprint: "tail" });
      return "done";
    }) });
    llm.completeChat.mockResolvedValueOnce('{"candidates":[{"changes":{"punchMinSig":4}},{"changes":{"punchFootprint":"ellipsoid","punchFitUnconstrained":true}}]}')
      .mockResolvedValueOnce('{"best":1}');
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 3, llm: DEFAULT_SETTINGS, auto: true });
    expect(trialOptions().map((o) => o.tuning?.trial)).toEqual(["punch-1", "punch-2"]);
    expect(useTuneStore.getState().stages[0].trials[2]).toMatchObject({
      status: "skipped", error: "punchFootprint stays at tail: the user picked it, and auto mode leaves it alone.",
    });
    expect(llm.completeChat.mock.calls[1][0].messages[1].content).not.toContain('"trial":3');
  });

  it("records no adopted changes for a single auto trial", async () => {
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 1, llm: DEFAULT_SETTINGS, auto: true });
    expect(useTuneStore.getState().stages[0].adopted).toEqual({});
  });

  it("explains a footprint-only refusal in the proposal retry", async () => {
    usePipelineStore.getState().patch({ punchFootprint: "tail" });
    llm.completeChat.mockResolvedValueOnce('{"candidates":[{"changes":{"punchFootprint":"own"}}]}')
      .mockResolvedValueOnce('{"candidates":[]}');
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 2, llm: DEFAULT_SETTINGS, auto: true });
    const [first, retry] = llm.completeChat.mock.calls.map(([request]) => request.messages);
    expect(retry).toEqual([...first, { role: "user", content: "None of those can run: punchFootprint stays at tail: the user picked it, and auto mode leaves it alone. Propose again." }]);
    expect(promoted()).toEqual(["punch-1"]);
    expect(useTuneStore.getState().stages[0].why).toBe("Your settings are kept. punchFootprint stays at tail: the user picked it, and auto mode leaves it alone.");
  });

  it("gives the kept reason when the catalog refused the proposals", async () => {
    llm.completeChat.mockResolvedValueOnce('{"candidates":[{"changes":{"punchMinSig":1}}]}').mockResolvedValueOnce('{"candidates":[]}');
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 2, llm: DEFAULT_SETTINGS, auto: true });
    expect(useTuneStore.getState().stages[0].why).toBe("Your settings are kept.");
  });

  it("drops the refusal once the user has left tail during the retry", async () => {
    initial.patch({ punchFootprint: "tail" });
    llm.completeChat.mockResolvedValueOnce('{"candidates":[{"changes":{"punchFootprint":"own"}}]}').mockImplementationOnce(async () => {
      initial.patch({ punchFootprint: "profile" });
      return '{"candidates":[]}';
    });
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 2, llm: DEFAULT_SETTINGS, auto: true });
    expect(useTuneStore.getState().stages[0].why).toBe("Your settings are kept.");
  });

  it.each([undefined, false, true])("explains an empty candidate as a repeat (auto %s)", async (auto) => {
    llm.completeChat.mockResolvedValueOnce('{"candidates":[{"changes":{}}]}').mockResolvedValueOnce('{"candidates":[]}');
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 2, llm: DEFAULT_SETTINGS, auto });
    const [first, retry] = llm.completeChat.mock.calls.map(([request]) => request.messages);
    expect(retry).toEqual([...first, { role: "user", content: "None of those can run: {} repeats a trial. Propose again." }]);
  });

  it.each([{}, { punchMinSig: 4 }, { punchFitUnconstrained: true }])("keeps trial 1 when tail rules out the judged footprint, even with %j", async (extra) => {
    const changes = { punchFootprint: "ellipsoid", ...extra };
    llm.completeChat.mockResolvedValueOnce(JSON.stringify({ candidates: [{ changes }] })).mockImplementationOnce(async () => {
      usePipelineStore.getState().patch({ punchFootprint: "tail", punchMinSig: "5" });
      return '{"best":2,"why":"ellipsoid won"}';
    });
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 2, llm: DEFAULT_SETTINGS, auto: true });
    const [punch, backfill] = useTuneStore.getState().stages;
    expect(promoted()).toEqual(["punch-1"]);
    expect(punch).toMatchObject({ best: 1, adopted: {}, why: "Your settings are kept. punchFootprint stays at tail: the user picked it, and auto mode leaves it alone." });
    expect(usePipelineStore.getState()).toMatchObject({ punchFootprint: "tail", punchMinSig: "5", punchFitUnconstrained: false });
    expect(runs).toHaveLength(2);
    expect(backfill.status).toBe("skipped");
  });

  it.each([1, 2])("tells backfill the promoted punch settings (trial %s)", async (best) => {
    llm.completeChat.mockResolvedValueOnce('{"candidates":[{"changes":{"punchMinSig":4}}]}').mockImplementationOnce(async () => {
      usePipelineStore.getState().patch(best === 1 ? { punchFootprint: "tail" } : { punchMargin: "0.3" });
      return '{"best":2,"why":"synthetic"}';
    }).mockResolvedValueOnce('{"candidates":[]}');
    await startTuning({ dataset, stages: ["punch", "backfill"], trialsPerStage: 2, llm: DEFAULT_SETTINGS, auto: true, budget: { trials: 2, stageMs: 60_000, spentMs: {} } });
    const punch = useTuneStore.getState().stages[0];
    expect(punch.best).toBe(best);
    expect(llm.completeChat.mock.calls[2][0].messages[1].content).toContain(JSON.stringify({ punch: punch.trials[best - 1].settings }));
  });

  it.each([1, 2])("auto tuning writes only the adopted trial (best %s), preserving concurrent edits", async (best) => {
    const flatten = best === 2;
    usePipelineStore.getState().patch({ flatten });
    const expected = formToParams({ ...usePipelineStore.getState(), punchMinSig: "4", pdfQMax: "4.1" });
    llm.completeChat.mockImplementationOnce(async () => {
      usePipelineStore.getState().patch({ punchMargin: "0.3", punchMinSig: "7", pdfQMax: "4.1" });
      return '{"candidates": [{"changes": {"punchMinSig": 4}}]}';
    }).mockResolvedValueOnce(JSON.stringify({ best, why: "synthetic" }));
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 2, llm: DEFAULT_SETTINGS, auto: true });
    expect(usePipelineStore.getState().punchMargin).toBe("0.3");
    expect(usePipelineStore.getState().punchMinSig).toBe("7");
    expect(runs[1].onForm).toBe("7");
    expect(trialOptions()[1].params).toEqual(expected);
    expect(trialOptions()[1].flattenEnabled).toBe(flatten);
  });

  it.each([
    ["running", false],
    ["running", true],
    ["judging", true],
    ["back at the starting value", true],
  ] as const)("explains why a conflicting edit rejects the whole winner while %s (auto %s)", async (when, auto) => {
    const edit = () => {
      initial.patch({ punchMinSig: "9" });
      if (when === "back at the starting value") initial.patch({ punchMinSig: "" });
    };
    usePipelineStore.setState({ runStages: vi.fn(async (_stages, opts?: RunOptions) => {
      if (when === "running" && opts?.tuning?.trial === "punch-2") edit();
      return "done";
    }) });
    llm.completeChat.mockResolvedValueOnce('{"candidates":[{"changes":{"punchMinSig":7,"punchMargin":0.1}}]}').mockImplementationOnce(async () => {
      if (when !== "running") edit();
      return '{"best":2,"why":"fewer peaks"}';
    });
    const { result } = await tunePunch(auto);
    expect(promoted()).toEqual(["punch-1"]);
    expect(usePipelineStore.getState()).toMatchObject({ punchMinSig: when === "back at the starting value" ? "" : "9", punchMargin: "" });
    const why = "The model chose trial 2 for Bragg punch, but your edit during tuning blocked the change.";
    expect(useTuneStore.getState().stages[0]).toMatchObject({ best: 1, ...(auto && { adopted: {} }), why });
    expect(result).toMatchObject({ note: `${why} Your processed files are unchanged.` });
  });

  it.each(["before", "proposing"])("auto tuning never tries or adopts a different footprint after tail is picked %s", async (when) => {
    if (when === "before") usePipelineStore.getState().patch({ punchFootprint: "tail" });
    llm.completeChat.mockImplementationOnce(async () => {
      if (when === "proposing") usePipelineStore.getState().patch({ punchFootprint: "tail" });
      return '{"candidates": [{"changes": {"punchFootprint": "ellipsoid", "punchMinSig": 4}}]}';
    }).mockResolvedValueOnce('{"best": 2, "why": "synthetic"}');
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 2, llm: DEFAULT_SETTINGS, auto: true });
    expect(usePipelineStore.getState().punchFootprint).toBe("tail");
    expect(usePipelineStore.getState().punchMinSig).toBe("4");
    expect(trialOptions()[1].params).toHaveProperty("punch_footprint", "tail");
    expect(useTuneStore.getState().stages[0].trials[1].settings.punchFootprint).toBe("tail");
    expect(useTuneStore.getState().stages[0]).toHaveProperty("adopted", { punchMinSig: 4 });
    expect(useTuneStore.getState().stages[0].why).toContain("punchFootprint stays at tail: the user picked it, and auto mode leaves it alone.");
  });

  it("auto tuning stopped during a trial leaves no temporary settings on the form", async () => {
    llm.completeChat.mockResolvedValueOnce('{"candidates": [{"changes": {"punchMinSig": 4}}]}');
    usePipelineStore.setState({ runStages: vi.fn(async (_stages, opts?: RunOptions) => {
      if (opts?.tuning?.trial === "punch-2") {
        usePipelineStore.getState().patch({ punchMargin: "0.3" });
        stopTuning();
      }
      return "done";
    }) });
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 2, llm: DEFAULT_SETTINGS, auto: true });
    expect(usePipelineStore.getState()).toMatchObject({ punchMinSig: "", punchMargin: "0.3" });
  });

  it.each(["judging", "promotion"])("a chat tuning that fails during %s of the first stage leaves Configure as it was", async (when) => {
    llm.completeChat.mockResolvedValueOnce('{"candidates":[{"changes":{"punchMinSig":4}}]}');
    const failure = new Error("scripted failure");
    if (when !== "judging") llm.completeChat.mockResolvedValueOnce('{"best":2}');
    if (when === "promotion") api.promoteTrial.mockRejectedValueOnce(failure);
    llm.completeChat.mockRejectedValueOnce(failure);
    await startTuning({ dataset, stages: ["punch", "backfill"], trialsPerStage: 2, llm: DEFAULT_SETTINGS });
    expect(useTuneStore.getState().error).toBe(failure.message);
    expect(usePipelineStore.getState().punchMinSig).toBe("");
    expect(useTuneStore.getState().stages[0].best).toBeUndefined();
  });

  it("reports only the winning fields written after a chat promotion", async () => {
    llm.completeChat.mockResolvedValueOnce('{"candidates":[{"changes":{"punchMinSig":4,"punchMargin":0.1}}]}').mockResolvedValueOnce('{"best":2}');
    api.promoteTrial.mockImplementationOnce(async () => initial.patch({ punchMargin: "0.3" }));
    const { result } = await tunePunch(false);
    expect(usePipelineStore.getState()).toMatchObject({ punchMinSig: "4", punchMargin: "0.3" });
    expect(result).toHaveProperty("stages.0.changes", { punchMinSig: 4 });
    expect(result).toHaveProperty("stages.0.trials.1.changes", { punchMinSig: 4, punchMargin: 0.1 });
  });

  it.each([false, true])("a stop during promotion reports only what reached Configure (auto %s)", async (auto) => {
    llm.completeChat.mockResolvedValueOnce('{"candidates":[{"changes":{"punchMinSig":4}}]}').mockResolvedValueOnce('{"best":2}');
    api.promoteTrial.mockImplementationOnce(async () => stopTuning());
    const { summary } = await tunePunch(auto);
    expect(usePipelineStore.getState().punchMinSig).toBe(auto ? "4" : "");
    expect(summary).toContain(`settings changed on ${auto ? 1 : 0} of 1 stages`);
    expect(useTuneStore.getState().stages[0].best).toBe(auto ? 2 : undefined);
  });

  it.each(["stops", "fails"])("keeps the punch winner and user edits when chat tuning %s during backfill promotion", async (end) => {
    useAgentEdits.setState({ last: null });
    llm.completeChat
      .mockResolvedValueOnce('{"candidates":[{"changes":{"punchMinSig":4,"punchMargin":0.1}}]}')
      .mockResolvedValueOnce('{"best":2}')
      .mockResolvedValueOnce('{"candidates":[{"changes":{"backfillMethod":"local"}}]}')
      .mockResolvedValueOnce('{"best":2}');
    api.promoteTrial.mockImplementationOnce(async () => {
      initial.patch({ punchMargin: "0.3" });
    }).mockImplementationOnce(async () => {
      initial.patch({ pdfQMax: "4.1" });
      if (end === "fails") throw new Error("scripted failure");
      stopTuning();
    });
    await startTuning({ dataset, stages: ["punch", "backfill"], trialsPerStage: 2, llm: DEFAULT_SETTINGS });
    const { stages, finishedNote, error } = useTuneStore.getState();
    if (end === "fails") expect(error).toBe("scripted failure");
    else expect(finishedNote).toMatch(/^Stopped/);
    expect(stages.filter((s) => s.tuned).map((s) => s.status)).toEqual(["done", "failed"]);
    expect(stages.slice(0, 2).map((s) => s.best)).toEqual([2, undefined]);
    expect(promoted()).toEqual(["punch-2", "backfill-2"]);
    expect(runs[2]).toMatchObject({ minSig: "4", onForm: "4" });
    expect(llm.completeChat.mock.calls[2][0].messages[1].content).toContain(JSON.stringify({ punch: stages[0].trials[1].settings }));
    expect(usePipelineStore.getState()).toMatchObject({ punchMinSig: "4", punchMargin: "0.3", backfillMethod: "", pdfQMax: "4.1" });
    expect(useAgentEdits.getState().last?.fields).toEqual(["punchMinSig"]);
  });

  it("tries each stage in its own trial folder and keeps the best", async () => {
    llm.completeChat
      // punch: propose two, one of them invalid, then pick trial 2
      .mockResolvedValueOnce(
        '{"candidates": [{"changes": {"punchMinSig": 4}, "why": "1 leftover peak"}, {"changes": {"punchMinSig": 1}}]}',
      )
      .mockResolvedValueOnce('{"best": 2, "why": "0 leftover peaks for a small punched-fraction rise"}')
      // backfill: propose one, pick the user's settings
      .mockResolvedValueOnce('{"candidates": [{"changes": {"backfillMethod": "local"}}]}')
      .mockResolvedValueOnce('{"best": 1, "why": "both seamless"}');

    await startTuning({ dataset, stages: ["punch", "backfill"], trialsPerStage: 3, llm: DEFAULT_SETTINGS });

    const { stages, error, finishedNote, run } = useTuneStore.getState();
    expect(error).toBeNull();
    expect(finishedNote).toMatch(/processed files are unchanged/);
    expect(run).toEqual(RUN);
    expect(api.startTuningRun).toHaveBeenCalledWith("demo", "punch");
    const [punch, backfill] = stages;
    // The invalid candidate (min σ 1 < 3) was dropped, not run.
    expect(punch.trials.map((t) => t.changes)).toEqual([{}, { punchMinSig: 4 }]);
    expect(punch.best).toBe(2);
    expect(punch.trials[1].evaluation).toEqual({ total_leftover_peaks: 0, mean_punched_fraction: 0.025 });
    expect(backfill.best).toBe(1);
    // Configure keeps the chosen settings.
    expect(usePipelineStore.getState().punchMinSig).toBe("4");
    expect(usePipelineStore.getState().backfillMethod).toBe("");
    // Every run is a trial in its own folder (none writes processed/), and the
    // chosen trial is kept by copying it — never by running it again.
    expect(runs).toEqual([
      { stages: ["punch"], trial: "punch-1", minSig: "", method: "", onForm: "" },
      { stages: ["punch"], trial: "punch-2", minSig: "4", method: "", onForm: "" },
      { stages: ["backfill"], trial: "backfill-1", minSig: "4", method: "", onForm: "4" },
      { stages: ["backfill"], trial: "backfill-2", minSig: "4", method: "local", onForm: "4" },
    ]);
    expect(promoted()).toEqual(["punch-2", "backfill-1"]);
    // Each trial is measured through its own view.
    expect(api.fetchDataset).toHaveBeenCalledWith(`${RUN.dataset_id}~punch-2`);
  });

  it.each([false, true])("tells Configure only about the punch when backfill keeps the user's settings (edited during punch %s)", async (edited) => {
    useAgentEdits.setState({ last: null, shown: 0 });
    llm.completeChat
      .mockResolvedValueOnce('{"candidates": [{"changes": {"punchMinSig": 4}}]}')
      .mockImplementationOnce(async () => {
        if (edited) initial.patch({ backfillMethod: "q_shell" });
        return '{"best": 2, "why": "fewer leftover peaks"}';
      })
      .mockResolvedValueOnce('{"candidates": [{"changes": {"backfillMethod": "local"}}]}')
      .mockResolvedValueOnce(edited ? '{"best":2}' : '{"best": 1, "why": "both seamless"}');
    await startTuning({ dataset, stages: ["punch", "backfill"], trialsPerStage: 2, llm: DEFAULT_SETTINGS });
    expect(useTuneStore.getState().error).toBeNull();
    expect(usePipelineStore.getState().backfillMethod).toBe(edited ? "q_shell" : "");
    expect(promoted()).toEqual(["punch-2", "backfill-1"]);
    // The punch kept trial 2 (min σ 4); the backfill kept the user's settings, so only the punch is told.
    expect(useAgentEdits.getState().last).toEqual({ fields: ["punchMinSig"], seq: 1 });
  });

  it("keeps the user's settings when the model proposes nothing", async () => {
    llm.completeChat.mockResolvedValueOnce('{"candidates": []}');
    await startTuning({ dataset, stages: ["backfill"], trialsPerStage: 3, llm: DEFAULT_SETTINGS });
    const [backfill] = useTuneStore.getState().stages;
    expect(backfill.trials).toHaveLength(1);
    expect(backfill.best).toBe(1);
    expect(runs.map((r) => r.trial)).toEqual(["backfill-1"]);
    expect(promoted()).toEqual(["backfill-1"]);
  });

  it("does not choose a ΔPDF window that reaches unmeasured space, whatever its SNR", async () => {
    usePipelineStore.setState({ punchEnabled: false, backfillEnabled: false, pdfEnabled: true, pdfWindowShape: "" });
    evaluate.evaluateStage.mockImplementation(async () => {
      const trials = trialOptions();
      const separable = trials[trials.length - 1].params?.pdf_window_shape === "separable";
      return { mean_feature_snr: separable ? 980 : 950, window_weight_on_unmeasured: separable ? 0.043 : 4.1e-6 };
    });
    llm.completeChat
      .mockResolvedValueOnce('{"candidates": [{"changes": {"pdfWindowShape": "separable"}, "why": "more SNR"}]}')
      .mockResolvedValueOnce('{"best": 2, "why": "higher SNR"}'); // never asked
    await startTuning({ dataset, stages: ["pdf"], trialsPerStage: 2, llm: DEFAULT_SETTINGS });
    const [pdf] = useTuneStore.getState().stages;
    expect(pdf.trials).toHaveLength(2);
    expect(pdf.best).toBe(1);
    expect(pdf.why).toMatch(/Trial 2 was not a candidate: its window puts 0\.043 of its weight on unmeasured reciprocal space/);
    expect(llm.completeChat).toHaveBeenCalledTimes(1); // no judging between one candidate
    expect(promoted()).toEqual(["pdf-1"]);
    expect(usePipelineStore.getState().pdfWindowShape).toBe("");
  });

  it("re-runs untuned stages between tuned ones, into the run", async () => {
    llm.completeChat.mockResolvedValue('{"candidates": []}');
    usePipelineStore.setState({ ringsEnabled: true });
    await startTuning({ dataset, stages: ["rings", "backfill"], trialsPerStage: 2, llm: DEFAULT_SETTINGS });
    expect(runs.map((r) => r.trial)).toEqual(["rings-1", "punch-1", "backfill-1"]);
    expect(promoted()).toEqual(["rings-1", "punch-1", "backfill-1"]);
    const punch = useTuneStore.getState().stages.find((r) => r.stage === "punch")!;
    expect(punch.tuned).toBe(false);
    expect(punch.status).toBe("done");
  });

  it("does not re-run the later stages when the tuned stages kept the user's settings", async () => {
    llm.completeChat.mockResolvedValue('{"candidates": []}');
    usePipelineStore.setState({ ringsEnabled: true });
    await startTuning({ dataset, stages: ["rings"], trialsPerStage: 2, llm: DEFAULT_SETTINGS });
    expect(runs.map((r) => r.trial)).toEqual(["rings-1"]);
    const { stages, finishedNote } = useTuneStore.getState();
    const punch = stages.find((r) => r.stage === "punch")!;
    expect(punch.status).toBe("skipped");
    expect(punch.message).toMatch(/kept your settings/);
    expect(finishedNote).toMatch(/nothing changed/);
  });

  it("asks the model it is given for the proposals and the pick, and hands each request's counts to onUsage", async () => {
    llm.completeChat
      .mockResolvedValueOnce('{"candidates": [{"changes": {"punchMinSig": 4}}]}')
      .mockResolvedValueOnce('{"best": 2, "why": "0 leftover peaks"}');
    const model = { baseUrl: "http://run.invalid/v1", model: "run", apiKey: "k", temperature: 0.3 };
    const onUsage = vi.fn();
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 2, llm: model, onUsage, maxTokens: 16_000 });
    expect(llm.completeChat).toHaveBeenCalledTimes(2);
    for (const [args] of llm.completeChat.mock.calls) {
      expect(args).toMatchObject({ baseUrl: "http://run.invalid/v1", model: "run", apiKey: "k", temperature: 0.3, maxTokens: 16_000 });
      // Each request's counts go on to the caller's onUsage with its stop reason
      // (and to the reply's usage shown in the chat, usage.ts).
      args.onUsage?.({ input: 812, output: 40 }, "stop");
    }
    expect(onUsage.mock.calls).toEqual([
      [{ input: 812, output: 40 }, "stop"],
      [{ input: 812, output: 40 }, "stop"],
    ]);
    // Without one (the app), the counts go to the chat's usage only, and no cap is asked: each transport asks its own.
    onUsage.mockClear();
    llm.completeChat.mockReset().mockResolvedValue('{"candidates": []}');
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 2, llm: DEFAULT_SETTINGS });
    const [app] = llm.completeChat.mock.calls[0];
    expect(app).toMatchObject({ baseUrl: DEFAULT_SETTINGS.baseUrl, model: DEFAULT_SETTINGS.model });
    app.onUsage?.({ input: 1, output: 1 }, null);
    expect(onUsage).not.toHaveBeenCalled();
    expect(app).not.toHaveProperty("maxTokens");
  });

  describe.each([false, true])("when no edit blocks the winner (auto %s)", (auto) => {
    it.each([
      [1, { punchMinSig: "9" }],
      [2, undefined],
      [2, { punchMargin: "0.3" }],
    ] as const)("keeps the usual note and re-runs later stages only for a change (trial %s, edit %j)", async (best, edit) => {
      llm.completeChat.mockResolvedValueOnce('{"candidates":[{"changes":{"punchMinSig":4}}]}').mockImplementationOnce(async () => {
        if (edit) initial.patch(edit);
        return JSON.stringify({ best });
      });
      await startTuning({ dataset, stages: ["punch"], trialsPerStage: 2, llm: DEFAULT_SETTINGS, auto });
      const { finishedNote } = useTuneStore.getState();
      expect(finishedNote).not.toContain("blocked");
      expect(finishedNote).toContain(best === 1 ? "Your settings won every tuned stage, so nothing changed" : "Done. Your processed files are unchanged.");
      if (edit) expect(usePipelineStore.getState()).toMatchObject(edit);
      if (best === 2) expect(usePipelineStore.getState().punchMinSig).toBe("4");
      expect(runs.map((r) => r.trial)).toEqual(best === 1 ? ["punch-1", "punch-2"] : ["punch-1", "punch-2", "backfill-1"]);
    });
  });

  it("asks with the flatten's goal and settings without the skill's step when the skills are off (the switch)", async () => {
    usePipelineStore.setState({ punchEnabled: false, backfillEnabled: false, flatten: true });
    evaluate.evaluateStage.mockImplementation(async () => ({ max_floor_trend: usePipelineStore.getState().flattenQ2 ? 0.2 : 0.97 }));
    const asked = (): string[] => llm.completeChat.mock.calls.map(([args]) => (args as { messages: { content: string }[] }).messages[1].content);
    const reply = () =>
      llm.completeChat
        .mockResolvedValueOnce('{"candidates": [{"changes": {"flattenQ2": true}}]}')
        .mockResolvedValueOnce('{"best": 2, "why": "the trend fell"}');

    reply();
    await startTuning({ dataset, stages: ["flatten"], trialsPerStage: 2, llm: DEFAULT_SETTINGS, skills: false });
    const [propose, judge] = asked();
    expect(propose).toContain(`Goal: ${STAGE_GOALS_WITHOUT_SKILLS.flatten}`);
    expect(judge).toContain(`Goal: ${STAGE_GOALS_WITHOUT_SKILLS.flatten}`);
    for (const text of [propose, judge]) {
      expect(text).not.toMatch(/a rising one wants flattenQ2|Use it when the shell floors climb|Raise it toward the data's coverage/);
    }

    // On (the default): the goal and the settings' help as written.
    llm.completeChat.mockReset();
    usePipelineStore.setState({ flattenQ2: false });
    reply();
    await startTuning({ dataset, stages: ["flatten"], trialsPerStage: 2, llm: DEFAULT_SETTINGS });
    const [on] = asked();
    expect(on).toContain(`Goal: ${STAGE_GOALS.flatten}`);
    expect(on).toMatch(/Use it when the shell floors climb with \|Q\| after the flatten/);
    expect(STAGE_GOALS.flatten.startsWith(STAGE_GOALS_WITHOUT_SKILLS.flatten.replace(/\.$/, ""))).toBe(true);
  });

  it("stops with an error when the user's settings fail to run", async () => {
    usePipelineStore.setState({ runStages: vi.fn(async () => "error") });
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 3, llm: DEFAULT_SETTINGS });
    const { stages, error, active } = useTuneStore.getState();
    expect(active).toBe(false);
    expect(error).toMatch(/punch: the run with the current settings failed/);
    expect(stages[0].status).toBe("failed");
    expect(llm.completeChat).not.toHaveBeenCalled();
    expect(api.promoteTrial).not.toHaveBeenCalled();
  });

  it("leaves no trial running or queued when the user stops during a trial", async () => {
    llm.completeChat.mockResolvedValueOnce('{"candidates": [{"changes": {"punchMinSig": 4}}, {"changes": {"punchMinSig": 6}}]}');
    usePipelineStore.setState({
      runStages: vi.fn(async (_stages: string[], opts?: RunOptions) => {
        if (opts?.tuning?.trial === "punch-2") {
          stopTuning(); // the user's Stop while trial 2 runs
          return "cancelled";
        }
        return "done";
      }),
    });
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 3, llm: DEFAULT_SETTINGS });
    const { stages, active, finishedNote } = useTuneStore.getState();
    expect(active).toBe(false);
    expect(finishedNote).toMatch(/^Stopped/);
    expect(usePipelineStore.getState().punchMinSig).toBe("");
    expect(stages[0].trials.map((t) => [t.n, t.status])).toEqual([[1, "done"], [2, "stopped"], [3, "skipped"]]);
  });

  it("under auto mode's budget, starts no trial that would end past the stage's time, judges those that ran, and counts the time", async () => {
    // Each trial's run takes a minute of the clock; the stage may take two and a half in all.
    let clock = 0;
    const now = vi.spyOn(performance, "now").mockImplementation(() => clock);
    usePipelineStore.setState({
      runStages: vi.fn(async () => {
        clock += 60_000;
        return "done";
      }),
    });
    llm.completeChat
      .mockResolvedValueOnce('{"candidates": [{"changes": {"punchMinSig": 4}}, {"changes": {"punchMinSig": 6}}]}')
      .mockResolvedValueOnce('{"best": 1, "why": "no better"}');
    const budget = { trials: 3, stageMs: 150_000, spentMs: {} as Record<string, number> };
    try {
      await startTuning({ dataset, stages: ["punch"], trialsPerStage: 3, llm: DEFAULT_SETTINGS, budget });
    } finally {
      now.mockRestore();
    }
    const [punch] = useTuneStore.getState().stages;
    // Trial 3 would start at 2:00 and end at 3:00, past 2:30: not run.
    expect(punch.trials.map((t) => [t.n, t.status])).toEqual([[1, "done"], [2, "done"], [3, "skipped"]]);
    expect(punch.message).toBe("1 of the 2 proposed trials not run: auto mode's time for tuning this stage was spent");
    expect(punch.best).toBe(1);
    expect(budget.spentMs.punch).toBe(120_000);
  });

  it("keeps a ring tuning on a full-size volume (trials of about a minute) within four minutes and a judging, and leaves no time for a second", async () => {
    // Made-up timings of the size a full-size volume gives: trials of about a minute, a proposal and a judging some 20 s each.
    for (const durations of [[70, 95, 50], [95, 95, 95], [50, 50, 50]]) {
      let clock = 0;
      let n = 0;
      const now = vi.spyOn(performance, "now").mockImplementation(() => clock);
      usePipelineStore.setState({
        ringsEnabled: true,
        runStages: vi.fn(async () => {
          clock += durations[n++] * 1000;
          return "done";
        }),
      });
      llm.completeChat.mockReset();
      llm.completeChat
        .mockImplementationOnce(async () => {
          clock += 20_000;
          return '{"candidates": [{"changes": {"ringPooledSectors": 48}}, {"changes": {"ringPooledSectors": 96}}]}';
        })
        .mockImplementationOnce(async () => {
          clock += 20_000;
          return '{"best": 1, "why": "no better"}';
        });
      const budget = { trials: 3, stageMs: 4 * 60_000, spentMs: {} as Record<string, number> };
      try {
        await startTuning({ dataset, stages: ["rings"], trialsPerStage: 3, llm: DEFAULT_SETTINGS, budget });
      } finally {
        now.mockRestore();
      }
      expect(useTuneStore.getState().error).toBeNull();
      // Never past the four minutes but for the judging, and none left for a second tuning of the rings.
      expect(budget.spentMs.rings).toBeLessThanOrEqual(4 * 60_000 + 20_000);
      expect(stageTimeLeft(budget, "rings")).toBeLessThanOrEqual(0);
    }
  });

  // Trial 1 of a stage whose existing output is what it would compute is not
  // computed: its job only says the output is there (nebula3d.server.tuning).
  describe("with trial 1 taken from the existing output", () => {
    // The job of each trial, as the pipeline store logs it: trial 1 ends on its
    // skip line after a second when `reuse`, else every trial computes for a minute.
    const trialJobs = (reuse: boolean, tick: (ms: number) => void) =>
      vi.fn(async (_stages: string[], opts?: RunOptions) => {
        const skipped = reuse && opts?.tuning?.trial === "punch-1";
        tick(skipped ? 1000 : 60_000);
        usePipelineStore.setState({
          startedAt: 0,
          times: [0, skipped ? 1000 : 60_000],
          events: skipped
            ? [{ type: "progress", stage: "punch", status: "skip", message: "demo_ringremoved_braggpunched.h5 exists" }, { type: "done" }]
            : [{ type: "progress", stage: "punch", status: "start" }, { type: "progress", stage: "punch", status: "done", message: "detected 12 peaks" }],
        });
        return "done";
      });
    // The pipeline run the tuning starts from, whose punch took `punchSeconds`.
    const lastRun = (datasetId: string, punchSeconds: number) =>
      usePipelineStore.setState({
        lastRun: { datasetId, stages: ["punch"], force: false, flattenEnabled: false, params: {} },
        startedAt: 0,
        times: [0, punchSeconds * 1000],
        events: [{ type: "progress", stage: "punch", status: "start" }, { type: "progress", stage: "punch", status: "done", message: "detected 12 peaks" }],
      });
    const TWO = '{"candidates": [{"changes": {"punchMinSig": 4}}, {"changes": {"punchMinSig": 6}}]}';

    it("asks the model the same questions and keeps the same trial", async () => {
      const asked: unknown[][] = [];
      for (const reuse of [false, true]) {
        usePipelineStore.setState({ punchMinSig: "", runStages: trialJobs(reuse, () => {}) });
        llm.completeChat.mockReset().mockResolvedValueOnce(TWO).mockResolvedValueOnce('{"best": 2, "why": "0 leftover peaks"}');
        api.promoteTrial.mockClear();
        await startTuning({ dataset: { ...dataset, id: `same-${reuse}` }, stages: ["punch"], trialsPerStage: 3, llm: DEFAULT_SETTINGS });
        const [punch] = useTuneStore.getState().stages;
        expect(punch.trials.map((t) => [t.n, t.status, t.reused ?? false])).toEqual([[1, "done", reuse], [2, "done", false], [3, "done", false]]);
        expect(promoted()).toEqual(["punch-2", "backfill-1"]); // the backfill after it is re-run on the kept punch
        asked.push(llm.completeChat.mock.calls.map(([args]) => (args as { messages: unknown }).messages));
      }
      expect(asked[0]).toHaveLength(2); // the proposal and the pick
      expect(asked[1]).toEqual(asked[0]);
    });

    it("under auto mode's budget, takes the stage's time in the last run for a trial's length, never the reused trial's second", async () => {
      // The stage may take two and a half minutes; trial 1 took a second.
      const outcome = async (id: string, punchSeconds: number | null) => {
        let clock = 0;
        const now = vi.spyOn(performance, "now").mockImplementation(() => clock);
        if (punchSeconds !== null) lastRun(id, punchSeconds);
        usePipelineStore.setState({ runStages: trialJobs(true, (ms) => (clock += ms)) });
        llm.completeChat.mockReset().mockResolvedValueOnce(TWO).mockResolvedValueOnce('{"best": 1, "why": "no better"}');
        const budget = { trials: 3, stageMs: 150_000, spentMs: {} as Record<string, number>, longestMs: {} as Record<string, number> };
        try {
          await startTuning({ dataset: { ...dataset, id }, stages: ["punch"], trialsPerStage: 3, llm: DEFAULT_SETTINGS, budget });
        } finally {
          now.mockRestore();
        }
        const [punch] = useTuneStore.getState().stages;
        return { trials: punch.trials.map((t) => t.status), budget };
      };
      // The punch took 200 s in the last run: a trial would end past the 150 s, so none is started.
      const long = await outcome("budget-long", 200);
      expect(long.trials).toEqual(["done", "skipped", "skipped"]);
      expect(long.budget.spentMs.punch).toBe(1000);
      expect(long.budget.longestMs.punch).toBe(200_000);
      expect(stageTimeLeft(long.budget, "punch")).toBeLessThanOrEqual(0);
      // It took 100 s: trial 2 fits (0:01 + 1:40) and runs for a minute; then that minute is the estimate, and trial 3 fits too.
      const short = await outcome("budget-short", 100);
      expect(short.trials).toEqual(["done", "done", "done"]);
      expect(short.budget.longestMs.punch).toBe(60_000);
      // No run of the stage in this session to go by: the first candidate is started, the next by its length.
      const unknown = await outcome("budget-unknown", null);
      expect(unknown.trials).toEqual(["done", "done", "done"]);
    });
  });
});
