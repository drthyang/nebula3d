// The console's copies of the stage table (nebula3d.stages), pinned to it.
// stageTable.json is the table's own (tests/test_stage_table.py holds it so);
// after a change to the table, write it again from the repository root with
//   PYTHONPATH=src python -m nebula3d.stages > web/src/api/__tests__/stageTable.json
// and change these lists with it.

import { describe, expect, it } from "vitest";

import { TUNE_STAGES } from "../../llm/tune/catalog";
import { STAGES } from "../../state/pipelineStore";
import { OUTPUT_ORDER } from "../stale";
import table from "./stageTable.json";

describe("the console's lists are the stage table's", () => {
  it("the stages, in run order (STAGES, state/pipelineStore.ts)", () => {
    expect([...STAGES]).toEqual(table.stages);
  });

  it("the outputs, upstream first (OUTPUT_ORDER, api/stale.ts)", () => {
    expect([...OUTPUT_ORDER]).toEqual(table.outputs);
  });

  it("the tuning stages (TUNE_STAGES, llm/tune/catalog.ts)", () => {
    expect([...TUNE_STAGES]).toEqual(table.tune_stages);
  });
});
