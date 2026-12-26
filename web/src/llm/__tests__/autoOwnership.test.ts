import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Dataset } from "../../api/types";
import { rememberConfig } from "../../state/configMemory";
import { useDatasetStore } from "../../state/datasetStore";
import { usePipelineStore } from "../../state/pipelineStore";
import { captureSession, parseSession, restoreSession } from "../../state/session";
import { resetVolumeState } from "../../state/volumeReset";
import { applyCard, undoAll, undoDecision } from "../apply/actions";
import { addProposals, clearDecisions, logDecision, readDecisions, restoreDecisions, useDecisionStore } from "../apply/decisions";
import { buildProposals } from "../apply/proposals";
import { tailHeld, watchSettings, writeAutoSettings, type SettingsWrite } from "../auto/settingsWrites";

const A = "S-60K-a", B = "Other-150K-hex";
const dataset = { id: A, stem: A, raw_name: "synthetic.nxs", temperature: null, stages: [] } as Dataset;
const storage = new Map<string, string>();
let cleanup: (() => void)[] = [];
beforeEach(() => {
  storage.clear();
  vi.stubGlobal("localStorage", { getItem: (k: string) => storage.get(k) ?? null, setItem: (k: string, v: string) => storage.set(k, v) });
  useDatasetStore.getState().setDataset(A);
  usePipelineStore.setState(usePipelineStore.getInitialState());
  clearDecisions();
});
afterEach(() => { cleanup.reverse().forEach((f) => f()); cleanup = []; vi.unstubAllGlobals(); });
const watch = () => { const writes: SettingsWrite[] = []; cleanup.push(watchSettings((w) => writes.push(w))); return writes; };
const decide = () => {
  const [p] = buildProposals({ turn: 1, steps: [], answer: "Try punchMinSig 6.", config: usePipelineStore.getState(), dataset: useDatasetStore.getState().datasetId!, firstId: useDecisionStore.getState().proposals.length + 1 });
  addProposals([p]);
  writeAutoSettings({ punchMinSig: "6" });
  return logDecision({ proposal: p.id, kind: "setting", title: p.title, shown: p.shown, action: "apply", by: "auto", at: 1, before: { punchMinSig: "" }, after: { punchMinSig: "6" } });
};

describe("restoration and dataset ownership", () => {
  it("dataset restoration neither owns nor reports a change, and auto can undo", () => {
    cleanup.push(rememberConfig());
    const d = decide();
    const writes = watch();
    useDatasetStore.getState().setDataset(B);
    useDatasetStore.getState().setDataset(A);
    expect(usePipelineStore.getState().punchMinSig).toBe("6");
    expect(writes).toEqual([]);
    expect(undoDecision(d)).toBe(true);
    expect(usePipelineStore.getState().punchMinSig).toBe("");
  });
  it("first-page restoration takes no ownership or credit", () => {
    storage.set("nebula3d.configByDataset.v1", JSON.stringify({ [A]: { punchMinSig: "6" } }));
    const writes = watch();
    cleanup.push(rememberConfig());
    expect(usePipelineStore.getState().punchMinSig).toBe("6");
    expect(writes).toEqual([]);
  });
  it("session-file restoration neither owns nor reports its settings", () => {
    const d = decide();
    const saved = JSON.stringify(captureSession(dataset));
    usePipelineStore.getState().patch({ punchMinSig: "7" });
    const writes = watch();
    restoreSession(parseSession(saved), [dataset]);
    expect(writes).toEqual([]);
    expect(undoDecision(d)).toBe(true);
  });
  it.each([A, B])("only edits on the proposal's dataset supersede it: editing %s", (selected) => {
    const a = decide();
    useDatasetStore.getState().setDataset(B);
    usePipelineStore.getState().patch({ punchMinSig: "" });
    // Clear the old commit's switch/setup attribution so this tests only the edit below.
    useDecisionStore.setState({ decisions: [a] });
    const b = decide();
    useDatasetStore.getState().setDataset(selected);
    usePipelineStore.getState().patch({ punchMinSig: "7" });
    usePipelineStore.getState().patch({ punchMinSig: "6" });
    const ds = useDecisionStore.getState().decisions;
    expect(ds.find((d) => d.id === (selected === A ? b.id : a.id))?.superseded ?? []).toEqual([]);
    expect(ds.find((d) => d.id === (selected === A ? a.id : b.id))?.superseded).toEqual(["punchMinSig"]);
  });
  it("Undo all on A leaves an equal change on B available there", async () => {
    cleanup.push(rememberConfig());
    decide();
    useDatasetStore.getState().setDataset(B);
    const b = decide();
    useDatasetStore.getState().setDataset(A);
    const [card] = buildProposals({ turn: 2, steps: [], answer: "Try punchMinSig 8.", config: usePipelineStore.getState(), dataset: A, firstId: 3 });
    addProposals([card]);
    await applyCard(card, { dataset, datasets: [dataset] });
    undoAll();
    expect(usePipelineStore.getState().punchMinSig).toBe("");
    useDatasetStore.getState().setDataset(B);
    expect(undoDecision(b)).toBe(true);
    expect(usePipelineStore.getState().punchMinSig).toBe("");
  });

  it.each([A, "S-150K-a"])("undoing a card gives an auto-owned tail back to auto on %s", async (id) => {
    cleanup.push(rememberConfig());
    const [p] = buildProposals({ turn: 1, steps: [], answer: "Try punchFootprint tail.", config: usePipelineStore.getState(), dataset: A, firstId: 1 });
    addProposals([p]);
    writeAutoSettings({ punchFootprint: "tail" });
    logDecision({ proposal: p.id, kind: "setting", title: p.title, shown: p.shown, action: "apply", by: "auto", at: 1, before: { punchFootprint: "" }, after: { punchFootprint: "tail" } });
    useDatasetStore.getState().setDataset(id);
    const here = { ...dataset, id };
    const [card] = buildProposals({ turn: 2, steps: [], answer: "Try punchFootprint profile.", config: usePipelineStore.getState(), dataset: id, firstId: 2 });
    addProposals([card]);
    await applyCard(card, { dataset: here, datasets: [here] });
    restoreDecisions(readDecisions(JSON.parse(JSON.stringify(useDecisionStore.getState()))));
    expect(undoDecision(useDecisionStore.getState().decisions[1])).toBe(true);
    expect(usePipelineStore.getState().punchFootprint).toBe("tail");
    expect(tailHeld(true, { punchFootprint: "own" })).toBe(false);
  });

  it("restoration is neutral but a synchronous subscriber's edit is the user's", () => {
    storage.set("nebula3d.configByDataset.v1", JSON.stringify({ [A]: { punchMinSig: "6" } }));
    cleanup.push(usePipelineStore.subscribe((s, prev) => { if (s.punchMinSig !== prev.punchMinSig) s.patch({ punchMargin: "0.3" }); }));
    const writes = watch();
    cleanup.push(rememberConfig());
    expect(writes.map((w) => [w.auto, w.fields])).toEqual([[false, ["punchMargin"]]]);
  });
  it("a user away-and-back takes tail from auto, while unknown tail is held", () => {
    writeAutoSettings({ punchFootprint: "tail" });
    expect(tailHeld(true, { punchFootprint: "own" })).toBe(false);
    usePipelineStore.getState().patch({ punchFootprint: "profile" });
    usePipelineStore.getState().patch({ punchFootprint: "tail" });
    expect(tailHeld(true, { punchFootprint: "own" })).toBe(true);
    const saved = JSON.stringify(captureSession(dataset));
    writeAutoSettings({ punchFootprint: "" });
    restoreSession(parseSession(saved), [dataset]);
    expect(tailHeld(true, { punchFootprint: "own" })).toBe(true);
  });
});


it.each(["with", "without"])("remembers only matching auto provenance until a session %s a footprint loads", (file) => {
  cleanup.push(rememberConfig());
  writeAutoSettings({ punchFootprint: "tail" });
  useDatasetStore.getState().setDataset(B);
  useDatasetStore.getState().setDataset(A);
  expect(tailHeld(true, { punchFootprint: "own" })).toBe(false);
  const writes = watch();
  const saved = captureSession(dataset);
  if (file === "without") delete saved.settings.punchFootprint;
  restoreSession(parseSession(JSON.stringify(saved)), [dataset]);
  expect(writes).toEqual([]);
  expect(tailHeld(true, { punchFootprint: "own" })).toBe(true);
  useDatasetStore.getState().setDataset(B);
  useDatasetStore.getState().setDataset(A);
  expect(tailHeld(true, { punchFootprint: "own" })).toBe(true);

  // The remembered value disagrees with the last auto write: provenance is unknown.
  writeAutoSettings({ punchFootprint: "profile" });
  writeAutoSettings({ punchFootprint: "tail" });
  useDatasetStore.getState().setDataset(B);
  const memory = JSON.parse(storage.get("nebula3d.configByDataset.v1")!);
  memory[A].punchFootprint = "profile";
  storage.set("nebula3d.configByDataset.v1", JSON.stringify(memory));
  useDatasetStore.getState().setDataset(A);
  expect(usePipelineStore.getState().punchFootprint).toBe("profile");
  useDatasetStore.getState().setDataset(B);
  const changed = JSON.parse(storage.get("nebula3d.configByDataset.v1")!);
  changed[A].punchFootprint = "tail";
  storage.set("nebula3d.configByDataset.v1", JSON.stringify(changed));
  useDatasetStore.getState().setDataset(A);
  expect(tailHeld(true, { punchFootprint: "own" })).toBe(true);
});

it("keeps the form's writer across temperatures and no selection, until replaced or closed", () => {
  const { setDataset, resetDataset, closeDataset } = useDatasetStore.getState();
  const held = () => {
    expect(usePipelineStore.getState().punchFootprint).toBe("tail");
    return tailHeld(true, { punchFootprint: "own" });
  };
  cleanup.push(rememberConfig());
  writeAutoSettings({ punchFootprint: "tail" });
  setDataset("S-150K-a");
  expect(held()).toBe(false);
  resetDataset();
  expect(held()).toBe(false);
  setDataset("S-200K-a");
  expect(held()).toBe(false);
  setDataset(B);
  expect(usePipelineStore.getState().punchFootprint).toBe("");
  usePipelineStore.getState().patch({ punchFootprint: "tail" });
  setDataset("Other-20K-a");
  expect(held()).toBe(true);
  setDataset("S-150K-a");
  expect(held()).toBe(false);
  setDataset(B);
  expect(held()).toBe(true);
  setDataset(A);
  expect(held()).toBe(false);
  closeDataset();
  resetVolumeState();
  expect(usePipelineStore.getState().punchFootprint).toBe("");
  setDataset(A);
  expect(usePipelineStore.getState().punchFootprint).toBe("tail");
  expect(held()).toBe(true);
});
