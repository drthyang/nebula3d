import { QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query";
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";

import type { Lattice } from "../../api/types";
import { correlationQuery } from "../../api/hooks";
import { typedCell, typedLength, type TypedCell } from "../../correlation/fit";
import { useCorrelationStore } from "../../state/correlationStore";
import { buildModel, useStructureModel, type StructureModel } from "../../structure/useStructure";
import { useStructureStore } from "../../state/structureStore";
import { CorrelationPanel } from "../CorrelationPanel";
import { CellCheck, StructurePanel } from "../StructurePanel";

const NONE: Lattice = { a: null, b: null, c: null, alpha: null, beta: null, gamma: null };
const CELL: Lattice = { a: 4, b: 5, c: 6, alpha: 90, beta: 90, gamma: 90 };
const page = (el: ReactElement) =>
  renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, el)).replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'");

describe("the correlation panel on a file without a cell", () => {
  const panel = (lattice: Lattice, noCell: boolean) =>
    page(createElement(CorrelationPanel, { volumeId: "v", written: 1, datasetId: undefined, lattice, noCell, structureCentering: null, onClose: () => {} }));
  const said = "This file has no cell: the lengths come from the cell you type here, with right angles between a, b and c.";

  const initial = useCorrelationStore.getInitialState();
  afterEach(() => void Object.assign(initial, { typed: null }));

  it("says what a length 1 % off does: without a cell the vectors move with it", () => {
    const [none, cell] = [panel(NONE, true), panel(CELL, false)];
    expect(none).toContain("1 % off puts the correlation length along it about 1 % off");
    expect(none).not.toContain("off their features");
    expect(cell).toContain("A cell 1 % off moves the far vectors off their features.");
  });

  it("says where its lengths come from; with a cell it does not", () => {
    expect(panel(NONE, true)).toContain(said);
    expect(panel(CELL, false)).not.toContain(said);
  });

  it("goes by the ΔPDF's own unit: an old file in Å that records no lengths does not say it", () => {
    expect(panel(NONE, false)).not.toContain(said);
  });

  it("takes the three lengths one after another", () => {
    const one = typedCell([null, null, null], 0, "4")!;
    expect(one).toEqual({ cell: [4, null, null], whole: null });
    const two = typedCell(one.cell, 1, "5")!;
    expect(typedCell(two.cell, 2, "6")!.whole).toEqual([4, 5, 6]);
    expect(typedCell(two.cell, 2, "-6")).toBeNull();
  });

  it("empties a box again while the cell is not whole; a whole cell keeps its lengths", () => {
    expect(typedCell([4, 5, null], 0, "")).toEqual({ cell: [null, 5, null], whole: null });
    expect(typedCell([4, 5, 6], 0, "")).toBeNull();
  });

  it("keeps each length as it is typed without a cell, and only a whole cell with one", () => {
    const none = [null, null, null];
    expect(typedLength(undefined, none, true, 0, "4")).toEqual([4, null, null]);
    expect(typedLength([4, null, null], none, true, 1, "5")).toEqual([4, 5, null]);
    expect(typedLength([4, 5, null], none, true, 0, "")).toEqual([null, 5, null]);
    expect(typedLength(undefined, none, false, 0, "4")).toBeUndefined(); // in Å, no lengths recorded
    expect(typedLength(undefined, [4, 5, 6], false, 0, "8")).toEqual([8, 5, 6]);
    expect(typedLength([8, 5, 6], [4, 5, 6], false, 0, "4")).toBeNull(); // the file's own again
    expect(typedLength([8, 5, 6], [4, 5, 6], false, 0, "-1")).toBeUndefined();
  });

  /** The boxes and the fit asked for on one file, with this cell typed for that one. */
  const shown = (volumeId: string, written: number | null, lattice: Lattice, noCell: boolean, typed: { file: string; cell: TypedCell } | null) => {
    Object.assign(initial, { typed });
    const client = new QueryClient();
    const html = renderToStaticMarkup(
      createElement(QueryClientProvider, { client },
        createElement(CorrelationPanel, { volumeId, written, datasetId: undefined, lattice, noCell, structureCentering: null, onClose: () => {} })),
    );
    const boxes = [...html.matchAll(/aria-label="Cell length [abc]"[^>]*value="([^"]*)"/g)].map((m) => m[1]);
    const query = client.getQueryCache().getAll().find((q) => q.queryKey[0] === "dpdfCorrelation")!;
    const [, volume, time, body] = query.queryKey;
    expect([volume, time]).toEqual([volumeId, written]);
    return { boxes, lat: body === "" ? "no fit asked" : JSON.parse(body as string).lat };
  };

  it("shows and fits a typed cell on its own file only: no other volume's, no namesake's, not on the ΔPDF made anew", () => {
    for (const cell of [[4, 5, null], [4, 5, 6]]) {
      const typed = { file: JSON.stringify(["sample", 10]), cell };
      const lat = cell[2] === null ? "no fit asked" : cell;
      expect(shown("sample", 10, NONE, true, typed)).toEqual({ boxes: cell.map((c) => String(c ?? "")), lat });
      for (const [id, written] of [["other", 10], ["sample", 11], ["sample", null]] as const) {
        expect(shown(id, written, NONE, true, typed)).toEqual({ boxes: ["", "", ""], lat: "no fit asked" });
        // a file with a cell of its own shows and fits that one
        expect(shown(id, written, { ...CELL, a: 9 }, false, typed)).toEqual({ boxes: ["9", "5", "6"], lat: undefined });
      }
    }
    // in place of a file's own, while it is open
    expect(shown("sample", 10, CELL, false, { file: JSON.stringify(["sample", 10]), cell: [8, 5, 6] })).toEqual({ boxes: ["8", "5", "6"], lat: [8, 5, 6] });
  });

  it("asks for no fit before all three lengths are typed; with a cell, or in Å, it does at once", () => {
    /** Whether a fit is asked for on a file, and the panel's words under the boxes. */
    const asked = (lattice: Lattice, noCell: boolean, cell: TypedCell | null) => {
      Object.assign(initial, { typed: cell && { file: JSON.stringify(["v", 1]), cell } });
      const client = new QueryClient();
      const text = renderToStaticMarkup(createElement(QueryClientProvider, { client },
        createElement(CorrelationPanel, { volumeId: "v", written: 1, datasetId: undefined, lattice, noCell, structureCentering: null, onClose: () => {} })));
      const query = client.getQueryCache().getAll().find((q) => q.queryKey[0] === "dpdfCorrelation")!;
      expect(text.includes("Type the three cell lengths above to fit.")).toBe(query.queryKey[3] === "");
      expect(text.includes("Fitting…")).toBe(query.queryKey[3] !== "");
      return query.queryKey[3] !== "";
    };
    expect(asked(NONE, true, null)).toBe(false);
    expect(asked(NONE, true, [4, 5, null])).toBe(false);
    expect(asked(NONE, true, [4, 5, 6])).toBe(true);
    expect(asked(CELL, false, null)).toBe(true);
    expect(asked(NONE, false, null)).toBe(true); // an old file in Å: the server judges it
  });

  it("asks for no fit while the file's details load: whether it has a cell is not known yet", () => {
    const client = new QueryClient();
    const text = renderToStaticMarkup(createElement(QueryClientProvider, { client },
      createElement(CorrelationPanel, { volumeId: "v", written: 1, datasetId: undefined, lattice: undefined, noCell: false, structureCentering: null, onClose: () => {} })));
    expect(client.getQueryCache().getAll().find((q) => q.queryKey[0] === "dpdfCorrelation")!.queryKey[3]).toBe("");
    expect(text).toContain("Reading the file…");
    expect(text).not.toContain("Fitting…");
  });

  it("gives an error's last line, not the browser engine's traceback", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retryOnMount: false } } });
    const at = { file: JSON.stringify(["v", 1]), cell: [4, 5, 6] };
    Object.assign(initial, { typed: at });
    const show = () => renderToStaticMarkup(createElement(QueryClientProvider, { client },
      createElement(CorrelationPanel, { volumeId: "v", written: 1, datasetId: undefined, lattice: NONE, noCell: true, structureCentering: null, onClose: () => {} })));
    show();
    const query = client.getQueryCache().getAll().find((q) => q.queryKey[0] === "dpdfCorrelation")!;
    const error = new Error('Traceback (most recent call last):\n  File "/lib/x.py", line 3, in fit\n    raise ValueError(why)\nValueError: no feature stands out\n');
    query.setState({ ...query.state, status: "error", error, fetchStatus: "idle" });
    const text = show();
    expect(text).toContain("ValueError: no feature stands out");
    expect(text).not.toContain("Traceback");
    expect(text).not.toContain("/lib/x.py");
  });

  it("shows no fit of another volume, or of the ΔPDF before it was made anew, while its own is made; of the same file it does", () => {
    const client = new QueryClient();
    const ask = (id: string, rMax?: number, written = 10) => ({ ...correlationQuery(id, written, { n_boot: 200, ...(rMax ? { r_max: rMax } : {}) }), queryFn: () => new Promise<never>(() => {}) });
    const answer = { lat: [8, 8, 8], fit: null, refused: "v1's" };
    client.setQueryData(ask("v1").queryKey, answer as never);
    const observer = new QueryObserver(client, ask("v1"));
    const stop = observer.subscribe(() => {});
    observer.setOptions(ask("v1", 20));
    expect(observer.getCurrentResult().data).toEqual(answer);
    observer.setOptions(ask("v2"));
    expect(observer.getCurrentResult().data).toBeUndefined();
    observer.setOptions(ask("v1"));
    expect(observer.getCurrentResult().data).toEqual(answer);
    observer.setOptions(ask("v1", undefined, 11));
    expect(observer.getCurrentResult().data).toBeUndefined();
    stop();
    client.clear();
  });

  it("says in which unit the pages give a peak's width, for the resolution typed here; with a cell it does not", () => {
    const widths = "Widths of straight cuts along H, K or L on this file's pages are in reciprocal lattice units. If a, b and c are at right angles, multiply by 2π/a, 2π/b or 2π/c for Å⁻¹.";
    expect(panel(NONE, true)).toContain(widths);
    expect(panel(CELL, false)).not.toContain(widths);
  });
});

describe("the structure panel's line about the cell", () => {
  const def = {
    name: "s", cell: { a: 4, b: 4, c: 4, alpha: 90, beta: 90, gamma: 90 },
    sites: [{ label: "A1", element: "A", x: 0, y: 0, z: 0, occ: 1 }], ops: "x, y, z", centering: "P" as const, notes: [],
  };
  const line = (cell: typeof def.cell | null) => {
    const model = buildModel({ ...def, cell }, 0, null, true);
    return page(createElement(CellCheck, { model, perm: 0, setPerm: () => {}, hasData: false, noCell: true }));
  };
  it("says the units the vectors are placed in, with the CIF's cell and without, and keeps the choice of axes", () => {
    for (const cell of [def.cell, null]) {
      expect(line(cell)).toContain("This file has no cell: the vectors are placed in units of a, b, c.");
      expect(line(cell)).toContain("ΔPDF a, b, c = CIF");
      expect(line(cell)).not.toContain("cannot be placed");
    }
  });
});

describe("an old ΔPDF in Å that records no cell lengths", () => {
  const def = {
    name: "s", cell: { a: 4, b: 4, c: 4, alpha: 90, beta: 90, gamma: 90 },
    sites: [{ label: "A1", element: "A", x: 0, y: 0, z: 0, occ: 1 }, { label: "B1", element: "B", x: 0.5, y: 0, z: 0, occ: 1 }],
    ops: "x, y, z", centering: "P" as const, notes: [],
  };
  const initial = useStructureStore.getInitialState();
  const none = initial.def;
  afterEach(() => void Object.assign(initial, { def: none }));
  /** The page's model and panel with the structure stored (a static render reads a store's initial state). */
  const on = (noCell: boolean) => {
    Object.assign(initial, { def });
    let model: StructureModel | null = null;
    const Page = () => {
      model = useStructureModel(NONE, noCell);
      return createElement(StructurePanel, { model, lattice: NONE, noCell, halfVoxel: 0.1, onClose: () => {} });
    };
    const text = page(createElement(Page));
    return { model: model as StructureModel | null, text };
  };

  it("places no vector (0.5 of an unknown a is not 0.5 Å) and says why", () => {
    const { model, text } = on(false);
    expect([model!.drawLat, model!.diffs.length]).toEqual([null, 0]);
    expect(text).toContain("This ΔPDF records no cell, so the overlay cannot be placed.");
    expect(text).not.toContain("in units of a, b, c");
  });

  it("while a ΔPDF in units of a, b, c has them at their fractions", () => {
    const { model, text } = on(true);
    expect(model!.drawLat).toEqual([1, 1, 1]);
    expect(text).toContain("the vectors are placed in units of a, b, c.");
  });
});
