// Which sample a report is of (report/open.ts): an auto run's report opened
// while another sample is in view is the run's sample's, title and numbers.
// The backend is the synthetic crystal's stand-in; nothing measured.
import { beforeEach, expect, it, vi } from "vitest";

import type { Dataset } from "../../api/types";
import { appReportTurn } from "../auto/report";
import { newRun, useAutoStore } from "../auto/store";
import { startClock, stopClock } from "../clock";
import type { ChatTurn } from "../chatStore";
import { openReport } from "../report/open";
import { DEFAULT_SETTINGS } from "../settings";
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
