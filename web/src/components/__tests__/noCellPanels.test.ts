import { QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query";
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";

import type { Lattice } from "../../api/types";
import { correlationQuery } from "../../api/hooks";
import { typedCell, typedLength } from "../../correlation/fit";
import { cellKey, useCorrelationStore } from "../../state/correlationStore";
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
    page(createElement(CorrelationPanel, { volumeId: "v", datasetId: undefined, lattice, noCell, structureCentering: null, onClose: () => {} }));
  const said = "This file has no cell: the lengths come from the cell you type here, with right angles between a, b and c.";

  const initial = useCorrelationStore.getInitialState();
  afterEach(() => void Object.assign(initial, { cells: {} }));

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

  /** The boxes and the fit asked for, with cells typed and a data folder open (none: not known yet). */
  const shown = (folder: string | undefined, volumeId: string, lattice: Lattice, noCell: boolean, cells: Record<string, (number | null)[]>) => {
    Object.assign(initial, { cells });
    const client = new QueryClient();
    if (folder !== undefined) client.setQueryData(["dataRoot"], { data_root: folder });
    const html = renderToStaticMarkup(
      createElement(QueryClientProvider, { client },
        createElement(CorrelationPanel, { volumeId, datasetId: undefined, lattice, noCell, structureCentering: null, onClose: () => {} })),
    );
    const boxes = [...html.matchAll(/aria-label="Cell length [abc]"[^>]*value="([^"]*)"/g)].map((m) => m[1]);
    const query = client.getQueryCache().getAll().find((q) => q.queryKey[0] === "dpdfCorrelation")!;
    const [, inFolder, volume, body] = query.queryKey;
    return { boxes, folder: inFolder, volume, lat: JSON.parse(body as string).lat };
  };

  it("keeps the lengths typed for one volume away from the next one's cell", () => {
    for (const cell of [[4, 5, null], [4, 5, 6]]) {
      const lat = cell[2] === null ? undefined : cell;
      const text = cell.map((c) => (c === null ? "" : String(c)));
      const cells = { [cellKey("/one", "v1", null)]: cell };
      expect(shown("/one", "v1", NONE, true, cells)).toEqual({ boxes: text, folder: "/one", volume: "v1", lat });
      expect(shown("/one", "v2", NONE, true, cells)).toEqual({ boxes: ["", "", ""], folder: "/one", volume: "v2", lat: undefined });
      // a volume with a cell of its own shows and fits that one
      expect(shown("/one", "v2", { ...CELL, a: 9 }, false, cells)).toEqual({ boxes: ["9", "5", "6"], folder: "/one", volume: "v2", lat: undefined });
    }
  });

  it("keeps them away from a file of the same name in another data folder, and from one with a cell of its own", () => {
    const blank = { boxes: ["", "", ""], volume: "sample", lat: undefined };
    const cells = { [cellKey("/one", "sample", null)]: [4, 5, 6] };
    expect(shown("/one", "sample", NONE, true, cells).lat).toEqual([4, 5, 6]);
    expect(shown("/two", "sample", NONE, true, cells)).toEqual({ ...blank, folder: "/two" });
    expect(shown(undefined, "sample", NONE, true, cells)).toEqual({ ...blank, folder: undefined });
    for (const folder of ["/one", "/two"]) {
      expect(shown(folder, "sample", { ...CELL, a: 9 }, false, cells)).toEqual({ boxes: ["9", "5", "6"], folder, volume: "sample", lat: undefined });
    }
    // lengths typed in place of a file's own stay that file's
    const over = { [cellKey("/one", "sample", [4, 5, 6])]: [8, 5, 6] };
    expect(shown("/one", "sample", CELL, false, over).boxes).toEqual(["8", "5", "6"]);
    expect(shown("/one", "sample", { ...CELL, a: 9 }, false, over).boxes).toEqual(["9", "5", "6"]);
  });

  it("shows no fit of another volume, or of its namesake in another data folder, while its own is made; of the same volume it does", () => {
    const client = new QueryClient();
    const ask = (id: string, k?: number, folder = "/one") => ({ ...correlationQuery(folder, id, { n_boot: 200, ...(k ? { r_max: k } : {}) }), queryFn: () => new Promise<never>(() => {}) });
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
    observer.setOptions(ask("v1", undefined, "/two"));
    expect(observer.getCurrentResult().data).toBeUndefined();
    expect(correlationQuery(undefined, "v1", { n_boot: 200 }).enabled).toBe(false); // the folder not known yet
    stop();
    client.clear();
  });

  it("says in which unit the pages give a peak's width, for the resolution typed here; with a cell it does not", () => {
    const widths = "Widths of straight cuts along a*, b* or c* on this file's pages are in units of a*, b* or c*: where a, b and c are at right angles, multiply by 2π/a, 2π/b or 2π/c for Å⁻¹.";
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
