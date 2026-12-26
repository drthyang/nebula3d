// The console's copies of the stage table (nebula3d.stages), pinned to it.
// stageTable.json is the table's own (tests/test_stage_table.py holds it so);
// after a change to the table, write it again from the repository root with
//   PYTHONPATH=src python -m nebula3d.stages > web/src/api/__tests__/stageTable.json
// and change these lists with it.
//
// A list meant to equal one of the table's is held equal to it. A list that
// holds some of them on purpose is held to the table's order only:
// ADVANCED_STAGES (the stages with advanced settings to fold away) and
// RECIP_STAGES (the reciprocal-space volumes the Pilot's context loads,
// without the optional symmetrized one).

import { describe, expect, it } from "vitest";

import { RECIP_STAGES } from "../../llm/context/loadContext";
import { PIPELINE_STAGES } from "../../llm/evidence";
import { TUNE_STAGES } from "../../llm/tune/catalog";
import { STAGES as VERDICT_STAGES } from "../../llm/verdicts/rules";
import { ADVANCED_STAGES } from "../../state/configViewStore";
import { STAGES } from "../../state/pipelineStore";
import { OUTPUT_ORDER, STAGE_OUTPUT } from "../stale";
import table from "./stageTable.json";

/** A module's own constant, which it does not export, read off its source. */
const FIGURE = Object.values(
  import.meta.glob<string>(["../../figure/useFigure.ts"], { query: "?raw", import: "default", eager: true }),
)[0];

function listIn(source: string, name: string): string[] {
  const m = new RegExp(`const ${name} = \\[([^\\]]*)\\]`).exec(source);
  if (!m) throw new Error(`the module no longer holds ${name} as a list: find where it went and update this pin`);
  return [...m[1].matchAll(/"([a-z_]+)"/g)].map((x) => x[1]);
}

/** `list` in the order `order` holds its names (each of them must be there). */
function inOrder(list: readonly string[], order: readonly string[]): string[] {
  for (const name of list) expect(order, name).toContain(name);
  return [...list].sort((a, b) => order.indexOf(a) - order.indexOf(b));
}

describe("the console's lists are the stage table's", () => {
  it("the stages, in run order (STAGES, state/pipelineStore.ts)", () => {
    expect([...STAGES]).toEqual(table.stages);
  });

  it("the outputs, upstream first (OUTPUT_ORDER, api/stale.ts)", () => {
    expect([...OUTPUT_ORDER]).toEqual(table.outputs);
  });

  it("each stage's output (STAGE_OUTPUT, api/stale.ts), in the outputs' order", () => {
    expect(Object.values(STAGE_OUTPUT)).toEqual(table.outputs);
    expect(Object.keys(STAGE_OUTPUT)).toEqual(table.stages.slice(0, table.outputs.length));
  });

  it("the tuning stages (TUNE_STAGES, llm/tune/catalog.ts)", () => {
    expect([...TUNE_STAGES]).toEqual(table.tune_stages);
  });

  it("the stages a reply's evidence and the verdicts follow are the tuning stages", () => {
    expect([...PIPELINE_STAGES]).toEqual(table.tune_stages); // llm/evidence.ts
    expect([...VERDICT_STAGES]).toEqual(table.tune_stages); // llm/verdicts/rules.ts
  });

  it("a figure orders the stages as the raw input, then the outputs (STAGE_ORDER, figure/useFigure.ts)", () => {
    expect(listIn(FIGURE, "STAGE_ORDER")).toEqual(["raw", ...table.outputs]);
  });

  it("the lists of some of them keep the table's order", () => {
    expect([...ADVANCED_STAGES]).toEqual(inOrder(ADVANCED_STAGES, table.stages)); // state/configViewStore.ts
    expect([...RECIP_STAGES]).toEqual(inOrder(RECIP_STAGES, ["raw", ...table.outputs])); // llm/context/loadContext.ts
  });
});
