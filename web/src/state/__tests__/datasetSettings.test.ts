// The settings of a dataset, whichever is in view (settingsOf), above all in
// the moment a switch takes: the selection moves first, the form after it, and
// a listener of either store may read in between. Every setting differs
// between the samples, so a form read as the wrong dataset's shows.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { rememberConfig } from "../configMemory";
import { patchSettingsOf } from "../configWrites";
import { useDatasetStore } from "../datasetStore";
import { settingsOf, usePipelineStore } from "../pipelineStore";
import { resetVolumeState } from "../volumeReset";

const A = "First-10K-a", A2 = "First-20K-b", B = "Second-20K-c";
const { setDataset, resetDataset, closeDataset } = useDatasetStore.getState();
const patch = (p: Parameters<ReturnType<typeof usePipelineStore.getState>["patch"]>[0]) => usePipelineStore.getState().patch(p);
const read = (id: string | undefined) => {
  const { punchMinSig, punchMargin } = settingsOf(id);
  return [punchMinSig, punchMargin];
};
const SET: Record<string, string[]> = { [A]: ["7", "0.04"], [A2]: ["8", "0.05"], [B]: ["11", "0.2"] };
const type = (id: string) => (setDataset(id), patch({ punchMinSig: SET[id][0], punchMargin: SET[id][1] }));

const storage = new Map<string, string>();
const STORAGE = {
  works: { getItem: (k: string) => storage.get(k) ?? null, setItem: (k: string, v: string) => void storage.set(k, v) },
  "private mode": { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } },
  "past its quota": { getItem: (k: string) => storage.get(k) ?? null, setItem: () => { throw new Error("quota"); } },
};
let stops: (() => void)[] = [];
const start = (kind: keyof typeof STORAGE = "works") => {
  vi.stubGlobal("localStorage", STORAGE[kind]);
  stops.push(rememberConfig());
  [B, A2, A].forEach(type);
};
beforeEach(() => {
  storage.clear();
  usePipelineStore.setState(usePipelineStore.getInitialState(), true);
  resetDataset();
});
afterEach(() => {
  stops.reverse().forEach((f) => f());
  stops = [];
  vi.unstubAllGlobals();
});

describe.each(Object.keys(STORAGE) as (keyof typeof STORAGE)[])("storage %s", (kind) => {
  it("each dataset has its own settings, in view or not, and opening one brings them back", () => {
    if (kind === "past its quota") storage.set("nebula3d.configByDataset.v1", JSON.stringify({ [A]: { punchMinSig: "3" } }));
    start(kind);
    for (const seen of [B, A2, A, B, undefined, A]) {
      if (seen) setDataset(seen);
      else resetDataset();
      for (const id of [A, A2, B]) expect(read(id)).toEqual(SET[id]);
      if (seen) expect(usePipelineStore.getState()).toMatchObject({ punchMinSig: SET[seen][0], punchMargin: SET[seen][1] });
    }
  });
});

// Subscribed before the form memory (heard before the form is swapped) and after it.
describe.each(["before", "after"])("a listener subscribed %s the form memory", (order) => {
  const seen: { by: string; selected: string | undefined; a: string[]; a2: string[]; b: string[] }[] = [];
  const listen = () => {
    const note = (by: string) => () => void seen.push({ by, selected: useDatasetStore.getState().datasetId, a: read(A), a2: read(A2), b: read(B) });
    stops.push(useDatasetStore.subscribe(note("selection")), usePipelineStore.subscribe(note("form")));
  };
  const begin = () => {
    // The listeners join last to be heard last; to be heard first, the form memory joins again after them.
    start();
    listen();
    if (order === "before") {
      stops.shift()!();
      stops.unshift(rememberConfig());
    }
    seen.length = 0;
  };

  it.each([
    ["to another sample and back", [B, A]],
    ["to another temperature and back", [A2, A]],
    ["to no dataset and back", [undefined, A]],
    ["to no dataset, another sample, and back", [undefined, B, undefined, A]],
  ])("reads each dataset's own settings during a switch %s", (_name, path) => {
    begin();
    for (const id of path) {
      if (id) setDataset(id);
      else resetDataset();
    }
    expect(seen.filter((x) => x.by === "selection")).toHaveLength(path.length);
    for (const x of seen) expect(x).toMatchObject({ a: SET[A], a2: SET[A2], b: SET[B] });
  });

  it("reads what opening a dataset for the first time will show", () => {
    begin();
    const first: [string, string[], string[]][] = [];
    const note = () => void first.push([useDatasetStore.getState().datasetId!, read("First-30K-d"), read("Third-5K-e")]);
    stops.push(useDatasetStore.subscribe(note), usePipelineStore.subscribe(note));
    note();
    // Another temperature takes the form as it stands; another sample starts from the defaults.
    expect(first).toEqual([[A, SET[A], ["", ""]]]);
    setDataset("Third-5K-e");
    expect(read("Third-5K-e")).toEqual(["", ""]);
    expect(read(A)).toEqual(SET[A]);
    for (const [, , third] of first) expect(third).toEqual(["", ""]);
  });
});

it("an edit reaches its own dataset alone", () => {
  start();
  setDataset(B);
  patch({ punchMinSig: "12" });
  expect(read(A)).toEqual(SET[A]);
  expect(read(B)).toEqual(["12", "0.2"]);
});

it("a view of the same data has a form of its own", () => {
  start();
  setDataset(`${A}~tune~r1`);
  patch({ punchMinSig: "12" });
  expect(read(A)).toEqual(SET[A]);
});

const KEY = "nebula3d.configByDataset.v1";
const inStorage = () => JSON.parse(storage.get(KEY)!) as Record<string, Record<string, string>>;

it("a form stored without some settings (an older version) opens with their defaults, not the last sample's", () => {
  storage.set(KEY, JSON.stringify({ "Third-5K-e": { punchMinSig: "5" } }));
  start();
  expect(read("Third-5K-e")).toEqual(["5", ""]);
  setDataset("Third-5K-e");
  expect(usePipelineStore.getState()).toMatchObject({ punchMinSig: "5", punchMargin: "" });
});

it("a write to a dataset not in view keeps what another tab changed on it", () => {
  start();
  setDataset(B);
  storage.set(KEY, JSON.stringify({ ...inStorage(), [A]: { ...inStorage()[A], punchMargin: "0.09" } }));
  for (const punchMinSig of ["9", "10"]) {
    patchSettingsOf(A, { punchMinSig });
    expect(inStorage()[A]).toMatchObject({ punchMinSig, punchMargin: "0.09" });
  }
  setDataset(A);
  expect(usePipelineStore.getState()).toMatchObject({ punchMinSig: "10", punchMargin: "0.09" });
});

it("after a change of the data folder another sample starts from the defaults, the same one from its settings", () => {
  start();
  resetDataset();
  expect(read("Third-5K-e")).toEqual(["", ""]);
  setDataset("Third-5K-e");
  expect(usePipelineStore.getState()).toMatchObject({ punchMinSig: "", punchMargin: "" });
  setDataset(A);
  resetDataset();
  setDataset("First-30K-d");
  expect(usePipelineStore.getState()).toMatchObject({ punchMinSig: "7", punchMargin: "0.04" });
});

it("settings typed with no dataset open, after a Close, go to the first one opened", () => {
  start();
  closeDataset();
  resetVolumeState();
  patch({ punchMinSig: "6" });
  setDataset("Third-5K-e");
  expect(usePipelineStore.getState().punchMinSig).toBe("6");
});

it("closing the volume leaves the form of the closed dataset as it was", () => {
  start();
  closeDataset();
  usePipelineStore.setState(usePipelineStore.getInitialState(), true);
  expect(read(A)).toEqual(SET[A]);
});

it("with no form kept per dataset (tests, evals), the live form is every dataset's", () => {
  patch({ punchMinSig: "9" });
  expect(settingsOf(A)).toBe(usePipelineStore.getState());
});
