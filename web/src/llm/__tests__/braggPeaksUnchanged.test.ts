// The Bragg page's wording is the page's alone: what NEBULA Pilot reads of
// the punch's peaks (the bragg_peaks tool's description, parameters, result
// text and summary) is held here byte for byte, on peaks of every kind the
// page words differently: with three widths, with widths at the half-voxel
// floor, with no width, found by the search, and from an older record.  The
// snapshot was written before the page's words changed and must not change
// with them.  The tool's modules must not read the page's wording either.

import { beforeEach, describe, expect, it, vi } from "vitest";

import type { BraggProfile, Dataset } from "../../api/types";
import { callTool, CHAT_TOOLS, type ToolContext } from "../tools";

const api = vi.hoisted(() => ({ fetchBraggProfile: vi.fn(), fetchMeta: vi.fn(), fetchDataset: vi.fn() }));
vi.mock("../../api/client", () => api);

const dataset: Dataset = {
  id: "demo",
  temperature: "T1",
  raw_name: "demo.nxs",
  stem: "demo",
  stages: [{ name: "raw", exists: true, kind: "hkl", volume_id: "demo.raw" }],
};
const ctx: ToolContext = { dataset, datasets: [dataset] };

const base = {
  source_node_hkl: null,
  local_background: 0.31,
  width_hkl: [0.303, 0.348, 0.303],
  width_q: [0.3717, 0.52, 0.52],
  principal_width_hkl: [0.3476, 0.3476, 0.2485],
  principal_width_q: [0.52, 0.52, 0.3717],
  principal_directions_hkl: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
  fit_kind: "profile",
  found_by: "integer",
};
const PROFILE = {
  has_profile: true,
  n_peaks: 5,
  punch_frame: "spherical",
  peaks: [
    // three widths, none at the floor
    { ...base, index: 0, center_hkl: [-3.9930076, -0.0000918, 3.9930179], q_abs: 8.4479, intensity: 34.92, significance: 139.2, measured_width_hkl: [0.0806, 0.0808, 0.0791], measured_width_q: [0.09781, 0.11532, 0.17544], resolution_limited: [false, false, false] },
    // two widths at the half-voxel floor
    { ...base, index: 1, center_hkl: [-4, 0.00015, -4], q_abs: 8.4626, intensity: 35.53, significance: 140.4, measured_width_hkl: [0, 0.0975, 0], measured_width_q: [0.0000142, 0, 0.20627], resolution_limited: [true, true, false] },
    // no width could be measured
    { ...base, index: 2, center_hkl: [2, 0, 0], q_abs: 2.992, intensity: 115.2, significance: 262.3, fit_kind: "own", measured_width_hkl: null, measured_width_q: null, resolution_limited: null },
    // found by the search, off a node
    { ...base, index: 3, center_hkl: [1.9, 0.1, -3.85], q_abs: 6.423, intensity: 4.1, significance: 9.6, found_by: "search", measured_width_hkl: [0.21, 0.66, 0.3], measured_width_q: [0.31, 0.98, 0.45], resolution_limited: [false, false, false] },
    // an older record: no measured widths, no flags, no significance
    { ...base, index: 4, center_hkl: [0, 2, 2], q_abs: 4.2313, intensity: 61, significance: null, principal_width_q: undefined, principal_width_hkl: undefined, fit_kind: "tilted" },
  ],
} as unknown as BraggProfile;

beforeEach(() => {
  api.fetchBraggProfile.mockResolvedValue(PROFILE);
  api.fetchMeta.mockResolvedValue({ id: "demo.raw", stage: "raw", kind: "hkl", shape: [161, 161, 161], h_range: [-4, 4], k_range: [-4, 4], l_range: [-4, 4], lattice: { a: 4.2, b: 4.2, c: 4.2, alpha: 90, beta: 90, gamma: 90 } });
  api.fetchDataset.mockResolvedValue(dataset);
});

describe("what NEBULA Pilot reads of the Bragg peaks", () => {
  it("is byte for byte what it was before the page's wording changed", async () => {
    const tool = CHAT_TOOLS.find((t) => t.name === "bragg_peaks")!;
    const calls = [{}, { sort_by: "width" }, { sort_by: "q", limit: 2 }, { sort_by: "anisotropy" }, { near_hkl: [2, 0, 0], limit: 3 }];
    const out: Record<string, unknown> = { description: tool.description, parameters: tool.parameters };
    for (const args of calls) {
      const r = await callTool(ctx, "bragg_peaks", args);
      out[JSON.stringify(args)] = { text: r.text, summary: r.summary, view: r.view };
    }
    await expect(JSON.stringify(out, null, 1) + "\n").toMatchFileSnapshot("./__snapshots__/bragg-peaks-unchanged.json");
  });

  // Everything the tool can run: the files it imports, and theirs, and so on.
  const sources = import.meta.glob("../../**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true }) as Record<string, string>;
  const PAGE_TEXT = /\/components\/(braggPopulation|braggPeakFacts|braggFloor|BraggPeakDetails|BraggPeakTable|BraggPeakCard|BraggResolution|braggResolutionPlot)\.tsx?$/;
  const dir = (f: string) => f.slice(0, f.lastIndexOf("/"));
  const join = (base: string, rel: string) => {
    const parts = base.split("/");
    for (const seg of rel.split("/")) {
      if (seg === "." || seg === "") continue;
      if (seg === ".." && parts.length && parts[parts.length - 1] !== "..") parts.pop();
      else parts.push(seg);
    }
    return parts.join("/");
  };
  const resolve = (from: string, spec: string, files: Record<string, string>): string | null => {
    if (!spec.startsWith(".")) return null; // a package
    const at = join(dir(from), spec);
    return [at, `${at}.ts`, `${at}.tsx`, `${at}/index.ts`, `${at}/index.tsx`].find((f) => f in files) ?? null;
  };
  /** The files reachable from `start` by imports (static, re-exported or dynamic), type-only ones included. */
  const closure = (start: string, files: Record<string, string>): Set<string> => {
    const seen = new Set<string>([start]);
    const queue = [start];
    while (queue.length) {
      const f = queue.pop()!;
      for (const m of files[f].matchAll(/(?:\bfrom\s*|\bimport\s*\(\s*|\bimport\s+)["']([^"']+)["']/g)) {
        const to = resolve(f, m[1], files);
        if (to && !seen.has(to)) {
          seen.add(to);
          queue.push(to);
        }
      }
    }
    return seen;
  };
  const TOOL = "../tools/defs/bragg_peaks.ts";

  it("does not read the Bragg page's wording: nothing bragg_peaks imports, at any depth, is one of the page's text modules", () => {
    expect(sources[TOOL]).toBeDefined();
    const reached = closure(TOOL, sources);
    // the walk does walk: the tool's own imports and theirs are in it
    expect(reached.has("../../api/client.ts")).toBe(true);
    expect(reached.has("../../components/reciprocal.ts")).toBe(true);
    expect(reached.size).toBeGreaterThan(10);
    expect([...reached].filter((f) => PAGE_TEXT.test(f))).toEqual([]);
  });

  it("would catch the page's text reached through another file: an import of braggPopulation added to components/reciprocal.ts", () => {
    const planted = { ...sources, "../../components/reciprocal.ts": `import { CLASS_LABEL } from "./braggPopulation";\n${sources["../../components/reciprocal.ts"]}` };
    expect([...closure(TOOL, planted)].filter((f) => PAGE_TEXT.test(f))).toContain("../../components/braggPopulation.ts");
  });

  it("holds for every tool the Pilot can call, not only bragg_peaks", () => {
    const reached = closure("../tools/registry.ts", sources);
    expect(reached.has(TOOL)).toBe(true);
    expect([...reached].filter((f) => PAGE_TEXT.test(f))).toEqual([]);
  });
});
