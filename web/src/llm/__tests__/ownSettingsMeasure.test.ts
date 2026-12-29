// A tuning's trials are measured with the settings of the dataset it tunes.
// A trial is read through a view of that dataset (`<dataset>~tune~<run>~punch-2`),
// which has no settings of its own. The whole tuning runs here, its real
// measurement (tune/evaluate.ts) included; the server and the model are
// scripted, the cuts made up.
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { Dataset } from "../../api/types";
import { rememberConfig } from "../../state/configMemory";
import { useDatasetStore } from "../../state/datasetStore";
import { settingsOf, usePipelineStore } from "../../state/pipelineStore";
import { loadPipelineContext } from "../context/loadContext";
import { DEFAULT_SETTINGS } from "../settings";
import { callTool } from "../tools";
import { startTuning, useTuneStore } from "../tune/tuner";
import { labelsOn, makeSlice } from "./helpers";
import { installBackend } from "./syntheticCrystal";

const llm = vi.hoisted(() => ({ completeChat: vi.fn() }));
vi.mock("../provider/client", async (original) => ({ ...(await original<typeof import("../provider/client")>()), completeChat: llm.completeChat }));
const api = vi.hoisted(() => ({
  fetchBraggProfile: vi.fn(), fetchConsistencyCheck: vi.fn(), fetchDataset: vi.fn(), fetchDpdfFeatures: vi.fn(), fetchDpdfMeta: vi.fn(),
  fetchDpdfSlice: vi.fn(), fetchMeta: vi.fn(), fetchProtectedLabels: vi.fn(), fetchRingDiagnostics: vi.fn(), fetchRingIsotropy: vi.fn(),
  fetchShellFloors: vi.fn(), fetchSlice: vi.fn(), fetchUbCheck: vi.fn(), fetchVolumeCoverage: vi.fn(), fetchVolumeTexture: vi.fn(),
  startTuningRun: vi.fn(), promoteTrial: vi.fn(), runPipeline: vi.fn(),
}));
vi.mock("../../api/client", async (original) => ({ ...(await original<typeof import("../../api/client")>()), ...api }));

const stages = ["raw", "ringremoved", "braggpunched"];
const dataset = (id: string) => ({ id, stem: id, raw_name: "synthetic.nxs", temperature: null, stages: stages.map((name) => ({ name, exists: true, kind: "hkl", volume_id: `${id}.${name}` })) }) as unknown as Dataset;
const open = (id: string) => useDatasetStore.getState().setDataset(id);
let onRun: (n: number) => void = () => undefined;
let stop = () => {};

beforeEach(() => {
  installBackend(api);
  // Left by the punch on the H–L cut, 1/15 r.l.u. a voxel: sharp peaks at H = 1, −1 and 2 (L = 1).
  const noise = (ix: number, iy: number) => ((ix * 7919 + iy * 104729) % 1000) / 500 - 1;
  const at = [51, 21, 66];
  api.fetchSlice.mockImplementation(async (id: string, plane: string) =>
    makeSlice(73, 73, (_x, _y, ix, iy) => 1 + 0.02 * noise(ix, iy) + (id.endsWith("braggpunched") && plane === "h0l" ? at.reduce((s, cx) => s + 2 * Math.exp(-((ix - cx) ** 2 + (iy - 51) ** 2) / 2), 0) : 0), { half: 2.4 }));
  api.fetchProtectedLabels.mockRejectedValue(new Error("none"));
  api.fetchDataset.mockImplementation(async (id: string) => dataset(id));
  api.promoteTrial.mockResolvedValue({});
  let n = 0;
  api.runPipeline.mockImplementation(async () => (onRun(++n), { id: `j${n}` }));
  vi.stubGlobal("EventSource", class {
    onmessage: ((e: { data: string }) => void) | null = null;
    constructor() { setTimeout(() => this.onmessage?.({ data: '{"type":"done"}' }), 0); }
    close() {}
  });
  llm.completeChat.mockReset().mockResolvedValueOnce('{"candidates":[{"changes":{"punchMinSig":6}}]}').mockResolvedValue('{"best":1,"why":"scripted"}');
  usePipelineStore.setState(usePipelineStore.getInitialState(), true);
  useTuneStore.setState(useTuneStore.getInitialState(), true);
});
afterEach(() => {
  stop();
  onRun = () => undefined;
  vi.unstubAllGlobals();
  useDatasetStore.getState().resetDataset();
});

// With the cell doubled along H, H = ±1 are no Bragg nodes: one peak missed at a node (H = 2), two sharp ones off them.
it.each([
  ["mysample", null],
  ["First-10K-a", null],
  ["First-10K-a", "Second-20K-c"],
  ["First-10K-a", "First-20K-b"],
])("the trials of %s are counted on its own doubled cell (opened meanwhile: %s)", async (id, other) => {
  open(id);
  stop = rememberConfig();
  usePipelineStore.getState().patch({ punchSupercellH: "2" });
  api.startTuningRun.mockResolvedValue({ run_id: "r", dataset_id: `${id}~tune~r` });
  onRun = (n) => {
    if (n !== 1 || !other) return;
    open(other);
    usePipelineStore.getState().patch({ punchSupercellH: "3" });
  };
  await startTuning({ dataset: dataset(id), stages: ["punch"], trialsPerStage: 2, llm: { ...DEFAULT_SETTINGS, baseUrl: "http://scripted.invalid/v1", model: "scripted" }, skills: false });
  const { trials } = useTuneStore.getState().stages.find((s) => s.stage === "punch")!;
  expect(trials.map((t) => [t.evaluation?.leftover_at_nodes, t.evaluation?.leftover_off_lattice_sharp])).toEqual([[1, 2], [1, 2]]);
  // What the judge reads.
  expect(JSON.stringify(llm.completeChat.mock.calls[1][0].messages)).toContain('leftover_at_nodes\\":1');
});

it.each([
  ["First-10K-a", "Other-20K-a"],
  ["First-10K-a~tune~r", "Other-20K-a"],
  ["First-10K-a~tune~r", "First-20K-b"],
])("opening %s from %s measures on the punch's recorded cell", async (id, other) => {
  open("First-10K-a");
  stop = rememberConfig();
  usePipelineStore.getState().patch({ punchSupercellH: "2" });
  const labels = labelsOn(makeSlice(73, 73, () => 0, { half: 2.4 }), () => 0);
  labels.header.cell = [2, 1, 1];
  api.fetchProtectedLabels.mockResolvedValue(labels);
  usePipelineStore.getState().patch({ punchSupercellH: "4" }); // the source form changed since the punch
  open(other);
  usePipelineStore.getState().patch({ punchSupercellH: "3" });
  open(id);
  const result = await loadPipelineContext(dataset(id), { records: false });
  expect(result.scan?.supercell).toEqual([2, 1, 1]);
});

it("a tuned result keeps its own band but uses the source trim and, without a record, the source cell", async () => {
  open("mysample");
  stop = rememberConfig();
  usePipelineStore.getState().patch({ punchSupercellH: "2", edgeTrim: "0" });
  open("other");
  const tuned = dataset("mysample~tune~r");
  open(tuned.id);
  usePipelineStore.getState().patch({ punchMinSig: "9", pdfQMax: "4" });
  const result = await loadPipelineContext(tuned, { records: false });
  expect(result.scan?.supercell).toEqual([2, 1, 1]);
  const coverage = await callTool({ dataset: tuned, datasets: [tuned] }, "qmax_coverage", {});
  expect(api.fetchVolumeCoverage).toHaveBeenCalledWith("mysample~tune~r.raw", 0);
  expect(JSON.parse(coverage.text).settings.pdfQMax).toBe("4");
  open("mysample");
  expect(settingsOf(tuned.id).punchMinSig).toBe("9");
});
