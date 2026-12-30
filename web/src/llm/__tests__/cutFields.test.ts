// What the cut tools' fields mean (THY-63 R3): measure_reciprocal_cut and
// measure_dpdf_cut return `fields` in a reply's first result, as assess_stage
// sends a stage's whole criterion once, and not on their later results there.
// The meanings were the system prompt's glossary; with tools the context holds
// no cut, so they travel with the numbers they explain, costing nothing until
// called. With the skills off (arm C) they are their definitions only.
//
// Hermetic and synthetic: the synthetic crystal behind a mocked API.

import { beforeAll, describe, expect, it, vi } from "vitest";

import { nearestPlane } from "../../components/cutPlane";
import type { AgentStep } from "../agent";
import { callTool } from "../tools";
import { checkedCut, dpdfView } from "../tools/shared/cuts";
import { DPDF_FIELDS, RECIP_FIELDS } from "../tools/shared/fields";
import { makeSlice } from "./helpers";
import { DATASET, DATASETS, freshConsole, installBackend } from "./syntheticCrystal";

const api = vi.hoisted(() => ({
  fetchBraggProfile: vi.fn(),
  fetchConsistencyCheck: vi.fn(),
  fetchDataset: vi.fn(),
  fetchDpdfFeatures: vi.fn(),
  fetchDpdfMeta: vi.fn(),
  fetchDpdfSlice: vi.fn(),
  fetchMeta: vi.fn(),
  fetchProtectedLabels: vi.fn(),
  fetchRingDiagnostics: vi.fn(),
  fetchRingIsotropy: vi.fn(),
  fetchShellFloors: vi.fn(),
  fetchSlice: vi.fn(),
  fetchUbCheck: vi.fn(),
  compareLaueClasses: vi.fn(),
  fetchVolumeCoverage: vi.fn(),
  fetchVolumeTexture: vi.fn(),
}));
vi.mock("../../api/client", () => api);

beforeAll(() => {
  installBackend(api);
  freshConsole();
});

it.each([
  // first, last, count, requested, expected index, expected coordinate
  [-2, 2, 5, -0.5, 1, -1],
  [-2, 2, 5, 0.5, 2, 0],
  [-2, 2, 21, -1.9, 0, -2],
  [-2, 2, 21, 1.1, 15, 1],
  [-1.3, 2.7, 41, 1.35, 26, 1.3],
  [0, 1.2, 7, 1.1 - 1e-12, 5, 1],
  [0, 1.2, 7, 1.1, 5, 1],
  [0, 1.2, 7, 1.1 + 1e-12, 6, 1.2],
])("cuts on [%s, %s] with %i samples at %s", async (lo, hi, n, value, index, expected) => {
  const recip = { ...await api.fetchMeta("demo.raw"), h_range: [lo, hi], shape: [n, 3, 3] };
  const real = { ...await api.fetchDpdfMeta("demo.delta_pdf"), x_range: [lo, hi], shape: [n, 3, 3] };
  expect(nearestPlane([lo, hi], n, value)).toBe(index);
  expect(checkedCut(recip, 0, value)).toBeCloseTo(expected, 14);
  expect(checkedCut(real, 0, value)).toBeCloseTo(expected, 14);
  expect(dpdfView(real, "yz", value).index).toEqual([index, 1, 1]);
});

it("clamps viewer cuts and uses index order on a descending axis", () => {
  expect(nearestPlane([2, -2], 5, 3)).toBe(0);
  expect(nearestPlane([2, -2], 5, 0.5)).toBe(1);
  expect(nearestPlane([2, -2], 5, -3)).toBe(4);
  expect(nearestPlane([2, 2], 1, 2)).toBe(0);
});

it.each([
  { axis: [0, 1, 1.2, 2], value: 1.1, row: 1 },
  { axis: [0, 1, 1.2, 2], value: 1.1 + 1e-12, row: 2 },
  { axis: [2, 1.2, 1, 0], value: 1.1, row: 1 },
  { axis: [2, 1.2, 1, 0], value: 1.1 - 1e-12, row: 2 },
  { axis: [-0.2, 0.39999999999999986, 1], value: 0.1, row: 0 },
  { axis: [0, 1 - Number.EPSILON, 1, 2], value: 1, row: 2 },
])("line_profile reads row $row at $value on $axis", async ({ axis, value, row }) => {
  const slice = makeSlice(3, axis.length, (_x, _y, _i, j) => j);
  slice.header.y_axis = axis;
  api.fetchSlice.mockResolvedValueOnce(slice);
  const r = await callTool({ dataset: DATASET, datasets: DATASETS }, "line_profile", {
    stage: "raw", along: "H", at: { K: value },
  });
  expect(r.ok, r.text).toBe(true);
  expect(JSON.parse(r.text)).toMatchObject({ through: { K: axis[row] }, median: row });
});

const CASES = [
  { tool: "measure_reciprocal_cut", args: { plane: "hk0", value: 0 }, fields: RECIP_FIELDS },
  { tool: "measure_dpdf_cut", args: { plane: "xy", value: 0 }, fields: DPDF_FIELDS },
] as const;

describe("the cut tools say what their fields mean once in a reply", () => {
  for (const { tool, args, fields } of CASES) {
    it(tool, async () => {
      const call = (replySteps: AgentStep[], skills = true) => callTool({ dataset: DATASET, datasets: DATASETS, replySteps, skills }, tool, { ...args });
      const first = await call([]);
      expect(first.ok, first.text).toBe(true);
      expect(JSON.parse(first.text).fields).toBe(fields.whole);
      // A later call in the same reply leaves them out; a call in a new reply has them again.
      const earlier: AgentStep[] = [{ id: "0:call_0", name: tool, args: { ...args }, status: "done", result: first.text }];
      const later = await call(earlier);
      expect(JSON.parse(later.text)).not.toHaveProperty("fields");
      const rest = JSON.parse(first.text) as Record<string, unknown>;
      delete rest.fields;
      expect(JSON.parse(later.text)).toEqual(rest);
      // An earlier call that failed sent none.
      expect(JSON.parse((await call([{ ...earlier[0], status: "error", result: "Error: no such cut" }])).text).fields).toBe(fields.whole);
      // With the skills off, the definitions only.
      expect(fields.hasInference).toBe(true);
      expect(JSON.parse((await call([], false)).text).fields).toBe(fields.definitions);
    });
  }
});

it.each<[lo: number, hi: number, n: number, value: number, expected: number | null, digits?: number]>([
  [-1, 1, 11, 1e-6, 0],
  [-1, 1, 11, -1e-6, 0],
  [-1, 1, 11, -0, 0],
  [-1, 1, 11, 0.200001, 0.2, 15],
  [-1, 1, 11, -0.200001, -0.2, 15],
  [-1, 1, 11, 0.2, 0.2],
  [-1, 1, 11, -0.2, -0.2],
  [-0.1, 1.1, 13, 0.6, 0.6],
  [-1.1, 0.1, 13, -0.6, -0.6],
  [-1, 1, 2, 1.000001, 1],
  [-1, 1, 2, -1.000001, -1],
  [-1, 1, 2, 0.999999, 1],
  [-1, 1, 2, -0.999999, -1],
  [-1, 1, 2, 1.000003, null],
  [-1, 1, 2, -1.000003, null],
  [1e-6, 1.000001, 2, 0.04, 1e-6],
  [-1.000001, -1e-6, 2, -0.04, -1e-6],
  [-1e-6, 1e-6, 11, 2e-7, 2e-7],
  [-1e-6, 1e-6, 11, -2e-7, -2e-7],
  [-1e-6, 1e-6, 11, 1e-12, 0],
  [-0, 1, 2, 0.04, 0],
  [-1, -0, 2, -0.04, 0],
  [-0, -0, 1, -0, 0],
])("cut coordinate on [%d, %d] with %i planes at %d", async (lo, hi, n, value, expected, digits) => {
  const shape = [1, 1, n];
  const range = [lo, hi];
  for (const meta of [
    { ...await api.fetchMeta("synthetic_a.raw"), shape, l_range: range },
    { ...await api.fetchDpdfMeta("synthetic_a.delta_pdf"), shape, z_range: range },
  ]) {
    const cut = () => checkedCut(meta, 2, value);
    if (expected === null) expect(cut).toThrow("outside the data range");
    else if (digits !== undefined) expect(cut()).toBeCloseTo(expected, digits);
    else expect(cut()).toBe(expected);
  }
});
