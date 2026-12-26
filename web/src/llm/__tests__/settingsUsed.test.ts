// The report's "Settings used" against the record in each file. The stand-in
// backend holds, per output, the parameters typed here as its record, and
// answers in the words of nebula3d.pipeline.resume_plan.
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { Dataset, StaleOutputsRequest } from "../../api/types";
import { rememberConfig } from "../../state/configMemory";
import { noteRunDone, noteRunForm } from "../../state/datasetSettings";
import { useDatasetStore } from "../../state/datasetStore";
import { configOf, usePipelineStore } from "../../state/pipelineStore";
import { reportHtml, reportMarkdown } from "../report/render";
import { buildReport } from "../report/report";
import { NOT_KNOWN, settingsUsed } from "../report/settingsUsed";

const api = vi.hoisted(() => ({ fetchStaleOutputs: vi.fn(), isTuningView: (id: string) => id.includes("~tune~") }));
vi.mock("../../api/client", () => api);

const NAMES = ["ringremoved", "braggpunched", "backfilled", "flattened", "delta_pdf"] as const;
const PREFIX = { ringremoved: "rings_", braggpunched: "punch_", backfilled: "backfill_", flattened: "flatten_", delta_pdf: "pdf_" } as const;
type Name = (typeof NAMES)[number];
/** What each file says it was made with: only what was typed off the defaults. */
let files: Partial<Record<Name, Record<string, unknown> | "no record" | "another calculation">>;
const own = (params: object, name: Name) =>
  Object.fromEntries(Object.entries(params).filter(([k]) => k.startsWith(PREFIX[name]) && !k.endsWith("_enabled") && k !== "punch_frame"));

function stale({ dataset_id, params, flatten_enabled }: StaleOutputsRequest): { stale: Record<string, string> } {
  if (dataset_id.includes("~tune~")) return { stale: {} };
  const out: Record<string, string> = {};
  let before = "";
  for (const name of NAMES) {
    const record = files[name];
    if (!record || (name === "flattened" && !flatten_enabled)) continue;
    if (before) out[name] = `its input x_${before}.h5 is made again first`;
    else if (record === "no record") out[name] = "it records no inputs (written by an earlier version)";
    else if (record === "another calculation") out[name] = "the punch has changed since it was made (calculation 1, now 2)";
    else if (JSON.stringify(record) !== JSON.stringify(own(params, name))) out[name] = name === "delta_pdf" ? "it was made with other ΔPDF settings" : "it was made with other settings (x)";
    if (out[name]) before = name;
  }
  return { stale: out };
}

const A = "First-10K-a";
const B = "Second-20K-c";
const dataset = (id = A): Dataset => ({ id, temperature: "10 K", raw_name: "x.nxs", stem: "x", stages: NAMES.map((name) => ({ name, exists: !!files[name], kind: "hkl" })) }) as unknown as Dataset;
const live = () => usePipelineStore.getState();
const MADE = { rings_model: "pooled", rings_n_fourier: 8, rings_slice_axis: "K" }; // the page always sends the texture order
const typeA = () => live().patch({ ringSliceAxis: "K", punchMinSig: "7", punchSupercellH: "2", pdfQMin: "0.25", pdfQMax: "4.4", flattenIon: "Mn2" });
const byStage = async (id = A) => {
  const { settings, sampleFacts } = await settingsUsed(dataset(id));
  return { notes: Object.fromEntries(settings.map((s) => [s.stage, s.note ?? "known"])), settings, sampleFacts };
};
const KNOWN = { rings: "known", punch: "known", backfill: "known", flatten: "known", pdf: "known" };
let stop = () => {};

beforeEach(() => {
  usePipelineStore.setState(usePipelineStore.getInitialState(), true);
  useDatasetStore.getState().setDataset(A);
  stop = rememberConfig();
  noteRunForm(A, undefined);
  noteRunDone(A);
  api.fetchStaleOutputs.mockReset().mockImplementation(async (r: StaleOutputsRequest) => stale(r));
  files = {
    ringremoved: MADE,
    braggpunched: { punch_min_significance: 7, punch_supercell_h: 2 },
    backfilled: {},
    flattened: { flatten_ion: "Mn2" },
    delta_pdf: { pdf_q_min: 0.25, pdf_q_max: 4.4 },
  };
});
afterEach(() => {
  stop();
  useDatasetStore.getState().resetDataset();
});

it("lists the form's settings when the files record them, in one request", async () => {
  typeA();
  const { notes, settings, sampleFacts } = await byStage();
  expect(notes).toEqual(KNOWN);
  expect(settings.find((s) => s.stage === "punch")!.values.punchMinSig).toBe(7);
  expect(sampleFacts).toMatchObject({ punchSupercellH: 2, "|Q| band": "0.25 … 4.4 Å⁻¹", flattenIon: "Mn2" });
  expect(api.fetchStaleOutputs).toHaveBeenCalledTimes(1);
});

// The catalog the model reads has neither: its texture order falls back to the page's 8, its subtraction to conservative.
it("lists what the server used where the model's catalog has no word for it", async () => {
  const rings = async () => (await byStage()).settings.find((s) => s.stage === "rings")!.values;
  live().patch({ ringModel: "patched", ringNFourier: "" });
  files = { ringremoved: { rings_model: "patched", rings_slice_axis: "H" } };
  expect(await rings()).toEqual({ ringModel: "patched", ringNFourier: 6 });
  live().patch({ ringNFourier: "3" });
  files = { ringremoved: { rings_model: "patched", rings_n_fourier: 3, rings_slice_axis: "H" } };
  expect(await rings()).toEqual({ ringModel: "patched", ringNFourier: 3 });
  live().patch({ ringModel: "global_v2", ringGlobalSubtraction: "diagnose_only" });
  api.fetchStaleOutputs.mockResolvedValue({ stale: {} });
  expect(await rings()).toEqual({ ringModel: "global_v2", ringGlobalSubtraction: "diagnose_only" });
  live().patch({ ringGlobalSubtraction: "mean" });
  expect(await rings()).toEqual({ ringModel: "global_v2", ringGlobalSubtraction: "mean" });
});

it("with another sample opened, still lists the dataset's own", async () => {
  typeA();
  useDatasetStore.getState().setDataset(B);
  live().patch({ punchMinSig: "11", pdfQMax: "3.1", flattenIon: "Fe3" });
  const { notes, settings, sampleFacts } = await byStage();
  expect(notes).toEqual(KNOWN);
  expect(settings.find((s) => s.stage === "punch")!.values.punchMinSig).toBe(7);
  expect(sampleFacts).toMatchObject({ "|Q| band": "0.25 … 4.4 Å⁻¹", flattenIon: "Mn2" });
});

it("after an edit, lists what the last run took, never the edit", async () => {
  typeA();
  noteRunForm(A, configOf(live()));
  live().patch({ punchMinSig: "9" });
  const { notes, settings } = await byStage();
  expect(notes).toEqual(KNOWN);
  expect(settings.find((s) => s.stage === "punch")!.values.punchMinSig).toBe(7);
  expect(api.fetchStaleOutputs).toHaveBeenCalledTimes(2);
});

it("after an edit and a run that did not finish, still lists what the last finished run took", async () => {
  typeA();
  noteRunForm(A, configOf(live()));
  noteRunDone(A);
  live().patch({ punchMinSig: "9" });
  noteRunForm(A, configOf(live()));
  live().patch({ punchMinSig: "10" });
  const { notes, settings } = await byStage();
  expect(notes).toEqual(KNOWN);
  expect(settings.find((s) => s.stage === "punch")!.values.punchMinSig).toBe(7);
});

// The server gives the same reason for an edited setting and for a file from
// before a setting existed ("it was made with other settings (…)"), so the
// report never says which.
it("after an edit with no run in this window, says it is not known from the edited stage on", async () => {
  typeA();
  live().patch({ punchMinSig: "9" });
  const { notes, sampleFacts } = await byStage();
  expect(notes).toEqual({ rings: "known", punch: NOT_KNOWN, backfill: NOT_KNOWN, flatten: NOT_KNOWN, pdf: NOT_KNOWN });
  expect(sampleFacts).toEqual({});
});

it("a file without a record is not known, and nothing is claimed of its settings", async () => {
  typeA();
  files.braggpunched = "no record";
  expect((await byStage()).notes).toEqual({ rings: "known", punch: NOT_KNOWN, backfill: NOT_KNOWN, flatten: NOT_KNOWN, pdf: NOT_KNOWN });
});

it("a file made by another version's calculation is not known, and no other settings are claimed", async () => {
  typeA();
  files.braggpunched = "another calculation";
  expect((await byStage()).notes).toEqual({ rings: "known", punch: NOT_KNOWN, backfill: NOT_KNOWN, flatten: NOT_KNOWN, pdf: NOT_KNOWN });
});

it("no answer, or a tuning view the backend compares nothing for: not known", async () => {
  typeA();
  const none = { rings: NOT_KNOWN, punch: NOT_KNOWN, backfill: NOT_KNOWN, flatten: NOT_KNOWN, pdf: NOT_KNOWN };
  expect((await byStage(`${A}~tune~r1`)).notes).toEqual(none);
  api.fetchStaleOutputs.mockRejectedValue(new Error("404"));
  expect((await byStage()).notes).toEqual(none);
});

it("leaves out a stage with no output, and one switched off whose file is left from before", async () => {
  typeA();
  live().patch({ flatten: false });
  files.backfilled = undefined;
  expect((await byStage()).notes).toEqual({ rings: "known", punch: "known", pdf: "known" });
});

it("the report shows the words in place of the table", async () => {
  typeA();
  live().patch({ punchMinSig: "9" });
  const { settings, sampleFacts } = await settingsUsed(dataset());
  const r = buildReport({ created: new Date(0), question: "", answer: "", steps: [], model: { provider: "p", model: "m", local: true }, dataset: { label: "x", rawName: "x.nxs", temperature: null }, settings, sampleFacts, tuning: null, measured: {} as never, figures: [] });
  for (const text of [reportMarkdown(r), reportHtml(r)]) {
    expect(text.split(NOT_KNOWN)).toHaveLength(5);
    expect(text).not.toContain("punchMinSig");
    expect(text).toContain("ringModel");
  }
});
