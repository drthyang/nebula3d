import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("../ringPool", () => ({
  ensureRingPool: vi.fn(), disposeRingPool: vi.fn(),
  ringPoolStatus: vi.fn(), subscribeRingPool: vi.fn(() => () => undefined),
}));

type Msg = {
  id: number; type: string; method?: string; args?: string[];
  name?: string; names?: string; buffer?: ArrayBuffer;
};
// Fixed Python answers for synthetic fixtures, not another ID implementation.
const FIRST = "demo-10K-_2304a18301";
const SECOND = "demo-10K-_0966bb16de";
const DEMO = "synthetic_rocksalt.nxs";
const PAIRS = [
  ["demo 10K.nxs", "demo_10K.nxs", "demo-10K", FIRST, SECOND],
  [DEMO, "synthetic rocksalt.nxs", "synthetic-rocksalt", "demo-tag-a", "demo-tag-b"],
];
class FakeWorker {
  static last: FakeWorker;
  listeners = new Map<string, ((ev: unknown) => void)[]>();
  files = new Map<string, ArrayBuffer | undefined>();
  names: string[] = [];
  selected = "";
  ran: string[] = [];
  constructor() { FakeWorker.last = this; }
  identities(): Map<string, string> {
    const names = new Set([...this.names, ...this.files.keys()]);
    return new Map(PAIRS.flatMap(([a, b, plain, first, second]) =>
      [[a, names.has(b) ? first : plain], [b, names.has(a) ? second : plain]],
    ));
  }
  listing() {
    return [...this.files.keys()].map((name) => ({ id: this.identities().get(name), raw_name: name }));
  }
  postMessage(msg: Msg): void {
    let payload: unknown = "wheel";
    if (msg.type === "load_file" || msg.type === "load_demo") {
      this.names = JSON.parse(msg.names ?? "[]") as string[];
      this.selected = msg.name ?? DEMO;
      this.files.set(this.selected, msg.buffer);
      payload = this.identities().get(this.selected);
    } else if (msg.type === "json_call") {
      const [id, names] = msg.args ?? [];
      if (msg.method === "select_input") {
        if (names) this.names = JSON.parse(names) as string[];
        const found = this.listing().find((d) => d.id === id);
        if (found) this.selected = found.raw_name;
        payload = JSON.stringify(!!found);
      } else if (msg.method === "input_name_json") {
        payload = JSON.stringify(this.names.find((name) => this.identities().get(name) === id) ?? null);
      } else if (msg.method === "datasets_json") payload = JSON.stringify(this.listing());
      else throw new Error(`unexpected method ${msg.method}`);
    } else if (msg.type === "run_pipeline") {
      this.ran.push(this.selected);
      payload = JSON.stringify(this.listing());
    }
    queueMicrotask(() => this.emit("message", { data: { id: msg.id, type: "result", payload } }));
  }
  addEventListener(type: string, fn: (ev: unknown) => void): void {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  emit(type: string, ev: unknown): void { for (const fn of this.listeners.get(type) ?? []) fn(ev); }
  terminate(): void {}
}
let mod: typeof import("../pyodideEngine");
const file = (name: string, value = 1) => ({
  name, arrayBuffer: async () => new Uint8Array([value]).buffer,
}) as File;
const run = (datasetId: string) => mod.engine.runPipeline({
  datasetId, paramsJson: "{}", flattenEnabled: false, force: false,
});
beforeEach(async () => {
  vi.resetModules();
  vi.stubGlobal("Worker", FakeWorker);
  vi.stubGlobal("window", { location: { origin: "https://example.invalid" } });
  vi.stubGlobal("navigator", { userAgent: "test", hardwareConcurrency: 4 });
  mod = await import("../pyodideEngine");
});
afterEach(() => vi.unstubAllGlobals());

it.each(["cancel", "crash"])("keeps both listed identities after a %s", async (stop) => {
  expect(await mod.engine.loadFile(file("demo 10K.nxs"))).toBe("demo-10K");
  expect(await mod.engine.loadFile(file("demo_10K.nxs"))).toBe(SECOND);
  expect((await mod.engine.datasets()).map((d) => d.id)).toEqual([FIRST, SECOND]);
  const restart = () => stop === "cancel" ? mod.cancelPipeline()
    : FakeWorker.last.emit("error", { message: "synthetic crash" });
  restart();
  await run(SECOND);
  expect(FakeWorker.last.ran).toEqual(["demo_10K.nxs"]);
  expect((await mod.engine.datasets()).map((d) => d.id)).toEqual([SECOND]);
  restart();
  await expect(run("demo-10K")).rejects.toThrow("demo-10K is not loaded in the in-browser engine");
  expect(FakeWorker.last.ran).toEqual([]);
  await run(FIRST);
  expect(FakeWorker.last.ran).toEqual(["demo 10K.nxs"]);
  await run(SECOND);
  expect(FakeWorker.last.ran).toEqual(["demo 10K.nxs", "demo_10K.nxs"]);
  // Same-name loads replace the source, including the one reloaded after cancellation.
  await mod.engine.loadFile(file("demo_10K.nxs", 7));
  restart();
  await run(SECOND);
  expect(new Uint8Array(FakeWorker.last.files.get("demo_10K.nxs")!)[0]).toBe(7);
  mod.restartEngine();
  expect(await mod.engine.loadFile(file("demo_10K.nxs"))).toBe("demo-10K");
  await expect(run(FIRST)).rejects.toThrow("is not loaded in the in-browser engine");
});

it("reloads the first file by the ID assigned when the second was listed", async () => {
  await mod.engine.loadFile(file("demo 10K.nxs"));
  await mod.engine.loadFile(file("demo_10K.nxs"));
  mod.cancelPipeline();
  await run(FIRST);
  expect(FakeWorker.last.ran).toEqual(["demo 10K.nxs"]);
});

it("never reuses the old plain ID for a remembered file after reloading its neighbour", async () => {
  await mod.engine.loadFile(file("demo 10K.nxs"));
  await mod.engine.loadFile(file("demo_10K.nxs"));
  mod.cancelPipeline();
  await run(SECOND);
  mod.cancelPipeline();
  await expect(run("demo-10K")).rejects.toThrow("is not loaded in the in-browser engine");
  expect(FakeWorker.last.ran).toEqual([]);
});

it("reserves the demo's name and forgets it when the volume closes", async () => {
  await mod.engine.loadDemo();
  await mod.engine.loadFile(file("synthetic rocksalt.nxs"));
  const listed = await mod.engine.datasets();
  const id = listed.find((d) => d.raw_name === DEMO)!.id;
  mod.cancelPipeline();
  await run(id);
  expect(FakeWorker.last.ran).toEqual([DEMO]);
  expect((await mod.engine.datasets()).map((d) => d.id)).toEqual([id]);
  await mod.engine.loadFile(file(DEMO, 9));
  mod.cancelPipeline();
  await run(id);
  expect(new Uint8Array(FakeWorker.last.files.get(DEMO)!)[0]).toBe(9);
  await mod.engine.loadDemo();
  mod.cancelPipeline();
  await run(id);
  expect(FakeWorker.last.files.get(DEMO)).toBeUndefined();
  mod.restartEngine();
  expect(await mod.engine.loadDemo()).toBe("synthetic-rocksalt");
});

// webbridge.input_name_json takes the last name of one stem: the latest load must come last.
it("names a file loaded again last, after another file of the same stem", async () => {
  const upload = "synthetic_rocksalt.h5";
  await mod.engine.loadFile(file(upload));
  await mod.engine.loadDemo();
  mod.cancelPipeline();
  await mod.engine.loadFile(file(upload));
  mod.cancelPipeline();
  await run("not-an-id").catch(() => undefined); // tells the new worker the names
  expect(FakeWorker.last.names).toEqual([DEMO, upload]);
});

it("forgets the cell typed for a file once another is loaded under its name, and no other cell", async () => {
  const { cellKey, IN_BROWSER, useCorrelationStore: store } = await import("../../state/correlationStore");
  const of = (volume: string, folder = IN_BROWSER) => cellKey(folder, volume, null);
  for (const key of [of("demo-10K.delta_pdf"), of("demo-10K-b.delta_pdf"), of("demo-10K.delta_pdf", "/data")]) store.getState().setCell(key, [4, 5, 6]);
  await mod.engine.loadFile(file("demo 10K.nxs"));
  expect(Object.keys(store.getState().cells)).toEqual([of("demo-10K-b.delta_pdf"), of("demo-10K.delta_pdf", "/data")]);
});
