// Each place the Pilot reads or writes settings, one test each: with another
// sample in view, what the server is asked, what the reply lists and where a
// change lands are the Pilot's own sample's. The two samples' values all
// differ, and what is expected is typed out by hand, never read from a form.
// Synthetic only: the server is a stand-in.

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { rememberConfig } from "../../state/configMemory";
import { useDatasetStore } from "../../state/datasetStore";
import { settingsOf, usePipelineStore, type PipelineConfig } from "../../state/pipelineStore";
import { applyCard, applyOnClick, offerRun, proposeFromReply, retireCovered, undoDecision } from "../apply/actions";
import { clearDecisions, useDecisionStore } from "../apply/decisions";
import { useChatStore } from "../chatStore";
import { ProposalCards } from "../components/ProposalCards";
import { callTool, CHAT_TOOLS, type ToolContext } from "../tools";
import { laueRequest } from "../tools/shared/laueRequest";
import { DATASET, DATASETS, freshConsole, installBackend } from "./syntheticCrystal";

const api = vi.hoisted(() => ({
  fetchBraggProfile: vi.fn(), fetchConsistencyCheck: vi.fn(), fetchDataset: vi.fn(), fetchDpdfFeatures: vi.fn(),
  fetchDpdfMeta: vi.fn(), fetchDpdfSlice: vi.fn(), fetchMeta: vi.fn(), fetchProtectedLabels: vi.fn(),
  fetchRingDiagnostics: vi.fn(), fetchRingSurvey: vi.fn(), fetchBraggSense: vi.fn(), fetchRingIsotropy: vi.fn(),
  fetchShellFloors: vi.fn(), fetchSlice: vi.fn(), fetchUbCheck: vi.fn(), compareLaueClasses: vi.fn(),
  fetchVolumeCoverage: vi.fn(), fetchVolumeTexture: vi.fn(), regridDataset: vi.fn(),
}));
vi.mock("../../api/client", () => api);

const A = DATASET.id, B = "Other-60K-b";
const CUSTOM = "-x,-y,z";
const TYPED_A: Partial<PipelineConfig> = {
  punchSupercellH: "2", punchSupercellK: "3", punchSupercellL: "4", ringSliceAxis: "K", edgeTrim: "2", punchMinSig: "7", punchMargin: "0.07",
  punchFootprint: "ellipsoid", pdfQMin: "0.35", pdfQMax: "3.9", symmetryLaue: CUSTOM, flatten: false, backfillEnabled: false,
};
const TYPED_B: Partial<PipelineConfig> = {
  punchSupercellH: "5", punchSupercellK: "6", punchSupercellL: "7", ringSliceAxis: "L", edgeTrim: "3", punchMinSig: "11", punchMargin: "0.2",
  punchFootprint: "tail", pdfQMin: "0.6", pdfQMax: "3.1", symmetryLaue: "mmm", flatten: true, backfillEnabled: true,
};
const CELL_A = [2, 3, 4];

const ctx = (userMessage = ""): ToolContext => ({ dataset: DATASET, datasets: DATASETS, userMessage });
const live = () => usePipelineStore.getState();
const run = async (name: string, args: Record<string, unknown> = {}, said = "") => {
  const r = await callTool(ctx(said), name, args, { tools: CHAT_TOOLS });
  expect(r.ok, r.text).toBe(true);
  return JSON.parse(r.text) as Record<string, unknown>;
};

let stop = () => {};
beforeEach(() => {
  vi.clearAllMocks();
  installBackend(api);
  freshConsole();
  clearDecisions();
  useChatStore.setState({ turns: [], busy: false });
  useDatasetStore.setState({ datasetId: B, closed: false });
  stop = rememberConfig();
  live().patch(TYPED_B);
  useDatasetStore.getState().setDataset(A);
  live().patch(TYPED_A);
  useDatasetStore.getState().setDataset(B);
});
afterEach(() => {
  expect(useDatasetStore.getState().datasetId).toBe(B);
  stop();
  useDatasetStore.getState().resetDataset();
});

describe("a tool asks the server with its own sample's settings", () => {
  it("ub_check: the punch cell", async () => {
    await run("ub_check");
    expect(api.fetchUbCheck.mock.calls.map((c) => c[1])).toEqual([CELL_A]);
  });

  it("regrid_refined_ub: the punch cell", async () => {
    const r = await run("regrid_refined_ub", {}, "The UB is turned: regrid the volume onto the refined UB.");
    expect(api.regridDataset.mock.calls.map((c) => [c[0], c[1]])).toEqual([[A, CELL_A]]);
    expect(r.bragg_nodes_every).toEqual(CELL_A);
  });

  it("ring_survey: the slice axis and the edge trim", async () => {
    await run("ring_survey");
    expect(api.fetchRingSurvey.mock.calls.map((c) => [c[1], c[2]])).toEqual([["K", 2]]);
  });

  it("bragg_sense: the run's parameters", async () => {
    await run("bragg_sense");
    expect(api.fetchBraggSense).toHaveBeenCalledTimes(1);
    expect(api.fetchBraggSense.mock.calls[0][1]).toMatchObject({ edge_trim: 2, punch_supercell_h: 2, punch_supercell_k: 3, punch_supercell_l: 4 });
  });

  it("the Laue comparison: the parameters it reads and the custom class", () => {
    const req = laueRequest(DATASET)!;
    expect(req.params).toMatchObject({ edge_trim: 2, punch_supercell_h: 2, punch_supercell_k: 3, punch_supercell_l: 4, punch_margin: 0.07 });
    expect(req.extra).toEqual([CUSTOM]);
  });
});

describe("a tool lists its own sample's settings", () => {
  const tuned = `${A}~tune~20261230T120000-abcd`;
  it.each([
    { id: A, h: 2.05, modulation: { cell: [3, 1, 1] }, punch_cell: [3, 1, 1], near_bragg_nodes: 0 },
    { id: A, h: 2.05, modulation: null, punch_cell: CELL_A, near_bragg_nodes: 1 },
    { id: tuned, h: 2.05, modulation: { cell: [3, 1, 1] }, punch_cell: [3, 1, 1], near_bragg_nodes: 0 },
    { id: tuned, h: 1.05, modulation: null, punch_cell: CELL_A, near_bragg_nodes: 0 },
  ])("grain_check: $id with modulation $modulation", async ({ id, h, modulation, punch_cell, near_bragg_nodes }) => {
    if (id === tuned) {
      useDatasetStore.getState().setDataset(tuned);
      useDatasetStore.getState().setDataset(B);
      expect(settingsOf(tuned).punchSupercellH).toBe("");
    }
    const center_hkl = [h, 0, 0];
    const peaks = [{ source_node_hkl: null, center_hkl, intensity: 100 }];
    api.fetchBraggProfile.mockResolvedValueOnce({ has_profile: true, modulation, peaks });
    const dataset = { ...DATASET, id };
    const r = await callTool({ dataset, datasets: [dataset] }, "grain_check", {}, { tools: CHAT_TOOLS });
    expect(r.ok, r.text).toBe(true);
    expect(api.fetchBraggProfile).toHaveBeenCalledWith(id);
    expect(JSON.parse(r.text)).toMatchObject({
      punch_cell, judged: 1, near_bragg_nodes, far: near_bragg_nodes ? [] : [{ hkl: center_hkl }],
    });
    expect(live()).toMatchObject(TYPED_B);
  });

  it("configure_settings", async () => {
    expect((await run("configure_settings", { all: true })).settings).toMatchObject({ punchMinSig: "7", ringSliceAxis: "K", edgeTrim: "2", pdfQMax: "3.9", flatten: false });
  });

  it("qmax_coverage: the |Q| band", async () => {
    const r = await run("qmax_coverage");
    expect(r.settings).toMatchObject({ pdfQMin: "0.35", pdfQMax: "3.9" });
    expect(r).toMatchObject({ transform_reach_q: 3.9 });
  });

  it("run_pipeline: the stages its sample has switched on", async () => {
    const runStages = vi.fn(async () => "done");
    usePipelineStore.setState({ runStages } as never);
    await run("run_pipeline", { from_stage: "punch" }, "Run the pipeline.");
    const [stages, opts] = runStages.mock.calls[0] as unknown as [string[], { datasetId: string }];
    expect(opts.datasetId).toBe(A);
    expect(stages).toEqual(["rings", "punch", "pdf", "pdf_check"]);
  });
});

describe("a change lands on its own sample, read from there", () => {
  it("update_settings in the chat", async () => {
    const r = await run("update_settings", { changes: { punchMinSig: 6 } });
    expect(r.changed).toEqual([expect.objectContaining({ setting: "punchMinSig", from: 7, to: 6 })]);
    expect(settingsOf(A)).toMatchObject({ ...TYPED_A, punchMinSig: "6" });
    expect(live()).toMatchObject(TYPED_B);
  });

  it("update_settings to the value the other sample has is a change", async () => {
    await run("update_settings", { changes: { punchMinSig: 11 } });
    expect(settingsOf(A).punchMinSig).toBe("11");
  });

  const card = (answer: string) => {
    proposeFromReply(1, [], answer, A);
    return useDecisionStore.getState().proposals;
  };

  it("a card of a reply starts from its sample's value", () => {
    expect(card("Try punchMinSig 6.").map((p) => [p.dataset, p.from, p.shown])).toEqual([[A, { punchMinSig: "7" }, { from: "7", to: "6" }]]);
  });

  it("Apply, edited: the change, its record and the run it calls for", async () => {
    const [p] = card("Try punchMinSig 6.");
    await applyCard(p, ctx(), { punchMinSig: "9" });
    expect(settingsOf(A).punchMinSig).toBe("9");
    expect(live()).toMatchObject(TYPED_B);
    const [d] = useDecisionStore.getState().decisions;
    expect(d).toMatchObject({ before: { punchMinSig: "7" }, after: { punchMinSig: "9" }, shown: { from: "7", to: "9" }, runFrom: "punch" });
    expect(undoDecision(d)).toBe(true);
    expect(settingsOf(A).punchMinSig).toBe("7");
    expect(live()).toMatchObject(TYPED_B);
  });

  it("Apply: the run starts from the symmetry average where its sample has it on", async () => {
    useDatasetStore.getState().setDataset(A);
    live().patch({ symmetryAverageEnabled: true });
    useDatasetStore.getState().setDataset(B);
    const [p] = card("Try edgeTrim 3.");
    await applyOnClick(p, ctx(), { isTrusted: true, type: "click" } as never);
    expect(useDecisionStore.getState().decisions[0].runFrom).toBe("symmetry_average");
  });

  it("another card is covered by what its own sample holds", () => {
    const [p] = card("Try punchMinSig 11.");
    expect(retireCovered(A, "none")).toEqual([]);
    useDatasetStore.getState().setDataset(A);
    live().patch({ punchMinSig: "11" });
    useDatasetStore.getState().setDataset(B);
    live().patch({ punchMinSig: "5" });
    expect(retireCovered(A, "none").map((q) => q.id)).toEqual([p.id]);
  });

  // Rendered as on a server, which reads each store's initial state: the cards are put there for the call.
  const rendered = (): string => {
    const first = useDecisionStore.getInitialState();
    const kept = { ...first };
    Object.assign(first, useDecisionStore.getState());
    try {
      return renderToStaticMarkup(createElement(ProposalCards, { turn: 1, ctx: ctx() }));
    } finally {
      Object.assign(first, kept);
    }
  };

  it("a Run card counts the stages its sample has switched on", () => {
    offerRun(1, A, "punch", "Punch min σ 7 → 6");
    expect(rendered()).toMatch(/pc-count">3 stages</);
  });
});
