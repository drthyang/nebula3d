// Attribute each synchronous form write, not an asynchronous reply's net diff.
// Only the explicit auto writer is tagged. Every other store change is the
// user's, including edits made by a subscriber during an auto write.
import { configOf } from "../../state/configMemory";
import { usePipelineStore, type PipelineConfig } from "../../state/pipelineStore";

export type Fields = Partial<PipelineConfig>;
export interface SettingsWrite {
  auto: boolean;
  before: Fields;
  after: Fields;
  fields: string[];
  users: Record<string, number>;
}
let serial = 0;
const users: Record<string, number> = {};
const listeners = new Set<(write: SettingsWrite) => void>();
let observed = configOf(usePipelineStore.getState());

export const userWrite = (field: string): number => users[field] ?? 0;
export const watchSettings = (listen: (write: SettingsWrite) => void): (() => void) => {
  listeners.add(listen);
  return () => { listeners.delete(listen); };
};

function record(auto: boolean, before: Fields, after: Fields): void {
  const fields = Object.keys(after).filter((k) => after[k as keyof PipelineConfig] !== before[k as keyof PipelineConfig]);
  if (!fields.length) return;
  if (!auto) for (const k of fields) users[k] = ++serial;
  const write = { auto, before, after, fields, users: Object.fromEntries(fields.map((k) => [k, userWrite(k)])) };
  for (const listen of listeners) listen(write);
}

usePipelineStore.subscribe(() => {
  const before = observed;
  observed = configOf(usePipelineStore.getState());
  record(false, before, observed);
});

export function writeAutoSettings(patch: Fields): void {
  const before = configOf(usePipelineStore.getState());
  const after = { ...before, ...patch };
  // Account for precisely this patch before notifying store subscribers. Any
  // nested edit they make is then observed as the user's, in either order.
  observed = after;
  record(true, before, after);
  usePipelineStore.getState().patch(patch);
}

export const TAIL_REFUSAL = "punchFootprint stays at tail: the user picked it, and auto mode leaves it alone.";
export const tailHeld = (auto: boolean | undefined, changes: Record<string, unknown>): boolean =>
  !!auto && usePipelineStore.getState().punchFootprint === "tail" && "punchFootprint" in changes && changes.punchFootprint !== "tail";
