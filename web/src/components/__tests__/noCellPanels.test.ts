import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { Lattice } from "../../api/types";
import { typedCell } from "../../correlation/fit";
import { buildModel } from "../../structure/useStructure";
import { CorrelationPanel } from "../CorrelationPanel";
import { CellCheck } from "../StructurePanel";

const NONE: Lattice = { a: null, b: null, c: null, alpha: null, beta: null, gamma: null };
const CELL: Lattice = { a: 4, b: 5, c: 6, alpha: 90, beta: 90, gamma: 90 };
const page = (el: ReactElement) =>
  renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, el)).replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'");

describe("the correlation panel on a file without a cell", () => {
  const panel = (lattice: Lattice) =>
    page(createElement(CorrelationPanel, { volumeId: "v", datasetId: undefined, lattice, structureCentering: null, onClose: () => {} }));
  const said = "This file has no cell: the lengths come from the cell you type here, with right angles between a, b and c.";

  it("says where its lengths come from; with a cell it does not", () => {
    expect(panel(NONE)).toContain(said);
    expect(panel(CELL)).not.toContain(said);
  });

  it("takes the three lengths one after another", () => {
    const one = typedCell([null, null, null], 0, "4")!;
    expect(one).toEqual({ cell: [4, null, null], whole: null });
    const two = typedCell(one.cell, 1, "5")!;
    expect(typedCell(two.cell, 2, "6")!.whole).toEqual([4, 5, 6]);
    expect(typedCell(two.cell, 2, "-6")).toBeNull();
    expect(typedCell(two.cell, 2, "")).toBeNull();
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
