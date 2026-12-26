// The Configure form remembered per dataset, in this browser.  Switching to a
// dataset brings back the settings last used with it, and a reload keeps both
// the dataset and its settings.  A dataset seen for the first time keeps the
// form as it stands when it is the same sample at another temperature, and
// starts from the defaults when it is another sample.  Facts about a sample —
// its modulation, the magnetic ion, the punch cell — then stay with their
// sample instead of leaking to the next.  A form remembered before
// modulations were declared has its protected H planes migrated, once
// (migrateSaved).

import { useEffect } from "react";

import { rememberFootprint, restoreSettings } from "./configWrites";
import { beforeTrial, formOwner, keepForm, readSaved, setFormOwner, storedForm, takesLiveForm, trackForms, writeSaved } from "./datasetSettings";
import { DATASET_KEY, useDatasetStore } from "./datasetStore";
import { LEGACY_PROTECTION_KEYS, migratedProtection } from "./modulation";
import { configOf, usePipelineStore, type PipelineConfig } from "./pipelineStore";

export { sampleOf } from "./datasetSettings";
export { configOf } from "./pipelineStore";

/**
 * The one-time migration of the protected H planes a remembered form held
 * before modulations were declared (punchProtectH, punchProtectHalfWidth) to
 * the sample's modulation (state/modulation.ts, migratedProtection): an
 * explicit value becomes k = (f, 0, 0) in plane form, "none" none, and a
 * blank one stays blank (the backend's default). The legacy keys go, so it
 * runs once; a form that already declares a modulation keeps its own. In
 * place; whether anything changed.
 */
export function migrateSaved(saved: Record<string, unknown>): boolean {
  let changed = false;
  for (const config of Object.values(saved)) {
    if (!config || typeof config !== "object") continue;
    const c = config as Record<string, unknown>;
    if (!LEGACY_PROTECTION_KEYS.some((k) => k in c)) continue;
    const declared = typeof c.modulationK === "string" && c.modulationK.trim() !== "";
    const fields = declared ? null : migratedProtection(c);
    if (fields) Object.assign(c, fields);
    for (const k of LEGACY_PROTECTION_KEYS) delete c[k];
    changed = true;
  }
  return changed;
}

/** Starts remembering the form per dataset; returns the stop function. */
export function rememberConfig(): () => void {
  const remembered = readSaved();
  if (migrateSaved(remembered)) writeSaved(remembered);
  const stop = trackForms(undefined);
  const current = () => formOwner(undefined);
  let applying = false;
  const save = () => {
    const id = current();
    if (!id || applying) return;
    rememberFootprint(id);
    keepForm(id, configOf(usePipelineStore.getState()));
  };
  const defaults = configOf(usePipelineStore.getInitialState());
  const switchTo = (id: string | undefined) => {
    if (!id) return setFormOwner(id);
    try {
      localStorage.setItem(DATASET_KEY, id);
    } catch {
      // not remembered
    }
    const own = storedForm(id);
    const known = own ?? (takesLiveForm(id) ? null : defaults);
    const live = configOf(usePipelineStore.getState());
    // Copied from another temperature: without what is on trial there.
    const untried = Object.entries(known ? {} : beforeTrial(current())).filter(([k, v]) => v !== live[k as keyof PipelineConfig]);
    // The form is this dataset's from here: whoever hears of the change below reads it as such.
    setFormOwner(id);
    if (known || untried.length) {
      applying = true;
      // Only the settings the form still has: a key a newer build retired
      // (e.g. punchMethod) is dropped, and the next save forgets it. One an
      // older build did not have yet is at its default.
      restoreSettings(
        Object.fromEntries((known ? Object.entries({ ...defaults, ...known }) : untried).filter(([k]) => k in defaults)) as Partial<PipelineConfig>,
        { remembered: true },
      );
      applying = false;
    }
    if (!own) save();
  };
  switchTo(useDatasetStore.getState().datasetId);
  const offDataset = useDatasetStore.subscribe((s) => {
    if (s.datasetId !== current()) switchTo(s.datasetId);
  });
  let last = JSON.stringify(configOf(usePipelineStore.getState()));
  const offConfig = usePipelineStore.subscribe((s) => {
    const now = JSON.stringify(configOf(s));
    if (now === last) return; // a job event, not a setting
    last = now;
    save();
  });
  return () => {
    offDataset();
    offConfig();
    stop();
  };
}

/** Keeps the form and the selected dataset remembered; mount once. */
export function useRememberedConfig(): void {
  useEffect(() => rememberConfig(), []);
}
