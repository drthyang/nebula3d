// The Pilot works with the settings of the sample it works on, whichever
// sample is open meanwhile. Two samples whose settings all differ; what is
// checked is the run request the server gets, against the values typed for
// the sample (written out here by hand, never read back from the form). The
// server and its progress stream are faked, the model's replies scripted.
// Synthetic only.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Dataset } from "../../api/types";
import { useAgentEdits } from "../../state/agentEdits";
import { rememberConfig } from "../../state/configMemory";
import { runForms } from "../../state/datasetSettings";
import { useDatasetStore } from "../../state/datasetStore";
import { usePipelineStore, type PipelineConfig } from "../../state/pipelineStore";
import { clearDecisions } from "../apply/decisions";
import { useChatStore } from "../chatStore";
import { DEFAULT_SETTINGS } from "../settings";
import { callTool, CHAT_TOOLS, toolsWithSkills, type ToolContext } from "../tools";
import { startTuning, useTuneStore } from "../tune/tuner";

const llm = vi.hoisted(() => ({ completeChat: vi.fn() }));
vi.mock("../provider/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../provider/client")>()),
  completeChat: llm.completeChat,
}));
const api = vi.hoisted(() => ({ startTuningRun: vi.fn(), promoteTrial: vi.fn(), fetchDataset: vi.fn() }));
vi.mock("../../api/client", async (importOriginal) => ({ ...(await importOriginal<typeof import("../../api/client")>()), ...api }));
vi.mock("../tune/evaluate", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../tune/evaluate")>()),
  evaluateStage: vi.fn(async () => ({})),
}));

const A = "First-10K-a", A2 = "First-20K-b", B = "Second-20K-c";
const FORM_A: Partial<PipelineConfig> = { edgeTrim: "2", ringPooledSectors: "36", punchMinSig: "7", punchMargin: "0.04", punchSupercellH: "2", backfillMethod: "local", flattenIon: "Mn2+", pdfQMax: "9", pdfApod: "hann" };
const FORM_B: Partial<PipelineConfig> = { edgeTrim: "3", ringPooledSectors: "48", punchMinSig: "11", punchMargin: "0.2", punchSupercellH: "3", backfillMethod: "q_shell", flattenIon: "Tb3+", pdfQMax: "4", pdfApod: "gaussian" };
/** What the server must be sent for each, typed out. */
const SENT_A = { edge_trim: 2, rings_pooled_sectors: 36, punch_min_significance: 7, punch_margin: 0.04, punch_supercell_h: 2, backfill_method: "local", flatten_ion: "Mn2+", pdf_q_max: 9, pdf_apodization: "hann" };
const SENT_B = { edge_trim: 3, rings_pooled_sectors: 48, punch_min_significance: 11, punch_margin: 0.2, punch_supercell_h: 3, backfill_method: "q_shell", flatten_ion: "Tb3+", pdf_q_max: 4, pdf_apodization: "gaussian" };

const dataset = { id: A, stem: A, raw_name: "synthetic.nxs", temperature: "10K", stages: [] } as unknown as Dataset;
const ctx = (): ToolContext => ({ dataset, datasets: [dataset], userMessage: "Run the pipeline." });
const offered = toolsWithSkills(CHAT_TOOLS, false);
const open = (id: string) => useDatasetStore.getState().setDataset(id);
const patch = (p: Partial<PipelineConfig>) => usePipelineStore.getState().patch(p);
const form = () => usePipelineStore.getState();

interface Sent {
  dataset_id: string;
  params: Record<string, unknown>;
  tuning?: { trial: string };
}
let sent: Sent[] = [];
/** Called as each run's request reaches the server, before the run ends. */
let onRun: (r: Sent) => void = () => undefined;
let ends = "done"; // how the next run ends
class FakeSource {
  onmessage: ((e: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor() {
    setTimeout(() => this.onmessage?.({ data: JSON.stringify({ type: ends }) }), 0);
  }
  close() {}
}

const storage = new Map<string, string>();
let stop: () => void = () => undefined;
beforeEach(() => {
  storage.clear();
  sent = [];
  ends = "done";
  onRun = () => undefined;
  vi.stubGlobal("localStorage", { getItem: (k: string) => storage.get(k) ?? null, setItem: (k: string, v: string) => void storage.set(k, v), removeItem: (k: string) => void storage.delete(k) });
  vi.stubGlobal("EventSource", FakeSource);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: { body?: string }) => {
    if (url !== "/api/pipeline/run") throw new Error(`unexpected ${url}`);
    const r = JSON.parse(init!.body!) as Sent;
    sent.push(r);
    onRun(r);
    return new Response(JSON.stringify({ id: `j${sent.length}`, input: "x", status: "running", error: null, n_events: 0 }));
  }));
  api.startTuningRun.mockReset().mockResolvedValue({ run_id: "r", dataset_id: `${A}~tune~r` });
  api.promoteTrial.mockReset().mockResolvedValue({});
  api.fetchDataset.mockReset().mockImplementation(async (id: string) => ({ ...dataset, id }));
  llm.completeChat.mockReset();
  usePipelineStore.setState(usePipelineStore.getInitialState(), true);
  useTuneStore.setState(useTuneStore.getInitialState(), true);
  useChatStore.setState({ turns: [], busy: false });
  clearDecisions();
  // Each sample's settings typed with it open; the Pilot starts on the first.
  useDatasetStore.setState({ datasetId: B, closed: false });
  stop = rememberConfig();
  patch(FORM_B);
  open(A);
  patch(FORM_A);
});
afterEach(() => {
  stop();
  vi.unstubAllGlobals();
});

describe("a run asked for in the chat", () => {
  it("uses its own sample's settings with that sample open", async () => {
    await callTool(ctx(), "run_pipeline", {}, { tools: offered });
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatchObject({ dataset_id: A, params: SENT_A });
  });

  it("uses its own sample's settings with another sample open", async () => {
    open(B);
    await callTool(ctx(), "run_pipeline", {}, { tools: offered });
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatchObject({ dataset_id: A, params: SENT_A });
    expect(form()).toMatchObject(FORM_B);
  });

  it("leaves the other sample's own run to the other sample's settings", async () => {
    open(B);
    await callTool(ctx(), "run_pipeline", {}, { tools: offered });
    await form().runStages(["punch"]);
    expect(sent.map((r) => r.dataset_id)).toEqual([A, B]);
    expect(sent[1].params).toMatchObject(SENT_B);
  });

  it("uses its own with another temperature of the sample open, and an edit there does not reach it", async () => {
    open(A2);
    patch(FORM_B);
    await callTool(ctx(), "run_pipeline", {}, { tools: offered });
    expect(sent[0]).toMatchObject({ dataset_id: A, params: SENT_A });
  });

  it("takes an edit made on its own sample, after a look at the other", async () => {
    open(B);
    open(A);
    patch({ punchMargin: "0.07" });
    open(B);
    await callTool(ctx(), "run_pipeline", {}, { tools: offered });
    expect(sent[0]).toMatchObject({ dataset_id: A, params: { ...SENT_A, punch_margin: 0.07 } });
  });
});

it.each(["cancelled", "error"])("a run that ends %s leaves known the settings of the last one done, for the report", async (end) => {
  const run = async () => {
    await form().runStages(["punch"]);
    await vi.waitFor(() => expect(form().running).toBe(false));
  };
  await run();
  patch({ punchMinSig: "9" });
  ends = end;
  await run();
  patch({ punchMinSig: "10" });
  expect(runForms(A).map((f) => f.punchMinSig)).toEqual(["9", "7"]);
  ends = "done";
  await run();
  expect(runForms(A).map((f) => f.punchMinSig)).toEqual(["10"]);
});

describe("a tuning asked for in the chat", () => {
  const PROPOSE = '{"candidates":[{"changes":{"punchMinSig":5}},{"changes":{"punchMinSig":8}}]}';
  const tune = () => startTuning({ dataset, stages: ["punch"], trialsPerStage: 3, llm: { ...DEFAULT_SETTINGS, baseUrl: "http://scripted.invalid/v1", model: "scripted" }, skills: false });
  const check = () => {
    const trials = sent.filter((r) => r.tuning && r.params.punch_enabled);
    expect(sent.every((r) => r.dataset_id === A)).toBe(true);
    expect(trials.length).toBeGreaterThanOrEqual(3);
    // Every request holds the sample's own settings, the tuned one apart.
    // The typed settings, the two proposals, then the later stages once on the winner.
    const minSig = sent.map((r) => r.params.punch_min_significance);
    expect(minSig).toEqual([7, 5, 8, ...Array(minSig.length - 3).fill(5)]);
    expect(minSig.length).toBeGreaterThan(3);
    for (const [i, r] of sent.entries()) expect(r.params).toMatchObject({ ...SENT_A, punch_min_significance: minSig[i] });
    // The trial kept (the second) is on the sample's form, and the other sample's is as typed.
    open(B);
    expect(form()).toMatchObject(FORM_B);
    open(A);
    expect(form()).toMatchObject({ ...FORM_A, punchMinSig: "5" });
  };

  it("with no switch", async () => {
    llm.completeChat.mockResolvedValueOnce(PROPOSE).mockResolvedValue('{"best":2,"why":"scripted"}');
    await tune();
    check();
  });
  it("another sample opened while the model proposes", async () => {
    llm.completeChat.mockImplementationOnce(async () => (open(B), PROPOSE)).mockResolvedValue('{"best":2,"why":"scripted"}');
    await tune();
    check();
  });
  it("another sample opened during a trial", async () => {
    onRun = () => sent.length === 2 && open(B);
    llm.completeChat.mockResolvedValueOnce(PROPOSE).mockResolvedValue('{"best":2,"why":"scripted"}');
    await tune();
    check();
  });
  it("another sample opened while the model judges", async () => {
    llm.completeChat.mockResolvedValueOnce(PROPOSE).mockImplementation(async () => (open(B), '{"best":2,"why":"scripted"}'));
    await tune();
    check();
  });
  it("another sample opened and closed again during the trials", async () => {
    onRun = () => (sent.length === 2 ? open(B) : sent.length === 3 ? open(A) : undefined);
    llm.completeChat.mockResolvedValueOnce(PROPOSE).mockResolvedValue('{"best":2,"why":"scripted"}');
    await tune();
    check();
  });
  // Trials: punchMinSig 7 (typed), 5, 8; the third runs when the other temperature is first opened.
  it.each([
    ["put back", 1, "7"],
    ["kept", 3, "8"],
  ])("another temperature first opened during a trial that is %s has the values from before it", async (_, best, own) => {
    onRun = () => sent.length === 3 && open(A2);
    llm.completeChat.mockResolvedValueOnce(PROPOSE).mockResolvedValue(`{"best":${best},"why":"scripted"}`);
    await tune();
    expect(sent.slice(0, 3).map((r) => r.params.punch_min_significance)).toEqual([7, 5, 8]);
    expect(form()).toMatchObject(FORM_A);
    open(A);
    expect(form()).toMatchObject({ ...FORM_A, punchMinSig: own });
  });

  // The other sample in view all along, its punch switched off and its min σ the value that wins; this one's backfill off.
  it.each([["in the chat", false], ["by auto mode", true]])("another sample open from the start, a tuning %s: the stages, the trials, what is listed and what is kept are this sample's", async (_, auto) => {
    patch({ backfillEnabled: false });
    open(B);
    patch({ punchEnabled: false });
    llm.completeChat.mockResolvedValueOnce('{"candidates":[{"changes":{"punchMinSig":11}},{"changes":{"punchMinSig":8}}]}').mockResolvedValue('{"best":2,"why":"scripted"}');
    await startTuning({ dataset, stages: ["punch"], trialsPerStage: 3, llm: { ...DEFAULT_SETTINGS, baseUrl: "http://scripted.invalid/v1", model: "scripted" }, skills: false, auto });
    expect(sent.slice(0, 3).map((r) => [r.dataset_id, r.params.punch_min_significance, r.params.punch_margin])).toEqual([[A, 7, 0.04], [A, 11, 0.04], [A, 8, 0.04]]);
    const stages = useTuneStore.getState().stages;
    expect(stages.map((x) => [x.stage, x.status])).toEqual([["punch", "done"], ["backfill", "skipped"], ["flatten", "done"], ["pdf", "done"]]);
    const listed = (stage: string, key: string) => stages.find((x) => x.stage === stage)!.trials.map((t) => t.settings[key]);
    expect(listed("punch", "punchMinSig")).toEqual([7, 11, 8]);
    expect(listed("punch", "punchMargin")).toEqual([0.04, 0.04, 0.04]);
    expect(listed("pdf", "pdfApod")).toEqual(["hann"]);
    if (auto) expect(stages[0].adopted).toEqual({ punchMinSig: 11 });
    expect(form()).toMatchObject({ ...FORM_B, punchEnabled: false });
    open(A);
    expect(form()).toMatchObject({ ...FORM_A, punchMinSig: "11", backfillEnabled: false });
  });

  // The tuning writes punchMinSig alone; whatever else is edited meanwhile is the user's.
  const edits: [string, (then: () => void) => void][] = [
    ["during a trial", (edit) => void (onRun = () => { if (sent.length === 2) edit(); })],
    ["while the model judges", (edit) => void llm.completeChat.mockReset().mockResolvedValueOnce(PROPOSE).mockImplementation(async () => (edit(), '{"best":2,"why":"scripted"}'))],
  ];
  it.each(edits)("another setting of the stage edited %s stays", async (_, at) => {
    llm.completeChat.mockResolvedValueOnce(PROPOSE).mockResolvedValue('{"best":2,"why":"scripted"}');
    at(() => patch({ punchMargin: "0.09" }));
    await tune();
    expect(form()).toMatchObject({ ...FORM_A, punchMinSig: "5", punchMargin: "0.09" });
    // Each trial ran with the settings it is listed and judged with: those the tuning started from, and its own change.
    expect(sent.slice(0, 3).map((r) => [r.params.punch_min_significance, r.params.punch_margin])).toEqual([[7, 0.04], [5, 0.04], [8, 0.04]]);
    const { trials } = useTuneStore.getState().stages.find((s) => s.stage === "punch")!;
    expect(trials.map((t) => [t.settings.punchMinSig, t.settings.punchMargin])).toEqual([[7, 0.04], [5, 0.04], [8, 0.04]]);
  });
  it("such an edit stays with the winner the settings it had, and a temperature first opened then has it", async () => {
    onRun = () => {
      if (sent.length !== 3) return;
      patch({ punchMargin: "0.09" });
      open(A2);
    };
    llm.completeChat.mockResolvedValueOnce(PROPOSE).mockResolvedValue('{"best":1,"why":"scripted"}');
    await tune();
    expect(form()).toMatchObject({ ...FORM_A, punchMargin: "0.09" });
    open(A);
    expect(form()).toMatchObject({ ...FORM_A, punchMargin: "0.09" });
  });
  // The model repeats a value it does not change: the margin is no part of the tuning.
  const REPEATS = '{"candidates":[{"changes":{"punchMinSig":5,"punchMargin":0.04}},{"changes":{"punchMinSig":8,"punchMargin":0.04}}]}';
  it.each(edits)("an edit made %s of a setting the proposals only repeat stays", async (when, at) => {
    at(() => patch({ punchMargin: "0.09" }));
    llm.completeChat.mockReset().mockResolvedValueOnce(REPEATS).mockImplementation(async () => (when === "during a trial" || patch({ punchMargin: "0.09" }), '{"best":2,"why":"scripted"}'));
    await tune();
    expect(sent.slice(0, 3).map((r) => [r.params.punch_min_significance, r.params.punch_margin])).toEqual([[7, 0.04], [5, 0.04], [8, 0.04]]);
    expect(form()).toMatchObject({ ...FORM_A, punchMinSig: "5", punchMargin: "0.09" });
  });
  // The same value written another way, or a blank field for the value it stands for (the shown default, which the server takes).
  const BLANK: [keyof PipelineConfig, "rings" | "punch" | "flatten", number, Record<string, unknown>, string][] = [
    ["ringPooledSectors", "rings", 72, { ringPooledWindow: 8 }, "36"],
    ["ringPooledWindow", "rings", 5, { ringPooledSectors: 48 }, "7"],
    ["punchMinSig", "punch", 5, { punchMargin: 0.06 }, "9"],
    ["punchHGuard", "punch", 0.12, { punchMargin: 0.06 }, "0.2"],
    ["punchSearchFloor", "punch", 27, { punchMargin: 0.06 }, "40"],
    ["punchProfileNSigma", "punch", 0.5, { punchMargin: 0.06 }, "1.5"],
    ["punchMargin", "punch", 0.02, { punchMinSig: 9 }, "0.09"],
    ["flattenFitQMax", "flatten", 10, { flattenQ2: true }, "14"],
  ];
  it.each([...BLANK.map((b) => ["", ...b] as const), ...["0.040", ".04"].map((was) => [was, "punchMargin", "punch", 0.04, { punchMinSig: 9 }, "0.09"] as const)])(
    "a field that reads '%s', %s of the %s, repeated as %s: an edit of it stays", async (was, key, stage, value, changes, edit) => {
      patch({ [key]: was });
      onRun = () => { if (sent.length === 2) patch({ [key]: edit }); };
      llm.completeChat.mockResolvedValueOnce(JSON.stringify({ candidates: [{ changes: { ...changes, [key]: value } }] })).mockResolvedValue('{"best":2,"why":"scripted"}');
      await startTuning({ dataset, stages: [stage], trialsPerStage: 2, llm: { ...DEFAULT_SETTINGS, baseUrl: "http://scripted.invalid/v1", model: "scripted" }, skills: false });
      expect(form()).toMatchObject({ ...FORM_A, ...Object.fromEntries(Object.entries(changes).map(([k, v]) => [k, typeof v === "number" ? String(v) : v])), [key]: edit });
      // The page marks what the tuning kept, not what it only repeated.
      expect(useAgentEdits.getState().last!.fields).toEqual(Object.keys(changes));
    });
  it.each(["0.040", ""])("a field that reads '%s', repeated: an edit made in another window stays", async (was) => {
    const KEY = "nebula3d.configByDataset.v1";
    patch({ punchMargin: was });
    onRun = () => {
      if (sent.length !== 2) return;
      open(B);
      const all = JSON.parse(storage.get(KEY)!);
      all[A] = { ...all[A], punchMargin: "0.09" };
      storage.set(KEY, JSON.stringify(all));
    };
    llm.completeChat.mockResolvedValueOnce(`{"candidates":[{"changes":{"punchMinSig":5,"punchMargin":${was || 0.02}}}]}`.replace("0.040", "0.04")).mockResolvedValue('{"best":2,"why":"scripted"}');
    await tune();
    expect(form()).toMatchObject(FORM_B);
    open(A);
    expect(form()).toMatchObject({ ...FORM_A, punchMinSig: "5", punchMargin: "0.09" });
  });
  it("a setting one trial changed and the winner repeats goes back to its value", async () => {
    llm.completeChat.mockResolvedValueOnce('{"candidates":[{"changes":{"punchMargin":0.05}},{"changes":{"punchMinSig":8,"punchMargin":0.04}}]}').mockResolvedValue('{"best":3,"why":"scripted"}');
    await tune();
    expect(sent.slice(0, 3).map((r) => [r.params.punch_min_significance, r.params.punch_margin])).toEqual([[7, 0.04], [7, 0.05], [8, 0.04]]);
    expect(form()).toMatchObject({ ...FORM_A, punchMinSig: "8" });
  });
  it("a trial lists the settings its own sample's model has, with another sample's modulation in view", async () => {
    // The tail footprint has no H guard, but with a declared modulation: B declares one.
    patch({ punchFootprint: "tail" });
    open(B);
    patch({ modulationK: "1/3, 0, 0" });
    llm.completeChat.mockResolvedValueOnce(PROPOSE).mockResolvedValue('{"best":2,"why":"scripted"}');
    await tune();
    const { trials } = useTuneStore.getState().stages.find((s) => s.stage === "punch")!;
    expect(trials.map((t) => t.settings.punchMinSig)).toEqual([7, 5, 8]);
    expect(trials.map((t) => "punchHGuard" in t.settings)).toEqual([false, false, false]);
  });
  it("the next stage's proposal is told the settings the kept trial ran with, not an edit made since", async () => {
    onRun = () => { if (sent.length === 2) patch({ punchMargin: "0.09" }); };
    llm.completeChat.mockResolvedValueOnce(PROPOSE).mockResolvedValueOnce('{"best":2,"why":"scripted"}').mockResolvedValue('{"candidates":[]}');
    await startTuning({ dataset, stages: ["punch", "backfill"], trialsPerStage: 3, llm: { ...DEFAULT_SETTINGS, baseUrl: "http://scripted.invalid/v1", model: "scripted" }, skills: false });
    const asked = JSON.stringify(llm.completeChat.mock.calls[2]).replace(/\\/g, "");
    expect(asked).toMatch(/"punchMinSig": ?5/);
    expect(asked).toMatch(/"punchMargin": ?0\.04/);
    expect(asked).not.toMatch(/"punchMargin": ?0\.09/);
    expect(form().punchMargin).toBe("0.09");
  });
  it("an edit made on the sample in another window stays", async () => {
    const KEY = "nebula3d.configByDataset.v1";
    onRun = () => {
      if (sent.length !== 2) return;
      open(B);
      const saved = JSON.parse(storage.get(KEY)!);
      storage.set(KEY, JSON.stringify({ ...saved, [A]: { ...saved[A], punchMargin: "0.09", pdfQMax: "8" } }));
    };
    llm.completeChat.mockResolvedValueOnce(PROPOSE).mockResolvedValue('{"best":2,"why":"scripted"}');
    await tune();
    open(A);
    expect(form()).toMatchObject({ ...FORM_A, punchMinSig: "5", punchMargin: "0.09", pdfQMax: "8" });
  });
});
