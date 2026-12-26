// Which sample a report is of (report/open.ts): an auto run's report opened
// while another sample is in view is the run's sample's, title and numbers.
// The backend is the synthetic crystal's stand-in; nothing measured.
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Dataset } from "../../api/types";
import { appReportTurn } from "../auto/report";
import { newRun, useAutoStore } from "../auto/store";
import { startClock, stopClock } from "../clock";
import type { AgentStep } from "../agent";
import { useChatStore, type ChatTurn } from "../chatStore";
import { openReport } from "../report/open";
import { DEFAULT_SETTINGS } from "../settings";
import { useTuneStore } from "../tune/tuner";
import { DATASET, freshConsole, installBackend } from "./syntheticCrystal";

const api = vi.hoisted(() => ({
  fetchBraggProfile: vi.fn(), fetchConsistencyCheck: vi.fn(), fetchDataset: vi.fn(), fetchDpdfFeatures: vi.fn(), fetchDpdfMeta: vi.fn(),
  fetchDpdfSlice: vi.fn(), fetchMeta: vi.fn(), fetchProtectedLabels: vi.fn(), fetchRingDiagnostics: vi.fn(), fetchRingIsotropy: vi.fn(),
  fetchShellFloors: vi.fn(), fetchSlice: vi.fn(), fetchUbCheck: vi.fn(), compareLaueClasses: vi.fn(), fetchVolumeCoverage: vi.fn(),
  fetchVolumeTexture: vi.fn(), fetchStaleOutputs: vi.fn(async () => ({ stale: {} })), isTuningView: () => false,
}));
vi.mock("../../api/client", () => api);

const OTHER = { ...DATASET, id: "other_b", stem: "other_b", raw_name: "other_b.nxs", temperature: "77 K", stages: [] } as unknown as Dataset;
const run = () => ({ ...newRun({ id: "A1", dataset: DATASET.id, clock: stopClock(startClock(0, 60_000), 30_000), limits: { minutes: 30, fixesPerStage: 2, replies: 12, costUsd: 2, fixRounds: 6, reportRounds: 4 }, snapshot: {}, costUsd: 0 }), state: "done" as const, appReport: "stopped" as const, reportTurn: 7 });
const reply = (id: number): ChatTurn => ({ id, role: "assistant", content: "", steps: [] });
const open = (turn: ChatTurn, datasets = [DATASET, OTHER], dataset = OTHER) => openReport({ dataset, datasets, turn, question: "", llm: DEFAULT_SETTINGS });

beforeEach(() => {
  installBackend(api);
  freshConsole();
  useAutoStore.setState({ run: run() });
});

it.each([["the app's own report", () => appReportTurn(run())], ["the report reply", () => reply(7)]])("%s of an auto run is its own sample's, with another in view", async (_, turn) => {
  const inView = await open(turn(), undefined, DATASET);
  const r = await open(turn());
  expect(r.dataset.rawName).toBe(DATASET.raw_name);
  expect(r.auto).toBeDefined();
  expect({ ...r, created: "" }).toEqual({ ...inView, created: "" });
});

it("another reply's report stays the sample in view", async () => {
  expect((await open(reply(3))).dataset.rawName).toBe("other_b.nxs");
});

it("of a sample no longer there, no report of another one", async () => {
  await expect(open(reply(7), [OTHER])).rejects.toThrow("the report could not be built");
});

// The page keeps the trials of one tuning, the last. Each here chose another value for a reason of its own.
const tuned = (id: string, minutes: number, status: AgentStep["status"] = "done", result = "{}"): AgentStep => ({ id, name: "tune_pipeline", args: {}, status, summary: `${minutes} min`, result });
const lastTuning = (dataset: string, value: number, why: string) =>
  useTuneStore.setState({
    run: { run_id: "r", dataset_id: `${dataset}~tune~r` } as never,
    stages: [{ stage: "punch", tuned: true, status: "done", best: 2, why, trials: [{ n: 1, changes: {}, settings: {}, status: "done" }, { n: 2, changes: { punchMinSig: value }, settings: {}, status: "done" }] }],
  });
const said = (steps: AgentStep[]) => useChatStore.getState().addTurn({ role: "assistant", content: "", steps });
const turnOf = (step: string) => useChatStore.getState().turns.find((t) => t.steps?.some((s) => s.id === step))!;

describe("the tuning in a report", () => {
  beforeEach(() => {
    useChatStore.getState().clear();
    useChatStore.setState({ live: null });
    useTuneStore.setState(useTuneStore.getInitialState(), true);
    useAutoStore.setState({ run: null });
  });
  const autoTuned = () => {
    said([tuned("a", 3)]);
    useAutoStore.setState({ run: { ...run(), reportTurn: null, steps: [tuned("a", 3)], turns: useChatStore.getState().turns.slice(-1).map((t) => t.id) } });
  };
  const autoReport = () => open(appReportTurn(useAutoStore.getState().run!));

  it("is the run's own, while it is the last one", async () => {
    autoTuned();
    lastTuning(DATASET.id, 6, "alpha winner");
    expect((await autoReport()).tuning).toMatchObject([{ why: "alpha winner", trials: [{}, { changes: "punchMinSig=6", chosen: true }] }]);
  });

  it.each([["another sample", OTHER.id], ["the same sample, a later reply", DATASET.id]])("of a later tuning of %s: left out", async (_, id) => {
    autoTuned();
    said([tuned("b", 4)]);
    lastTuning(id, 12, "beta winner");
    const r = await autoReport();
    expect(r.dataset.rawName).toBe(DATASET.raw_name);
    expect(r.tuning).toBeNull();
    expect(JSON.stringify(r)).not.toMatch(/beta winner|punchMinSig=12/);
  });

  it("of a later tuning with the same call id and the same summary: left out, and the later reply's own", async () => {
    autoTuned();
    said([tuned("a", 3)]);
    lastTuning(DATASET.id, 12, "beta winner");
    expect((await autoReport()).tuning).toBeNull();
    const [first, later] = useChatStore.getState().turns;
    expect((await open(first, undefined, DATASET)).tuning).toBeNull();
    expect((await open(later, undefined, DATASET)).tuning).toMatchObject([{ why: "beta winner" }]);
  });

  it("of an auto run's tuning after a chat reply's: not in that reply's report", async () => {
    said([tuned("c", 3)]);
    autoTuned();
    lastTuning(DATASET.id, 12, "beta winner");
    expect((await open(turnOf("c"), undefined, DATASET)).tuning).toBeNull();
    expect((await autoReport()).tuning).toMatchObject([{ why: "beta winner" }]);
  });

  it("whose reply is gone from the chat: left out, as whose it is cannot be told", async () => {
    autoTuned();
    useChatStore.getState().clear();
    lastTuning(DATASET.id, 12, "beta winner");
    expect((await autoReport()).tuning).toBeNull();
  });

  it("of one under way in the reply being written: left out", async () => {
    autoTuned();
    useChatStore.setState({ live: { content: "", reasoning: "", steps: [tuned("b", 0, "running")] } });
    lastTuning(DATASET.id, 12, "beta winner");
    expect((await autoReport()).tuning).toBeNull();
  });

  it("a later one that was refused leaves the earlier reply's its own, and has none", async () => {
    said([tuned("a", 3)]);
    said([tuned("b", 0, "error", "Error: tuning waits for the skill")]);
    lastTuning(OTHER.id, 6, "alpha winner");
    expect((await open(turnOf("a"))).tuning).toMatchObject([{ why: "alpha winner" }]);
    expect((await open(turnOf("b"))).tuning).toBeNull();
  });

  it("one that failed after its trials keeps them", async () => {
    said([tuned("a", 0, "error", "Error: tuning stopped: punch: the run failed")]);
    lastTuning(OTHER.id, 6, "alpha winner");
    expect((await open(turnOf("a"))).tuning).toMatchObject([{ why: "alpha winner" }]);
  });

  it("a reply's report opened with another sample in view has none", async () => {
    said([tuned("a", 3)]);
    lastTuning(DATASET.id, 6, "alpha winner");
    expect((await open(turnOf("a"))).tuning).toBeNull();
    expect((await open(turnOf("a"), undefined, DATASET)).tuning).not.toBeNull();
    expect((await open(turnOf("a"), undefined, { ...DATASET, id: `${DATASET.id}~tune~r` })).tuning).not.toBeNull();
  });
});
