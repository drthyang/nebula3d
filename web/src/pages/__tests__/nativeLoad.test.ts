// Load volume… and Use demo on the native console's Configure page
// (components/NativeLoad.tsx, api/client.ts): what the buttons ask of the
// server, and the dataset they select. The in-browser build has neither.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DataRoot, Dataset, LoadedVolume } from "../../api/types";
import { useDatasetStore } from "../../state/datasetStore";
import { LOAD_HINT } from "../dataSource";

type Props = Parameters<typeof import("../../components/NativeLoad").NativeLoad>[0];
const seen = vi.hoisted(() => ({ props: null as unknown, pyodide: false }));
vi.mock("../../components/NativeLoad", async (original) => {
  const real = await original<typeof import("../../components/NativeLoad")>();
  return { ...real, NativeLoad: (props: Props) => { seen.props = props; return real.NativeLoad(props); } };
});
vi.mock("../../api/pyodideEngine", async (original) => {
  const real = await original<typeof import("../../api/pyodideEngine")>();
  return new Proxy(real, { get: (target, key) => (key === "PYODIDE_MODE" ? seen.pyodide : Reflect.get(target, key)) });
});

const { PipelineConfig } = await import("../PipelineConfig");
const { DatasetPlaces } = await import("../../components/NativeLoad");

const ROOT: DataRoot = { data_root: "/data", raw_exists: true, processed_exists: true, n_datasets: 1, processed_dir: "/data/processed", loose_volumes: 0 };
const DATASET: Dataset = { id: "crystal", temperature: null, raw_name: "crystal.nxs", stem: "crystal", stages: [], loaded_from: "/elsewhere/crystal.h5" };
const NOTHING: LoadedVolume = { dataset_id: null, raw_name: null, loaded_from: null, processed_dir: null };

let client: QueryClient;
beforeEach(() => {
  seen.props = null;
  seen.pyodide = false;
  client = new QueryClient();
  client.setQueryData(["dataRoot"], ROOT);
  client.setQueryData(["datasets"], [DATASET]);
  useDatasetStore.getState().setDataset("before");
});
afterEach(() => vi.unstubAllGlobals());

const page = () =>
  renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(PipelineConfig, { onStarted: () => undefined })));
const buttons = (): Props => {
  page();
  return seen.props as Props;
};
function server(answer: LoadedVolume) {
  const fetch = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async () => new Response(JSON.stringify(answer)));
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

describe("the native Configure page", () => {
  it("has the two buttons beside the data folder, and says what they do", () => {
    const html = page();
    expect(html).toContain("Load volume…");
    expect(html).toContain("Use demo");
    expect(html).toContain("not measured data");
    expect(html).toContain(LOAD_HINT);
    expect(html).toContain('placeholder="/path/to/data"');
  });

  it("loads what is picked in the server's window, and selects it", async () => {
    const fetch = server({ dataset_id: "crystal", raw_name: "crystal.nxs", loaded_from: "/elsewhere/crystal.h5", processed_dir: "/data/processed" });
    const asked = vi.spyOn(client, "invalidateQueries");
    buttons().onLoad();
    await vi.waitFor(() => expect(useDatasetStore.getState().datasetId).toBe("crystal"));
    // No path goes to the server: it opens the window itself.
    expect(fetch.mock.calls).toEqual([["/api/load/browse", { method: "POST", headers: { "X-Nebula3d-Local": "1" } }]]);
    expect(asked.mock.calls.map(([filter]) => filter?.queryKey)).toEqual([["datasets"], ["dataRoot"]]);
  });

  it("loads the demo", async () => {
    const fetch = server({ dataset_id: "synthetic-rocksalt", raw_name: "synthetic_rocksalt.nxs", loaded_from: null, processed_dir: "/data/processed" });
    buttons().onDemo();
    await vi.waitFor(() => expect(useDatasetStore.getState().datasetId).toBe("synthetic-rocksalt"));
    expect(fetch.mock.calls[0][0]).toBe("/api/load/demo");
  });

  it("keeps the dataset when the window is cancelled", async () => {
    const fetch = server(NOTHING);
    const asked = vi.spyOn(client, "invalidateQueries");
    buttons().onLoad();
    await vi.waitFor(() => expect(fetch).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 0));
    expect(useDatasetStore.getState().datasetId).toBe("before");
    expect(asked).not.toHaveBeenCalled();
  });

  it("shows where a loaded volume is and where its outputs go", () => {
    const places = (dataset: Dataset | undefined, root: DataRoot | undefined) =>
      renderToStaticMarkup(createElement(DatasetPlaces, { dataset, root })).replace(/<[^>]*>/g, "|");
    expect(places(DATASET, ROOT)).toBe("|Loaded from /elsewhere/crystal.h5||Outputs in /data/processed|");
    expect(places({ ...DATASET, loaded_from: null }, ROOT)).toBe("|Outputs in /data/processed|");
    expect(places(undefined, ROOT)).toBe("");
    // The in-browser build's folder and datasets say neither.
    expect(places({ ...DATASET, loaded_from: undefined }, { ...ROOT, processed_dir: undefined })).toBe("");
  });

  it("says that a folder has its volumes in the wrong place", () => {
    client.setQueryData(["dataRoot"], { ...ROOT, n_datasets: 0, loose_volumes: 2 });
    expect(page()).toContain("2 volumes are directly in this folder");
  });
});

describe("the in-browser Configure page", () => {
  it("keeps its own buttons", () => {
    seen.pyodide = true;
    const html = page();
    expect(seen.props).toBeNull();
    expect(html).toContain('type="file" accept=".nxs,.h5,.hdf5"');
    expect(html).not.toContain(LOAD_HINT);
  });
});
