// The cell typed in *Correlation lengths…* belongs to one file. The
// Configure page's four ways to other data must clear it: Apply and Browse
// (another data folder), Load volume… and Use demo (a file loaded over the one
// of its name). The page's own handlers are run here, on a static render.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { DataRoot, LoadedVolume } from "../../api/types";
import { useCorrelationStore } from "../../state/correlationStore";
import { useDatasetStore } from "../../state/datasetStore";

type Click = () => void;
const page = vi.hoisted(() => ({ clicks: new Map<string, () => void>(), folder: "", pyodide: false }));

// Each button's handler by its words; and the folder typed in its field, while
// the page renders (a static render takes no event).
vi.mock("react/jsx-dev-runtime", async (original) => {
  const real = await original<{ jsxDEV: (type: unknown, props: Record<string, unknown>, ...rest: unknown[]) => unknown }>();
  const jsxDEV: typeof real.jsxDEV = (type, props, ...rest) => {
    const words = [props.children].flat().find((c) => typeof c === "string") as string | undefined;
    if (type === "button" && words) page.clicks.set(words, props.onClick as Click);
    if (props.placeholder === "/path/to/data" && page.folder && props.value !== page.folder)
      (props.onChange as (e: unknown) => void)({ target: { value: page.folder } });
    return real.jsxDEV(type, props, ...rest);
  };
  return { ...real, jsxDEV };
});
vi.mock("../../api/pyodideEngine", async (original) => {
  const real = await original<typeof import("../../api/pyodideEngine")>();
  const engine = { ...real.engine, loadDemo: async () => "crystal" };
  return new Proxy(real, {
    get: (target, key) => (key === "PYODIDE_MODE" ? page.pyodide : key === "engine" ? engine : Reflect.get(target, key)),
  });
});

const { PipelineConfig } = await import("../PipelineConfig");

const ROOT: DataRoot = { data_root: "/other", raw_exists: true, processed_exists: true, n_datasets: 1, processed_dir: "/other/processed", loose_volumes: 0 };
const LOADED: LoadedVolume = { dataset_id: "crystal", raw_name: "crystal.nxs", loaded_from: "/elsewhere/crystal.h5", processed_dir: "/data/processed" };
const TYPED = { file: "crystal's", cell: [8, 10, 12] };

beforeEach(() => {
  Object.assign(page, { folder: "", pyodide: false });
  page.clicks.clear();
  useDatasetStore.getState().setDataset("crystal");
  useCorrelationStore.setState({ typed: TYPED });
});
afterEach(() => vi.unstubAllGlobals());

/** Render the page, press the button, and give the addresses asked of the server. */
function press(words: string, answer: unknown) {
  const fetch = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async () => new Response(JSON.stringify(answer)));
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient();
  client.setQueryData(["dataRoot"], { ...ROOT, data_root: "/data" });
  client.setQueryData(["datasets"], []);
  renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(PipelineConfig, { onStarted: () => undefined })));
  expect(useCorrelationStore.getState().typed).toBe(TYPED); // drawing the page alone keeps it
  page.clicks.get(words)!();
  return fetch;
}
const gone = () => vi.waitFor(() => expect(useCorrelationStore.getState().typed).toBeNull());

it("Apply: another data folder", async () => {
  page.folder = "/other";
  const fetch = press("Apply", ROOT);
  await gone();
  expect(fetch.mock.calls[0]).toEqual(["/api/data-root", expect.objectContaining({ body: '{"data_root":"/other"}' })]);
  expect(useDatasetStore.getState().datasetId).toBeUndefined();
});

it("Browse: another data folder", async () => {
  const fetch = press("Browse", ROOT);
  await gone();
  expect(fetch.mock.calls[0][0]).toBe("/api/data-root/browse");
  expect(useDatasetStore.getState().datasetId).toBeUndefined();
});

it("Load volume…: a file over the one of its name", async () => {
  const fetch = press("Load volume…", LOADED);
  await gone();
  expect(fetch.mock.calls[0][0]).toBe("/api/load/browse");
  expect(useDatasetStore.getState().datasetId).toBe("crystal");
});

it("the in-browser build's load: a file over the one of its name", async () => {
  page.pyodide = true;
  press("Use demo", null);
  await gone();
  expect(useDatasetStore.getState().datasetId).toBe("crystal");
});
