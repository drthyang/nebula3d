// Whose settings are whose. The Configure form (pipelineStore.ts) is one live
// store that holds the form of one dataset at a time, its owner; every other
// dataset's form is kept here, in memory, with a copy in this browser's
// storage where there is one (private mode has none, and works the same).
//
// The form's owner is not the dataset menu's selection: opening another
// dataset sets the selection first, and configMemory.ts swaps the form after
// it. Whoever reads or writes "the settings of dataset X" goes by the owner
// (settingsOf in pipelineStore.ts, the writers in configWrites.ts), so
// neither sees another dataset's form in between.
//
// A leaf: the stores import it, and it imports none of them.

import type { PipelineConfig } from "./pipelineStore";

const CONFIG_KEY = "nebula3d.configByDataset.v1";

export type Form = Partial<PipelineConfig>;
type Saved = Record<string, Form>;

const kept = new Map<string, Form>();
// Each dataset's form in storage as this page last read or wrote it: another
// text there now is another page's edit.
const stored = new Map<string, string>();
// The forms each dataset's runs took, a tuning's trials aside: the report's (llm/report/settingsUsed.ts).
// The last one done stays beside the last one started: a run cancelled or failed leaves files of either.
const ranWith = new Map<string, { last?: Form; done?: Form }>();
// The settings on trial on a dataset (a fix of auto mode, a chat tuning's stage), as they were before it.
const onTrial = new Map<string, () => Form>();
let tracking = false;
let owner: string | undefined;
// Whose form the live one still is with no dataset selected (a change of the data folder); none after a Close.
let left: string | undefined;

export const readSaved = (): Saved => {
  try {
    const v = JSON.parse(localStorage.getItem(CONFIG_KEY) ?? "{}");
    return v && typeof v === "object" && !Array.isArray(v) ? (v as Saved) : {};
  } catch {
    return {};
  }
};

/** Whether the storage took it (not in private mode, or past its quota). */
export const writeSaved = (saved: Saved): boolean => {
  try {
    localStorage.setItem(CONFIG_KEY, JSON.stringify(saved));
    return true;
  } catch {
    return false;
  }
};

/** The forms the files of `id` may have been made with in this window: its last run's, then the last finished one's. */
export function runForms(id: string): Form[] {
  const { last, done } = ranWith.get(id) ?? {};
  return [...new Set([last, done])].filter((f) => f !== undefined);
}
/** A run of `id` starts with `form` (none: with settings that are no form's). */
export const noteRunForm = (id: string, form: Form | undefined): void => void ranWith.set(id, { last: form, done: ranWith.get(id)?.done });
/** The run of `id` ended well: its outputs are all that form's. */
export const noteRunDone = (id: string): void => void ranWith.set(id, { last: ranWith.get(id)?.last, done: ranWith.get(id)?.last });

/** Until endTrial, `before` gives the values `id`'s settings on trial had before it: another
 * temperature first opened meanwhile starts with those, the trial being judged on `id` alone. */
export const startTrial = (id: string, before: () => Form): void => void onTrial.set(id, before);
export const endTrial = (id: string): void => void onTrial.delete(id);
export const beforeTrial = (id: string | undefined): Form => (id !== undefined && onTrial.get(id)?.()) || {};

/** Start keeping a form per dataset, the live one `id`'s; returns the stop function. */
export function trackForms(id: string | undefined): () => void {
  kept.clear();
  stored.clear();
  tracking = true;
  owner = id;
  left = undefined;
  return () => {
    tracking = false;
    owner = undefined;
  };
}

/** The live form is `id`'s from here on (undefined: no dataset's). */
export const setFormOwner = (id: string | undefined): void => {
  left = id === undefined ? (owner ?? left) : undefined;
  owner = id;
};
/** The live form was reset (a Close): no dataset's. */
export const forgetLeft = (): void => {
  left = undefined;
};

/** Whose form the live one is, or `selected` while no form is kept per dataset (the tests, the evals). */
export const formOwner = (selected: string | undefined): string | undefined => (tracking ? owner : selected);

/** Whether the live form is the one of dataset `id` (none named: the live one is meant). */
export const isLiveForm = (id: string | undefined): boolean => !tracking || id === undefined || id === owner;

/** The form kept for a dataset not in view, as this page knows it. */
export const keptForm = (id: string): Form | undefined => kept.get(id) ?? storedForm(id);

/** The form to bring back when `id` is opened: this page's, unless another page has changed it since. */
export function storedForm(id: string): Form | undefined {
  const entry = readSaved()[id];
  const text = entry && JSON.stringify(entry);
  if (entry && text && text !== stored.get(id)) {
    kept.set(id, entry);
    stored.set(id, text);
  }
  return kept.get(id);
}

/** Keep `form` as the dataset's, here and in storage. Where only `patch` of it is new, another
 * page's edits since stay in storage: opening the dataset brings them (storedForm). */
export function keepForm(id: string, form: Form, patch?: Form): void {
  kept.set(id, form);
  const saved = readSaved();
  const theirs = patch && saved[id] && JSON.stringify(saved[id]) !== stored.get(id);
  saved[id] = theirs ? { ...saved[id], ...patch } : form;
  if (writeSaved(saved) && !theirs) stored.set(id, JSON.stringify(form));
}

/** The dataset a tuning run's view shows ("<id>~tune~<run>…", server/tuning.py); any other id is its own. */
export const tunedDataset = (id: string): string => id.split("~tune~")[0];

/** The sample a dataset id names: the part before its temperature token
 * ("Ab2Cd3-<T>-…" → "Ab2Cd3"), else its first segment. */
export function sampleOf(id: string): string {
  const m = /^(.*?)-?\d+(?:\.\d+)?K(?:-|$)/i.exec(id);
  return m ? m[1] : id.split("-")[0];
}

/** Whether a dataset seen for the first time takes the live form as it stands: the same sample, or no other in view before it. */
export function takesLiveForm(id: string): boolean {
  const from = owner ?? left;
  return from === undefined || sampleOf(from) === sampleOf(id);
}
