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
// load_demo and the datasets question.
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
    if (msg.type === "json_call") this.reply({ id: msg.id, type: "result", payload: "[]" });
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
