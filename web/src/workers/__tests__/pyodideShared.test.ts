// The in-browser engine runs only the stages its pipeline worker lists
// (pyodideShared.ts RUN_STAGES): a stage missing there is dropped from every
// in-browser run without a word, as the symmetry average once was. They are
// the store's, which mirror nebula3d.pipeline.STAGES.

import { afterEach, describe, expect, it, vi } from "vitest";

import { ENGINE_STAGES } from "../../api/pyodideEngine";
import { STAGES } from "../../state/pipelineStore";
import { DownloadError } from "../bootDownloads";
import { loadPyodideRuntime, PYODIDE_INDEX, RUN_STAGES } from "../pyodideShared";

describe("the stages the in-browser engine runs", () => {
  it("are the pipeline's, in its order", () => {
    expect([...RUN_STAGES]).toEqual([...STAGES]);
    expect([...ENGINE_STAGES]).toEqual([...STAGES]);
  });
});

// Pyodide imports pyodide.asm.js as a module, as this file imports pyodide.mjs:
// a script that did not arrive gives only the browser's words.
describe("loading the Pyodide runtime", () => {
  const entry = `${PYODIDE_INDEX}pyodide.mjs`;
  const loading = async (error: Error) => {
    vi.doMock(entry, () => ({ loadPyodide: () => Promise.reject(error) }));
    return loadPyodideRuntime().then(() => null, (e: Error) => e);
  };
  afterEach(() => { vi.doUnmock(entry); vi.resetModules(); });

  it("tells a script that did not arrive as a download's failure", async () => {
    const words = `Failed to fetch dynamically imported module: ${PYODIDE_INDEX}pyodide.asm.js`;
    const err = await loading(new TypeError(words));
    expect(err).toBeInstanceOf(DownloadError);
    expect(err?.message).toBe(words);
  });

  it("leaves any other failure as it is", async () => {
    const own = new Error("Program terminated with exit(1)");
    expect(await loading(own)).toBe(own);
  });
});
