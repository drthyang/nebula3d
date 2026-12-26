// In-browser compute engine (Pyodide) — Web Worker edition.
//
// When VITE_DATA_MODE === "pyodide" there is no FastAPI server: the *real* nebula3d
// reduction pipeline runs locally in the user's browser via Pyodide hosted in a
// Web Worker.  Moving Pyodide off the main thread means the UI stays responsive
// during the ~3-minute pipeline run: progress events stream in as Worker messages
// while React can repaint freely.
//
// Architecture
// ────────────
//  pyodideWorker.ts  — classic Worker; boots Pyodide, dispatches RPC calls.
//  pyodideEngine.ts  — Worker lifecycle + RPC layer + typed public API.
//
//  Main thread ↔ Worker protocol:
//    request:  { id: number, type: string, ...payload }
//    response: { id: number|null, type: "result"|"result_binary"|"error"|..., ...payload }
//
//  Binary slice envelopes ([uint32 hdr_len][JSON hdr][float32 data]) are
//  transferred as Transferable ArrayBuffer (zero-copy Worker → main thread).
//
// See docs/web.md ("In-browser run" / "Architecture") for context.

import {
  BrowserLimitError,
  classifyBrowserLimit,
  markGateRefusal,
  markWorkerStopped,
  parseGateReport,
  type GateReport,
} from "./browserLimit";
import { forgetCells } from "../state/correlationStore";
import { thrownText } from "../workers/bootDownloads";
import { RUN_STAGES } from "../workers/pyodideShared";
import { isMobileDevice } from "./device";
import { clearMainHeap, setMainHeap } from "./engineMemory";
import { clearFailedRun, clearRefusedLoad, setFailedRun, setRefusedLoad } from "./limitSignals";
import { decodePairSignal, type PairSignal } from "./pairSignal";
import { disposeRingPool, ensureRingPool } from "./ringPool";
import { forgetSlices } from "./sliceStore";
import type {
  BraggProfile,
  ConsistencyCheck,
  ConsistencyMeta,
  ConsistencySettings,
  CorrelationLengths,
  Dataset,
  DeltaPdfMeta,
  DpdfFeatures,
  LaueComparison,
  LaueProgress,
  ModulationCheck,
  RegridResult,
  RingDiagnostics,
  RingIsotropy,
  RingSurvey,
  BraggSense,
  ShellFloors,
  Slice,
  SliceHeader,
  SetAside,
  SetAsideRestore,
  StaleOutputs,
  TuningPromote,
  TuningRun,
  TuningTrial,
  UbCheck,
  UbNotChecked,
  VolumeCoverage,
  VolumeMeta,
  VolumeTexture,
} from "./types";

export { ringPoolStatus, subscribeRingPool } from "./ringPool";

export const PYODIDE_MODE = import.meta.env.VITE_DATA_MODE === "pyodide";

// Pipeline stages — exposed so callers can iterate them for display purposes
// (nebula3d.pipeline.STAGES; the symmetry average, stage 0, first).
export const ENGINE_STAGES = RUN_STAGES;

// The progress events of a Laue-class comparison carry this stage name.
export const LAUE_COMPARE_STAGE = "laue_compare";

// ---------------------------------------------------------------------------
// Boot status (observable — drives the boot progress panel in the Configure UI)
// ---------------------------------------------------------------------------
const BOOT_STEPS = ["runtime", "packages", "wheel"] as const;
export type BootStep = (typeof BOOT_STEPS)[number];

export interface BootStatus {
  phase: "idle" | BootStep | "ready" | "error";
  message: string;
  ready: boolean;
  error?: string;
  // Phase "error" of a boot that failed (not of a worker that died after its
  // boot): the step it stopped at (null: before the first one), and whether
  // the reason is a file that did not arrive.
  failed?: { step: BootStep | null; download: boolean };
}

export const FILTER_HINT = "A network or security filter may be blocking the file.";

/** The in-browser engine did not start: what every call that needs it rejects with, until the user tries again. */
export class BootError extends Error {
  constructor(reason: string, download: boolean) {
    super(`The in-browser engine did not start: ${reason}${download ? `. ${FILTER_HINT}` : ""}`);
    this.name = "BootError";
  }
}

let bootStatus: BootStatus = { phase: "idle", message: "not started", ready: false };
const bootListeners = new Set<(s: BootStatus) => void>();

export function getBootStatus(): BootStatus {
  return bootStatus;
}
export function subscribeBoot(fn: (s: BootStatus) => void): () => void {
  bootListeners.add(fn);
  return () => bootListeners.delete(fn);
}
/** Boot progress in percent: the share of the steps (runtime, packages, wheel) reached; 100 in other phases. */
export function bootPercent(status: BootStatus): number {
  const idx = BOOT_STEPS.indexOf(status.phase as BootStep);
  return idx >= 0 ? Math.round(((idx + 1) / BOOT_STEPS.length) * 100) : 100;
}
/** Whether a boot is under way (not started, done and failed are not). */
export function bootInProgress(status: BootStatus): boolean {
  return BOOT_STEPS.includes(status.phase as BootStep);
}
/** The engine's state in a few words, for a page that waits for something else (the import banner). */
export function bootNote(status: BootStatus): string {
  if (status.ready) return "the in-browser engine is ready";
  if (status.phase === "error") {
    return status.failed
      ? "the in-browser engine did not start; it is tried again when the volume arrives"
      : "the in-browser engine stopped; it is started again when the volume arrives";
  }
  return "starting the in-browser engine meanwhile";
}
function setBoot(s: BootStatus): void {
  bootStatus = s;
  for (const fn of bootListeners) {
    fn(s);
    if (bootStatus !== s) return; // it cancelled or started a boot: all have heard of that since
  }
}

// ---------------------------------------------------------------------------
// GPU status (fire-and-forget from the Worker after its WebGPU probe)
// ---------------------------------------------------------------------------
export interface GpuStatus {
  available: boolean;
  adapter: string;
  maxBufferMB: number;
}

let gpuStatus: GpuStatus | null = null;
const gpuListeners = new Set<(s: GpuStatus) => void>();

export function getGpuStatus(): GpuStatus | null {
  return gpuStatus;
}
export function subscribeGpu(fn: (s: GpuStatus) => void): () => void {
  gpuListeners.add(fn);
  return () => gpuListeners.delete(fn);
}

// ---------------------------------------------------------------------------
// Pipeline progress (fire-and-forget events from the Worker during a run)
// ---------------------------------------------------------------------------
export interface PipelineProgressEvent {
  stage: string;
  status: string;
  fraction: number | null;
  message: string;
}

const progressListeners = new Set<(ev: PipelineProgressEvent) => void>();

function subscribeProgress(fn: (ev: PipelineProgressEvent) => void): () => void {
  progressListeners.add(fn);
  return () => progressListeners.delete(fn);
}

// ---------------------------------------------------------------------------
// Worker lifecycle
// ---------------------------------------------------------------------------
let workerInstance: Worker | null = null;
let bootPromise: Promise<void> | null = null;
// The last boot's failure. It stands until the user asks again (ensureBooted's
// `again`) or the engine is reset: the pages' queries call ensureBooted too,
// and each of their retries would otherwise download and boot once more.
let bootFailure: BootError | null = null;
// The step of the boot under way, as its worker last posted it; null before.
let bootStep: BootStep | null = null;
let idCounter = 0;
const pending = new Map<number, {
  type: string; // the request's, so a worker that dies can tell a run was in flight
  resolve: (v: unknown) => void;
  reject: (e: Error) => void;
}>();

function getOrCreateWorker(): Worker {
  if (!workerInstance) {
    const worker = new Worker(
      new URL("../workers/pyodideWorker.ts", import.meta.url),
      // Module worker: shares ESM code (pyodideShared/ringPoolClient) and loads
      // Pyodide via pyodide.mjs — works identically under vite dev and build.
      { type: "module" },
    );
    workerInstance = worker;
    // A worker let go can still be heard: the browser may deliver an error it
    // had raised after terminate(). It says nothing about the current one.
    worker.addEventListener("message", (ev: MessageEvent) => {
      if (worker === workerInstance) handleWorkerMessage(ev);
    });
    worker.addEventListener("error", (ev: ErrorEvent) => {
      if (worker !== workerInstance) return;
      // A worker whose script did not load gives an event with no message.
      const msg = ev.message ? `Worker error: ${ev.message}` : "the engine's worker script did not load";
      if ([...pending.values()].some((p) => p.type === "boot")) {
        failBoot(msg, !ev.message, ev.message ? bootStep : null);
        return;
      }
      // A run in flight died with the worker: the run-it-locally card reads
      // that mark (browserLimit.ts); the words stay these.
      rejectAllPending(msg, (type) => type === "run_pipeline");
      dropWorker(); // an 'error' event does NOT kill the worker
      setBoot({ phase: "error", message: msg, ready: false, error: msg });
    });
  }
  return workerInstance;
}

// Terminate the worker explicitly, and tear down the ring pool wired to it
// (otherwise up to ~1 GB of idle Pyodide heaps stay resident until the next
// boot).
function dropWorker(): void {
  workerInstance?.terminate();
  workerInstance = null;
  bootPromise = null;
  disposeRingPool();
  clearMainHeap(); // its heap went with it
  forgetSlices(); // and its files (api/sliceStore.ts)
}

// A boot's failure in one line. Of a Python traceback the line its exception
// begins with, the first after the frames, which are indented; the message can
// run on below it. Exceptions raised one from another give the last, and the
// first beside it: numpy's last one is advice, and hides what was missing. Of
// anything else its words.
function bootReason(raw: string): string {
  const exceptions = raw
    .split(/^.*Traceback \(most recent call last\):.*$/m)
    .slice(1)
    .map((trace) => {
      const lines = trace.split("\n");
      const at = lines.findIndex((line) => /^\S/.test(line));
      const own = lines[at]?.trim() ?? "";
      if (!/^[\w.]+:$/.test(own)) return own;
      // Its message starts further down (Python's words between two exceptions are none of it).
      const words = lines.slice(at + 1).find((line) => line.trim()) ?? "";
      return /^(During handling of|The above exception was) /.test(words) ? own : `${own} ${words.trim()}`.trim();
    })
    .filter(Boolean);
  const own = exceptions.pop();
  if (own) return exceptions.length ? `${own} (first error: ${exceptions[0]})` : own;
  return raw.trim() || "no reason given";
}

// The boot under way failed: say at which step and why, and let its worker go.
// A retry needs a new one: this one holds a half-booted Pyodide, and a second
// boot in it would add another. What waited in it behind the boot (a load whose
// file was read while the engine started again) gets the boot's failure, before
// the page hears of it and may start the next one.
function failBoot(raw: string, download: boolean, step = bootStep): void {
  const reason = bootReason(raw);
  const failure = new BootError(reason, download);
  console.error(`In-browser engine: the boot failed (${step ?? "start"}).`, raw);
  bootFailure = failure;
  dropWorker();
  for (const p of pending.values()) p.reject(failure);
  pending.clear();
  setBoot({ phase: "error", message: failure.message, ready: false, error: reason, failed: { step, download } });
}

function rejectAllPending(msg: string, stoppedMidRun?: (type: string) => boolean): void {
  const running = stoppedMidRun ? [...pending.values()].some((p) => stoppedMidRun(p.type)) : false;
  for (const p of pending.values()) p.reject(running ? markWorkerStopped(new Error(msg)) : new Error(msg));
  pending.clear();
}

function handleWorkerMessage(ev: MessageEvent): void {
  const msg = ev.data as {
    id: number | null;
    type: string;
    [k: string]: unknown;
  };

  // Fire-and-forget events (id is null).
  if (msg.id === null) {
    if (msg.type === "boot_status") {
      bootStep = BOOT_STEPS.find((s) => s === msg.phase) ?? null;
      setBoot({
        phase: msg.phase as BootStatus["phase"],
        message: msg.message as string,
        ready: msg.ready as boolean,
      });
    } else if (msg.type === "progress") {
      const ev: PipelineProgressEvent = {
        stage: msg.stage as string,
        status: msg.status as string,
        fraction: msg.fraction as number | null,
        message: msg.message as string,
      };
      for (const fn of progressListeners) fn(ev);
    } else if (msg.type === "gpu_status") {
      gpuStatus = {
        available: msg.available as boolean,
        adapter: msg.adapter as string,
        maxBufferMB: msg.maxBufferMB as number,
      };
      for (const fn of gpuListeners) fn(gpuStatus);
    } else if (msg.type === "memory") {
      // The worker's WASM heap grew (workers/heapReport.ts): the memory bar.
      setMainHeap(msg.heapBytes as number, msg.budget);
    }
    return;
  }

  // RPC response.
  const p = pending.get(msg.id);
  if (!p) return;
  pending.delete(msg.id);

  if (msg.type === "error") {
    const err = new Error(msg.message as string);
    // The size gate's refusal carries its report (pyodideWorker.ts, load_file).
    const report = msg.code === "size_gate" ? parseGateReport(msg.report) : null;
    // A boot's file that did not arrive (pyodideWorker.ts, boot).
    if (msg.code === "download") Object.assign(err, { download: true });
    p.reject(report ? markGateRefusal(err, report) : err);
  } else if (msg.type === "result_binary") {
    // Received transferred ArrayBuffer — wrap in Uint8Array for decoding.
    p.resolve(new Uint8Array(msg.payload as ArrayBuffer));
  } else {
    p.resolve(msg.payload);
  }
}

function rpc(
  type: string,
  data: Record<string, unknown> = {},
  transfer: Transferable[] = [],
): Promise<unknown> {
  const id = ++idCounter;
  const w = getOrCreateWorker();
  return new Promise((resolve, reject) => {
    pending.set(id, { type, resolve, reject });
    w.postMessage({ id, type, ...data }, transfer);
  });
}

// Trigger Pyodide boot (one-time ~15–25 MB WASM download + package install).
// Idempotent: returns the same promise on concurrent calls. After a boot that
// failed it rejects with that failure and boots nothing, unless the call is
// the user's asking (`again`: Try again, a load, a run).
export function ensureBooted({ again = false }: { again?: boolean } = {}): Promise<void> {
  if (again) bootFailure = null;
  if (bootFailure) return Promise.reject(bootFailure);
  if (!bootPromise) {
    bootStep = null;
    const attempt: Promise<void> = (async () => {
      getOrCreateWorker();
      const base = new URL(
        import.meta.env.BASE_URL ?? "/",
        window.location.origin,
      ).href;
      // The device class travels with the boot: only the main thread can tell
      // iPadOS from a Mac, and it picks the worker's size gate (device.ts).
      const wheelUrl = (await rpc("boot", {
        wheelBase: base,
        mobile: isMobileDevice(navigator),
      })) as string;
      // Prewarm the ring-worker pool strictly AFTER the main boot so its N
      // Pyodide/package downloads hit the HTTP cache instead of racing the
      // main worker's, and hand it the exact wheel URL the main worker
      // installed (no independent manifest fetch → no version skew).
      // Fire-and-forget: the pipeline engages however many workers are ready
      // at ring-stage start, serial if none.
      ensureRingPool(getOrCreateWorker(), wheelUrl);
    })().catch((e: unknown) => {
      // Not this boot's to tell once it is no longer the current one: it was
      // cancelled, or its worker died and the error listener has told.
      if (bootPromise === attempt) {
        failBoot(thrownText(e), (e as { download?: boolean } | null | undefined)?.download === true);
      }
      throw bootFailure ?? e;
    });
    bootPromise = attempt;
    // The page shows the new boot at once, not the last failure until the
    // worker's first message. Only now: what hears it may ask for the engine,
    // which is this boot, or cancel it.
    if (bootStatus.phase === "error") {
      setBoot({ phase: "runtime", message: "Downloading Python runtime (~10 MB)…", ready: false });
    }
    return attempt;
  }
  return bootPromise;
}

// Terminate the Worker (stops an in-progress pipeline run) and reset state.
// A new Worker will be created on the next ensureBooted() call.
export function cancelPipeline(why = "Pipeline cancelled"): void {
  dropWorker();
  bootFailure = null;
  rejectAllPending(why);
  setBoot({ phase: "idle", message: "not started", ready: false });
}

// Close the volume: the worker goes with everything loaded into it (its WASM
// heap never shrinks, so only a new worker gives the memory back), and the
// next call boots a fresh one with an empty workspace. Nothing is reloaded.
export function restartEngine(): void {
  inputSources.clear();
  cancelPipeline("The volume was closed");
}

// ---------------------------------------------------------------------------
// Binary slice envelope decoder (same format the FastAPI backend produces)
// ---------------------------------------------------------------------------
export function decodeSliceBytes(u8: Uint8Array): Slice {
  const dv = new DataView(u8.buffer, u8.byteOffset, u8.byteLength);
  const headerLen = dv.getUint32(0, true);
  const header = JSON.parse(
    new TextDecoder().decode(u8.subarray(4, 4 + headerLen)),
  ) as SliceHeader;
  // .slice() to a 0-offset buffer so the Float32Array view is correctly aligned.
  const data = new Float32Array(u8.slice(4 + headerLen).buffer);
  return { header, data };
}

/**
 * Several slices' answer (webbridge._pack_slices): per cut its envelope, or
 * the error that cut gave, and the version of the file they were read from,
 * as the worker took it in that call (null from a backend that gives none).
 */
export interface SliceBatch {
  version: string | null;
  items: (Uint8Array | Error)[];
}

// [uint32 LE header_len][JSON {version, items: [{bytes} | {error}]}][the envelopes, one after another]
export function decodeSliceBatch(u8: Uint8Array): SliceBatch {
  const headerLen = new DataView(u8.buffer, u8.byteOffset, u8.byteLength).getUint32(0, true);
  const header = JSON.parse(new TextDecoder().decode(u8.subarray(4, 4 + headerLen))) as {
    version?: string | null;
    items: ({ bytes: number } | { error: string })[];
  };
  let at = 4 + headerLen;
  const items = header.items.map((item) => {
    if ("error" in item) return new Error(item.error);
    const envelope = u8.subarray(at, at + item.bytes);
    at += item.bytes;
    if (envelope.byteLength !== item.bytes) throw new Error("a slice of the batch is cut short");
    return envelope;
  });
  if (at !== u8.byteLength) throw new Error("the batch holds more than its slices");
  return { version: typeof header.version === "string" && header.version ? header.version : null, items };
}

async function sliceBatchCall(method: string, args: unknown[]): Promise<SliceBatch> {
  await ensureBooted();
  return decodeSliceBatch((await rpc("slice_call", { method, args })) as Uint8Array);
}

async function jsonCall<T>(method: string, args: unknown[]): Promise<T> {
  await ensureBooted();
  return JSON.parse(
    (await rpc("json_call", { method, args })) as string,
  ) as T;
}

// A JSON call that reports its progress: the worker passes the bridge method a
// callback, whose calls arrive as progress events of `stage` (as a run's do).
async function jsonCallWithProgress<T>(
  method: string,
  args: unknown[],
  stage: string,
  onProgress?: (p: { fraction: number | null; message: string }) => void,
): Promise<T> {
  await ensureBooted();
  const unsub = onProgress
    ? subscribeProgress((ev) => {
        if (ev.stage === stage) onProgress({ fraction: ev.fraction, message: ev.message });
      })
    : (): boolean => false;
  try {
    return JSON.parse((await rpc("json_call", { method, args, progress: stage })) as string) as T;
  } finally {
    unsub();
  }
}

async function sliceCall(method: string, args: unknown[]): Promise<Slice> {
  await ensureBooted();
  const u8 = (await rpc("slice_call", { method, args })) as Uint8Array;
  return decodeSliceBytes(u8);
}

// ---------------------------------------------------------------------------
// Loaded inputs
// ---------------------------------------------------------------------------
// Sources keyed by file name: IDs can change when another name clashes.
// Python alone assigns IDs, reserving every name the page remembers.
// Cancel and a worker crash both terminate the worker, and its Pyodide
// workspace goes with it, while the page keeps the dataset selected: without
// this, the next run reaches a fresh worker with no input loaded.  A File
// picked from disk is only a handle; one built in memory (the NeXus Viewer
// hand-off) keeps its bytes alive for the session.
type InputSource = { kind: "file"; file: File } | { kind: "demo" };
const inputSources = new Map<string, InputSource>();

function inputNames(): string {
  return JSON.stringify([...inputSources.keys()]);
}

async function sendInput(src: InputSource): Promise<string> {
  if (src.kind === "demo") return (await rpc("load_demo", { names: inputNames() })) as string;
  let buffer: ArrayBuffer;
  try {
    buffer = await src.file.arrayBuffer();
  } catch (e) {
    // The file moved or changed on disk since it was picked.
    throw new Error(
      `Could not read ${src.file.name} again (${(e as Error).message}). Load the volume again, then run.`,
    );
  }
  return (await rpc("load_file", { name: src.file.name, buffer, names: inputNames() }, [buffer])) as string;
}

async function loadInput(src: InputSource): Promise<string> {
  await ensureBooted({ again: true });
  const id = await sendInput(src);
  const name = src.kind === "file" ? src.file.name : "synthetic_rocksalt.nxs";
  inputSources.delete(name); // keep replacement loads last, including extension aliases
  inputSources.set(name, src);
  forgetCells(id);
  return id;
}

// Point the worker's next run at *datasetId*, loading its volume again when
// the worker no longer holds it (it was restarted since the load).
async function selectInput(
  datasetId: string,
  onProgress?: (ev: PipelineProgressEvent) => void,
): Promise<void> {
  const select = () => jsonCall<boolean>("select_input", [datasetId, inputNames()]);
  if (await select()) return;
  const sourceName = await jsonCall<string | null>("input_name_json", [datasetId]);
  const src = sourceName === null ? undefined : inputSources.get(sourceName);
  if (!src) {
    throw new Error(
      `${datasetId} is not loaded in the in-browser engine. Load the volume again, then run.`,
    );
  }
  const name = src.kind === "file" ? src.file.name : "the demo volume";
  onProgress?.({
    stage: "",
    status: "info",
    fraction: null,
    message: `The in-browser engine was restarted: loading ${name} again`,
  });
  await sendInput(src);
  if (!await select()) {
    throw new Error(
      `${datasetId} is not loaded in the in-browser engine. Load the volume again, then run.`,
    );
  }
}

interface RunOptions {
  datasetId?: string;
  paramsJson: string;
  flattenEnabled: boolean;
  force: boolean;
  forceFrom?: string | null;
  stages?: string[];
  tuning?: TuningTrial;
  onProgress?: (ev: PipelineProgressEvent) => void;
}

async function runInWorker(opts: RunOptions): Promise<Dataset[]> {
  await ensureBooted({ again: true });
  const { datasetId, paramsJson, flattenEnabled, force, forceFrom, stages, tuning, onProgress } = opts;
  if (datasetId) await selectInput(datasetId, onProgress);
  const unsub = onProgress ? subscribeProgress(onProgress) : (): void => {};
  try {
    const json = (await rpc("run_pipeline", {
      paramsJson,
      flattenEnabled,
      force,
      forceFrom: forceFrom ?? null,
      stages: stages ?? null,
      tuningRun: tuning?.run_id ?? null,
      tuningTrial: tuning?.trial ?? null,
    })) as string;
    return JSON.parse(json) as Dataset[];
  } finally {
    unsub();
  }
}

// ---------------------------------------------------------------------------
// Public engine API (mirrors the FastAPI endpoints; same return types)
// ---------------------------------------------------------------------------
export const engine = {
  // A volume the size gate refuses rejects with a BrowserLimitError: a short
  // message, the gate's report and words beside it, and the refusal is kept
  // for the run-it-locally card (limitSignals.ts) until a load succeeds.
  async loadFile(file: File): Promise<string> {
    try {
      const id = await loadInput({ kind: "file", file });
      clearRefusedLoad();
      return id;
    } catch (e) {
      const report = (e as { gateReport?: GateReport }).gateReport;
      if (!report) throw e;
      const refused = new BrowserLimitError(file.name, report);
      const limit = classifyBrowserLimit(refused);
      if (limit) setRefusedLoad(file.name, limit);
      throw refused;
    }
  },

  async loadDemo(): Promise<string> {
    const id = await loadInput({ kind: "demo" });
    clearRefusedLoad();
    return id;
  },

  // The size gate's report for a dataset already loaded (a regridded volume
  // never passed it at load): the card says before a run that it won't fit.
  inspectDataset(datasetId: string): Promise<GateReport | null> {
    return jsonCall<unknown>("inspect_dataset_json", [datasetId]).then(parseGateReport);
  },

  async runPipeline(opts: RunOptions): Promise<Dataset[]> {
    clearFailedRun();
    try {
      return await runInWorker(opts);
    } catch (e) {
      // A failure that is the engine's limit is kept for the run-it-locally
      // card; the error itself goes on unchanged (its words reach the log and
      // NEBULA Pilot).
      const limit = classifyBrowserLimit(e);
      if (limit) setFailedRun(opts.datasetId ?? "", limit);
      throw e;
    }
  },

  datasets(): Promise<Dataset[]> {
    return jsonCall<Dataset[]>("datasets_json", []);
  },
  dataset(datasetId: string): Promise<Dataset> {
    return jsonCall<Dataset>("dataset_json", [datasetId]);
  },
  // The outputs a run with these settings would make again (webbridge.stale_outputs_json).
  staleOutputs(datasetId: string, paramsJson: string, flattenEnabled: boolean): Promise<StaleOutputs> {
    return jsonCall<StaleOutputs>("stale_outputs_json", [datasetId, paramsJson, flattenEnabled]);
  },
  // Outputs set aside before a run that may be put back (webbridge.set_aside_json and its twins).
  setAside(datasetId: string, fromStage: string): Promise<SetAside> {
    return jsonCall<SetAside>("set_aside_json", [datasetId, fromStage]);
  },
  setAsideRestore(datasetId: string, paramsJson: string, flattenEnabled: boolean): Promise<SetAsideRestore> {
    return jsonCall<SetAsideRestore>("set_aside_restore_json", [datasetId, paramsJson, flattenEnabled]);
  },
  setAsideDiscard(datasetId: string): Promise<{ discarded: boolean }> {
    return jsonCall<{ discarded: boolean }>("set_aside_discard_json", [datasetId]);
  },
  tuningStart(datasetId: string, firstStage: string): Promise<TuningRun> {
    return jsonCall<TuningRun>("tuning_start_json", [datasetId, firstStage]);
  },
  tuningPromote(runId: string, trial: string): Promise<TuningPromote> {
    return jsonCall<TuningPromote>("tuning_promote_json", [runId, trial]);
  },
  // How often the worker read a whole volume or ΔPDF from its file, and what
  // its caches hold (webbridge.read_counts_json): for measuring and the tests.
  readCounts(): Promise<{ volume_reads: number; dpdf_reads: number; volumes_cached: number; dpdfs_cached: number }> {
    return jsonCall("read_counts_json", []);
  },
  volumeMeta(volumeId: string): Promise<VolumeMeta> {
    return jsonCall<VolumeMeta>("volume_meta_json", [volumeId]);
  },
  volumeCoverage(volumeId: string): Promise<VolumeCoverage> {
    return jsonCall<VolumeCoverage>("volume_coverage_json", [volumeId]);
  },
  ringSurvey(volumeId: string, sliceAxis: string, edgeTrim: number): Promise<RingSurvey> {
    return jsonCall<RingSurvey>("volume_ring_survey_json", [volumeId, sliceAxis, edgeTrim]);
  },
  // The pre-run Bragg sensing (webbridge.volume_bragg_sense_json), with the run's settings.
  braggSense(volumeId: string, paramsJson: string): Promise<BraggSense> {
    return jsonCall<BraggSense>("volume_bragg_sense_json", [volumeId, paramsJson]);
  },
  ubCheck(volumeId: string, cell: string, qMax: number | null): Promise<UbCheck | UbNotChecked> {
    return jsonCall<UbCheck | UbNotChecked>("volume_ub_check_json", [volumeId, cell, qMax]);
  },
  // Every candidate Laue class compared by R_int (webbridge.volume_laue_compare_json),
  // with the run's settings; its progress arrives as the "laue_compare" stage's.
  laueCompare(volumeId: string, paramsJson: string, extraJson: string, onProgress?: (p: LaueProgress) => void): Promise<LaueComparison> {
    return jsonCallWithProgress<LaueComparison>("volume_laue_compare_json", [volumeId, paramsJson, extraJson], LAUE_COMPARE_STAGE, onProgress);
  },
  // The new file goes into the workspace's raw/ and is registered as an input
  // there (webbridge.dataset_regrid_json): it lives in the worker's memory
  // only, and a restarted worker loses it.
  datasetRegrid(datasetId: string, cell: string, qMax: number | null): Promise<RegridResult> {
    return jsonCall<RegridResult>("dataset_regrid_json", [datasetId, cell, qMax, false]);
  },
  volumeTexture(
    volumeId: string,
    limit: number,
    minSigma: number | null,
    oneWay: number | null,
    minHoles: number | null,
    floor: number | null,
  ): Promise<VolumeTexture> {
    return jsonCall<VolumeTexture>("volume_texture_json", [volumeId, limit, minSigma, oneWay, minHoles, floor]);
  },
  ringIsotropy(volumeId: string, q: string, fwhm: string): Promise<RingIsotropy> {
    return jsonCall<RingIsotropy>("volume_ring_isotropy_json", [volumeId, q, fwhm]);
  },
  shellFloors(volumeId: string): Promise<ShellFloors> {
    return jsonCall<ShellFloors>("volume_shell_floors_json", [volumeId]);
  },
  volumeSlice(volumeId: string, plane: string, value: number, interp: boolean): Promise<Slice> {
    return sliceCall("volume_slice", [volumeId, plane, value, interp]);
  },
  // Several slices of one volume in one call, so the worker reads it once for
  // all of them (webbridge.volume_slices): each envelope is volume_slice's own.
  volumeSlices(volumeId: string, cuts: readonly (readonly [string, number, boolean])[]): Promise<SliceBatch> {
    return sliceBatchCall("volume_slices", [volumeId, JSON.stringify(cuts)]);
  },
  dpdfSlices(volumeId: string, cuts: readonly (readonly [string, number])[]): Promise<SliceBatch> {
    return sliceBatchCall("dpdf_slices", [volumeId, JSON.stringify(cuts)]);
  },
  // The version of the file a volume's slices are read from, as the worker
  // has it now (webbridge.slice_version_json): no volume data is read. null
  // for a volume that is not there.
  async sliceVersion(volumeId: string): Promise<string | null> {
    const { version } = await jsonCall<{ version: string | null }>("slice_version_json", [volumeId]);
    return typeof version === "string" && version ? version : null;
  },
  dpdfMeta(volumeId: string): Promise<DeltaPdfMeta> {
    return jsonCall<DeltaPdfMeta>("dpdf_meta_json", [volumeId]);
  },
  dpdfFeatures(volumeId: string, minSigma: number, limit: number): Promise<DpdfFeatures> {
    return jsonCall<DpdfFeatures>("dpdf_features_json", [volumeId, minSigma, limit]);
  },
  dpdfCorrelationLengths(volumeId: string, bodyJson: string): Promise<CorrelationLengths> {
    return jsonCall<CorrelationLengths>("dpdf_correlation_lengths_json", [volumeId, bodyJson]);
  },
  dpdfSlice(volumeId: string, plane: string, value: number): Promise<Slice> {
    return sliceCall("dpdf_slice", [volumeId, plane, value]);
  },
  async dpdfPairSignal(volumeId: string, bodyJson: string): Promise<PairSignal> {
    await ensureBooted();
    return decodePairSignal((await rpc("slice_call", { method: "dpdf_pair_signal", args: [volumeId, bodyJson] })) as Uint8Array);
  },
  consistencyMeta(
    datasetId: string,
    qMin?: number,
    qMax?: number,
    rMin?: number,
    rMax?: number,
  ): Promise<ConsistencyMeta> {
    return jsonCall<ConsistencyMeta>("consistency_meta_json", [
      datasetId, qMin ?? null, qMax ?? null, rMin ?? null, rMax ?? null,
    ]);
  },
  consistencySettings(datasetId: string): Promise<ConsistencySettings> {
    return jsonCall<ConsistencySettings>("consistency_settings_json", [datasetId]);
  },
  consistencyCheck(datasetId: string): Promise<ConsistencyCheck> {
    return jsonCall<ConsistencyCheck>("consistency_check_json", [datasetId]);
  },
  consistencySlice(
    datasetId: string,
    panel: string,
    plane: string,
    value: number,
    qMin?: number,
    qMax?: number,
    rMin?: number,
    rMax?: number,
  ): Promise<Slice> {
    return sliceCall("consistency_slice", [
      datasetId, panel, plane, value,
      qMin ?? null, qMax ?? null, rMin ?? null, rMax ?? null,
    ]);
  },
  braggProfile(datasetId: string): Promise<BraggProfile> {
    return jsonCall<BraggProfile>("bragg_profile_json", [datasetId]);
  },
  ringDiagnostics(datasetId: string): Promise<RingDiagnostics> {
    return jsonCall<RingDiagnostics>("ring_diagnostics_json", [datasetId]);
  },
  // The sample's modulation: what a declaration means before a run, and the
  // labels of what a run's search left alone, from its punch record.
  modulationCheck(bodyJson: string): Promise<ModulationCheck> {
    return jsonCall<ModulationCheck>("modulation_check_json", [bodyJson]);
  },
  protectedLabels(datasetId: string, plane: string, value: number, interp: boolean): Promise<Slice> {
    return sliceCall("modulation_labels_slice", [datasetId, plane, value, interp]);
  },
  // Compute the band-limited ΔPDF .h5 in the Worker and return its bytes +
  // filename, decoded from the same [uint32 hdr_len][JSON hdr][payload]
  // envelope the slices use (transport: the generic binary "slice_call" RPC).
  async saveDpdf(
    datasetId: string,
    qMin?: number,
    qMax?: number,
    rMin?: number,
    rMax?: number,
  ): Promise<{ filename: string; bytes: Uint8Array }> {
    await ensureBooted();
    const u8 = (await rpc("slice_call", {
      method: "save_dpdf",
      args: [datasetId, qMin ?? null, qMax ?? null, rMin ?? null, rMax ?? null],
    })) as Uint8Array;
    const headerLen = new DataView(u8.buffer, u8.byteOffset, u8.byteLength)
      .getUint32(0, true);
    const header = JSON.parse(
      new TextDecoder().decode(u8.subarray(4, 4 + headerLen)),
    ) as { filename: string };
    return { filename: header.filename, bytes: u8.subarray(4 + headerLen) };
  },
};
