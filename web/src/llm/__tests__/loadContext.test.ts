// loadPipelineContext's data wiring: the pipeline's saved back-FFT check must
// reach the ΔPDF section of the context the model reads, and a missing or
// failed check must leave it null without breaking the rest of the context.

import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ConsistencyCheck, Dataset, VolumeMeta } from "../../api/types";
import { loadPipelineContext } from "../context/loadContext";
import { qRadius } from "../context/pipelineContext";
import { usePipelineStore } from "../../state/pipelineStore";
import { flattenMetrics } from "../metrics/flatten";
import { labelsOn, makeSlice, onTheThirds } from "./helpers";

const api = vi.hoisted(() => ({
  fetchBraggProfile: vi.fn(),
  fetchConsistencyCheck: vi.fn(),
  fetchDpdfMeta: vi.fn(),
  fetchDpdfSlice: vi.fn(),
  fetchMeta: vi.fn(),
  fetchProtectedLabels: vi.fn(),
  fetchSlice: vi.fn(),
}));
vi.mock("../../api/client", () => api);

const dataset: Dataset = {
  id: "demo",
  temperature: null,
  raw_name: "demo.nxs",
  stem: "demo",
  stages: [
    { name: "raw", exists: true, kind: "hkl", volume_id: "demo.raw" },
    { name: "delta_pdf", exists: true, kind: "delta_pdf", volume_id: "demo.delta_pdf" },
  ],
};

const check = (metrics: ConsistencyCheck["metrics"]): ConsistencyCheck => ({
  dataset_id: "demo",
  check_path: "/work/processed/demo_delta_pdf_consistency.json",
  has_check: metrics !== null,
  metrics,
});

const METRICS = {
  pearson_r: 0.97812,
  normalized_rms: 0.20931,
  rms: 0.01,
  n_voxels: 1000,
  per_plane_r: {},
  q_band: null,
  crop_hkl: null,
  apodization: "none",
};

beforeEach(() => {
  vi.resetAllMocks();
  const missing = () => Promise.reject(new Error("404"));
  api.fetchMeta.mockImplementation(missing);
  api.fetchDpdfMeta.mockImplementation(missing);
  api.fetchSlice.mockImplementation(missing);
  api.fetchBraggProfile.mockImplementation(missing);
  api.fetchDpdfSlice.mockResolvedValue(makeSlice(21, 21, (x, y) => Math.cos(x) * Math.cos(y)));
});

describe("loadPipelineContext", () => {
  it("passes the pipeline's saved back-FFT check into the ΔPDF context", async () => {
    api.fetchConsistencyCheck.mockResolvedValue(check(METRICS));
    const { context } = await loadPipelineContext(dataset);
    expect(api.fetchConsistencyCheck).toHaveBeenCalledWith("demo");
    expect(context.delta_pdf?.consistency_pearson_r).toBe(0.978);
    expect(context.delta_pdf?.consistency_normalized_rms).toBe(0.209);
  });

  it("leaves consistency null when the check never ran", async () => {
    api.fetchConsistencyCheck.mockResolvedValue(check(null));
    const { context } = await loadPipelineContext(dataset);
    expect(context.delta_pdf).toBeDefined();
    expect(context.delta_pdf?.consistency_pearson_r).toBeNull();
  });

  it("tolerates a failed check fetch", async () => {
    api.fetchConsistencyCheck.mockRejectedValue(new Error("500"));
    const { context } = await loadPipelineContext(dataset);
    expect(context.delta_pdf).toBeDefined();
    expect(context.delta_pdf?.consistency_pearson_r).toBeNull();
  });

  it("skips the check when the dataset has no ΔPDF", async () => {
    const noDpdf = { ...dataset, stages: dataset.stages.filter((s) => s.kind !== "delta_pdf") };
    const { context } = await loadPipelineContext(noDpdf);
    expect(api.fetchConsistencyCheck).not.toHaveBeenCalled();
    expect(context.delta_pdf).toBeUndefined();
  });

  it("judges the flatten with what its run recorded in the flattened file (4.11)", async () => {
    const flat: Dataset = {
      ...dataset,
      stages: [...dataset.stages, ...["backfilled", "flattened"].map((name) => ({ name, exists: true, kind: "hkl" as const, volume_id: `demo.${name}` }))],
    };
    const cell = { lattice: { a: 4, b: 4, c: 4 }, shape: [41, 41, 41], h_range: [-20, 20], k_range: [-20, 20], l_range: [-20, 20] };
    api.fetchMeta.mockImplementation(async (id: string) => (id === "demo.flattened" ? { ...cell, flatten_settings: { fit_q_range: [6, 20], floor_percentile: 10 } } : cell));
    const before = makeSlice(41, 41, (x, y) => 4 + 0.01 * (x * x + y * y) + Math.sin(2 * x) * Math.cos(3 * y));
    const after = makeSlice(41, 41, (x, y) => 0.01 * (x * x + y * y) + Math.sin(2 * x) * Math.cos(3 * y));
    api.fetchSlice.mockImplementation(async (id: string) => (id === "demo.backfilled" ? before : id === "demo.flattened" ? after : Promise.reject(new Error("404"))));
    after.header.cut_value = 0;
    const { context } = await loadPipelineContext(flat, { recip: { plane: "hk0", value: 0.5 } });
    const radius = qRadius("hk0", 0, cell as unknown as VolumeMeta);
    expect(context.cut_value).toBe(0);
    expect(context.flatten).toEqual(flattenMetrics(before, after, radius, [6, 20], 10));
    expect(api.fetchMeta).toHaveBeenCalledWith("demo.flattened");
    // No reciprocal cut, no flatten to judge: the record is not read.
    api.fetchMeta.mockClear();
    await loadPipelineContext(flat, { recip: null });
    expect(api.fetchMeta).not.toHaveBeenCalledWith("demo.flattened");
  });

  it("reads what the run's search left alone at the cut, from the dataset's punch record, whatever the form holds (plan 4.15)", async () => {
    const punched: Dataset = { ...dataset, stages: [...dataset.stages, { name: "braggpunched", exists: true, kind: "hkl", volume_id: "demo.braggpunched" }] };
    const cell = { lattice: { a: 4, b: 4, c: 4 }, shape: [41, 41, 41], h_range: [-2, 2], k_range: [-2, 2], l_range: [-2, 2] };
    api.fetchMeta.mockResolvedValue(cell);
    // A sharp peak at (1/3, 1/2) on the punched cut, 0.1 r.l.u. a voxel.
    const cut = makeSlice(41, 41, (_x, _y, ix, iy) => 1 + 0.01 * (((ix * 7919 + iy * 104729) % 100) / 50 - 1) + 3 * Math.exp(-((ix - 23.33) ** 2 + (iy - 25) ** 2) / 1.5), { half: 2 });
    api.fetchSlice.mockImplementation(async (id: string) => (id === "demo.braggpunched" ? cut : Promise.reject(new Error("404"))));
    api.fetchProtectedLabels.mockResolvedValue(labelsOn(cut, (x) => (onTheThirds(x) ? 1 : 0)));
    usePipelineStore.setState({ modulationK: "none" });
    const { context } = await loadPipelineContext(punched, { recip: { plane: "hk0", value: 0.04 } });
    expect(api.fetchProtectedLabels).toHaveBeenCalledWith("demo", "hk0", 0.04);
    expect(context.cut_value).toBe(0);
    expect(context.bragg_punch?.leftover.n_on_protected).toBe(1);
    expect(context.bragg_punch?.leftover.suspicious_peaks[0]).toMatchObject({ at_node: false, on_protected_plane: true });
    usePipelineStore.setState({ modulationK: "" });
    // Without a punched stage there is nothing to read.
    api.fetchProtectedLabels.mockClear();
    await loadPipelineContext(dataset);
    expect(api.fetchProtectedLabels).not.toHaveBeenCalled();
  });
});

describe("the meta that declares the data's point group (declaringMeta)", () => {
  const OPS = [
    [
      [1, 0, 0],
      [0, 1, 0],
      [0, 0, 1],
    ],
    [
      [-1, 0, 0],
      [0, -1, 0],
      [0, 0, -1],
    ],
  ];
  const meta = (id: string, symmetry: string | null): VolumeMeta =>
    ({ id, stage: id.split(".")[1], symmetry, symmetry_ops: symmetry ? OPS : null }) as unknown as VolumeMeta;
  const chain: Dataset = {
    ...dataset,
    stages: [
      { name: "raw", exists: true, kind: "hkl", volume_id: "demo.raw" },
      { name: "symmetrized", exists: true, kind: "hkl", volume_id: "demo.symmetrized" },
      { name: "flattened", exists: true, kind: "hkl", volume_id: "demo.flattened" },
      { name: "delta_pdf", exists: true, kind: "delta_pdf", volume_id: "demo.delta_pdf", source: "flattened" },
    ],
  };

  it("is the ΔPDF's source when it declares one (the symmetry average and every stage after it do)", async () => {
    const { declaringMeta } = await import("../context/loadContext");
    api.fetchMeta.mockImplementation(async (id: string) => meta(id, id === "demo.raw" ? null : "-1"));
    expect((await declaringMeta(chain, "delta_pdf"))?.id).toBe("demo.flattened");
    expect((await declaringMeta(chain, "flattened"))?.id).toBe("demo.flattened");
  });

  it("is the raw volume's when the output declares none (written before outputs declared it)", async () => {
    const { declaringMeta } = await import("../context/loadContext");
    api.fetchMeta.mockImplementation(async (id: string) => meta(id, id === "demo.raw" ? "-1" : null));
    expect((await declaringMeta(chain, "delta_pdf"))?.id).toBe("demo.raw");
    api.fetchMeta.mockImplementation(async (id: string) => {
      if (id === "demo.flattened") throw new Error("gone");
      return meta(id, null);
    });
    expect((await declaringMeta(chain, "delta_pdf"))?.id).toBe("demo.raw");
  });
});
