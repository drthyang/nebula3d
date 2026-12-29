// Every sentence the user and the model read that gives a real-space position,
// cut or length: the Pilot's tool results, the transcript's lines and view
// labels, the highlights, the marks, the context and the report.
//
// With a unit cell they stay as they are, to the letter: the file snapshot
// (__snapshots__/no-cell/with-a-cell.md) was written by the code from before
// volumes without a cell had units of their own. Without one, nothing is in Å.
// The synthetic crystal behind a mocked API: no backend, no model, no measured data.

import { beforeEach, describe, expect, it, vi } from "vitest";

import type { DeltaPdfMeta, DpdfFeatures, Lattice, Slice, VolumeMeta } from "../../api/types";
import { regionText, useMarkStore } from "../../state/markStore";
import type { AgentStep } from "../agent";
import type { ChatTurn } from "../chatStore";
import { answerIssues, contradictions, missingEvidence } from "../answerChecks";
import { loadPipelineContext } from "../context/loadContext";
import { viewDraw } from "../examine/draw";
import { overlaysOf, wordedFor } from "../examine/overlays";
import { collectReport } from "../report/collect";
import { reportMarkdown } from "../report/render";
import { DEFAULT_SETTINGS } from "../settings";
import { contractDisagreements } from "../tools/contracts";
import { verdicts } from "../verdicts/readers";
import { callTool, type Args, type ToolContext } from "../tools";
import { evaluateStage } from "../tune/evaluate";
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
  fetchStaleOutputs: vi.fn(async () => ({ stale: {} })),
  isTuningView: () => false,
}));
vi.mock("../../api/client", () => api);
// No canvas here: a figure's caption is read, its pixels are not.
const figures = vi.hoisted(() => ({ halves: [] as number[] }));
vi.mock("../report/figures", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../report/figures")>()),
  rasterize: (_s: Slice, o: { half: number }) => (figures.halves.push(o.half), new Uint8ClampedArray(4)),
  pngDataUrl: () => "data:image/png;base64,AAAA",
}));

const NONE: Lattice = { a: null, b: null, c: null, alpha: null, beta: null, gamma: null };
const A = 4; // the crystal's cell, Å: what one unit of a, b, c is when nobody says so

// Three features planted at (2, 1, 0), (1, 0, 0) and (0, 0, 2) cells.
const PLANTED: { v: [number, number, number]; sign: 1 | -1; size: number }[] = [
  { v: [2, 1, 0], sign: 1, size: 63.4 },
  { v: [1, 0, 0], sign: -1, size: 40.2 },
  { v: [0, 0, 2], sign: 1, size: 21.1 },
];
const featuresOf = (id: string, cell: boolean): DpdfFeatures => ({
  id,
  sigma: 0.71,
  min_sigma: 5,
  origin_radius: cell ? 1.8 : null!,
  n_extrema: 6,
  grouped_by: "sign, length and size (no operations are declared)",
  groups: PLANTED.map(({ v, sign, size }) => ({
    sign,
    length: cell ? A * Math.hypot(...v) : null!,
    size_sigma: size,
    mean_size_sigma: size,
    value: sign * size * 0.71,
    n: 1,
    multiplicity: null,
    vectors: [cell ? v.map((x) => x * A) : v],
    vectors_rlu: [v],
    sizes_sigma: [size],
  })),
});

/** The same volumes; those `none` names, as files that record no unit cell (the server's own answers for them). */
function backend(none: (id: string) => boolean): void {
  installBackend(api);
  api.fetchDpdfFeatures.mockImplementation(async (id: string) => featuresOf(id, !none(id)));
  const meta = api.fetchMeta.getMockImplementation()!;
  api.fetchMeta.mockImplementation(async (id: string) => {
    const m = (await meta(id)) as VolumeMeta;
    return none(id) ? { ...m, lattice: NONE, ub_matrix: [[1, 0, 0], [0, 1, 0], [0, 0, 1]] } : m;
  });
  const ub = api.fetchUbCheck.getMockImplementation()!;
  api.fetchUbCheck.mockImplementation(async (id: string) => (none(id) ? { id, no_cell: true, reason: "The volume records no unit cell." } : ub(id)));
  const dmeta = api.fetchDpdfMeta.getMockImplementation()!;
  const third = (r: [number, number]): [number, number] => [r[0] / A, r[1] / A];
  api.fetchDpdfMeta.mockImplementation(async (id: string) => {
    const m = (await dmeta(id)) as DeltaPdfMeta;
    return none(id) ? { ...m, lattice: NONE, x_range: third(m.x_range), y_range: third(m.y_range), z_range: third(m.z_range), length_unit: "a, b, c" } : m;
  });
  const slice = api.fetchDpdfSlice.getMockImplementation()!;
  api.fetchDpdfSlice.mockImplementation(async (id: string, plane: string, value: number) => {
    if (!none(id)) return slice(id, plane, value);
    const s = (await slice(id, plane, value * A)) as Slice;
    return { ...s, header: { ...s.header, x_axis: s.header.x_axis.map((x) => x / A), y_axis: s.header.y_axis.map((x) => x / A) } };
  });
}

const PEAKS: AgentStep = { id: "0:a", name: "dpdf_peaks", args: {}, status: "done", result: JSON.stringify({ features: [{ size_sigma: 63.4 }] }) };
const CTX: ToolContext = { dataset: DATASET, datasets: DATASETS, replySteps: [PEAKS] };

/** A call as the transcript keeps it. */
async function call(name: string, args: Args, ctx: ToolContext = CTX) {
  const r = await callTool(ctx, name, args);
  expect(r.ok, `${name}: ${r.text}`).toBe(true);
  expect(contractDisagreements(name, JSON.parse(r.text))).toEqual([]);
  const step: AgentStep = { id: "0:x", name, args, status: "done", result: r.text, ...(r.view ? { view: r.view } : {}), ...(r.overlay ? { overlay: r.overlay } : {}) };
  return { text: r.text, json: JSON.parse(r.text), summary: r.summary, view: r.view && "label" in r.view ? r.view.label : undefined, step };
}

// The calls whose words name a place; `u` turns cells into the volume's own units.
const calls = (u: number): [string, Args][] => [
  ["describe_dataset", {}],
  ["current_view", {}],
  ["dpdf_peaks", {}],
  ["measure_dpdf_cut", { plane: "xy", value: 2 * u }],
  ["symmetry_check", {}],
  ["line_profile", { stage: "delta_pdf", along: "x", at: { y: u, z: 2 * u } }],
  ["line_profile", { stage: "delta_pdf", along: "z", at: { x: u, y: 0 } }],
  ["compare_datasets", { kind: "dpdf", plane: "xz", value: u }],
  ["assess_stage", { stage: "pdf" }],
  ["dpdf_contrast", {}],
  ["show_in_viewer", { view: "dpdf", plane: "yz", value: 2 * u }],
  ["mark_region", { where: "pdf", shape: "ellipsoid", center: [2 * u, u, 0], half_size: [u / 4, u / 4, u / 4], label: "the strongest + pair", evidence: ["dpdf_peaks"] }],
  ["mark_region", { where: "pdf", shape: "box", center: [2.9 * u, 0, 0], half_size: [u / 4, u / 4, u / 4], label: "at the edge", evidence: ["dpdf_peaks"] }],
  ["mark_region", { where: "pdf", shape: "points", points: [[u, 0, 0], [0, 0, 2 * u]], label: "two", evidence: ["dpdf_peaks"] }],
];

const TURN: ChatTurn = { id: 1, role: "assistant", content: "The answer.", steps: [] };
async function report(): Promise<string> {
  const r = await collectReport({ dataset: DATASET, datasets: DATASETS, turn: TURN, question: "Is it right?", llm: DEFAULT_SETTINGS });
  return reportMarkdown({ ...r, created: "1970-01-01T12:00:00.000Z" }).split("\n").filter((l) => !/^\*Final|1970|1969/.test(l)).join("\n");
}

const highlights = (step: AgentStep, u: number, noCell?: boolean) => {
  const set = overlaysOf(step)!;
  const draw = viewDraw(set, { stage: "delta_pdf", plane: "xy", cut: 0, cutStep: u / 8, sx: 1, sy: 1, ...(noCell ? { noCell } : {}) } as Parameters<typeof viewDraw>[1]);
  return { set, magnetic: wordedFor(set, "magnetic"), drawn: draw.peaks.map((p) => ({ X: p.X, Y: p.Y, label: p.label })) };
};

beforeEach(() => {
  vi.clearAllMocks();
  freshConsole();
  figures.halves.length = 0;
});

describe("with a unit cell", () => {
  it("every sentence is what it was, to the letter", async () => {
    backend(() => false);
    const out: string[] = ["# What the user and the model read about a ΔPDF with a unit cell", ""];
    const say = (title: string, text: string) => out.push(`## ${title}`, "", text, "");
    for (const [name, args] of calls(A)) {
      const r = await call(name, args);
      say(`${name} ${JSON.stringify(args)}`, [`line: ${r.summary}`, `view: ${r.view ?? "–"}`, `measured on: ${JSON.stringify((r.step.view as { measured_on?: string[] } | undefined)?.measured_on ?? r.json.measured_on ?? null)}`, "", "```json", JSON.stringify(r.json), "```"].join("\n"));
    }
    const { set, magnetic, drawn } = highlights((await call("dpdf_peaks", {})).step, A);
    say("Highlights", [set.where, ...set.help, ...magnetic.help, ...drawn.map((d) => JSON.stringify(d))].join("\n"));
    say("Marks", useMarkStore.getState().marks.map((m) => `${m.id} ${regionText(m.region, m.where)} ${JSON.stringify(m)}`.replace(/"created":"[^"]*"/, '"created":"…"')).join("\n"));
    const outside = await callTool(CTX, "mark_region", { where: "pdf", shape: "box", center: [40, 0, 0], half_size: [1, 1, 1], label: "out", evidence: ["dpdf_peaks"] });
    say("A mark outside", outside.text);
    say("Context", `\`\`\`json\n${JSON.stringify((await loadPipelineContext(DATASET)).context, null, 1)}\n\`\`\``);
    say("Report", await report());
    say("The figures' half-widths", figures.halves.join(", "));
    await expect(`${out.join("\n")}\n`).toMatchFileSnapshot("./__snapshots__/no-cell/with-a-cell.md");
  });
});

describe("without a unit cell", () => {
  const FACT = "This volume records no unit cell: ΔPDF positions and cuts are in units of a, b, c, not Å.";

  it("no text about the ΔPDF gives a length in Å", async () => {
    backend(() => true);
    for (const [name, args] of calls(1)) {
      const { text, summary, view } = await call(name, args);
      // Å⁻¹ is |Q|'s unit; the settled fact names Å to say it is not used.
      const read = [text, summary, view ?? ""].join("\n").split(FACT).join("").split("Å⁻¹").join("");
      expect(read, `${name} ${JSON.stringify(args)}`).not.toContain("Å");
    }
  });

  it("describe_dataset: no cell, and what the positions are in", async () => {
    backend(() => true);
    const { json } = await call("describe_dataset", {});
    expect(json.cell).toBeNull();
    expect(json.no_cell).toBe(FACT);
    expect(json.delta_pdf.x).toEqual([-3, 3]);
  });

  it("dpdf_peaks: the planted vectors in units of a, b, c, and no length", async () => {
    backend(() => true);
    const { json, summary, view } = await call("dpdf_peaks", {});
    expect(json.no_cell).toBe(FACT);
    expect(json.features.map((f: Record<string, unknown>) => [f.vectors_rlu, f.vectors_A, f.length_A])).toEqual([
      [[[2, 1, 0]], null, null],
      [[[1, 0, 0]], null, null],
      [[[0, 0, 2]], null, null],
    ]);
    expect(json.origin_disk_A).toBeNull();
    expect(summary).toBe("6 extrema above 5σ; strongest + at x = 2 a, y = 1 b, z = 0 c, 63.4σ");
    expect(view).toBe("ΔPDF x–y section at z = 0 c");
  });

  it("every result that gives a ΔPDF position says what it is in; one on reciprocal space does not", async () => {
    backend(() => true);
    const said = async (name: string, args: Args) => (await call(name, args)).json.no_cell;
    expect(await said("measure_dpdf_cut", { plane: "xy", value: 2 })).toBe(FACT);
    expect(await said("line_profile", { stage: "delta_pdf", along: "x" })).toBe(FACT);
    expect(await said("symmetry_check", {})).toBe(FACT);
    expect(await said("show_in_viewer", { view: "dpdf", plane: "yz", value: 2 })).toBe(FACT);
    expect(await said("compare_datasets", { kind: "dpdf", plane: "xz", value: 1 })).toBe(FACT);
    const region = { shape: "ellipsoid", half_size: [0.25, 0.25, 0.25], label: "a pair", evidence: ["dpdf_peaks"] };
    expect(await said("mark_region", { ...region, where: "pdf", center: [2, 1, 0] })).toBe(FACT);
    expect(await said("line_profile", { stage: "raw", along: "H" })).toBeUndefined();
    expect(await said("show_in_viewer", { view: "cleanup", plane: "hk0", value: 0 })).toBeUndefined();
    expect(await said("compare_datasets", { kind: "reciprocal", plane: "hk0", value: 0 })).toBeUndefined();
  });

  it("a cut out of range says the unit of the range; with a cell the words are as they were", async () => {
    const outside = async () => {
      const out = [];
      for (const [name, args] of [
        ["measure_dpdf_cut", { plane: "xy", value: 40 }],
        ["line_profile", { stage: "delta_pdf", along: "x", at: { y: 0, z: 40 } }],
        ["show_in_viewer", { view: "dpdf", plane: "yz", value: 40 }],
      ] as [string, Args][]) out.push((await callTool(CTX, name, args)).text.replace(/^.*? — /, "").replace(/\. .*$/s, ""));
      return out;
    };
    backend(() => true);
    expect(await outside()).toEqual(["z = 40 is outside the data range [-3, 3] c", "z = 40 is outside the data range [-3, 3] c", "x = 40 is outside the data range [-3, 3] a"]);
    backend(() => false);
    expect(await outside()).toEqual(["z = 40 is outside the data range [-12, 12]", "z = 40 is outside the data range [-12, 12]", "x = 40 is outside the data range [-12, 12]"]);
  });

  it("the cuts, the line and the sections are named in their own axis's unit", async () => {
    backend(() => true);
    const cut = await call("measure_dpdf_cut", { plane: "xy", value: 2 });
    expect([cut.json.cut, cut.view]).toEqual(["ΔPDF x–y section at z = 2 c", "ΔPDF x–y section at z = 2 c"]);
    expect(cut.json).not.toHaveProperty("noCell");
    expect((await call("symmetry_check", { z: 2 })).json.sections).toMatch(/^xy at z = [\d.]+( and -?−?[\d.]+)? c, xz at y = 0, yz at x = 0$/);
    for (const [along, unit] of [["x", "a"], ["y", "b"], ["z", "c"]]) expect((await call("line_profile", { stage: "delta_pdf", along })).json.units).toBe(unit);
    expect((await call("line_profile", { stage: "raw", along: "H", at: { K: 1 } })).json.units).toBe("r.l.u.");
    expect((await call("assess_stage", { stage: "pdf" })).json.measured_on).toEqual(["ΔPDF x–y section at z = 0 c", "ΔPDF x–z section at y = 0 b", "ΔPDF y–z section at x = 0 a"]);
    // As the server measures them: the same picture as with the cell, its axes divided by 4 Å.
    const inUnits = (await call("measure_dpdf_cut", { plane: "xy", value: 2 })).json.delta_pdf;
    backend(() => false);
    const inAngstrom = (await call("measure_dpdf_cut", { plane: "xy", value: 8 })).json.delta_pdf;
    // A direction, a ratio of spreads and a radius need the lengths of a, b and c: none of them without a cell.
    const noShape = { origin_excluded_radius: null, anisotropy_ratio: null, anisotropy_angle_deg: null };
    expect(inUnits).toEqual({ ...inAngstrom, ...noShape });
    expect(inAngstrom.origin_excluded_radius).toBeGreaterThan(0);
  });

  it("current_view: the three cuts under a key that does not say Å", async () => {
    backend(() => true);
    const { json } = await call("current_view", {});
    expect(json).toMatchObject({ dpdf_cuts_A: null, dpdf_cuts_abc: { x: 0, y: 0, z: 1 }, no_cell: FACT });
  });

  it("compare_datasets shares a label only when the units agree", async () => {
    backend(() => true);
    // The two planes at 1.0001 and 1 have the same four-significant-digit label.
    const meta = await api.fetchDpdfMeta("synthetic_a.delta_pdf");
    api.fetchDpdfMeta.mockResolvedValueOnce({ ...meta, y_range: [-2.9999, 3.0001] });
    const all = (await call("compare_datasets", { kind: "dpdf", plane: "xz", value: 1 })).json;
    expect(all.cut).toBe("ΔPDF x–z section at y = 1 b");
    expect(all.rows.some((r: object) => "cut" in r || "no_cell" in r)).toBe(false);
    backend((id) => id.startsWith("synthetic_b"));
    const mixed = (await call("compare_datasets", { kind: "dpdf", plane: "xz", value: 1 })).json;
    expect(mixed.cut).toBeUndefined();
    expect(mixed.rows.map((r: { cut: string }) => r.cut)).toEqual(["ΔPDF x–z section at y = 1 Å", all.cut]);
    expect(mixed.rows.map((r: { no_cell?: string }) => r.no_cell)).toEqual([undefined, FACT]);
  });

  it.each([
    ["reciprocal", "hk0", 0.1, ["H–K plane at L = 0.125", "H–K plane at L = 0"]],
    ["dpdf", "xz", 0.14, ["ΔPDF x–z section at y = 0 Å", "ΔPDF x–z section at y = 0.125 b"]],
  ] as const)("compare_datasets labels different %s cuts by row", async (kind, plane, value, cuts) => {
    backend((id) => id.startsWith("synthetic_b"));
    const meta = api.fetchMeta.getMockImplementation()!;
    api.fetchMeta.mockImplementation(async (id: string) => {
      const m = await meta(id);
      return id.startsWith("synthetic_b") ? { ...m, shape: [97, 97, 25] } : m;
    });
    const { json, summary } = await call("compare_datasets", { kind, plane, value });
    expect(json.rows.map((r: { cut: string }) => r.cut)).toEqual(cuts);
    expect(json.cut).toBeUndefined();
    for (const cut of cuts) expect(summary).toContain(cut);
    expect(summary).toMatch(/ on 2 datasets$/);
  });

  it("compare_datasets takes the shared unit from the section it could read", async () => {
    backend((id) => id.startsWith("synthetic_b"));
    api.fetchDpdfSlice.mockRejectedValueOnce(new Error("offline"));
    const { json, summary } = await call("compare_datasets", { kind: "dpdf", plane: "xy", value: 1 });
    expect(json.rows[0]).toEqual({ dataset: expect.any(String), error: expect.any(String) });
    expect(json).toMatchObject({ cut: "ΔPDF x–y section at z = 1 c", no_cell: FACT });
    expect(summary).toBe(`${json.cut} on 1 dataset`);
  });

  it.each([["reciprocal", "hk0"], ["dpdf", "xy"]])("compare_datasets reports only errors when no %s slice was read", async (kind, plane) => {
    backend(() => false);
    api.fetchSlice.mockRejectedValue(new Error("offline"));
    api.fetchDpdfSlice.mockRejectedValue(new Error("offline"));
    const { json, summary } = await call("compare_datasets", { kind, plane, value: 1 });
    for (const row of json.rows) expect(row).toEqual({ dataset: expect.any(String), error: expect.any(String) });
    expect(json.cut).toBeUndefined();
    expect(json.no_cell).toBeUndefined();
    expect(summary).toBe("no cuts read on 0 datasets");
  });

  it("a failed metadata request leaves the radius, the ratio of spreads and the direction out, everywhere the model reads them", async () => {
    const noShape = { origin_excluded_radius: null, anisotropy_ratio: null, anisotropy_angle_deg: null };
    const context = async () => (await loadPipelineContext(DATASET)).context.delta_pdf;
    const ratios = async () => Object.values((await evaluateStage("pdf", DATASET)).per_plane as Record<string, { anisotropy_ratio: number | null }>).map((p) => p.anisotropy_ratio);
    const offline = async () => Promise.reject(new Error("offline"));
    for (const cell of [false, true]) {
      backend(() => cell);
      const read = api.fetchDpdfMeta.getMockImplementation()!;
      const whole = (await context())!;
      expect(whole.feature_snr).toBeGreaterThan(5);
      // the slice failed, then the metadata too
      const slice = api.fetchDpdfSlice.getMockImplementation()!;
      api.fetchDpdfSlice.mockImplementation(offline);
      expect((await context())!.origin_excluded_radius).toBe(cell ? null : 0);
      api.fetchDpdfMeta.mockImplementation(offline);
      expect(await context()).toMatchObject(noShape);
      api.fetchDpdfSlice.mockImplementation(slice);
      // the metadata alone
      expect(await context()).toEqual({ ...whole, ...noShape });
      expect(await ratios()).toEqual([null, null, null]);
      // a second request that fails changes nothing: a call reads them once
      api.fetchDpdfMeta.mockImplementation(read);
      const cut = { plane: "xy", value: cell ? 2 : 8 };
      const before = (await call("measure_dpdf_cut", cut)).json.delta_pdf;
      const all = await ratios();
      api.fetchDpdfMeta.mockImplementation(offline).mockImplementationOnce(read);
      expect((await call("measure_dpdf_cut", cut)).json.delta_pdf).toEqual(before);
      api.fetchDpdfMeta.mockImplementation(offline).mockImplementationOnce(read);
      expect(await ratios()).toEqual(all);
    }
  });

  it("a failed metadata request gives no unit in assess_stage and in the report's figures", async () => {
    backend(() => true);
    api.fetchDpdfMeta.mockImplementation(async () => Promise.reject(new Error("offline")));
    expect((await call("assess_stage", { stage: "pdf" })).json.measured_on).toEqual(["ΔPDF x–y section at z = 0", "ΔPDF x–z section at y = 0", "ΔPDF y–z section at x = 0"]);
    const captions = (await report()).split("\n").filter((l) => l.includes("99.9th percentile"));
    expect(captions).toHaveLength(3);
    for (const c of captions) {
      expect(c).toContain("±3 in the file's own units.");
      expect(c).not.toContain("Å");
    }
  });

  it("symmetry_check with nothing declared: whether the cell is hexagonal or orthogonal is not known, not denied", async () => {
    backend(() => true);
    const meta = api.fetchMeta.getMockImplementation()!;
    api.fetchMeta.mockImplementation(async (id: string) => ({ ...((await meta(id)) as VolumeMeta), symmetry: null, symmetry_ops: null }));
    const { text } = await call("symmetry_check", {});
    expect(text).toContain("no operations are declared, and without a unit cell it is not known whether the cell is hexagonal or orthogonal");
    expect(text).not.toContain("neither hexagonal nor orthogonal");
  });

  it("mark_region: the region and its sections in units of a, b, c, in the model's words and the user's", async () => {
    backend(() => true);
    const { json, summary } = await call("mark_region", { where: "pdf", shape: "box", center: [2.9, 1, 0], half_size: [0.25, 0.25, 0.25], label: "edge", evidence: ["dpdf_peaks"] });
    expect(json.region.unit).toBe("a, b, c");
    expect(json.clipped).toEqual(["x 2.65 to 3.15 cut to 2.65 to 3.063 a"]);
    expect(json.drawn_on.map((d: { view: string }) => d.view)).toEqual(["ΔPDF x–y section at z = 0 c", "ΔPDF x–z section at y = 1 b", "ΔPDF y–z section at x = 2.875 a"]);
    expect(summary).toBe("M1 · edge: x–y section at z = 0 c; x–z section at y = 1 b; y–z section at x = 2.875 a");
    const [m] = useMarkStore.getState().marks;
    expect(m.unit).toBe("a, b, c");
    expect(regionText(m.region, m.where, m.unit)).toBe("Box at (2.86, 1, 0) in units of a, b, c, half-widths (0.206, 0.25, 0.25)");
    const out = await callTool(CTX, "mark_region", { where: "pdf", shape: "box", center: [9, 0, 0], half_size: [1, 1, 1], label: "out", evidence: ["dpdf_peaks"] });
    expect(out.text).toBe("Error: not marked: the box (x 8 to 10) is outside the volume: the volume spans x -3 to 3 a, y -3 to 3 b, z -3 to 3 c");
  });

  it("the highlights name each feature by its vector and draw it where it is", async () => {
    backend(() => true);
    const { step } = await call("dpdf_peaks", {});
    // From the vectors kept beside the result, and from the result alone (a reloaded reply).
    for (const s of [step, { ...step, overlay: undefined }]) {
      const { set, magnetic, drawn } = highlights(s, 1, true);
      expect(set.where).toBe("3 features of 6 extrema above 5σ · strongest + at x = 2 a, y = 1 b, z = 0 c, 63.4σ");
      expect(set.help.join(" ")).toMatch(/the strongest 8 named by their vector, in units of a, b, c\.$/);
      expect(magnetic.help.join(" ")).toMatch(/moments at that separation parallel.*the strongest 8 named by their vector, in units of a, b, c\.$/);
      expect(drawn).toEqual([
        { X: 2, Y: 1, label: "(2, 1, 0)" },
        { X: -2, Y: -1, label: "(-2, -1, 0)" },
        { X: 1, Y: 0, label: "(1, 0, 0)" },
        { X: -1, Y: 0, label: "(-1, 0, 0)" },
      ]);
    }
  });

  it("a list from before, in Å at 2π to a cell, is drawn on the same features", () => {
    const at = (v: number[]) => v.map((x) => x * 2 * Math.PI);
    const old: AgentStep = { id: "0:o", name: "dpdf_peaks", args: {}, status: "done", result: JSON.stringify({ features: [{ length_A: 14.05, size_sigma: 63.4, vectors_rlu: [[2, 1, 0]], vectors_A: [at([2, 1, 0])] }] }) };
    const [p] = highlights(old, 1, true).drawn;
    expect([p.X, p.Y]).toEqual([expect.closeTo(2, 10), expect.closeTo(1, 10)]);
    // Named by its vector: 14.05 was 2π times √5 cells, no length in Å. On a file with a cell it is one.
    expect(p.label).toBe("(2, 1, 0)");
    expect(highlights(old, 2 * Math.PI).drawn[0].label).toBe("14.1 Å");
  });

  it("a line profile's line is drawn where it was read; one from before, in Å at 2π to a cell, on the same line", async () => {
    backend(() => true);
    const view = { stage: "delta_pdf", plane: "xy", cut: 0, cutStep: 1 / 8, sx: 1, sy: 1, slice: { header: { x_axis: [-3, 3], y_axis: [-3, 3] } } };
    const lines = (step: AgentStep, noCell: boolean) => viewDraw(overlaysOf(step)!, { ...view, noCell } as unknown as Parameters<typeof viewDraw>[1]).lines ?? [];
    const { step, json } = await call("line_profile", { stage: "delta_pdf", along: "x", at: { y: 1, z: 0 } });
    const now = lines(step, true);
    expect(now.map((l) => [l.Y0, l.Y1])).toEqual([[1, 1]]);
    const T = 2 * Math.PI;
    const old = { ...step, result: JSON.stringify({ ...json, units: "Å", through: { y: 6.283, z: 0 } }) };
    expect(lines(old, true).map((l) => [l.Y0, l.Y1])).toEqual([[expect.closeTo(6.283 / T, 12), expect.closeTo(6.283 / T, 12)]]);
    // With a cell, Å are Å: off this slice.
    expect(lines(old, false)).toEqual([]);
  });

  it("the context leaves the cell out; the report says there is none, and draws and names its figures in a, b, c", async () => {
    backend(() => true);
    expect((await loadPipelineContext(DATASET)).context).not.toHaveProperty("lattice_A");
    const text = await report();
    expect(text).toContain("| Unit cell | none in this file |");
    expect(text).toContain("| 3D-ΔPDF grid | 49 × 49 × 49; x -3 … 3 a, y -3 … 3 b, z -3 … 3 c |");
    expect(text).toContain("±3 a, ±3 b, axes drawn at right angles.");
    expect(text).toContain("±3 a, ±3 c, axes drawn at right angles.");
    expect(text).toContain("±3 b, ±3 c, axes drawn at right angles.");
    expect(text.split("Å⁻¹").join("")).not.toContain("Å");
    expect(figures.halves.slice(-3)).toEqual([3, 3, 3]);
  });

  it("ub_check: not checked, and why; no angle, no cell, and nothing drawn", async () => {
    backend(() => true);
    const { json, summary, step } = await call("ub_check", {});
    expect(json).toEqual({
      verdict: "not checked: the volume records no unit cell, so neither its UB nor the origin of its HKL grid was judged",
      no_cell: true,
    });
    expect(summary).toBe("not checked: the volume records no unit cell");
    expect(overlaysOf(step)).toBeNull();
  });

  it("a ub_check that checked nothing settles nothing: a verdict on the UB or the origin is sent back as without it; the report names no UB problem", async () => {
    backend(() => true);
    const { step } = await call("ub_check", {});
    // Called again, as the send-back asks: the loop answers with a pointer to the first call (tools/round.ts).
    const again = { ...step, id: "again", result: JSON.stringify({ already_called: "Called with these arguments earlier in this reply (step 1)" }), full: undefined, outcomes: undefined };
    for (const [claim, topic] of [
      ["The UB is right.", "ub"],
      ["The UB is off.", "ub"],
      ["The UB is turned by 0.5°.", "ub"],
      ["The HKL origin is right.", "origin"],
      ["The HKL origin is shifted.", "origin"],
    ]) {
      const issues = answerIssues(claim, [step], "");
      expect(issues!.missing.map((t) => t.id), claim).toContain(topic);
      expect(issues, claim).toEqual(answerIssues(claim, [], ""));
      expect(answerIssues(claim, [step, again], ""), claim).toEqual(issues);
    }
    for (const honest of ["The UB was not checked, as the file records no unit cell.", "The UB check: not checked: the volume records no unit cell, so neither its UB nor the origin of its HKL grid was judged."]) {
      expect(missingEvidence(honest, [step]), honest).toEqual([]);
      expect(contradictions(honest, [step]), honest).toEqual([]);
    }
    expect(verdicts({ reply: [step] }).achieved?.dataProblems).toEqual([]);
    const goal = (await collectReport({ dataset: DATASET, datasets: DATASETS, turn: TURN, question: "Is it right?", llm: DEFAULT_SETTINGS })).achieved;
    expect(goal.text).not.toMatch(/UB|origin/);
  });

  it("a larger map's figure shows ±25/2π, the picture of ±25 Å at 2π to a cell", async () => {
    backend(() => true);
    const slice = api.fetchDpdfSlice.getMockImplementation()!;
    api.fetchDpdfSlice.mockImplementation(async (id: string, plane: string, value: number) => {
      const s = (await slice(id, plane, value)) as Slice;
      return { ...s, header: { ...s.header, x_axis: s.header.x_axis.map((x) => 3 * x), y_axis: s.header.y_axis.map((x) => 3 * x) } };
    });
    expect(await report()).toContain("±3.98 a, ±3.98 b, axes drawn at right angles.");
    expect(figures.halves[figures.halves.length - 1]).toBeCloseTo(25 / (2 * Math.PI), 12);
  });
});

describe("a ΔPDF file the server refuses", () => {
  const REASON = "x_delta_pdf.h5: the units of its x, y and z axes ('a', 'Angstrom', 'c') do not say whether they are in Å or in units of a, b and c, and the file records no unit cell. Compute the ΔPDF again.";
  // The local server's answer; the browser build's, with Python's traceback.
  it.each([
    ["the local server's", REASON],
    ["the browser build's", `Traceback (most recent call last):\n  File "x.py", line 1, in f\nnebula3d.io.delta_pdf_file.DeltaPdfUnitsError: ${REASON}`],
  ])("every tool that reads it gives the reason, never that there is no ΔPDF: %s", async (_, message) => {
    backend(() => true);
    for (const read of [api.fetchDpdfMeta, api.fetchDpdfSlice, api.fetchDpdfFeatures]) read.mockImplementation(async () => Promise.reject(new Error(message)));
    for (const [name, args] of calls(1)) {
      // These two list the ΔPDF's grid and cuts as null, as for any failed read.
      if (name === "describe_dataset" || name === "current_view") continue;
      const { text } = await callTool(CTX, name, args);
      expect(text, name).toContain(JSON.stringify(REASON).slice(1, -1));
      expect(text, name).not.toMatch(/no 3D-ΔPDF yet|Traceback|meets its goal/);
    }
    // One not made yet still says so.
    const before = { ...DATASET, stages: DATASET.stages.filter((s) => s.name !== "delta_pdf") };
    expect((await callTool({ ...CTX, dataset: before }, "dpdf_peaks", {})).text).toBe("Error: this dataset has no 3D-ΔPDF yet");
  });
});
