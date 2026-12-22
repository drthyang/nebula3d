// The pipeline worker's boot (pyodideWorker.ts) when a file does not arrive:
// what it posts. Pyodide is a stand-in that does as the real one: its
// loadPackage logs a package that did not arrive and resolves, and its
// loadPyodide logs a runtime that did not and never settles.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Posted = { id: number | null; type: string; phase?: string; ready?: boolean; message?: string; code?: string };

const pyodide = vi.hoisted(() => ({ start: vi.fn(), load: vi.fn(), install: vi.fn() }));
vi.mock("../../gpu", () => ({ installGpuGlobal: () => { (self as unknown as { nebulaGpu: unknown }).nebulaGpu = { init: () => undefined }; } }));
vi.mock("../heapReport", () => ({ startHeapReporter: () => ({ report: () => undefined, stop: () => undefined }), wasmHeapBytes: () => 0 }));
vi.mock("../ringPoolClient", () => ({ addRingPort: () => undefined, installRingPoolGlobal: () => undefined }));
vi.mock("../pyodideShared", () => ({
  RUN_STAGES: [],
  resolveWheelUrl: async () => "https://example.invalid/nebula3d.whl",
  loadPyodideRuntime: async () => {
    await pyodide.start();
    return {
      loadPackage: pyodide.load,
      runPythonAsync: pyodide.install,
      globals: { set: () => undefined, delete: () => undefined },
      pyimport: () => ({ setup: () => undefined, memory_budget_json: () => "null" }),
    };
  },
}));

let posted: Posted[];
let boot: () => Promise<Posted>;

beforeEach(async () => {
  vi.resetModules();
  posted = [];
  let receive: (ev: unknown) => void = () => undefined;
  let answered: (m: Posted) => void = () => undefined;
  vi.stubGlobal("self", {
    fetch: async (url: string) => new Response("", { status: url.includes("refused") ? 403 : 200 }),
    WebAssembly: { instantiateStreaming: () => Promise.reject(new TypeError("Network error")) },
    addEventListener: (_: string, fn: (ev: unknown) => void) => { receive = fn; },
    postMessage: (m: Posted) => { posted.push(m); if (m.id !== null) answered(m); },
  });
  pyodide.start.mockReset().mockResolvedValue(undefined);
  pyodide.load.mockReset().mockResolvedValue(undefined);
  pyodide.install.mockReset().mockResolvedValue(undefined);
  await import("../pyodideWorker");
  boot = () => new Promise((resolve) => { answered = resolve; receive({ data: { id: 1, type: "boot", wheelBase: "https://example.invalid/" } }); });
});
afterEach(() => vi.unstubAllGlobals());

const phases = () => posted.filter((m) => m.type === "boot_status").map((m) => m.phase);
const fetchIt = (url: string) => (self as unknown as { fetch: (u: string) => Promise<unknown> }).fetch(url);

describe("the worker's boot", () => {
  it("posts its steps, then ready, then the wheel it installed", async () => {
    expect(await boot()).toEqual({ id: 1, type: "result", payload: "https://example.invalid/nebula3d.whl" });
    expect(phases()).toEqual(["runtime", "packages", "wheel", "ready"]);
  });

  it("does not wait for ever for a runtime that broke off on its way", async () => {
    const scope = self as unknown as { WebAssembly: { instantiateStreaming: (r: Response) => Promise<unknown> } };
    pyodide.start.mockImplementation(async () => {
      const answer = Object.defineProperty(new Response(""), "url", { value: "https://example.invalid/pyodide.asm.wasm" });
      await scope.WebAssembly.instantiateStreaming(answer).catch(() => undefined);
      await new Promise(() => undefined);
    });
    expect(await boot()).toEqual({
      id: 1, type: "error", code: "download", message: "https://example.invalid/pyodide.asm.wasm did not arrive whole (Network error)",
    });
    expect(phases()).toEqual(["runtime"]);
  });

  it("stops at the packages when one was refused, though loadPackage resolves", async () => {
    pyodide.load.mockImplementation(async () => { await fetchIt("https://example.invalid/refused-numpy.whl"); });
    expect(await boot()).toEqual({ id: 1, type: "error", code: "download", message: "HTTP 403 for https://example.invalid/refused-numpy.whl" });
    expect(phases()).toEqual(["runtime", "packages"]); // not the next step, which the page would blame
  });

  it.each([
    ["null", null, "no reason given"],
    ["undefined", undefined, "no reason given"],
    ["a string", "it broke", "it broke"],
    ["an error without words", new Error(""), "no reason given"],
    ["an object that cannot be read", Object.create(null) as unknown, "no reason given"],
  ])("answers when %s is thrown, and goes on answering", async (_, thrown, words) => {
    pyodide.install.mockImplementationOnce(async () => { throw thrown; });
    expect(await boot()).toEqual({ id: 1, type: "error", message: words });
    expect(await boot()).toMatchObject({ type: "result" });
  });

  it("is never ready without a file it asked for", async () => {
    pyodide.install.mockImplementation(async () => { await fetchIt("https://example.invalid/refused.whl"); });
    expect(await boot()).toMatchObject({ type: "error", code: "download" });
    expect(posted.some((m) => m.ready)).toBe(false);
  });
});
