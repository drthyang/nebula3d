// The correlation-length panel's reading of its fields and of a fit
// (correlation/fit.ts): what a request carries, which fields stop it, what
// the panel says about a fit, and the decay plot's points and scales.

import { QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import * as hooks from "../../api/hooks";
import type { CorrelationFit } from "../../api/types";
import { CorrelationPanel } from "../../components/CorrelationPanel";
import { useCorrelationStore } from "../../state/correlationStore";
import {
  AGREEMENT_NOTE,
  alongAxes,
  BLANK_INPUTS,
  centringDifferences,
  correlationRequest,
  decadeTicks,
  decayPoints,
  decayScales,
  envelopeAt,
  fitNotes,
  fmtLength,
  N_BOOT,
  PLATEAU_NOTE,
  rangeText,
  readK,
  readResolution,
  readRMax,
  SCATTER_NOTE,
  uvwText,
} from "../fit";

const FIT: CorrelationFit = {
  xi: [12, 6, 3],
  xi_low: [11, 5.5, 2.8],
  xi_high: [13, 6.5, 3.2],
  directions_uvw: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
  xi_axes: [12, 6, 3],
  xi_axes_low: [11, 5.5, 2.8],
  xi_axes_high: [13, 6.5, 3.2],
  amplitude: 100,
  power: 0,
  plateau: 0.01,
  scatter: 0.1,
  noise: 0.5,
  sigma: 0.02,
  origin_radius: 1,
  min_sigma: 4,
  n_vectors: 800,
  n_values: 400,
  n_features: 60,
  free_components: 3,
  grouped_by: "declared symmetry (mmm: 8 operations, r ≡ −r)",
  r_nearest: 2.5,
  r_range: 20,
  ceiling: 20,
  ceiling_from: "range",
  n_boot: 200,
  modulation: null,
  pattern_agreement: null,
  resolution_fwhm: null,
  n_points: 4,
  points: { r: [4, 8, 12, 16], rho: [0.5, 1, 2, 4], value: [60, -37, 13.5, 0.4], gain: [1, 1, 1, 1], damping: [1, 1, 1, 1] },
};

describe("the fields", () => {
  it("read k as three components, fractions included", () => {
    expect(readK("")).toEqual({});
    expect(readK("1/3 0 0").value).toEqual([1 / 3, 0, 0]);
    expect(readK("(0.5, 0.5, -1/2)").value).toEqual([0.5, 0.5, -0.5]);
    expect(readK("1/3 0").error).toMatch(/three numbers/);
    expect(readK("a b c").error).toMatch(/three numbers/);
    expect(readK("0 0 0").error).toMatch(/no modulation/);
  });

  it("read the resolution as one width or three, and zero as none", () => {
    expect(readResolution(" ")).toEqual({});
    expect(readResolution("0.05").value).toBe(0.05);
    expect(readResolution("0.05, 0.06, 0.08").value).toEqual([0.05, 0.06, 0.08]);
    expect(readResolution("0")).toEqual({});
    expect(readResolution("0.05 0.06").error).toMatch(/one width/);
    expect(readResolution("-0.1").error).toMatch(/one width/);
    expect(readResolution("wide").error).toMatch(/one width/);
  });

  it("read the range as a positive length", () => {
    expect(readRMax("")).toEqual({});
    expect(readRMax("35").value).toBe(35);
    expect(readRMax("0").error).toMatch(/length/);
    expect(readRMax("far").error).toMatch(/length/);
  });

  it("give a centring's translations with the lattice vectors", () => {
    expect(centringDifferences("P")).toEqual([[0, 0, 0]]);
    expect(centringDifferences("I")).toEqual([[0, 0, 0], [0.5, 0.5, 0.5]]);
    expect(centringDifferences("F")).toHaveLength(4);
    expect(centringDifferences("R")).toHaveLength(3);
  });
});

describe("the request", () => {
  it("carries only the bootstrap when every field is blank", () => {
    expect(correlationRequest(BLANK_INPUTS, null)).toEqual({ request: { n_boot: N_BOOT }, errors: {} });
  });

  it("carries each field that is set", () => {
    const { request, errors } = correlationRequest(
      { k: "1/3 0 0", resolution: "0.05", rMax: "40", centering: "F", symmetry: "mmm", lat: [4, 5, 6.3], form: "oz", isotropic: true },
      null,
    );
    expect(errors).toEqual({});
    expect(request).toEqual({
      n_boot: N_BOOT,
      lat: [4, 5, 6.3],
      differences: centringDifferences("F"),
      symmetry: "mmm",
      modulation: [1 / 3, 0, 0],
      resolution_fwhm: 0.05,
      power: 1,
      r_max: 40,
      isotropic: true,
    });
  });

  it("takes the structure's centring until the panel's own is set", () => {
    expect(correlationRequest(BLANK_INPUTS, "I").request?.differences).toEqual(centringDifferences("I"));
    expect(correlationRequest({ ...BLANK_INPUTS, centering: "P" }, "I").request?.differences).toBeUndefined();
    expect(correlationRequest({ ...BLANK_INPUTS, centering: "C" }, "I").request?.differences).toEqual(centringDifferences("C"));
  });

  it("is not made while a field cannot be read, and names each such field", () => {
    const { request, errors } = correlationRequest({ ...BLANK_INPUTS, k: "1/3", rMax: "-2" }, null);
    expect(request).toBeNull();
    expect(Object.keys(errors).sort()).toEqual(["k", "rMax"]);
  });
});

describe("writing a fit", () => {
  it("writes lengths to three figures", () => {
    expect([fmtLength(3.284), fmtLength(22.31), fmtLength(146.2), fmtLength(null), fmtLength(NaN)]).toEqual([
      "3.28", "22.3", "146", "—", "—",
    ]);
    expect(rangeText(18.62, 25.01)).toBe("18.6 – 25.0");
    expect(rangeText(null, 25)).toBe("—");
  });

  it("writes a direction along a, b, c and knows the axes", () => {
    expect(uvwText([1, -0.5, 0])).toBe("[1 -0.5 0]");
    expect(uvwText([1, -0.001, 0])).toBe("[1 0 0]");
    expect(alongAxes(FIT)).toBe(true);
    expect(alongAxes({ ...FIT, directions_uvw: [[1, 1, 0], [1, -1, 0], [0, 0, 1]] })).toBe(false);
  });
});

describe("what the panel says about a fit", () => {
  it("shows only the current width warning beside Resolution FWHM, even on a refusal", () => {
    const client = new QueryClient();
    const state = useCorrelationStore.getInitialState();
    const lattice = { a: 4, b: 4, c: 5, alpha: 90, beta: 90, gamma: 120 };
    const warning = "These three widths do not follow the declared symmetry: the lengths can be wrong, the more so the more they differ.";
    const query = (resolution: string) => {
      const { request } = correlationRequest({ ...BLANK_INPUTS, resolution }, null);
      return hooks.correlationQuery("v", 1, request);
    };
    const show = (resolution: string) => {
      state.resolution = resolution;
      return renderToStaticMarkup(createElement(QueryClientProvider, { client },
        createElement(CorrelationPanel, { volumeId: "v", written: 1, datasetId: undefined, lattice, noCell: false, structureCentering: null, onClose: () => {} })));
    };
    const answer = { id: "v", lat: [4, 4, 5], width_warning: warning };
    const refused = "No decay measured: the resolution damps every vector read below 1/e.";
    const widths = (html: string) => html.split("Resolution FWHM (Å⁻¹)")[1].split("Cell a, b, c")[0];
    const hook = vi.spyOn(hooks, "useCorrelationLengths");
    try {
      client.setQueryData(query("0.16 0.08 0.11").queryKey, { ...answer, fit: FIT, refused: null });
      expect(widths(show("0.16 0.08 0.11"))).toContain(warning);
      client.setQueryData(query("10 8 11").queryKey, { ...answer, fit: null, refused });
      const refusal = show("10 8 11");
      expect(refusal).toContain(refused);
      expect(widths(refusal)).toContain(warning);
      for (const previous of ["0.16 0.08 0.11", "10 8 11"]) {
        const observer = new QueryObserver(client, query(previous));
        observer.setOptions(query("0.16"));
        expect(observer.getCurrentResult().isPlaceholderData).toBe(true);
        hook.mockReturnValueOnce(observer.getCurrentResult());
        const pending = show("0.16");
        expect(pending).not.toContain(warning);
        expect(pending).not.toContain(refused);
        expect(pending).toContain(previous === "10 8 11" ? "Fitting…" : FIT.grouped_by);
      }
    } finally {
      hook.mockRestore();
      client.clear();
      state.resolution = "";
    }
  });

  const texts = (fit: CorrelationFit) => fitNotes(fit).map((n) => `${n.tone}: ${n.text}`);

  it("says nothing about a clean fit", () => {
    expect(fitNotes(FIT)).toEqual([]);
  });

  it("warns of a length at its ceiling, and notes an upper limit that reaches it", () => {
    const at = texts({ ...FIT, xi_axes: [21, 6, 3], xi_axes_high: [40, 6.5, 3.2] });
    expect(at).toHaveLength(1);
    expect(at[0]).toMatch(/^warn: ξ along a is at the ceiling of 20\.0 Å \(the vectors fitted reach no further\)/);
    const reach = texts({ ...FIT, xi_axes: [18, 19, 3], xi_axes_high: [25, 22, 3.2] });
    expect(reach).toEqual([expect.stringMatching(/^info: The upper limit along a and b reaches the ceiling/)]);
    // No bootstrap: no upper limit to speak of.
    expect(fitNotes({ ...FIT, xi_axes_high: [null, null, null] })).toEqual([]);
  });

  it("names the ceiling's cause", () => {
    const res = texts({ ...FIT, xi_axes: [50, 6, 3], ceiling: 40, ceiling_from: "resolution" });
    expect(res[0]).toMatch(/resolution damps the features to 1\/e there; with three widths, in the direction where the peak is widest/);
    // Three different widths: in the other directions vectors past the ceiling are fitted.
    expect(res[0]).not.toMatch(/no vector/);
  });

  it("warns of a plateau from its threshold", () => {
    expect(fitNotes({ ...FIT, plateau: PLATEAU_NOTE - 0.01 })).toEqual([]);
    expect(texts({ ...FIT, plateau: PLATEAU_NOTE })).toEqual([expect.stringMatching(/^warn: A plateau of 3\.0σ/)]);
  });

  it("warns when the signs are not k's", () => {
    const withK = { ...FIT, modulation: [1 / 3, 0, 0] };
    expect(fitNotes({ ...withK, pattern_agreement: AGREEMENT_NOTE })).toEqual([]);
    expect(texts({ ...withK, pattern_agreement: 0.6 })).toEqual([expect.stringMatching(/^warn: Only 60 % of the features/)]);
  });

  it("suggests k for a large scatter only while none is given", () => {
    expect(texts({ ...FIT, scatter: SCATTER_NOTE })).toEqual([expect.stringMatching(/^info: .*give k\.$/)]);
    expect(fitNotes({ ...FIT, scatter: 0.99, modulation: [0.5, 0, 0], pattern_agreement: 0.9 })).toEqual([]);
  });

  it("notes a length that rests on the first shells", () => {
    expect(texts({ ...FIT, xi_axes: [12, 6, 2.5] })).toEqual([expect.stringMatching(/^info: The shortest length .*\(2\.50 Å\)/)]);
  });
});

describe("the decay plot", () => {
  it("draws each value's size over its gain, the features last", () => {
    const fit = { ...FIT, points: { ...FIT.points, gain: [1, 0.5, 0.5, 1], damping: [1, 0.5, 0.5, 1] } };
    const pts = decayPoints(fit);
    expect(pts.map((p) => p.feature)).toEqual([false, true, true, true]);
    expect(pts[0]).toMatchObject({ rho: 4, size: 0.4, value: 0.4, r: 16 });
    expect(pts.find((p) => p.rho === 1)).toMatchObject({ size: 74, value: -37 });
    expect(pts.find((p) => p.rho === 2)).toMatchObject({ size: 27 });
  });

  it.each([1, 0.8])("puts a half-modulated point on the envelope with damping %s", (damping) => {
    const decay = 6;
    const plateau = 4;
    const value = -damping * (decay / 2 + plateau);
    const fit = {
      ...FIT, amplitude: decay * Math.E, plateau, modulation: [1 / 3, 0, 0],
      points: { r: [4], rho: [1], value: [value], gain: [damping / 2], damping: [damping] },
    };
    const [point] = decayPoints(fit);
    expect(point.value).toBe(value);
    expect(point.size).toBeCloseTo(envelopeAt(fit, 1), 10);
  });

  it("leaves out a value with no gain or at the origin", () => {
    const fit = { ...FIT, points: { r: [0, 4], rho: [0, 1], value: [9, 9], gain: [1, 0], damping: [1, 1] } };
    expect(decayPoints(fit)).toEqual([]);
  });

  it("gives the envelope with its plateau and its power", () => {
    expect(envelopeAt(FIT, 1)).toBeCloseTo(100 / Math.E + 0.01, 10);
    expect(envelopeAt({ ...FIT, power: 1, plateau: 2 }, 2)).toBeCloseTo(50 * Math.exp(-2) + 2, 10);
  });

  it("scales the sizes over whole decades, no more than four below the top", () => {
    const { rhoMax, top, floor } = decayScales(FIT, decayPoints(FIT));
    expect([rhoMax, top, floor]).toEqual([4, 100, 0.1]);
    expect(decadeTicks(floor, top)).toEqual([0.1, 1, 10, 100]);
    // A value far below the top sits on the floor, four decades down.
    const deep = { ...FIT, amplitude: 1e5, points: { r: [4, 8], rho: [0.5, 9], value: [6e4, 0.2], gain: [1, 1], damping: [1, 1] } };
    const s = decayScales(deep, decayPoints(deep));
    expect([s.top, s.floor]).toEqual([1e5, 10]);
  });

  it("holds its scales with no points", () => {
    const empty = { ...FIT, points: { r: [], rho: [], value: [], gain: [], damping: [] } };
    const s = decayScales(empty, []);
    expect(s.rhoMax).toBe(1);
    expect(s.top).toBeGreaterThan(s.floor);
  });
});
