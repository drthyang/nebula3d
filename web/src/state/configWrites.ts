// Synchronous form provenance. Restoring a form is neutral; untagged changes
// belong to the user. Keep this below llm/ so state restoration has no cycle.
import { useDatasetStore } from "./datasetStore";
import { configOf, usePipelineStore, type PipelineConfig } from "./pipelineStore";
import { clearsWithVolume } from "./volumeReset";

export type Fields = Partial<PipelineConfig>;
export interface SettingsWrite {
  auto: boolean;
  dataset: string | undefined;
  before: Fields;
  after: Fields;
  fields: string[];
  users: Record<string, number>;
}
let serial = 0;
const users = new Map<string | undefined, Record<string, number>>();
// Ownership follows the live form. Only replacing the footprint can change it.
// A remembered form has its own same-page record, never persisted to a file.
let autoTail = false;
const rememberedTails = new Set<string>();
const listeners = new Set<(write: SettingsWrite) => void>();
let observed = configOf(usePipelineStore.getState());
const selected = () => useDatasetStore.getState().datasetId;

export const userWrite = (field: string, dataset = selected()): number => users.get(dataset)?.[field] ?? 0;
export const watchSettings = (listen: (write: SettingsWrite) => void): (() => void) => {
  listeners.add(listen);
  return () => { listeners.delete(listen); };
};

function record(auto: boolean, before: Fields, after: Fields): void {
  const fields = Object.keys(after).filter((k) => after[k as keyof PipelineConfig] !== before[k as keyof PipelineConfig]);
  if (!fields.length) return;
  const dataset = selected();
  if (fields.includes("punchFootprint")) autoTail = auto && after.punchFootprint === "tail";
  if (!auto) {
    const counts = users.get(dataset) ?? {};
    for (const k of fields) counts[k] = ++serial;
    users.set(dataset, counts);
  }
  const write = { auto, dataset, before, after, fields, users: Object.fromEntries(fields.map((k) => [k, userWrite(k, dataset)])) };
  for (const listen of listeners) listen(write);
}

usePipelineStore.subscribe(() => {
  const before = observed;
  observed = configOf(usePipelineStore.getState());
  record(false, before, observed);
});

function writeSettings(patch: Fields, source: "auto" | "decision" | "memory" | "session", wasAuto = false): void {
  const before = configOf(usePipelineStore.getState());
  const after = { ...before, ...patch };
  // Account for precisely this patch before notifying store subscribers. Any
  // nested edit they make is then observed as the user's, in either order.
  observed = after;
  if (source === "auto") record(true, before, after);
  else if (source === "session" || "punchFootprint" in patch) {
    const id = selected();
    autoTail = patch.punchFootprint === "tail" && (wasAuto || (source === "memory" && id !== undefined && rememberedTails.has(id)));
    if (id && !autoTail) rememberedTails.delete(id);
  }
  usePipelineStore.getState().patch(patch);
}

export const writeAutoSettings = (patch: Fields): void => writeSettings(patch, "auto");
// A logged decision can be unwound. It never counts as a permanent hand edit.
export const writeDecisionSettings = (patch: Fields, wasAuto = false): void => writeSettings(patch, "decision", wasAuto);
// Same-page memory can retain a matching known writer; a session file cannot.
export const restoreSettings = (patch: Fields, { remembered = false }: { remembered?: boolean } = {}): void => writeSettings(patch, remembered ? "memory" : "session");
export function rememberFootprint(id: string): void {
  if (autoTail) rememberedTails.add(id);
  else rememberedTails.delete(id);
}

// At a new run, the starting form is the user's. Resume does not reset this.
export function beginAutoSettings(): void {
  autoTail = false;
  rememberedTails.clear();
}
export const userOwnsTail = (): boolean => usePipelineStore.getState().punchFootprint === "tail" && !autoTail;
clearsWithVolume(() => { users.clear(); beginAutoSettings(); });
