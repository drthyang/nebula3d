// The Laue-class comparison's table (state/laueCompare.ts), on comparisons the
// backend made (nebula3d.analysis.laue_compare, on the known-answer volumes of
// tests/test_laue_compare.py): a 6/m crystal, strong m-3m Bragg peaks over a
// 4/mmm diffuse (the flag), counting noise alone (no preference), and the 6/m
// crystal with an error only its poorly covered region carries (the
// common-subset flag).

import { describe, expect, it } from "vitest";

import type { LaueComparison } from "../../api/types";
import { DEFAULT_EDGE_TRIM, edgeTrimLayers, formToParams, usePipelineStore } from "../pipelineStore";
import braggOverDiffuse from "./__fixtures__/laue-compare-bragg-over-diffuse.json";
import hex6m from "./__fixtures__/laue-compare-hex-6m.json";
import noise from "./__fixtures__/laue-compare-noise.json";
import poorlyCovered from "./__fixtures__/laue-compare-poorly-covered.json";
import {
  bootstrapLine,
  commonLine,
  commonRows,
  diffuseLine,
  formatChi2,
  formatRint,
  labelOf,
  laueCompareParams,
  laueRows,
  refusalText,
  specOf,
  verdictLine,
} from "../laueCompare";

const HEX = hex6m as unknown as LaueComparison;
const FLAG = braggOverDiffuse as unknown as LaueComparison;
const NOISE = noise as unknown as LaueComparison;
const REGION = poorlyCovered as unknown as LaueComparison;

describe("the comparison's rows", () => {
  it("keeps the backend's order, indents by the chain of subgroups, and marks the suggestion", () => {
    const rows = laueRows(HEX, "");
    expect(rows.map((r) => r.laue)).toEqual(["-1", "2/m (c unique)", "-3", "-3m1", "-31m", "6/m", "6/mmm"]);
    expect(rows.map((r) => r.depth)).toEqual([0, 1, 1, 2, 2, 2, 3]);
    expect(rows.find((r) => r.laue === "6/mmm")?.contains).toEqual(["-3m1", "-31m", "6/m"]);
    expect(rows.filter((r) => r.suggested).map((r) => r.laue)).toEqual(["6/m"]);
    expect(rows.every((r) => !r.current)).toBe(true);
  });

  it("words what the rule made of each reading", () => {
    const rows = laueRows(HEX, "");
    const sixM = rows.find((r) => r.laue === "6/m")!;
    expect(sixM.all.state).toBe("ok");
    expect(sixM.all.detail).toMatch(/^(0\.9\d|1\.0\d)× noise$/);
    const sixMmm = rows.find((r) => r.laue === "6/mmm")!;
    expect(sixMmm.all.state).toBe("rose");
    expect(sixMmm.all.detail).toMatch(/^rose 2\.\d\d× vs (-1|2\/m \(c unique\)|-3)$/);
    expect(sixMmm.all.title).toMatch(/orbits, .* voxels, .* pairs compared/);
    expect(sixMmm.orbits).toMatch(/^\d[\d,]*$/);
  });

  it("marks the class the form holds, by preset name or by its generators", () => {
    expect(laueRows(HEX, "6/m").filter((r) => r.current).map((r) => r.laue)).toEqual(["6/m"]);
    // The same group written as generators is the same class.
    expect(laueRows(HEX, "h+k,-h,l; -h,-k,-l").filter((r) => r.current).map((r) => r.laue)).toEqual(["6/m"]);
    expect(labelOf("not a class")).toBeNull();
    expect(specOf({ laue: "6/m", generators: "h+k,-h,l; -h,-k,-l" })).toBe("6/m");
    expect(specOf({ laue: "custom", generators: "h+k,-h,l" })).toBe("h+k,-h,l");
  });

  it("flags the diffuse cells of the classes only the full reading supports", () => {
    const rows = laueRows(FLAG, "");
    const m3m = rows.find((r) => r.laue === "m-3m")!;
    expect(FLAG.suggested_by).toEqual({ all: "m-3m", diffuse: "4/mmm" });
    expect(m3m.all.state).toBe("ok");
    expect(m3m.diffuse.state).toBe("flag");
    expect(rows.find((r) => r.laue === "4/mmm")!.diffuse.state).toBe("ok");
    expect(rows.find((r) => r.suggested)?.laue).toBe("4/mmm");
  });

  it("says why there is no suggestion when the noise cannot tell", () => {
    expect(NOISE.suggestion).toBeNull();
    expect(verdictLine(NOISE)).toMatch(/^No meaningful preference/);
    expect(laueRows(NOISE, "").some((r) => r.suggested)).toBe(false);
    expect(verdictLine(HEX)).toMatch(/^Suggested: 6\/m\. 6\/m is the class with the most operations/);
  });

  it("words the refused classes, the diffuse reading's mask and R_int", () => {
    const metric = HEX.refused.find((r) => r.laue === "mmm")!;
    expect(refusalText(metric)).toMatch(/^metric changes by up to \d+%: not symmetries of this lattice$/);
    expect(refusalText({ laue: "4/m", order: 8, reason: "grid", detail: "x", metric_change: null })).toBe("its operations do not map this grid onto itself");
    expect(diffuseLine(HEX)).toMatch(/^Diffuse: the Bragg nodes of the 1×1×1 cell masked within 0\.25 Å⁻¹, \d+\.\d% of the measured voxels\. Edge trim 1\.$/);
    expect(formatRint(0.0654)).toBe("0.065");
    expect(formatRint(0.00123)).toBe("0.0012");
    expect(formatRint(null)).toBe("–");
  });
});

describe("χ²/dof, the bootstrap and the common subset", () => {
  it("gives each class's χ²/dof for both readings, near 1 for the classes the crystal has", () => {
    const rows = laueRows(HEX, "");
    const sixM = rows.find((r) => r.laue === "6/m")!;
    expect(Number(sixM.chi2.all)).toBeCloseTo(1, 1);
    expect(Number(sixM.chi2.diffuse)).toBeCloseTo(1, 1);
    expect(sixM.chi2.title).toMatch(/^χ²\/dof \d\.\d\d on every measured voxel, \d\.\d\d on the diffuse \([\d,]+ and [\d,]+ degrees of freedom\): 1 is/);
    expect(Number(rows.find((r) => r.laue === "6/mmm")!.chi2.all)).toBeGreaterThan(2);
    expect(sixM.all.title).toMatch(/block bootstrap\); χ²\/dof /);
    expect([formatChi2(0.998), formatChi2(12.34), formatChi2(1500.4), formatChi2(null)]).toEqual(["1.00", "12.3", "1500", "–"]);
  });

  it("says the bootstrap behind the errors in one line", () => {
    expect(bootstrapLine(HEX)).toMatch(/^Errors: \d+ blocks of \d³ voxels \(≈ \d+ effective\), resampled 200 times\.$/);
    expect(bootstrapLine({ ...HEX, bootstrap: undefined })).toBeNull();
  });

  it("reads the common subset as the table on full coverage", () => {
    expect(HEX.common?.share).toBe(1);
    expect(commonLine(HEX)).toBe("Common subset: -1 judges every measured voxel, so it reads the same as the table.");
    expect(HEX.common?.flag).toBeNull();
  });

  it("flags a suggestion the common subset changes, and gives each class on it", () => {
    expect(REGION.suggestion).toBe("2/m (c unique)");
    expect(REGION.common?.flag).toMatch(/^On the voxels -1 can judge \(56% of the measured voxels\) the rule supports 6\/m, where every measured voxel supports only 2\/m \(c unique\)/);
    expect(commonLine(REGION)).toBe("Common subset, the voxels -1 can judge (56% of the measured): suggests 6/m.");
    const rows = commonRows(REGION);
    const sixM = rows.find((r) => r.laue === "6/m")!;
    expect(sixM.suggested).toBe(true);
    expect(sixM.all.state).toBe("ok");
    expect(sixM.all.value).toMatch(/^(0\.9\d|1\.0\d)×$/);
    expect(rows.find((r) => r.laue === "6/mmm")!.all.state).toBe("rose");
    // On every measured voxel 6/m is rejected: the table's own row.
    expect(laueRows(REGION, "").find((r) => r.laue === "6/m")!.all.state).toBe("rose");
  });
});

describe("the settings the comparison sends", () => {
  it("are the edge trim and the punch cell and footprint, nothing a run's other stages read", () => {
    const base = usePipelineStore.getState();
    const params = formToParams({ ...base, edgeTrim: "2", punchSupercellH: "2", punchRho: "0.12", punchMargin: "0.03", incidentBeamQA: "0.2", pdfQMin: "9", pdfQMax: "1", modulationK: "nonsense", ringModel: "patched" });
    expect(laueCompareParams(params)).toEqual({
      edge_trim: 2,
      punch_supercell_h: 2,
      punch_frame: "spherical",
      punch_spherical_radius_rho: 0.12,
      punch_margin: 0.03,
      incident_beam_q_radius_a: 0.2,
    });
  });
});

describe("the raw edge trim on the form", () => {
  it("is 1 layer by default and sent only when it is not", () => {
    const base = usePipelineStore.getState();
    expect(base.edgeTrim).toBe("");
    expect(edgeTrimLayers(base)).toBe(DEFAULT_EDGE_TRIM);
    expect(formToParams(base).edge_trim).toBeUndefined();
    expect(formToParams({ ...base, edgeTrim: "0" }).edge_trim).toBe(0);
    expect(formToParams({ ...base, edgeTrim: "3" }).edge_trim).toBe(3);
    expect(formToParams({ ...base, edgeTrim: "1" }).edge_trim).toBeUndefined();
    // Anything the page does not offer is the default.
    expect(edgeTrimLayers({ edgeTrim: "7" })).toBe(1);
    expect(edgeTrimLayers({ edgeTrim: "x" })).toBe(1);
  });
});

// THY-86: a class rising against a class whose equivalents agree to the last
// bit has no finite rise; a class that holds exactly is suggested without the
// rule, and the common subset is not read.
describe("an unbounded rise and the exact outcome", () => {
  const unbounded = (): LaueComparison => {
    const cmp = structuredClone(HEX);
    const six = cmp.candidates.find((c) => c.laue === "6/mmm")!;
    six.verdict.diffuse = { supported: false, rises: true, against: "-1", rise: null, se: null, judged: true };
    return cmp;
  };

  it("writes an unbounded rise as ∞ in the cell and its title", () => {
    const row = laueRows(unbounded(), "").find((r) => r.laue === "6/mmm")!;
    expect(row.diffuse.lead).toBe("rose ∞×");
    expect(row.diffuse.title).toContain("rose ∞× against -1's");
  });

  it("hides the common subset's line when a class holds exactly", () => {
    const exact = { ...structuredClone(REGION), exact: { class: "6/m", tau: 1e-6, tau_rho: 1e-2, orbits_min: 32, r_int: 0, flag: "x" } };
    expect(commonLine(exact)).toBeNull();
    expect(commonLine(REGION)).not.toBeNull();
  });
});
