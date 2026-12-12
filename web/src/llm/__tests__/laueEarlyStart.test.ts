// startLaueComparison (tools/shared/laueRequest.ts): auto mode's
// preflight starts the Laue comparison as its UB check starts, so the two
// compute side by side on the server. It asks the backend for exactly what the
// tool will ask for, waits for nothing and reports nothing; in the browser
// build, whose engine has one thread, it does nothing.

import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Dataset } from "../../api/types";
import { usePipelineStore } from "../../state/pipelineStore";

const mocks = vi.hoisted(() => {
  const mode = { pyodide: false };
  return { mode, compareLaueClasses: vi.fn() };
});
vi.mock("../../api/pyodideEngine", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  get PYODIDE_MODE() {
    return mocks.mode.pyodide;
  },
}));
vi.mock("../../api/client", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  compareLaueClasses: mocks.compareLaueClasses,
}));

import { compare_laue_classes } from "../tools/defs/compare_laue_classes";
import { startLaueComparison } from "../tools/shared/laueRequest";

const stage = (name: string, exists = true) => ({ name, kind: "hkl", volume_id: `demo.${name}`, exists });
const DATASET = { id: "demo", stages: [stage("raw"), stage("ringremoved", false)] } as unknown as Dataset;
const NO_RAW = { id: "demo", stages: [] } as unknown as Dataset;

beforeEach(() => {
  mocks.mode.pyodide = false;
  mocks.compareLaueClasses.mockReset();
  usePipelineStore.getState().patch({ symmetryLaue: "", punchSupercellH: "2" });
});

describe("the Laue comparison started early", () => {
  it("asks the backend for what the tool asks for, with no progress callback", async () => {
    mocks.compareLaueClasses.mockResolvedValue({});
    startLaueComparison(DATASET);
    await Promise.resolve();
    expect(mocks.compareLaueClasses).toHaveBeenCalledTimes(1);
    const early = mocks.compareLaueClasses.mock.calls[0];
    expect(early).toHaveLength(3);
    expect(early[0]).toBe("demo.raw");
    expect(early[1]).toMatchObject({ punch_supercell_h: 2 });
    // The tool's own call: the same volume, settings and custom classes.
    await compare_laue_classes.run({}, { dataset: DATASET, datasets: [DATASET], userMessage: "" }, {}).catch(() => undefined);
    expect(mocks.compareLaueClasses).toHaveBeenCalledTimes(2);
    expect(mocks.compareLaueClasses.mock.calls[1].slice(0, 3)).toEqual(early);
  });

  it("sends the form's custom class as the tool does", async () => {
    mocks.compareLaueClasses.mockResolvedValue({});
    usePipelineStore.getState().patch({ symmetryLaue: "h+k,-h,l" });
    startLaueComparison(DATASET);
    await Promise.resolve();
    expect(mocks.compareLaueClasses.mock.calls[0][2]).toEqual(["h+k,-h,l"]);
  });

  it("does nothing in the browser build, whose engine has one thread", async () => {
    mocks.mode.pyodide = true;
    startLaueComparison(DATASET);
    await Promise.resolve();
    expect(mocks.compareLaueClasses).not.toHaveBeenCalled();
  });

  it("throws nothing when the request cannot be built: the tool's own step reports that", async () => {
    // A dataset whose stages cannot be read: the request's builder throws.
    const broken = { id: "demo", stages: null } as unknown as Dataset;
    expect(() => startLaueComparison(broken)).not.toThrow();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mocks.compareLaueClasses).not.toHaveBeenCalled();
    await expect(compare_laue_classes.run({}, { dataset: broken, datasets: [broken], userMessage: "" }, {})).rejects.toThrow();
  });

  it("does nothing without a raw volume, and throws nothing when the backend fails", async () => {
    startLaueComparison(NO_RAW);
    await Promise.resolve();
    expect(mocks.compareLaueClasses).not.toHaveBeenCalled();
    mocks.compareLaueClasses.mockRejectedValue(new Error("the server went away"));
    expect(() => startLaueComparison(DATASET)).not.toThrow();
    mocks.compareLaueClasses.mockImplementation(() => {
      throw new Error("thrown at once");
    });
    expect(() => startLaueComparison(DATASET)).not.toThrow();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mocks.compareLaueClasses).toHaveBeenCalledTimes(2);
  });
});
