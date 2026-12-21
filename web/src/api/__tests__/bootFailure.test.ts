// A boot of the in-browser engine that fails (pyodideEngine.ts): it reaches
// phase "error" with the step and the reason, it stands until the user asks
// again, and a retry gets a new worker and a working engine.

import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../ringPool", () => ({
  ensureRingPool: vi.fn(),
  disposeRingPool: vi.fn(),
  ringPoolStatus: vi.fn(),
  subscribeRingPool: vi.fn(() => () => undefined),
}));

type Msg = { id: number; type: string; method?: string };
type Reply = Record<string, unknown>;

// A pipeline worker whose boot the test answers; after a boot it answers
// load_demo, a run and the datasets question.
class FakeWorker {
  static all: FakeWorker[] = [];
  listeners = new Map<string, ((ev: unknown) => void)[]>();
  posted: Msg[] = [];
  terminated = false;
  constructor() {
    FakeWorker.all.push(this);
  }
  postMessage(msg: Msg): void {
    this.posted.push(msg);
    if (msg.type === "load_demo") this.reply({ id: msg.id, type: "result", payload: "demo" });
    if (msg.type === "json_call" || msg.type === "run_pipeline") this.reply({ id: msg.id, type: "result", payload: "[]" });
  }
  reply(data: Reply): void {
    queueMicrotask(() => this.emit("message", { data }));
  }
  phase(phase: string, ready = false): void {
    this.emit("message", { data: { id: null, type: "boot_status", phase, message: `${phase}…`, ready } });
  }
  answerBoot(data: Reply): void {
    this.reply({ id: this.posted.find((m) => m.type === "boot")!.id, ...data });
  }
  fail(phase: string, message: string, code?: string): void {
    this.phase(phase);
    this.answerBoot({ type: "error", message, ...(code ? { code } : {}) });
  }
  succeed(): void {
    this.phase("ready", true);
    this.answerBoot({ type: "result", payload: "wheel" });
  }
  addEventListener(type: string, fn: (ev: unknown) => void): void {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  emit(type: string, ev: unknown): void {
    for (const fn of this.listeners.get(type) ?? []) fn(ev);
  }
  terminate(): void {
    this.terminated = true;
  }
}

const workers = FakeWorker.all;
const last = () => workers[workers.length - 1];
const REFUSED = "HTTP 403 for https://example.invalid/wheels/ab/nebula3d-0.7.0-py3-none-any.whl";

let mod: typeof import("../pyodideEngine");

beforeEach(async () => {
  vi.resetModules();
  workers.length = 0;
  vi.stubGlobal("Worker", FakeWorker);
  vi.stubGlobal("window", { location: { origin: "https://example.invalid" } });
  vi.stubGlobal("navigator", { userAgent: "test", hardwareConcurrency: 4 });
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  mod = await import("../pyodideEngine");
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// The boot as a page load asks for it, failed at *phase*.
async function failedBoot(phase = "wheel", message = REFUSED, code: "download" | "" = "download") {
  const boot = mod.ensureBooted();
  last().fail(phase, message, code);
  return boot.then(
    () => { throw new Error("the boot did not fail"); },
    (e: Error) => e,
  );
}

describe("a boot that fails", () => {
  it.each(["runtime", "packages", "wheel"])("reaches phase error with the step (%s) and the reason", async (step) => {
    const seen: string[] = [];
    mod.subscribeBoot((s) => seen.push(s.phase));
    const err = await failedBoot(step, "it broke", "");

    expect(mod.getBootStatus()).toMatchObject({ phase: "error", ready: false, error: "it broke", failed: { step, download: false } });
    expect(seen).toEqual([step, "error"]);
    expect(err).toBeInstanceOf(mod.BootError);
    expect(err.message).toContain("it broke");
    expect(mod.bootInProgress(mod.getBootStatus())).toBe(false); // the page is not left waiting
  });

  it("says a file did not arrive, and that a filter may be the reason", async () => {
    const err = await failedBoot();
    expect(mod.getBootStatus()).toMatchObject({ phase: "error", error: REFUSED, failed: { step: "wheel", download: true } });
    expect(err.message).toContain("HTTP 403");
    expect(err.message).toContain("may be blocking");
  });

  it("gives a Python failure's own line as the reason, the traceback to the console", async () => {
    // Pyodide's words for a missing package run on after the exception's line.
    const trace =
      'Traceback (most recent call last):\n  File "<exec>", line 2, in <module>\nModuleNotFoundError: No module named \'x\'\n' +
      "The module 'x' is included in the Pyodide distribution, but it is not installed.\nYou can install it by calling:\n" +
      '  await micropip.install("x") in Python\nSee https://pyodide.org/en/stable/usage/loading-packages.html for more details.\n';
    await failedBoot("wheel", trace, "");
    expect(mod.getBootStatus().error).toBe("ModuleNotFoundError: No module named 'x'");
    expect(vi.mocked(console.error).mock.calls.flat().join(" ")).toContain('File "<exec>"');
  });

  const FRAMES = 'Traceback (most recent call last):\n  File "<exec>", line 2, in <module>\n    await micropip.install(url)\n';
  it.each([
    [
      "a message that runs on in lines that look like an exception's",
      `${FRAMES}ValueError: Can't find a pure Python 3 wheel for 'x'.\nSee: https://pyodide.org/en/stable/usage/faq.html\nYou can use \`await micropip.install(..., keep_going=True)\` to get a list.\n`,
      "ValueError: Can't find a pure Python 3 wheel for 'x'.",
    ],
    [
      // As Pyodide 0.27.7 gives it when numpy's library is not there.
      "numpy's import error, three raised one from another",
      `${FRAMES}ModuleNotFoundError: No module named 'numpy._core._multiarray_umath'\n\nDuring handling of the above exception, another exception occurred:\n\n${FRAMES}` +
        "ImportError: \n\nIMPORTANT: PLEASE READ THIS FOR ADVICE ON HOW TO SOLVE THIS ISSUE!\n\nPlease note and check the following:\n\n" +
        `The above exception was the direct cause of the following exception:\n\n${FRAMES}` +
        "ImportError: Error importing numpy: you should not try to import numpy from\n        its source directory; please exit the numpy source tree, and relaunch\n        your python interpreter from there.\n",
      "ImportError: Error importing numpy: you should not try to import numpy from (first error: ModuleNotFoundError: No module named 'numpy._core._multiarray_umath')",
    ],
    ["an exception without words", `${FRAMES}AssertionError\n`, "AssertionError"],
    ["a message that starts below its exception's line", `${FRAMES}ImportError: \n\n  the library is not there\nSee: the log\n`, "ImportError: the library is not there"],
    [
      "a first error whose message is blank, and not Python's words after it",
      `${FRAMES}KeyError: \n\nDuring handling of the above exception, another exception occurred:\n\n${FRAMES}OSError: no space\n`,
      "OSError: no space (first error: KeyError:)",
    ],
    ["words that are no traceback", "The runtime did not start: see below\nDetails: none", "The runtime did not start: see below\nDetails: none"],
  ])("takes the reason from %s", async (_, raw, reason) => {
    await failedBoot("wheel", raw, "");
    expect(mod.getBootStatus().error).toBe(reason);
  });

  it("does not boot again by itself, and leaves no worker", async () => {
    const err = await failedBoot();
    expect(last().terminated).toBe(true);

    // What the page's queries do: ask, and ask again.
    for (let i = 0; i < 4; i += 1) await expect(mod.engine.datasets()).rejects.toBe(err);
    expect(workers).toHaveLength(1);
    expect(mod.getBootStatus().phase).toBe("error");
  });

  it("is one attempt for a page load's query, whatever its retries", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retryDelay: 1 } } }); // three retries, as the app's
    const asked = client.fetchQuery({ queryKey: ["datasets"], queryFn: () => mod.engine.datasets(), retry: 3 });
    last().fail("wheel", REFUSED, "download");
    await expect(asked).rejects.toBeInstanceOf(mod.BootError);
    expect(workers).toHaveLength(1);
    expect(workers[0].posted.filter((m) => m.type === "boot")).toHaveLength(1);
  });

  it("covers a worker that dies while booting, or whose script never loaded", async () => {
    const dying = mod.ensureBooted();
    last().phase("packages");
    last().emit("error", { message: "out of memory" });
    await expect(dying).rejects.toBeInstanceOf(mod.BootError);
    expect(mod.getBootStatus()).toMatchObject({ phase: "error", error: "Worker error: out of memory", failed: { step: "packages" } });
    expect(last().terminated).toBe(true);
    await expect(mod.ensureBooted()).rejects.toBeInstanceOf(mod.BootError);
    expect(workers).toHaveLength(1);

    const again = mod.ensureBooted({ again: true });
    last().emit("error", {}); // a script that did not load: an event with no message
    await expect(again).rejects.toBeInstanceOf(mod.BootError);
    expect(mod.getBootStatus()).toMatchObject({ phase: "error", failed: { step: null, download: true } });
    expect(mod.getBootStatus().error).not.toContain("undefined");
  });
});

// A load reads its file before it asks the worker: the engine may die and be
// started again meanwhile, and the load then waits behind that boot.
describe("a load that waits behind a boot", () => {
  const refused = () => last().fail("wheel", REFUSED, "download");
  const dies = () => last().emit("error", { message: "out of memory" });

  async function waitingLoad() {
    const first = mod.ensureBooted();
    last().succeed();
    await first;
    let read: (b: ArrayBuffer) => void = () => undefined;
    const file = { name: "a.nxs", arrayBuffer: vi.fn(() => new Promise<ArrayBuffer>((r) => { read = r; })) };
    const load = mod.engine.loadFile(file as unknown as File);
    await vi.waitFor(() => expect(file.arrayBuffer).toHaveBeenCalled());
    last().emit("error", { message: "table index is out of bounds" });
    const boot = mod.ensureBooted();
    read(new ArrayBuffer(8));
    await vi.waitFor(() => expect(last().posted.map((m) => m.type)).toEqual(["boot", "load_file"]));
    return { load, boot };
  }

  it.each([["is refused a file", refused], ["loses its worker", dies]])("ends with it when the boot %s", async (_, fail) => {
    const { load, boot } = await waitingLoad();
    const ended = Promise.allSettled([load, boot]);
    fail();
    const [ofLoad, ofBoot] = await ended;
    expect(ofBoot).toMatchObject({ status: "rejected", reason: expect.any(mod.BootError) as unknown });
    expect(ofLoad).toEqual(ofBoot); // the boot's own failure: the page shows it once, in the panel
  });

  it.each([["is refused a file", refused], ["loses its worker", dies]])("does not take the next boot with it when the boot %s", async (_, fail) => {
    const { load, boot } = await waitingLoad();
    const ended = Promise.allSettled([load, boot]);
    let next: Promise<void> | undefined;
    const off = mod.subscribeBoot((s) => {
      if (s.phase === "error" && !next) next = mod.ensureBooted({ again: true }); // at once, as the failure is told
    });
    fail();
    await ended;
    off();
    last().succeed();
    await expect(next).resolves.toBeUndefined();
    expect(mod.getBootStatus().ready).toBe(true);
  });
});

describe("a retry", () => {
  it("shows its start at once and gives a working engine, in a new worker", async () => {
    await failedBoot();
    const again = mod.ensureBooted({ again: true });
    expect(mod.getBootStatus()).toMatchObject({ phase: "runtime", ready: false });
    expect(mod.getBootStatus().failed).toBeUndefined();
    expect(mod.bootInProgress(mod.getBootStatus())).toBe(true);
    expect(workers).toHaveLength(2);

    last().succeed();
    await again;
    expect(mod.getBootStatus()).toMatchObject({ phase: "ready", ready: true });
    await expect(mod.engine.datasets()).resolves.toEqual([]);
    expect(workers).toHaveLength(2);
    expect(last().terminated).toBe(false);
  });

  it("is one boot, however often it is asked for", async () => {
    await failedBoot();
    const both = [mod.ensureBooted({ again: true }), mod.ensureBooted({ again: true }), mod.ensureBooted()];
    expect(workers).toHaveLength(2);
    last().succeed();
    await Promise.all(both);
    expect(workers).toHaveLength(2);
  });

  // The page hears of the new boot while it is being made.
  it("is one boot when who hears of it asks for the engine", async () => {
    await failedBoot();
    let heard: Promise<void> | undefined;
    const off = mod.subscribeBoot((s) => { if (s.phase === "runtime") heard ??= mod.ensureBooted(); });
    const again = mod.ensureBooted({ again: true });
    off();
    expect(heard).toBe(again);
    expect(workers).toHaveLength(2);
    expect(last().posted.map((m) => m.type)).toEqual(["boot"]);
    last().succeed();
    await again;
  });

  it("stays cancelled when who hears of it cancels it", async () => {
    await failedBoot();
    const seen: string[] = [];
    const offs = [
      mod.subscribeBoot((s) => { if (s.phase === "runtime") mod.cancelPipeline(); }),
      mod.subscribeBoot((s) => seen.push(s.phase)), // told after it
    ];
    const again = mod.ensureBooted({ again: true });
    await expect(again).rejects.toThrow("Pipeline cancelled");
    expect(mod.getBootStatus().phase).toBe("idle");
    expect(seen[seen.length - 1]).toBe("idle");
    expect(workers.every((w) => w.terminated)).toBe(true);
    for (const off of offs) off();
  });

  it("names no step when it fails before its worker began one", async () => {
    await failedBoot();
    const dies = mod.ensureBooted({ again: true });
    last().emit("error", { message: "it broke" });
    await expect(dies).rejects.toBeInstanceOf(mod.BootError);
    expect(mod.getBootStatus()).toMatchObject({ phase: "error", failed: { step: null } });

    vi.stubGlobal("Worker", class { constructor() { throw new Error("workers are not allowed"); } });
    await expect(mod.ensureBooted({ again: true })).rejects.toBeInstanceOf(mod.BootError);
    expect(mod.getBootStatus()).toMatchObject({ phase: "error", error: "workers are not allowed", failed: { step: null } });
  });

  it.each([[null], [undefined]])("is told as failed when %s is all that was thrown", async (nothing) => {
    vi.stubGlobal("Worker", class { constructor() { throw nothing; } });
    await expect(mod.ensureBooted()).rejects.toBeInstanceOf(mod.BootError);
    expect(mod.getBootStatus()).toMatchObject({ phase: "error", error: "no reason given", failed: { step: null, download: false } });
  });

  it("that fails too stands as the first did", async () => {
    await failedBoot();
    const again = mod.ensureBooted({ again: true });
    last().fail("runtime", "still refused", "download");
    await expect(again).rejects.toThrow("still refused");
    expect(mod.getBootStatus()).toMatchObject({ phase: "error", error: "still refused", failed: { step: "runtime" } });
    await expect(mod.ensureBooted()).rejects.toThrow("still refused");
    expect(workers.map((w) => w.terminated)).toEqual([true, true]);
  });

  it("comes with a load the user asks for", async () => {
    await failedBoot();
    const load = mod.engine.loadDemo();
    expect(workers).toHaveLength(2);
    last().succeed();
    await expect(load).resolves.toBe("demo");
  });

  it("comes with a run the user asks for", async () => {
    await failedBoot();
    const run = mod.engine.runPipeline({ paramsJson: "{}", flattenEnabled: true, force: false });
    expect(workers).toHaveLength(2);
    last().succeed();
    await expect(run).resolves.toEqual([]);
  });

  it("comes with the next call once the engine was reset", async () => {
    await failedBoot();
    mod.cancelPipeline();
    expect(mod.getBootStatus().phase).toBe("idle");
    const next = mod.engine.datasets(); // not the user's asking: the failure is gone
    expect(workers).toHaveLength(2);
    last().succeed();
    await expect(next).resolves.toEqual([]);
  });

  it("asks again what failed for want of the engine, and only that", async () => {
    const { askAgainOnceBooted } = await import("../bootRecovery");
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const off = askAgainOnceBooted(client);
    const datasets = vi.fn(() => mod.engine.datasets());
    const other = vi.fn(() => Promise.reject(new Error("its own")));
    // As two pages' queries, on screen throughout.
    const views = [
      new QueryObserver(client, { queryKey: ["datasets"], queryFn: datasets }),
      new QueryObserver(client, { queryKey: ["other"], queryFn: other }),
    ].map((o) => o.subscribe(() => undefined));
    last().fail("wheel", REFUSED, "download");
    await vi.waitFor(() => expect(client.getQueryState(["datasets"])?.status).toBe("error"));
    expect(client.getQueryState(["other"])?.status).toBe("error");

    const again = mod.ensureBooted({ again: true });
    last().succeed();
    await again;
    await vi.waitFor(() => expect(client.getQueryState(["datasets"])?.status).toBe("success"));
    expect(datasets).toHaveBeenCalledTimes(2);
    expect(other).toHaveBeenCalledTimes(1);
    for (const stop of [...views, off]) stop();
  });
});

describe("bootNote", () => {
  it("does not say the engine is starting once it failed", async () => {
    expect(mod.bootNote({ phase: "wheel", message: "", ready: false })).toContain("starting");
    await failedBoot();
    expect(mod.bootNote(mod.getBootStatus())).toContain("did not start");
    expect(mod.bootNote({ phase: "ready", message: "", ready: true })).toContain("ready");
  });

  it("does not say of an engine that ran and stopped that it did not start", async () => {
    const boot = mod.ensureBooted();
    last().succeed();
    await boot;
    last().emit("error", { message: "table index is out of bounds" });
    expect(mod.bootNote(mod.getBootStatus())).toBe("the in-browser engine stopped; it is started again when the volume arrives");
  });
});

// terminate() does not take back an event the browser had already raised.
describe("a worker let go", () => {
  const late = (w: FakeWorker) => {
    w.emit("error", { message: "late" });
    w.phase("ready", true);
    w.answerBoot({ type: "error", message: "late" });
  };

  it("does not end the boot that followed it, nor stop the engine it gave", async () => {
    const cancelled = mod.ensureBooted();
    const a = last();
    mod.cancelPipeline();
    await expect(cancelled).rejects.toThrow("Pipeline cancelled");

    const boot = mod.ensureBooted();
    last().phase("packages");
    late(a);
    expect(mod.getBootStatus()).toMatchObject({ phase: "packages", ready: false });
    expect(last().terminated).toBe(false);
    last().succeed();
    await boot;

    late(a);
    expect(mod.getBootStatus()).toMatchObject({ phase: "ready", ready: true });
    expect(last().terminated).toBe(false);
    await expect(mod.engine.datasets()).resolves.toEqual([]);
    expect(workers).toHaveLength(2);
  });

  it("does not replace the reason its boot failed for", async () => {
    await failedBoot();
    late(last());
    expect(mod.getBootStatus()).toMatchObject({ phase: "error", error: REFUSED, failed: { step: "wheel", download: true } });
  });
});

describe("what is not a failed boot", () => {
  it("a cancel while booting: idle, and the next call boots", async () => {
    const boot = mod.ensureBooted();
    last().phase("packages");
    mod.cancelPipeline();
    const next = mod.ensureBooted(); // before the cancelled boot has heard
    await expect(boot).rejects.toThrow("Pipeline cancelled");
    expect(mod.getBootStatus().phase).not.toBe("error");
    expect(mod.ensureBooted()).toBe(next); // and it did not lose the new one
    expect(workers).toHaveLength(2);
    last().succeed();
    await next;
  });

  it("a worker that dies after its boot: the next call boots a new one, as before", async () => {
    const boot = mod.ensureBooted();
    last().succeed();
    await boot;
    last().emit("error", { message: "table index is out of bounds" });
    expect(mod.getBootStatus()).toMatchObject({ phase: "error", error: "Worker error: table index is out of bounds" });
    expect(mod.getBootStatus().failed).toBeUndefined();

    const next = mod.ensureBooted();
    expect(workers).toHaveLength(2);
    last().succeed();
    await next;
    expect(mod.getBootStatus().ready).toBe(true);
  });
});
