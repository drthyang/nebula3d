// configure_settings: the Configure page's settings, what the next run would
// use. A fact about the sample that the page holds in several fields (the
// sample's modulation: tune/catalog.ts, SampleParam) is one setting here, by
// the name update_settings takes, where its first field stands.

import { JOB_STATE_KEYS, settingsOf, usePipelineStore, type PipelineConfig } from "../../../state/pipelineStore";
import { hGuardOff } from "../../../state/modulation";
import { SAMPLE_PARAMS } from "../../tune/catalog";
import type { ChatTool } from "../types";

// Settings that only steer the Configure page's previews, not the run.
const UI_ONLY = /^punch(Slice|Cut)/;

// A blank that is no default: the symmetry average's Laue class is the
// sample's, and none is chosen until the user chooses one.
const BLANK: Record<string, string> = { symmetryLaue: "(none chosen: the user's to set)", edgeTrim: "1 (default)" };

// The facts held in several fields, and those fields.
const COMPOSITE = SAMPLE_PARAMS.filter((p) => p.fields.length > 1);
const HELD = new Set<string>(COMPOSITE.flatMap((p) => p.fields));

/** The page's settings as this tool shows them, by the names update_settings takes. */
function shown(state: PipelineConfig): Record<string, unknown> {
  const s = state as unknown as Record<string, unknown>;
  const settings: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(s)) {
    if (typeof v === "function" || UI_ONLY.test(k)) continue;
    if (JOB_STATE_KEYS.has(k)) continue;
    // The run has no H guard then, whatever the field holds: left out, as the
    // tuning prompts' current settings leave it out (tune/catalog.ts, appliesWhen).
    if (k === "punchHGuard" && hGuardOff(state)) continue;
    if (HELD.has(k)) {
      const p = COMPOSITE.find((q) => q.fields[0] === k);
      // Read as one: "default" (nothing it needs is set) shows as a blank field does.
      const value = p?.read(state);
      if (p) settings[p.key] = value === "default" ? "(default)" : value;
      continue;
    }
    settings[k] = v === "" ? (BLANK[k] ?? "(default)") : v;
  }
  return settings;
}

export const configure_settings: ChatTool = {
  name: "configure_settings",
  facts: { label: "Read the run settings", acts: null, reachesBackend: false, measures: false },
  description:
    "The Configure page's settings that differ from their defaults, what the next run would use (\"(default)\": the backend's), and how many are at their defaults; all: true lists every one. They may differ from the settings that made the files on disk. update_settings lists the settings it can change; name them exactly as there.",
  parameters: {
    type: "object",
    properties: { all: { type: "boolean", description: "Every setting, those at their defaults too" } },
  },
  run: async (args, ctx) => {
    const all = args.all === true;
    const settings = shown(settingsOf(ctx.dataset.id));
    if (all) return { result: { settings }, summary: `${Object.keys(settings).length} settings` };
    // A setting at its default: the page's own initial value (the store's), as
    // this tool reads it (THY-63 R2: the defaults are not echoed).
    const initial = shown(usePipelineStore.getInitialState());
    const changed = Object.fromEntries(Object.entries(settings).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(initial[k])));
    const atDefault = Object.keys(settings).length - Object.keys(changed).length;
    return {
      result: { settings: changed, at_default: atDefault },
      summary: `${Object.keys(changed).length} settings off their defaults, ${atDefault} at them`,
    };
  },
};
