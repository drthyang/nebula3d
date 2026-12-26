// The Pilot's region marks as the console keeps and shows them (Linear
// THY-44): the plan for a mark on the cleanup page and on the 3D-ΔPDF page
// (the plane and cut that cross it, the views it is drawn on, the zoom), its
// refusals, what showing a mark does to the views, and the mark store: ids,
// hide and clear, a reload, and what it reads back from storage or a file.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { queryClient } from "../../api/queryClient";
import { frameIn, MARGIN, MIN_VIEW_SHARE, type Frame, type MarkRegion } from "../../components/regionMark";
import { useExamineStore } from "../../llm/examine/store";
import { openView } from "../../llm/tools/openView";
import { useDatasetStore } from "../datasetStore";
import { useDpdfStore } from "../dpdfStore";
import { marksInFileUnits, readMark, readMarks, regionText, shortLabel, useMarkStore, visibleMarks, type Mark } from "../markStore";
import { dpdfVolume, markPlaneLabel, placeMark, planMark, showMark, type MarkSpec, type MarkVolume, type ViewsNow } from "../marks";
import { useNavStore } from "../navStore";
import { useViewerStore } from "../viewerStore";

const ALL = ["raw", "ringremoved", "braggpunched", "backfilled", "flattened", "delta_pdf"];

// A tetragonal reciprocal grid (a = b = 4 Å, c = 8 Å): H, K ±4 in 0.02, L ±2 in 0.05.
const RECIP: MarkVolume = {
  grid: { ranges: [[-4, 4], [-4, 4], [-2, 2]], shape: [401, 401, 81], names: ["H", "K", "L"], unit: "r.l.u." },
  cell: { a: 4, b: 4, c: 8 },
  outputs: ALL,
};
// A hexagonal ΔPDF (γ = 120°): ±20 Å in 0.5 Å steps.
const DPDF: MarkVolume = {
  grid: { ranges: [[-20, 20], [-20, 20], [-20, 20]], shape: [81, 81, 81], names: ["x", "y", "z"], unit: "Å" },
  cell: { a: 5, b: 5, c: 8, alpha: 90, beta: 90, gamma: 120 },
  outputs: ALL,
};
const NOW: ViewsNow = { fixedAxis: "L", views: {}, dpdfViews: {} };
const spec = (where: MarkSpec["where"], region: MarkRegion, label = "satellites"): MarkSpec => ({ where, region, label, evidence: ["dpdf_peaks"] });
const SATELLITES: MarkRegion = { shape: "points", points: [[1.25, 0, 0], [0.75, 0, 0]] };
// A frame as a file holds one (regionMark.ts Frame).
const FRAME: Frame = { target: { x0: 1, x1: 2, y0: -1, y1: 0 }, fit: { cx: 0, cy: 0, half: 40 }, data: { x0: -20, x1: 20, y0: -20, y1: 20 }, minHalf: 1.5, maxHalf: 50 };

function memoryStorage(): Storage {
  const m = new Map<string, string>();
  return {
    get length() {
      return m.size;
    },
    clear: () => m.clear(),
    getItem: (k) => m.get(k) ?? null,
    key: (i) => [...m.keys()][i] ?? null,
    removeItem: (k) => void m.delete(k),
    setItem: (k, v) => void m.set(k, String(v)),
  };
}

beforeEach(() => {
  useMarkStore.setState({ marks: [], next: 1, showAll: true, layoutRequest: null, revealed: null });
  useViewerStore.setState(useViewerStore.getInitialState(), true);
  useDpdfStore.setState(useDpdfStore.getInitialState(), true);
  useNavStore.setState({ tab: "config" });
});

describe("planMark on the cleanup page", () => {
  it("cuts points on the plane that holds them all and draws them on every stage's view", () => {
    const plan = planMark(spec("flatten", SATELLITES), RECIP, { ...NOW, fixedAxis: "H" });
    expect(plan.ok).toBe(true);
    if (!plan.ok) return;
    // Both satellites lie on K = 0 and on L = 0; the current axis (H) holds one only, and L comes first among the rest.
    expect(plan.view).toMatchObject({ page: "cleanup", axis: "L" });
    expect(plan.view.page === "cleanup" && plan.view.value).toBeCloseTo(0, 12);
    expect(plan.drawn).toEqual([
      { view: "H–K plane at L = 0", plane: "hk0", cut: plan.view.page === "cleanup" ? plan.view.value : NaN, stages: ["raw", "rings", "punch", "backfill", "flatten"], points: 2 },
    ]);
    expect(plan.missed).toEqual([]);
    expect(plan.clipped).toEqual([]);
  });

  it("keeps the current plane when it holds as many points as any", () => {
    const plan = planMark(spec("flatten", SATELLITES), RECIP, { ...NOW, fixedAxis: "K" });
    expect(plan.ok && plan.view.page === "cleanup" && plan.view.axis).toBe("K");
  });

  it("cuts a region across its thinnest axis in Å⁻¹, so the view shows its widest section", () => {
    // Half-widths (0.1, 0.1, 0.1) r.l.u. are 2π·0.1/4, 2π·0.1/4 and 2π·0.1/8 Å⁻¹: thinnest along L.
    const plan = planMark(spec("raw", { shape: "ellipsoid", center: [1, 0, 0.51], half: [0.1, 0.1, 0.1] }), RECIP, { ...NOW, fixedAxis: "H" });
    expect(plan.ok).toBe(true);
    if (!plan.ok || plan.view.page !== "cleanup") return;
    expect(plan.view.axis).toBe("L");
    // Snapped to the grid, as the page snaps its cut: 0.51 → 0.5.
    expect(plan.view.value).toBeCloseTo(0.5, 12);
    expect(plan.drawn[0].view).toBe("H–K plane at L = 0.5");
  });

  it("zooms to a small region, in the page's display units (Å⁻¹)", () => {
    const plan = planMark(spec("flatten", { shape: "box", center: [1, 1, 0], half: [0.05, 0.05, 0.05] }), RECIP, NOW);
    expect(plan.ok).toBe(true);
    if (!plan.ok || plan.view.page !== "cleanup") return;
    expect(plan.zoomed).toBe(true);
    const s = (2 * Math.PI) / 4;
    const vp = frameIn(plan.view.frame, undefined)!;
    expect(vp.cx).toBeCloseTo(1 * s, 12);
    expect(vp.cy).toBeCloseTo(1 * s, 12);
    // A box 0.1 r.l.u. wide, MARGIN times over, or MIN_VIEW_SHARE of the full view (±4 r.l.u.).
    expect(vp.half).toBeCloseTo(Math.max(0.05 * s * MARGIN, 4 * s * MIN_VIEW_SHARE), 12);
  });

  it("leaves the zoom alone when the region already shows well", () => {
    const plan = planMark(spec("flatten", { shape: "box", center: [0, 0, 0], half: [2, 2, 0.5] }), RECIP, NOW);
    expect(plan.ok && plan.view.page === "cleanup" && frameIn(plan.view.frame, undefined)).toBeNull();
    expect(plan.ok && plan.zoomed).toBe(false);
  });

  it("refuses a stage the dataset has no output for, naming those it has", () => {
    const plan = planMark(spec("flatten", SATELLITES), { ...RECIP, outputs: ["raw", "ringremoved"] }, NOW);
    expect(plan).toEqual({ ok: false, reason: "the flatten stage has no output for this dataset yet (the cleanup page shows raw, rings); run the pipeline first" });
  });

  it("refuses a region outside the volume, and an empty one", () => {
    const out = planMark(spec("raw", { shape: "box", center: [0, 0, 3], half: [0.1, 0.1, 0.2] }), RECIP, NOW);
    expect(out.ok).toBe(false);
    if (!out.ok) expect(out.reason).toMatch(/^the box \(L 2.8 to 3.2\) is outside the volume: the volume spans H -4 to 4 r.l.u./);
    const empty = planMark(spec("raw", { shape: "box", center: [0, 0, 0], half: [0.1, 0, 0.1] }), RECIP, NOW);
    expect(empty.ok).toBe(false);
    if (!empty.ok) expect(empty.reason).toMatch(/box is empty/);
  });

  it("reports what the volume cut off", () => {
    const plan = planMark(spec("raw", { shape: "box", center: [3.9, 0, 0], half: [0.3, 0.1, 0.1] }), RECIP, NOW);
    expect(plan.ok && plan.clipped).toEqual(["H 3.6 to 4.2 cut to 3.6 to 4.01 r.l.u."]);
  });
});

describe("planMark on the 3D-ΔPDF page", () => {
  it("cuts the three sections through a region's centre and draws it on each", () => {
    const plan = planMark(spec("pdf", { shape: "ellipsoid", center: [2.5, 0, 4], half: [1, 1, 1] }), DPDF, NOW);
    expect(plan.ok).toBe(true);
    if (!plan.ok || plan.view.page !== "dpdf") return;
    expect(plan.view.index).toEqual([45, 40, 48]);
    expect(plan.drawn.map((d) => d.view)).toEqual(["ΔPDF x–y section at z = 4 Å", "ΔPDF x–z section at y = 0 Å", "ΔPDF y–z section at x = 2.5 Å"]);
    expect(plan.missed).toEqual([]);
  });

  it("counts the points each section holds: the x cut holds one of a pair along x", () => {
    const plan = planMark(spec("pdf", { shape: "points", points: [[2.5, 0, 0], [-2.5, 0, 0]] }), DPDF, NOW);
    expect(plan.ok).toBe(true);
    if (!plan.ok) return;
    expect(plan.drawn.map((d) => [d.plane, d.points])).toEqual([["xy", 2], ["xz", 2], ["yz", 1]]);
    expect(plan.missed).toEqual([]);
  });

  it("frames an oblique (120°) section by the region's true extent on screen", () => {
    // A box 1 Å along a and along b, centred at (10, 10): drawn as a parallelogram whose
    // centre is at X = 10 + 10·cos 120° = 5, Y = 10·sin 120°.
    const plan = planMark(spec("pdf", { shape: "box", center: [10, 10, 0], half: [0.5, 0.5, 0.5] }), DPDF, NOW);
    expect(plan.ok).toBe(true);
    if (!plan.ok || plan.view.page !== "dpdf") return;
    const xy = frameIn(plan.view.frames.xy!, undefined)!;
    expect(xy.cx).toBeCloseTo(5, 9);
    expect(xy.cy).toBeCloseTo(10 * Math.sin((2 * Math.PI) / 3), 9);
    expect(plan.zoomed).toBe(true);
  });

  it("refuses a dataset without a ΔPDF", () => {
    const plan = planMark(spec("pdf", { shape: "points", points: [[1, 0, 0]] }), { ...DPDF, outputs: ["raw"] }, NOW);
    expect(plan).toEqual({ ok: false, reason: "this dataset has no 3D-ΔPDF yet; run the pipeline through the ΔPDF stage first" });
  });
});

describe("showing a mark", () => {
  it("opens the cleanup page on its plane and cut, zoomed, with its stage forward", () => {
    const s = spec("flatten", { shape: "box", center: [1, 1, 0.5], half: [0.05, 0.05, 0.05] });
    const plan = planMark(s, RECIP, NOW);
    if (!plan.ok) throw new Error(plan.reason);
    const { mark } = placeMark(s, plan, "ds1", new Date("2026-10-26T12:00:00Z"));
    expect(mark).toMatchObject({ id: "M1", datasetId: "ds1", where: "flatten", label: "satellites", evidence: ["dpdf_peaks"], created: "2026-10-26T12:00:00.000Z" });
    const vs = useViewerStore.getState();
    expect(vs.fixedAxis).toBe("L");
    expect(vs.focus).toEqual({ axis: "L", value: plan.view.page === "cleanup" ? plan.view.value : NaN });
    expect(vs.views.hk0).toEqual(plan.view.page === "cleanup" ? frameIn(plan.view.frame, undefined) : null);
    expect(useNavStore.getState().tab).toBe("reciprocal");
    expect(useMarkStore.getState().layoutRequest).toEqual({ page: "cleanup", primary: "flattened" });
    // The dock brings the outlined view into sight: each showing is a new request.
    expect(useMarkStore.getState().revealed).toEqual({ id: "M1", seq: 1 });
    showMark(mark, "ds1");
    expect(useMarkStore.getState().revealed).toEqual({ id: "M1", seq: 2 });
  });

  it("scales the mark's own stage's view on its own, the others keeping the shared scale, and the Highlights bar no longer names the step shown before", () => {
    useViewerStore.getState().setScaleRef("raw");
    useExamineStore.setState({ current: "grain_check|{}" });
    const s = spec("punch", { shape: "box", center: [1, 1, 0.5], half: [0.05, 0.05, 0.05] });
    const plan = planMark(s, RECIP, NOW);
    if (!plan.ok) throw new Error(plan.reason);
    placeMark(s, plan, "ds1");
    // The shared scale stays the user's (a punch residual's range saturated the raw views); the punch's view scales itself.
    expect(useViewerStore.getState().scaleRef).toBe("raw");
    expect(useViewerStore.getState().markScale).toBe("braggpunched");
    expect(useExamineStore.getState().current).toBeNull();
    // Picking the scale again puts the mark's view back on it.
    useViewerStore.getState().setScaleRef("flattened");
    expect(useViewerStore.getState().markScale).toBeNull();
  });

  it("opens the 3D-ΔPDF page with its three cuts and the zoom of each section", () => {
    const s = spec("pdf", { shape: "box", center: [10, 10, 0], half: [0.5, 0.5, 0.5] });
    const plan = planMark(s, DPDF, NOW);
    if (!plan.ok) throw new Error(plan.reason);
    placeMark(s, plan, "ds1");
    const ds = useDpdfStore.getState();
    expect([ds.cutX, ds.cutY, ds.cutZ]).toEqual([60, 60, 40]);
    expect(ds.centered).toBe(true);
    expect(ds.views.xy).toEqual(plan.view.page === "dpdf" ? frameIn(plan.view.frames.xy!, undefined) : null);
    expect(useNavStore.getState().tab).toBe("dpdf");
  });

  it("frames the mark again against the view as it is when shown again", () => {
    // Satellites that show well in the full view: placing the mark leaves the zoom alone.
    const s = spec("flatten", { shape: "points", points: [[1.25, 0, 0], [-1.25, 0, 0]] });
    const plan = planMark(s, RECIP, NOW);
    if (!plan.ok) throw new Error(plan.reason);
    const { mark } = placeMark(s, plan, "ds1");
    expect(useViewerStore.getState().views.hk0).toBeUndefined();
    // The user zooms into a corner far from them; the mark, shown from the list, brings them back into view.
    useViewerStore.getState().setView("hk0", { cx: -5, cy: -5, half: 0.3 });
    showMark(mark, "ds1");
    const vp = useViewerStore.getState().views.hk0!;
    const s1 = (2 * Math.PI) / 4;
    expect(vp.cx).toBeCloseTo(0, 9);
    expect(vp.cy).toBeCloseTo(0, 9);
    expect(vp.cx - vp.half).toBeLessThan(-1.25 * s1);
    expect(vp.cx + vp.half).toBeGreaterThan(1.25 * s1);
  });

  it("shows a hidden mark again, with the rest, and never a mark of another dataset", () => {
    const s = spec("flatten", SATELLITES);
    const plan = planMark(s, RECIP, NOW);
    if (!plan.ok) throw new Error(plan.reason);
    const { mark } = placeMark(s, plan, "ds1");
    useMarkStore.getState().toggle(mark.id);
    useMarkStore.getState().setShowAll(false);
    useNavStore.setState({ tab: "config" });
    expect(showMark(useMarkStore.getState().marks[0], "ds2")).toBe(false);
    expect(useNavStore.getState().tab).toBe("config");
    expect(showMark(useMarkStore.getState().marks[0], "ds1")).toBe(true);
    expect(useMarkStore.getState().marks[0].hidden).toBeUndefined();
    expect(useMarkStore.getState().showAll).toBe(true);
  });
});

describe("the transcript's Show on a mark", () => {
  it("opens the mark by its id on the selected dataset, and nothing for a mark since removed", () => {
    const s = spec("pdf", { shape: "points", points: [[2.5, 0, 0]] });
    const plan = planMark(s, DPDF, NOW);
    if (!plan.ok) throw new Error(plan.reason);
    const { mark } = placeMark(s, plan, "ds1");
    useDatasetStore.setState({ datasetId: "ds1" });
    useNavStore.setState({ tab: "config" });
    openView({ view: "mark", label: `${mark.id} · ${mark.label}`, mark: mark.id });
    expect(useNavStore.getState().tab).toBe("dpdf");
    useNavStore.setState({ tab: "config" });
    useMarkStore.getState().remove(mark.id);
    openView({ view: "mark", label: "gone", mark: mark.id });
    expect(useNavStore.getState().tab).toBe("config");
  });
});

describe("the mark store", () => {
  const add = (datasetId = "ds1", label = "a ring left over") => {
    const s = spec("rings", { shape: "box", center: [0, 0, 0], half: [1, 1, 0.1] }, label);
    const plan = planMark(s, RECIP, NOW);
    if (!plan.ok) throw new Error(plan.reason);
    return placeMark(s, plan, datasetId).mark;
  };

  it("numbers marks in order and never reuses a number once cleared", () => {
    expect([add("ds1", "one").id, add("ds1", "two").id]).toEqual(["M1", "M2"]);
    useMarkStore.getState().clear("ds1");
    expect(useMarkStore.getState().marks).toEqual([]);
    expect(add("ds1", "one").id).toBe("M3");
  });

  it("clears one dataset's marks, keeping the others'", () => {
    add("ds1");
    add("ds2");
    useMarkStore.getState().clear("ds1");
    expect(useMarkStore.getState().marks.map((m) => m.datasetId)).toEqual(["ds2"]);
  });

  it("clears every dataset's marks with the conversation, shows marks again, and numbers on", () => {
    const a = add("ds1", "one");
    add("ds2");
    useMarkStore.getState().toggle(a.id);
    useMarkStore.getState().setShowAll(false);
    useMarkStore.getState().setLayoutRequest({ page: "cleanup", primary: "ringremoved" });
    useMarkStore.getState().clearAll();
    expect(useMarkStore.getState()).toMatchObject({ marks: [], showAll: true, revealed: null, layoutRequest: null });
    // "M1" and "M2" stay the marks the cleared transcript named.
    expect(add("ds1", "one").id).toBe("M3");
  });

  it("adds the same mark once, and shows it again", () => {
    const a = add();
    useNavStore.setState({ tab: "config" });
    expect(add().id).toBe(a.id);
    expect(useMarkStore.getState().marks).toHaveLength(1);
    expect(useNavStore.getState().tab).toBe("reciprocal");
    // Another label, or another dataset, is another mark.
    expect(add("ds1", "another reading").id).toBe("M2");
    expect(add("ds2").id).toBe("M3");
  });

  it("draws a dataset's shown marks: none of another dataset, none hidden, none while Hide all is on", () => {
    const a = add("ds1", "one");
    add("ds1", "two");
    add("ds2");
    useMarkStore.getState().toggle(a.id);
    expect(visibleMarks(useMarkStore.getState(), "ds1").map((m) => m.id)).toEqual(["M2"]);
    useMarkStore.getState().setShowAll(false);
    expect(visibleMarks(useMarkStore.getState(), "ds1")).toEqual([]);
    expect(visibleMarks(useMarkStore.getState(), undefined)).toEqual([]);
  });

  it("removes one mark", () => {
    add("ds1", "one");
    const b = add("ds1", "two");
    useMarkStore.getState().remove("M1");
    expect(useMarkStore.getState().marks.map((m) => m.id)).toEqual([b.id]);
  });

  it("keeps a label to one short line", () => {
    expect(shortLabel("  a ring\n left  over ")).toBe("a ring left over");
    const long = shortLabel("x".repeat(80));
    expect(long).toHaveLength(48);
    expect(long.endsWith("…")).toBe(true);
    expect(add("ds1", "y".repeat(80)).label).toHaveLength(48);
  });
});

describe("reading marks back", () => {
  const good = (): Mark => ({
    id: "M4",
    datasetId: "ds1",
    where: "pdf",
    region: { shape: "ellipsoid", center: [1, 2, 3], half: [0.5, 0.5, 0.5] },
    label: "a strong + feature",
    evidence: ["dpdf_peaks.features.0"],
    created: "2026-10-26T12:00:00.000Z",
    view: { page: "dpdf", index: [10, 20, 30], frames: { xy: FRAME } },
  });

  it("reads a well-formed mark as it was", () => {
    expect(readMark(JSON.parse(JSON.stringify(good())))).toEqual(good());
    expect(readMark({ ...good(), hidden: true })).toEqual({ ...good(), hidden: true });
  });

  it("refuses a mark with any part not of its type", () => {
    expect(readMark({ ...good(), id: "X1" })).toBeNull();
    expect(readMark({ ...good(), where: "elsewhere" })).toBeNull();
    expect(readMark({ ...good(), region: { shape: "box", center: [0, 0, 0], half: [0, 1, 1] } })).toBeNull();
    expect(readMark({ ...good(), region: { shape: "points", points: [[0, 0]] } })).toBeNull();
    expect(readMark({ ...good(), view: { page: "dpdf", index: [1.5, 2, 3], frames: {} } })).toBeNull();
    // A ΔPDF mark must open the ΔPDF page, and a stage's the cleanup page.
    expect(readMark({ ...good(), view: { page: "cleanup", axis: "L", value: 0, frame: FRAME } })).toBeNull();
    // A cleanup view without its frame.
    expect(readMark({ ...good(), where: "raw", view: { page: "cleanup", axis: "L", value: 0 } })).toBeNull();
    expect(readMark(null)).toBeNull();
  });

  it("drops what it does not know from a mark, and a malformed zoom", () => {
    const m = readMark({ ...good(), extra: "<script>", view: { page: "dpdf", index: [1, 2, 3], frames: { xy: { ...FRAME, minHalf: -1 }, zz: FRAME } } });
    expect(m).not.toHaveProperty("extra");
    expect(m?.view).toEqual({ page: "dpdf", index: [1, 2, 3], frames: {} });
  });

  it("reads each id once, the first", () => {
    expect(readMarks([good(), { ...good(), label: "again" }, "junk"]).map((m) => m.label)).toEqual(["a strong + feature"]);
    expect(readMarks("junk")).toEqual([]);
  });

  it("restores a saved list, numbering on after it", () => {
    useMarkStore.setState({ next: 2 });
    useMarkStore.getState().restore([good(), { junk: true }]);
    expect(useMarkStore.getState().marks.map((m) => m.id)).toEqual(["M4"]);
    expect(useMarkStore.getState().next).toBe(5);
  });
});

describe("a reload keeps the marks", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("saves them to sessionStorage and reads them back, with the next number and Hide all", async () => {
    vi.stubGlobal("sessionStorage", memoryStorage());
    vi.resetModules();
    const first = await import("../markStore");
    first.useMarkStore.getState().add({
      datasetId: "ds1",
      where: "raw",
      region: SATELLITES,
      label: "pair",
      evidence: ["line_profile"],
      created: "",
      view: { page: "cleanup", axis: "L", value: 0, frame: FRAME },
    });
    first.useMarkStore.getState().setShowAll(false);
    vi.resetModules();
    const again = await import("../markStore");
    const s = again.useMarkStore.getState();
    expect(s.marks.map((m) => [m.id, m.label])).toEqual([["M1", "pair"]]);
    expect(s.next).toBe(2);
    expect(s.showAll).toBe(false);
  });

  it("starts empty without storage", async () => {
    vi.stubGlobal("sessionStorage", undefined);
    vi.resetModules();
    const { useMarkStore: store } = await import("../markStore");
    expect(store.getState().marks).toEqual([]);
  });
});

describe("markPlaneLabel", () => {
  it("words a plane as the tools word a cut", () => {
    expect(markPlaneLabel("0kl", 1)).toBe("K–L plane at H = 1");
    expect(markPlaneLabel("h0l", -0.33333)).toBe("H–L plane at K = -0.3333");
    expect(markPlaneLabel("yz", 2.5)).toBe("ΔPDF y–z section at x = 2.5 Å");
  });
});

describe("regionText", () => {
  it("words a region for the panel's tooltip, in its space's unit", () => {
    expect(regionText({ shape: "ellipsoid", center: [1, 0, 0.5], half: [0.1, 0.1, 0.05] }, "flatten")).toBe("Ellipsoid at (1, 0, 0.5) r.l.u., half-widths (0.1, 0.1, 0.05)");
    expect(regionText({ shape: "points", points: [[2.5, 0, 0]] }, "pdf")).toBe("1 point: (2.5, 0, 0) Å");
  });
});

describe("marks on a ΔPDF without a unit cell", () => {
  const NONE = { a: null, b: null, c: null, alpha: null, beta: null, gamma: null };
  // ±4 cells in steps of 0.1, as the server gives such a file.
  const META = { id: "ds1.delta_pdf", shape: [81, 81, 81] as [number, number, number], x_range: [-4, 4] as [number, number], y_range: [-4, 4] as [number, number], z_range: [-4, 4] as [number, number], q_max: 6, planes: ["xy", "xz", "yz"] };
  const AT = { shape: "ellipsoid", center: [2, 1, 0], half: [0.2, 0.2, 0.2] } as const satisfies MarkRegion;
  const none = () => dpdfVolume({ ...META, lattice: NONE, length_unit: "a, b, c" }, ALL);

  it("carries its unit, opens the page's own views, and reads back from a file", () => {
    const s = spec("pdf", AT);
    const plan = planMark(s, none(), NOW);
    if (!plan.ok) throw new Error(plan.reason);
    expect(plan.drawn.map((d) => d.view)).toEqual(["ΔPDF x–y section at z = 0 c", "ΔPDF x–z section at y = 1 b", "ΔPDF y–z section at x = 2 a"]);
    const { mark } = placeMark(s, plan, "ds1");
    expect(mark.unit).toBe("a, b, c");
    // A zoom kept in Å for these planes is another picture: untouched.
    expect(Object.keys(useDpdfStore.getState().views).sort()).toEqual(["xy:a,b,c", "xz:a,b,c", "yz:a,b,c"]);
    // Asked for again, the views already show it: nothing to zoom.
    expect([plan.zoomed, planMark(s, none(), { ...NOW, dpdfViews: useDpdfStore.getState().views })]).toMatchObject([true, { zoomed: false }]);
    expect(readMark(JSON.parse(JSON.stringify(mark)))).toEqual(mark);
    expect(readMark({ ...mark, unit: "furlong" })).not.toHaveProperty("unit");
  });

  it("frames a region at the size it has on the picture at 2π Å to a cell", () => {
    const T = 2 * Math.PI;
    const scaled: MarkRegion = { shape: "ellipsoid", center: [2 * T, T, 0], half: [0.2 * T, 0.2 * T, 0.2 * T] };
    const wide = (r: [number, number]): [number, number] => [r[0] * T, r[1] * T];
    const inAngstrom = dpdfVolume({ ...META, x_range: wide(META.x_range), y_range: wide(META.y_range), z_range: wide(META.z_range), lattice: { a: T, b: T, c: T, alpha: 90, beta: 90, gamma: 90 } }, ALL);
    const [a, b] = [planMark(spec("pdf", AT), none(), NOW), planMark(spec("pdf", scaled), inAngstrom, NOW)];
    if (!a.ok || !b.ok || a.view.page !== "dpdf" || b.view.page !== "dpdf") throw new Error("not planned");
    expect(a.view.index).toEqual(b.view.index);
    const [va, vb] = [frameIn(a.view.frames.xy!, undefined)!, frameIn(b.view.frames.xy!, undefined)!];
    expect([va.cx * T, va.cy * T, va.half * T]).toEqual([vb.cx, vb.cy, vb.half].map((x) => expect.closeTo(x, 9)));
  });

  it("a mark from before, in Å at 2π to a cell, is drawn where it was", () => {
    const at = (v: readonly number[]) => v.map((x) => x * 2 * Math.PI) as [number, number, number];
    const old = { ...readMark({ id: "M1", datasetId: "ds1", where: "pdf", region: { ...AT, center: at(AT.center), half: at(AT.half) }, label: "old", evidence: [], created: "", view: { page: "dpdf", index: [60, 50, 40], frames: {} } })! };
    const points = { ...old, id: "M2", region: { shape: "points", points: [at([1, 0, 2])] } } as Mark;
    const flat = { ...old, id: "M3", where: "flatten" } as Mark;
    const [m, p, f] = marksInFileUnits([old, points, flat], true);
    expect(m.unit).toBe("a, b, c");
    expect(m.region.shape === "ellipsoid" && [...m.region.center, ...m.region.half]).toEqual([2, 1, 0, 0.2, 0.2, 0.2].map((x) => expect.closeTo(x, 12)));
    expect(p.region.shape === "points" && p.region.points[0]).toEqual([1, 0, 2].map((x) => expect.closeTo(x, 12)));
    expect(f).toBe(flat);
    // Once in the file's units it stays; with a cell nothing is touched.
    expect(marksInFileUnits([m], true)[0]).toBe(m);
    const all = [old, points];
    expect(marksInFileUnits(all, false)).toBe(all);
  });

  it("a new mark is compared with an old one in the file's units: the same numbers in Å are another place, the same place is the same mark", () => {
    const old = (id: string, scale: number): Mark => {
      const to = (v: readonly number[]) => v.map((x) => x * scale) as [number, number, number];
      return { id, datasetId: "ds1", where: "pdf", region: { ...AT, center: to(AT.center), half: to(AT.half) }, label: "a feature", evidence: [], created: "", view: { page: "dpdf", index: [60, 50, 40], frames: {} } };
    };
    const s: MarkSpec = { ...spec("pdf", AT), label: "a feature" };
    const plan = planMark(s, none(), NOW);
    if (!plan.ok) throw new Error(plan.reason);
    // [2, 1, 0] Å, the numbers asked for: 0.32 a, 0.16 b, not the place asked for.
    useMarkStore.setState({ marks: [old("M1", 1)], next: 2 });
    const placed = placeMark(s, plan, "ds1");
    expect([placed.added, placed.mark.id, placed.mark.unit]).toEqual([true, "M2", "a, b, c"]);
    // The same place, given in Å at 2π to a cell.
    useMarkStore.setState({ marks: [old("M1", 2 * Math.PI)], next: 2 });
    const again = placeMark(s, plan, "ds1");
    expect([again.added, again.mark.id, again.mark.unit]).toEqual([false, "M1", "a, b, c"]);
    expect(again.mark.region.shape === "ellipsoid" && again.mark.region.center).toEqual([2, 1, 0].map((x) => expect.closeTo(x, 9)));
  });

  it("shown again, a mark from before lands on its cut and its zoom, and leaves the views in Å alone", () => {
    // The same region planned on the same grid while it was given in Å at 2π to a cell, as such a file's marks were made.
    const T = 2 * Math.PI;
    const wide = (r: [number, number]): [number, number] => [r[0] * T, r[1] * T];
    const then = dpdfVolume({ ...META, x_range: wide(META.x_range), y_range: wide(META.y_range), z_range: wide(META.z_range), lattice: { a: T, b: T, c: T, alpha: 90, beta: 90, gamma: 90 } }, ALL);
    const old = planMark(spec("pdf", { shape: "ellipsoid", center: [2 * T, T, 0], half: [0.2 * T, 0.2 * T, 0.2 * T] }), then, NOW);
    const now = planMark(spec("pdf", AT), none(), NOW);
    if (!old.ok || !now.ok || old.view.page !== "dpdf" || now.view.page !== "dpdf") throw new Error("not planned");
    const mark: Mark = { id: "M1", datasetId: "ds1", where: "pdf", region: old.region, label: "old", evidence: [], created: "", view: old.view };
    useMarkStore.setState({ marks: [mark] });
    const inAngstrom = { cx: 3, cy: 3, half: 17 }; // the user's zoom on a file with a cell
    useDpdfStore.setState({ views: { xy: inAngstrom } });
    queryClient.setQueryData(["datasets"], [{ id: "ds1", stages: [{ name: "delta_pdf", kind: "delta_pdf", exists: true, volume_id: META.id }] }]);
    queryClient.setQueryData(["dpdfMeta", META.id], { ...META, lattice: NONE, length_unit: "a, b, c" });
    // From the list, and from the transcript's Show.
    for (const show of [() => showMark(mark, "ds1"), () => (useDatasetStore.setState({ datasetId: "ds1" }), openView({ view: "mark", label: "M1", mark: "M1" }))]) {
      useDpdfStore.setState({ views: { xy: inAngstrom } });
      show();
      const { views, cutX, cutY, cutZ } = useDpdfStore.getState();
      expect([cutX, cutY, cutZ]).toEqual(now.view.index);
      expect(views.xy).toBe(inAngstrom);
      for (const plane of ["xy", "xz", "yz"] as const) {
        const want = frameIn(now.view.frames[plane]!, undefined)!;
        const got = views[`${plane}:a,b,c`];
        expect([got.cx, got.cy, got.half]).toEqual([want.cx, want.cy, want.half].map((x) => expect.closeTo(x, 9)));
      }
    }
    // On a file with a cell the same mark is in Å, as it is.
    queryClient.setQueryData(["dpdfMeta", META.id], { ...META, length_unit: "Å" });
    useDpdfStore.setState({ views: {} });
    showMark(mark, "ds1");
    expect(Object.keys(useDpdfStore.getState().views).sort()).toEqual(["xy", "xz", "yz"]);
    queryClient.clear();
  });
});
