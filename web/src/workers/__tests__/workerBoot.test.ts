// The pipeline worker's boot (pyodideWorker.ts) when a file is refused: what it
// posts. Pyodide is a stand-in whose loadPackage does as the real one's: it
// logs a package that did not arrive and resolves.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Posted = { id: number | null; type: string; phase?: string; ready?: boolean; message?: string; code?: string };

const pyodide = vi.hoisted(() => ({ load: vi.fn(), install: vi.fn() }));
vi.mock("../../gpu", () => ({ installGpuGlobal: () => { (self as unknown as { nebulaGpu: unknown }).nebulaGpu = { init: () => undefined }; } }));
vi.mock("../heapReport", () => ({ startHeapReporter: () => ({ report: () => undefined, stop: () => undefined }), wasmHeapBytes: () => 0 }));
vi.mock("../ringPoolClient", () => ({ addRingPort: () => undefined, installRingPoolGlobal: () => undefined }));
vi.mock("../pyodideShared", () => ({
  RUN_STAGES: [],
  resolveWheelUrl: async () => "https://example.invalid/nebula3d.whl",
  loadPyodideRuntime: async () => ({
    loadPackage: pyodide.load,
    runPythonAsync: pyodide.install,
    globals: { set: () => undefined, delete: () => undefined },
    pyimport: () => ({ setup: () => undefined, memory_budget_json: () => "null" }),
  }),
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
    addEventListener: (_: string, fn: (ev: unknown) => void) => { receive = fn; },
    postMessage: (m: Posted) => { posted.push(m); if (m.id !== null) answered(m); },
  });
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

  it("stops at the packages when one was refused, though loadPackage resolves", async () => {
    pyodide.load.mockImplementation(async () => { await fetchIt("https://example.invalid/refused-numpy.whl"); });
    expect(await boot()).toEqual({ id: 1, type: "error", code: "download", message: "HTTP 403 for https://example.invalid/refused-numpy.whl" });
    expect(phases()).toEqual(["runtime", "packages"]); // not the next step, which the page would blame
  });

  it("is never ready without a file it asked for", async () => {
    pyodide.install.mockImplementation(async () => { await fetchIt("https://example.invalid/refused.whl"); });
    expect(await boot()).toMatchObject({ type: "error", code: "download" });
    expect(posted.some((m) => m.ready)).toBe(false);
  });
});
