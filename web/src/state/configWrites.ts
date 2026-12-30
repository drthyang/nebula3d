// Every write names its dataset (none: the form in view). One to a dataset the
// user has looked away from goes to the form kept for it (datasetSettings.ts),
// and leaves the form in view, and whose settings those are, alone.
//
// Synchronous form provenance. Restoring a form is neutral; untagged changes
// belong to the user. Keep this below llm/ so state restoration has no cycle.
import { forgetLeft, formOwner, isLiveForm, keepForm } from "./datasetSettings";
import { useDatasetStore } from "./datasetStore";
import { configOf, settingsOf, usePipelineStore, type PipelineConfig } from "./pipelineStore";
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
// The dataset whose form is in view: the selection, but for the moment a switch takes.
const selected = () => formOwner(useDatasetStore.getState().datasetId);

// Under which dataset a form's edits are counted: the one named, or with none named or none open, the one in view.
const counted = (id: string | undefined) => (id === undefined || (isLiveForm(id) && selected() === undefined) ? selected() : id);

export const userWrite = (field: string, dataset?: string): number => users.get(counted(dataset))?.[field] ?? 0;
export const watchSettings = (listen: (write: SettingsWrite) => void): (() => void) => {
  listeners.add(listen);
  return () => { listeners.delete(listen); };
};

const isAutoTail = (id: string | undefined): boolean => (isLiveForm(id) ? autoTail : rememberedTails.has(id!));
function setAutoTail(id: string | undefined, auto: boolean): void {
  if (isLiveForm(id)) autoTail = auto;
  else if (auto) rememberedTails.add(id!);
  else rememberedTails.delete(id!);
}

function record(auto: boolean, before: Fields, after: Fields, id?: string): void {
  const fields = Object.keys(after).filter((k) => after[k as keyof PipelineConfig] !== before[k as keyof PipelineConfig]);
  if (!fields.length) return;
  const dataset = counted(id);
  if (fields.includes("punchFootprint")) setAutoTail(id, auto && after.punchFootprint === "tail");
  if (!auto) {
    const counts = users.get(dataset) ?? {};
    for (const k of fields) counts[k] = ++serial;
    users.set(dataset, counts);
  }
  const write = { auto, dataset, before, after, fields, users: Object.fromEntries(fields.map((k) => [k, userWrite(k, id)])) };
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

// The same writes to a dataset not in view: its kept form, no store's change.
function writeKept(id: string, patch: Fields, source: "auto" | "decision" | "user", wasAuto = false): void {
  const before = configOf(settingsOf(id));
  const after = { ...before, ...patch };
  keepForm(id, after, patch);
  if (source !== "decision") record(source === "auto", before, after, id);
  else if ("punchFootprint" in patch) setAutoTail(id, patch.punchFootprint === "tail" && wasAuto);
}

// The open run supplies its own edit history, including after a saved Resume.
export const autoSettings: { protectedFields: (_dataset?: string) => readonly string[] } = { protectedFields: () => [] };
export function writeAutoSettings(patch: Fields, dataset?: string): void {
  const held = autoSettings.protectedFields(dataset ?? selected());
  const allowed = Object.fromEntries(Object.entries(patch).filter(([key]) => !held.includes(key)));
  if (!Object.keys(allowed).length) return;
  if (isLiveForm(dataset)) writeSettings(allowed, "auto");
  else writeKept(dataset!, allowed, "auto");
}
// A logged decision can be unwound. It never counts as a permanent hand edit.
export const writeDecisionSettings = (patch: Fields, wasAuto = false, dataset?: string): void =>
  isLiveForm(dataset) ? writeSettings(patch, "decision", wasAuto) : writeKept(dataset!, patch, "decision", wasAuto);
// A change the user asked for (the chat's, a chat tuning's): as an edit of the form, the user's.
export const patchSettingsOf = (dataset: string | undefined, patch: Fields): void =>
  isLiveForm(dataset) ? usePipelineStore.getState().patch(patch) : writeKept(dataset!, patch, "user");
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
export const userOwnsTail = (dataset?: string): boolean => settingsOf(dataset).punchFootprint === "tail" && !isAutoTail(dataset);
clearsWithVolume(() => { forgetLeft(); users.clear(); beginAutoSettings(); });
