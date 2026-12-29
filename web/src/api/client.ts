// Typed fetch wrappers for the nebula3d API, including the binary slice envelope.

import { decodePairSignal, type PairSignal } from "./pairSignal";
import { engine, getBootStatus, PYODIDE_MODE } from "./pyodideEngine";
import type {
  BraggProfile,
  ConsistencyCheck,
  ConsistencyMeta,
  ConsistencySettings,
  DataRoot,
  Dataset,
  DeltaPdfMeta,
  CorrelationLengths,
  CorrelationRequest,
  DpdfFeatures,
  JobOut,
  LaueComparison,
  LaueProgress,
  LoadedVolume,
  ModulationCheck,
  ModulationCheckIn,
  PipelineRunRequest,
  ProtectedLabels,
  RegridResult,
  RingDiagnostics,
  RingIsotropy,
  RingSurvey,
  BraggSense,
  ServerMemory,
  SetAside,
  SetAsideRestore,
  ShellFloors,
  Slice,
  SliceHeader,
  StageParamsIn,
  StaleOutputs,
  StaleOutputsRequest,
  TuningPromote,
  TuningRun,
  UbCheck,
  UbNotChecked,
  VolumeCoverage,
  VolumeMeta,
  VolumeTexture,
} from "./types";

function bandParams(qMin?: number, qMax?: number, rMin?: number, rMax?: number): string {
  const p = new URLSearchParams();
  if (qMin != null) p.set("q_min", String(qMin));
  if (qMax != null) p.set("q_max", String(qMax));
  if (rMin != null) p.set("r_min", String(rMin));
  if (rMax != null) p.set("r_max", String(rMax));
  return p.toString();
}

async function getJSON<T>(url: string): Promise<T> {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}: ${url}`);
  return (await r.json()) as T;
}

/** Why a ΔPDF was not read: a file that cannot be read says so itself (422), any other failure by its status. */
async function refusal(r: Response, status: string): Promise<Error> {
  const detail = r.status === 422 ? await r.json().then((b: { detail?: unknown }) => b?.detail, () => null) : null;
  return new Error(typeof detail === "string" ? detail : status);
}

/** getJSON for a ΔPDF. */
async function getDpdfJSON<T>(url: string): Promise<T> {
  const r = await fetch(url);
  if (!r.ok) throw await refusal(r, `${r.status} ${r.statusText}: ${url}`);
  return (await r.json()) as T;
}

// Decode the binary slice envelope: [uint32 LE header_len][JSON header][float32 data].
async function fetchEnvelope(url: string): Promise<Slice> {
  const r = await fetch(url);
  if (!r.ok) throw await refusal(r, `${r.status} ${r.statusText}`);
  const buf = await r.arrayBuffer();
  const headerLen = new DataView(buf).getUint32(0, true);
  const headerBytes = new Uint8Array(buf, 4, headerLen);
  const header = JSON.parse(new TextDecoder().decode(headerBytes)) as SliceHeader;
  // Copy to a fresh 0-offset buffer (float32 view needs 4-byte alignment, which
  // an arbitrary header length does not guarantee).
  const data = new Float32Array(buf.slice(4 + headerLen));
  return { header, data };
}

export function fetchHealth(): Promise<{ status: string }> {
  // Backend-less builds report healthy so the shell renders (Pyodide boots
  // lazily on the first compute, not here).
  if (PYODIDE_MODE) return Promise.resolve({ status: "pyodide" });
  return getJSON<{ status: string }>("/api/health");
}

// The native server's process memory (the memory bar). The in-browser build
// has no server: its workers report their heaps themselves (api/engineMemory.ts).
export function fetchServerMemory(): Promise<ServerMemory> {
  if (PYODIDE_MODE) return Promise.reject(new Error("no server in the in-browser build"));
  return getJSON<ServerMemory>("/api/memory");
}

export function fetchDatasets(): Promise<Dataset[]> {
  if (PYODIDE_MODE) return engine.datasets();
  return getJSON<Dataset[]>("/api/datasets");
}

/** Whether a dataset id is a tuning run's view of a dataset ("<id>~tune~<run>…"), listed beside it, no dataset of its own. */
export const isTuningView = (datasetId: string): boolean => datasetId.includes("~tune~");

// One dataset by id — including a tuning run's view of it
// ("<id>~tune~<run>" or "<id>~tune~<run>~<stage>-<n>").
export function fetchDataset(datasetId: string): Promise<Dataset> {
  if (PYODIDE_MODE) return engine.dataset(datasetId);
  return getJSON<Dataset>(`/api/datasets/${encodeURIComponent(datasetId)}`);
}

async function postJSON<T>(url: string, body: unknown): Promise<T> {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) {
    const detail = await r.json().then((d) => d?.detail, () => null);
    throw new Error(detail ? String(detail) : `${r.status} ${r.statusText}: ${url}`);
  }
  return (await r.json()) as T;
}

// A tuning run's folder (tuning/<run>/ beside processed/), starting at a stage.
export function startTuningRun(datasetId: string, firstStage: string): Promise<TuningRun> {
  if (PYODIDE_MODE) return engine.tuningStart(datasetId, firstStage);
  return postJSON<TuningRun>("/api/tuning/runs", { dataset_id: datasetId, first_stage: firstStage });
}

// Keep a trial: copy its output into the run's chain, drop the stage's trials.
export function promoteTrial(runId: string, trial: string): Promise<TuningPromote> {
  if (PYODIDE_MODE) return engine.tuningPromote(runId, trial);
  return postJSON<TuningPromote>(`/api/tuning/runs/${encodeURIComponent(runId)}/promote`, { trial });
}

export async function fetchDataRoot(): Promise<DataRoot> {
  if (PYODIDE_MODE) {
    const n = (await engine.datasets()).length;
    return {
      data_root: "in-browser (Pyodide)",
      raw_exists: true, processed_exists: true, n_datasets: n,
    };
  }
  return getJSON<DataRoot>("/api/data-root");
}

export async function setDataRoot(dataRoot: string): Promise<DataRoot> {
  const r = await fetch("/api/data-root", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ data_root: dataRoot }),
  });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return (await r.json()) as DataRoot;
}

export async function browseDataRoot(): Promise<DataRoot> {
  const r = await fetch("/api/data-root/browse", {
    method: "POST",
    headers: { "X-Nebula3d-Local": "1" },
  });
  if (!r.ok) {
    const body = await r.text();
    let detail = body;
    try {
      detail = (JSON.parse(body) as { detail?: string }).detail ?? body;
    } catch {
      // Plain text error body.
    }
    throw new Error(`${r.status} ${detail}`);
  }
  return (await r.json()) as DataRoot;
}

// Load volume… and Use demo of the native console. The header says the page
// itself asks: a page of another site that calls the server by its address
// cannot add it (CORS); see docs/web.md for what it does not stop.
async function askToLoad(what: "browse" | "demo"): Promise<LoadedVolume> {
  const r = await fetch(`/api/load/${what}`, { method: "POST", headers: { "X-Nebula3d-Local": "1" } });
  if (!r.ok) {
    const detail = await r.json().then((d) => d?.detail, () => null);
    throw new Error(detail ? String(detail) : `${r.status} ${r.statusText}`);
  }
  return (await r.json()) as LoadedVolume;
}
/** Opens the computer's file window and loads what is picked there; no dataset when the user cancels. */
export const browseVolume = (): Promise<LoadedVolume> => askToLoad("browse");
export const loadDemoVolume = (): Promise<LoadedVolume> => askToLoad("demo");

export function fetchMeta(volumeId: string): Promise<VolumeMeta> {
  if (PYODIDE_MODE) return engine.volumeMeta(volumeId);
  return getJSON<VolumeMeta>(`/api/volumes/${encodeURIComponent(volumeId)}/meta`);
}

export function fetchVolumeCoverage(volumeId: string, edgeTrim: number): Promise<VolumeCoverage> {
  if (PYODIDE_MODE) return engine.volumeCoverage(volumeId, edgeTrim);
  return getJSON<VolumeCoverage>(`/api/volumes/${encodeURIComponent(volumeId)}/coverage?edge_trim=${edgeTrim}`);
}

/**
 * The pre-run powder ring survey of a volume (the raw one, before a run): the
 * ring stage's detection as a dry run, nothing removed, with the ring stage's
 * stack axis and the run's edge trim.
 */
export function fetchRingSurvey(volumeId: string, sliceAxis = "H", edgeTrim = 1): Promise<RingSurvey> {
  if (PYODIDE_MODE) return engine.ringSurvey(volumeId, sliceAxis, edgeTrim);
  const q = new URLSearchParams({ slice_axis: sliceAxis, edge_trim: String(edgeTrim) });
  return getJSON<RingSurvey>(`/api/volumes/${encodeURIComponent(volumeId)}/ring-survey?${q}`);
}

/**
 * The pre-run Bragg sensing of a raw volume (before a run): the peaks' shapes
 * on a few raw sections and the punch settings they ask for, with the run's
 * `params` (its edge trim and punch settings), nothing punched.
 */
export function fetchBraggSense(volumeId: string, params: StageParamsIn): Promise<BraggSense> {
  if (PYODIDE_MODE) return engine.braggSense(volumeId, JSON.stringify(params));
  return postJSON<BraggSense>(`/api/volumes/${encodeURIComponent(volumeId)}/bragg-sense`, { params });
}

/** Whether the volume's UB puts its Bragg peaks (nodes every `cell`) on their nodes. */
export async function fetchUbCheck(volumeId: string, cell: [number, number, number], qMax: number | null = null): Promise<UbCheck | UbNotChecked> {
  if (PYODIDE_MODE) return engine.ubCheck(volumeId, cell.join(","), qMax);
  const q = new URLSearchParams({ cell: cell.join(",") });
  if (qMax != null) q.set("q_max", String(qMax));
  const url = `/api/volumes/${encodeURIComponent(volumeId)}/ub?${q}`;
  const r = await fetch(url);
  if (!r.ok) {
    // A fit with too few peaks says so (422); pass its reason on.
    const detail = await r.json().then((b: { detail?: unknown }) => (typeof b?.detail === "string" ? b.detail : null)).catch(() => null);
    throw new Error(detail ?? `${r.status} ${r.statusText}: ${url}`);
  }
  return (await r.json()) as UbCheck | UbNotChecked;
}

/** How often the page asks a native comparison how far it has come. */
const LAUE_POLL_MS = 400;

/**
 * Every candidate Laue class of a raw volume compared by R_int, with the
 * rule's suggestion (docs/algorithms/laue_compare.md): the volume read as the
 * symmetry average reads it, with the run's `params` (its edge trim, punch
 * cell and punch footprint), and `extra` custom classes beside the presets.
 * `onProgress` hears how far it has come: natively by polling the run's
 * token, in the browser from the worker's progress events. A volume
 * symmetrized already is refused, with why.
 */
export async function compareLaueClasses(
  volumeId: string,
  params: StageParamsIn,
  extra: string[] = [],
  onProgress?: (p: LaueProgress) => void,
): Promise<LaueComparison> {
  if (PYODIDE_MODE) return engine.laueCompare(volumeId, JSON.stringify(params), JSON.stringify(extra), onProgress);
  const url = `/api/volumes/${encodeURIComponent(volumeId)}/laue-compare`;
  const token = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  let done = false;
  if (onProgress) {
    void (async () => {
      while (!done) {
        await new Promise((resolve) => setTimeout(resolve, LAUE_POLL_MS));
        if (done) break;
        try {
          const p = await getJSON<LaueProgress & { running: boolean }>(`${url}/progress?token=${encodeURIComponent(token)}`);
          if (p.running && !done) onProgress({ fraction: p.fraction, message: p.message });
        } catch {
          // A missed poll costs one update; the comparison itself goes on.
        }
      }
    })();
  }
  try {
    return await postJSON<LaueComparison>(url, { params, extra, token });
  } finally {
    done = true;
  }
}

/**
 * Regrid a dataset's raw volume onto its refined UB (the UB check's fit, Bragg
 * nodes every `cell`), as a new dataset beside it; never over a file. A
 * refusal (the target exists, the turn is within the fit's noise, a
 * symmetrised volume without its source) comes back as data, `written` false;
 * too few peaks to fit, or no raw volume, is an error (docs/regrid.md).
 */
export function regridDataset(datasetId: string, cell: [number, number, number], qMax: number | null = null): Promise<RegridResult> {
  if (PYODIDE_MODE) return engine.datasetRegrid(datasetId, cell.join(","), qMax);
  return postJSON<RegridResult>(`/api/datasets/${encodeURIComponent(datasetId)}/regrid`, { cell, q_max: qMax, symmetrise: false });
}

/** The limits of the fill-bias rule a texture request judges by; one left out is the server's (texture.ts's). */
export interface TextureLimits {
  minSigma?: number; // the median bias in the rim's σ
  oneWay?: number; // the share of the judged holes leaning the median's way
  minHoles?: number; // the fewest judged holes
  floor?: number; // the median bias in units of the local diffuse level
}

/**
 * Whether a backfilled stage's fills sit systematically off the diffuse
 * around their holes: the fill-bias rule on every punch hole, with its 3-D
 * rim, and the `limit` holes farthest outside their range.
 */
export function fetchVolumeTexture(volumeId: string, limit = 20, limits: TextureLimits = {}): Promise<VolumeTexture> {
  const { minSigma = null, oneWay = null, minHoles = null, floor = null } = limits;
  if (PYODIDE_MODE) return engine.volumeTexture(volumeId, limit, minSigma, oneWay, minHoles, floor);
  const q = new URLSearchParams({ limit: String(limit) });
  for (const [key, value] of [["min_sigma", minSigma], ["one_way", oneWay], ["min_holes", minHoles], ["floor", floor]] as const) {
    if (value != null) q.set(key, String(value));
  }
  return getJSON<VolumeTexture>(`/api/volumes/${encodeURIComponent(volumeId)}/texture?${q}`);
}

/**
 * The floor of every |Q| shell over the whole volume, on the shells and at
 * the percentile the flatten recorded in the file (its defaults without a
 * record); for the flattened stage, its input's too, and the diffuse level.
 */
export function fetchShellFloors(volumeId: string): Promise<ShellFloors> {
  if (PYODIDE_MODE) return engine.shellFloors(volumeId);
  return getJSON<ShellFloors>(`/api/volumes/${encodeURIComponent(volumeId)}/shell-floors`);
}

/** Which shells (|Q| centre, FWHM in Å⁻¹) of a volume are powder rings: each rises in nearly every direction. */
export function fetchRingIsotropy(volumeId: string, shells: { q: number; fwhm: number }[]): Promise<RingIsotropy> {
  const q = shells.map((s) => s.q.toFixed(4)).join(",");
  const fwhm = shells.map((s) => s.fwhm.toFixed(4)).join(",");
  if (PYODIDE_MODE) return engine.ringIsotropy(volumeId, q, fwhm);
  return getJSON<RingIsotropy>(`/api/volumes/${encodeURIComponent(volumeId)}/rings?${new URLSearchParams({ q, fwhm })}`);
}

export function fetchSlice(
  volumeId: string,
  plane: string,
  value: number,
  interp = false,
): Promise<Slice> {
  if (PYODIDE_MODE) return engine.volumeSlice(volumeId, plane, value, interp);
  const params = new URLSearchParams({
    plane,
    value: String(value),
    interp: String(interp),
  });
  return fetchEnvelope(
    `/api/volumes/${encodeURIComponent(volumeId)}/slice?${params.toString()}`,
  );
}

export function fetchDpdfMeta(volumeId: string): Promise<DeltaPdfMeta> {
  if (PYODIDE_MODE) return engine.dpdfMeta(volumeId);
  return getDpdfJSON<DeltaPdfMeta>(`/api/deltapdf/${encodeURIComponent(volumeId)}/meta`);
}

/** The ΔPDF's strongest extrema above `minSigma` robust σ, grouped by the declared point group, else by sign, length and size. */
export function fetchDpdfFeatures(volumeId: string, minSigma = 5, limit = 12): Promise<DpdfFeatures> {
  if (PYODIDE_MODE) return engine.dpdfFeatures(volumeId, minSigma, limit);
  const params = new URLSearchParams({ min_sigma: String(minSigma), limit: String(limit) });
  return getDpdfJSON<DpdfFeatures>(`/api/deltapdf/${encodeURIComponent(volumeId)}/features?${params}`);
}

/**
 * How far the ΔPDF's correlations reach: the decay of its features at lattice
 * translations, fitted (nebula3d.analysis.correlation_length). Too few
 * features to fit is an answer (`refused`); a malformed request rejects.
 */
export function fetchCorrelationLengths(volumeId: string, request: CorrelationRequest): Promise<CorrelationLengths> {
  if (PYODIDE_MODE) return engine.dpdfCorrelationLengths(volumeId, JSON.stringify(request));
  return postJSON<CorrelationLengths>(`/api/deltapdf/${encodeURIComponent(volumeId)}/correlation-lengths`, request);
}

export function fetchDpdfSlice(
  volumeId: string,
  plane: string,
  value: number,
): Promise<Slice> {
  if (PYODIDE_MODE) return engine.dpdfSlice(volumeId, plane, value);
  const params = new URLSearchParams({ plane, value: String(value) });
  return fetchEnvelope(
    `/api/deltapdf/${encodeURIComponent(volumeId)}/slice?${params.toString()}`,
  );
}

// The ΔPDF at a structure's pair vectors, with the ETag it came under, for the
// last few (volume, structure) read. One request covers the whole volume, so
// the cuts move without another; a later read (the page opened again, a run
// finished) asks with the tag, and a 304 (the same volume file, the same
// vectors) reuses the table kept here.
const PAIR_SIGNALS_KEPT = 2;
const pairSignals = new Map<string, { etag: string; value: PairSignal }>();

/**
 * The ΔPDF, in robust σ, at every lattice translation inside the volume of
 * each pair difference. `diffs` holds three fractions of the cell per
 * difference, along the ΔPDF's a, b, c; `lat` the lengths (Å) they are drawn
 * at; `key` names the pair (diffs, lat) for the copy kept.
 */
export async function fetchPairSignal(volumeId: string, diffs: Float64Array, lat: readonly number[], key: string): Promise<PairSignal> {
  const rows: number[][] = [];
  for (let i = 0; i + 2 < diffs.length; i += 3) rows.push([diffs[i], diffs[i + 1], diffs[i + 2]]);
  const body = JSON.stringify({ diffs: rows, lat });
  if (PYODIDE_MODE) return engine.dpdfPairSignal(volumeId, body);
  const url = `/api/deltapdf/${encodeURIComponent(volumeId)}/pair-signal`;
  const id = `${volumeId}|${key}`;
  const kept = pairSignals.get(id);
  // no-store: a 304 reaches this code, and the table kept here is the one copy.
  const r = await fetch(url, {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json", ...(kept ? { "If-None-Match": kept.etag } : {}) },
    body,
  });
  if (r.status === 304 && kept) {
    pairSignals.delete(id);
    pairSignals.set(id, kept);
    return kept.value;
  }
  pairSignals.delete(id);
  if (!r.ok) throw await refusal(r, `${r.status} ${r.statusText}: ${url}`);
  const value = decodePairSignal(new Uint8Array(await r.arrayBuffer()));
  const etag = r.headers.get("ETag");
  if (etag) {
    pairSignals.set(id, { etag, value });
    for (const old of [...pairSignals.keys()].slice(0, Math.max(0, pairSignals.size - PAIR_SIGNALS_KEPT))) pairSignals.delete(old);
  }
  return value;
}

/** Forget the kept pair-vector tables (closing the volume lets go of what it read). */
export function forgetPairSignals(): void {
  pairSignals.clear();
}

export function fetchConsistencyMeta(
  datasetId: string,
  qMin?: number,
  qMax?: number,
  rMin?: number,
  rMax?: number,
): Promise<ConsistencyMeta> {
  if (PYODIDE_MODE) return engine.consistencyMeta(datasetId, qMin, qMax, rMin, rMax);
  const qs = bandParams(qMin, qMax, rMin, rMax);
  const url = `/api/consistency/${encodeURIComponent(datasetId)}/meta${qs ? `?${qs}` : ""}`;
  return getJSON<ConsistencyMeta>(url);
}

// What the round trip would transform and how, with the run's own |Q| band: a
// record read, asked before the round trip so the page opens at that band.
export function fetchConsistencySettings(datasetId: string): Promise<ConsistencySettings> {
  if (PYODIDE_MODE) return engine.consistencySettings(datasetId);
  return getJSON<ConsistencySettings>(`/api/consistency/${encodeURIComponent(datasetId)}/settings`);
}

// The pipeline's saved back-FFT check metrics — a small file read, unlike
// fetchConsistencyMeta, which re-runs the round trip.
export function fetchConsistencyCheck(datasetId: string): Promise<ConsistencyCheck> {
  if (PYODIDE_MODE) return engine.consistencyCheck(datasetId);
  return getJSON<ConsistencyCheck>(`/api/consistency/${encodeURIComponent(datasetId)}/check`);
}

// The punch's record, parsed, with the ETag it came under, for the last few
// datasets read. On a large volume it is tens of MB, and the console reads it
// each time it reads the run (the Pilot's context, an auto run's checks, the
// Bragg page): each read asks the server again, with the tag, and a 304 (the
// record unchanged on disk) reuses the parse instead of downloading and
// parsing it again. Every read still asks, so a record a run wrote again is
// never missed. Reads of one dataset go one at a time: a second waits for
// the first, then asks with its tag. A tuning run's views (each trial's own
// record, isTuningView) are kept apart, two of them: a tuning reads one per
// trial, and they must not push out the dataset's own record, which was then
// downloaded again, unchanged, once the tuning ended.
const BRAGG_PROFILES_KEPT = 2;
const braggProfiles = new Map<string, { etag: string; value: BraggProfile }>();
const braggReads = new Map<string, Promise<BraggProfile>>();

async function readBraggProfile(datasetId: string): Promise<BraggProfile> {
  const url = `/api/bragg/${encodeURIComponent(datasetId)}/profile`;
  const kept = braggProfiles.get(datasetId);
  // no-store: the browser neither keeps the body nor answers from its own
  // cache, so a 304 reaches this code (and the parse kept here is the one copy).
  const r = await fetch(url, { cache: "no-store", headers: kept ? { "If-None-Match": kept.etag } : {} });
  if (r.status === 304 && kept) {
    // The newest read last: the one kept longest.
    braggProfiles.delete(datasetId);
    braggProfiles.set(datasetId, kept);
    return kept.value;
  }
  braggProfiles.delete(datasetId);
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}: ${url}`);
  const value = (await r.json()) as BraggProfile;
  const etag = r.headers.get("ETag");
  if (etag) {
    braggProfiles.set(datasetId, { etag, value });
    // The oldest of its own kind goes: a view never pushes out a dataset's record, nor a dataset a view's.
    const kind = isTuningView(datasetId);
    const same = [...braggProfiles.keys()].filter((id) => isTuningView(id) === kind);
    for (const id of same.slice(0, Math.max(0, same.length - BRAGG_PROFILES_KEPT))) braggProfiles.delete(id);
  }
  return value;
}

export function fetchBraggProfile(datasetId: string): Promise<BraggProfile> {
  if (PYODIDE_MODE) return engine.braggProfile(datasetId);
  const before = braggReads.get(datasetId);
  const read = (before ? before.then(() => undefined, () => undefined) : Promise.resolve()).then(() => readBraggProfile(datasetId));
  braggReads.set(datasetId, read);
  const done = () => {
    if (braggReads.get(datasetId) === read) braggReads.delete(datasetId);
  };
  read.then(done, done);
  return read;
}

/** Forget the kept Bragg profiles (closing the volume lets go of what it read). */
export function forgetBraggProfiles(): void {
  braggProfiles.clear();
}

/**
 * What a declared modulation means before a run (POST /api/modulation/check):
 * its description and the positions it protects on the cell and under the
 * symmetry given, or what is wrong with it (ok false). Without a
 * `modulation`, the backend's default (which declares none).
 */
export function checkModulation(body: ModulationCheckIn): Promise<ModulationCheck> {
  if (PYODIDE_MODE) return engine.modulationCheck(JSON.stringify(body));
  return postJSON<ModulationCheck>("/api/modulation/check", body);
}

/**
 * Which protected position each voxel of a slice of the dataset's punched
 * stage lies in (GET /api/modulation/{id}/labels), on that stage's grid: what
 * the run's search left alone, from its punch record, never from the form.
 * The header's `recorded` is false for a record from before the punch kept it.
 */
export async function fetchProtectedLabels(datasetId: string, plane: string, value: number, interp = false): Promise<ProtectedLabels> {
  if (PYODIDE_MODE) return (await engine.protectedLabels(datasetId, plane, value, interp)) as ProtectedLabels;
  const params = new URLSearchParams({ plane, value: String(value), interp: String(interp) });
  return (await fetchEnvelope(`/api/modulation/${encodeURIComponent(datasetId)}/labels?${params.toString()}`)) as ProtectedLabels;
}

export function fetchRingDiagnostics(datasetId: string): Promise<RingDiagnostics> {
  if (PYODIDE_MODE) return engine.ringDiagnostics(datasetId);
  return getJSON<RingDiagnostics>(`/api/rings/${encodeURIComponent(datasetId)}/diagnostics`);
}

export async function saveConsistencyDpdf(
  datasetId: string,
  qMin?: number,
  qMax?: number,
  rMin?: number,
  rMax?: number,
): Promise<{ saved: boolean; path: string; filename: string }> {
  if (PYODIDE_MODE) {
    // No server disk in the browser build: compute the .h5 in the Worker and
    // hand it to the user as a download.
    const { filename, bytes } = await engine.saveDpdf(datasetId, qMin, qMax, rMin, rMax);
    const blob = new Blob([bytes as BlobPart], { type: "application/x-hdf5" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
    return { saved: true, path: filename, filename };
  }
  const qs = bandParams(qMin, qMax, rMin, rMax);
  const url = `/api/consistency/${encodeURIComponent(datasetId)}/save${qs ? `?${qs}` : ""}`;
  const r = await fetch(url, { method: "POST" });
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}: ${url}`);
  return (await r.json()) as { saved: boolean; path: string; filename: string };
}

export function fetchConsistencySlice(
  datasetId: string,
  panel: string,
  plane: string,
  value: number,
  qMin?: number,
  qMax?: number,
  rMin?: number,
  rMax?: number,
): Promise<Slice> {
  if (PYODIDE_MODE) {
    return engine.consistencySlice(datasetId, panel, plane, value, qMin, qMax, rMin, rMax);
  }
  const params = new URLSearchParams({ panel, plane, value: String(value) });
  if (qMin != null) params.set("q_min", String(qMin));
  if (qMax != null) params.set("q_max", String(qMax));
  if (rMin != null) params.set("r_min", String(rMin));
  if (rMax != null) params.set("r_max", String(rMax));
  return fetchEnvelope(
    `/api/consistency/${encodeURIComponent(datasetId)}/slice?${params.toString()}`,
  );
}

export async function runPipeline(req: PipelineRunRequest): Promise<JobOut> {
  const r = await fetch("/api/pipeline/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return (await r.json()) as JobOut;
}

// The outputs a run with the Configure page's settings would make again, and
// why (the backend's resume rule, nebula3d.pipeline.resume_plan).
export function fetchStaleOutputs(req: StaleOutputsRequest): Promise<StaleOutputs> {
  if (PYODIDE_MODE) return engine.staleOutputs(req.dataset_id, JSON.stringify(req.params), req.flatten_enabled);
  return postJSON<StaleOutputs>("/api/pipeline/stale", req);
}

// Outputs set aside before a run that may be put back (auto mode's fix:
// llm/auto/controller.ts; nebula3d.server.setaside). The backend keeps one
// set per dataset, beside processed/, listed nowhere.

/** Set aside the dataset's outputs from `fromStage` to the end; not when the disk (the browser: the memory) is short. */
export function setAsideOutputs(datasetId: string, fromStage: string): Promise<SetAside> {
  if (PYODIDE_MODE) return engine.setAside(datasetId, fromStage);
  return postJSON<SetAside>("/api/pipeline/set-aside", { dataset_id: datasetId, from_stage: fromStage });
}

/** Put back what was set aside, for these settings: restored only when a run with them would then compute nothing. What was set aside is gone afterwards. */
export function restoreSetAside(req: StaleOutputsRequest): Promise<SetAsideRestore> {
  if (PYODIDE_MODE) return engine.setAsideRestore(req.dataset_id, JSON.stringify(req.params), req.flatten_enabled);
  return postJSON<SetAsideRestore>("/api/pipeline/set-aside/restore", req);
}

/** Delete what was set aside for the dataset. */
export function discardSetAside(datasetId: string): Promise<{ discarded: boolean }> {
  if (PYODIDE_MODE) {
    // An engine not up holds nothing (a restart emptied its workspace): it is not booted to hear so.
    if (!getBootStatus().ready) return Promise.resolve({ discarded: false });
    return engine.setAsideDiscard(datasetId);
  }
  return postJSON<{ discarded: boolean }>("/api/pipeline/set-aside/discard", { dataset_id: datasetId });
}

/** A job's status, or null when the server does not know it (it restarted since). */
export async function fetchJob(jobId: string): Promise<JobOut | null> {
  const r = await fetch(`/api/pipeline/jobs/${encodeURIComponent(jobId)}`);
  if (r.status === 404) return null;
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
  return (await r.json()) as JobOut;
}

// Close the volume: the server lets go of the volumes and results it keeps in
// memory for the views (files on disk stay). The in-browser engine restarts
// instead (pyodideEngine.restartEngine).
export async function releaseServerCaches(): Promise<void> {
  if (PYODIDE_MODE) return;
  await postJSON<unknown>("/api/release", {});
}

export async function cancelJob(jobId: string): Promise<JobOut> {
  const r = await fetch(`/api/pipeline/jobs/${encodeURIComponent(jobId)}/cancel`, {
    method: "POST",
  });
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
  return (await r.json()) as JobOut;
}
