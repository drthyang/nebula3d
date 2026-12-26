// The pages that draw distances, on a file without a unit cell and on one with
// a cell: rendered whole, so a page that stopped passing the file's units on
// to its parts is seen here and not only in the parts' own tests.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement, type ComponentType } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ConsistencyMeta, Dataset, DeltaPdfMeta, Lattice } from "../../api/types";
import { MarksList } from "../../llm/components/MarksList";
import { useCorrelationStore } from "../../state/correlationStore";
import { useDatasetStore } from "../../state/datasetStore";
import { useFigureStore } from "../../state/figureStore";
import { readMark, useMarkStore } from "../../state/markStore";
import { ConsistencyViewer } from "../ConsistencyViewer";
import { DeltaPdfViewer } from "../DeltaPdfViewer";
import { FigureViewer } from "../FigureViewer";
import { MultiTempViewer } from "../MultiTempViewer";

// The Pilot's bar reads a store that has no state on a server; it shows no distance.
vi.mock("../../llm/components/ExamineBar", () => ({ ExamineBar: () => null }));

const NONE: Lattice = { a: null, b: null, c: null, alpha: null, beta: null, gamma: null };
const CELL: Lattice = { a: 4, b: 5, c: 6, alpha: 90, beta: 90, gamma: 90 };
const NOTICE = "No unit cell in this file: distances are in units of a, b, c, not Å.";

const stage = (name: string, kind: "hkl" | "delta_pdf") => ({ name, kind, exists: true, volume_id: `ds1:${name}` });
const DATASET: Dataset = { id: "ds1", temperature: "5K", raw_name: "s.nxs", stem: "s", stages: [stage("flattened", "hkl"), stage("delta_pdf", "delta_pdf")] };
const dpdfMeta = (cell: boolean): DeltaPdfMeta => ({
  id: "ds1:delta_pdf", shape: [21, 21, 21], x_range: [-10, 10], y_range: [-10, 10], z_range: [-10, 10],
  lattice: cell ? CELL : NONE, length_unit: cell ? "Å" : "a, b, c", q_max: null, planes: ["xy", "xz", "yz"],
});
const consMeta = (cell: boolean): ConsistencyMeta => ({
  shape: [21, 21, 21], h_range: [-2, 2], k_range: [-2, 2], l_range: [-2, 2],
  dpdf_shape: [21, 21, 21], x_range: [-10, 10], y_range: [-10, 10], z_range: [-10, 10],
  lattice: cell ? CELL : NONE, planes: ["hk0"], q_data_max: 5, r_data_max: 17.3,
  metrics: {
    pearson_r: 1, normalized_rms: 0, rms: 0, n_voxels: 9261, per_plane_r: {}, q_band: null, r_band: null,
    q_data_max: 5, r_data_max: 17.3, crop_hkl: null, apodization: "gaussian",
  } as ConsistencyMeta["metrics"],
  settings: { source: "defaults", note: null, defaulted: [] as string[], run_q_band: null } as ConsistencyMeta["settings"],
});

// A static render reads a store's initial state.
const stores = [useCorrelationStore, useDatasetStore, useFigureStore, useMarkStore].map((s) => {
  const state = s.getInitialState() as object;
  return { state, was: { ...state } };
});
beforeEach(() => void Object.assign(useDatasetStore.getInitialState(), { datasetId: "ds1" }));
afterEach(() => stores.forEach(({ state, was }) => Object.assign(state, was)));

function html<P extends object>(page: ComponentType<P>, cell: boolean, props?: P, dataset = DATASET): string {
  const client = new QueryClient();
  const meta = consMeta(cell);
  client.setQueryData(["datasets"], [dataset]);
  client.setQueryData(["dpdfMeta", "ds1:delta_pdf"], dpdfMeta(cell));
  client.setQueryData(["consSettings", "ds1"], meta.settings);
  client.setQueryData(["consMeta", "ds1", undefined, undefined, undefined, undefined], meta);
  const out = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(page, props as P)));
  client.clear();
  return out;
}
const words = (s: string) => s.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");

describe("a page with distances says the file has no cell, and only then", () => {
  // Each page with its words for a length: in the file's units, and in Å.
  const pages: [string, ComponentType, string[], string[]][] = [
    ["DeltaPdfViewer", DeltaPdfViewer, ["fixed z · -10.00 c", "fixed y · -10.00 b", "fixed x · -10.00 a"], ["fixed z · -10.00 Å", "fixed y · -10.00 Å", "fixed x · -10.00 Å"]],
    ["ConsistencyViewer", ConsistencyViewer, ["yz · x = -10.00 a", "Radius, taking a = b = c"], ["yz · x = -10.00 Å", "|R| band"]],
    ["MultiTempViewer", MultiTempViewer, ["Cut x -10.0 a Cut y -10.0 b Cut z -10.0 c", "xy ±6.4 a, ±6.4 b"], ["Cut x_H -10.0 Å", "xy ±40 Å"]],
    ["FigureViewer", FigureViewer, ["z = 0 c", "x to a y to b"], ["z = 0 Å", "x to Å y to Å"]],
  ];
  for (const [name, page, units, angstrom] of pages)
    it(name, () => {
      if (name === "FigureViewer") Object.assign(useFigureStore.getInitialState(), { stage: "delta_pdf" });
      const [without, with_] = [words(html(page, false)), words(html(page, true))];
      expect(without).toContain(NOTICE);
      expect(with_).not.toContain(NOTICE);
      for (const t of units) {
        expect(without).toContain(t);
        expect(with_).not.toContain(t);
      }
      for (const t of angstrom) {
        expect(with_).toContain(t);
        expect(without).not.toContain(t);
      }
    });
});

describe("the cell typed in Correlation lengths…", () => {
  it("is the ΔPDF's it was typed for, and not that of one written later", () => {
    Object.assign(useCorrelationStore.getInitialState(), {
      open: true,
      typed: { file: JSON.stringify(["ds1:delta_pdf", 1700]), cell: [8.25, 10.25, 12.25] },
    });
    const at = (mtime: number) => {
      const stages = DATASET.stages.map((s) => (s.name === "delta_pdf" ? { ...s, mtime } : s));
      const out = html(DeltaPdfViewer, false, undefined, { ...DATASET, stages });
      expect(words(out)).toContain("Correlation lengths");
      return [8.25, 10.25, 12.25].map((v) => out.includes(`value="${v}"`));
    };
    expect(at(1700)).toEqual([true, true, true]);
    expect(at(1800)).toEqual([false, false, false]);
  });
});

describe("the list of marks", () => {
  // Made when such a file's axes were still in Å, 2π to each a, b, c.
  const T = 2 * Math.PI;
  const old = readMark({
    id: "M1", datasetId: "ds1", where: "pdf", label: "old", evidence: [], created: "",
    region: { shape: "ellipsoid", center: [2 * T, T, 0], half: [0.2 * T, 0.2 * T, 0.2 * T] },
    view: { page: "dpdf", index: [10, 10, 10], frames: {} },
  })!;
  it("gives an old mark in the file's units; with a cell its Å stand", () => {
    Object.assign(useMarkStore.getInitialState(), { marks: [old] });
    const title = (cell: boolean) => /ai-mark-go" title="([^"]*)"/.exec(html(MarksList, cell, { datasetId: "ds1" }))![1];
    expect(title(false)).toBe("Ellipsoid at (2, 1, 0) in units of a, b, c, half-widths (0.2, 0.2, 0.2). Click to show it.");
    expect(title(true)).toBe("Ellipsoid at (12.6, 6.28, 0) Å, half-widths (1.26, 1.26, 1.26). Click to show it.");
  });
});
