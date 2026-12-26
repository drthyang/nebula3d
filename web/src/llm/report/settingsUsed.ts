// The report's "Settings used": those each output was made with, by the
// record in its own file, never the form as it stands (an edit since, or
// another sample's form, is no setting of the result).
//
// The page does not read the records. It asks the backend's resume rule, as
// the Configure page does, which outputs a run with given settings would make
// again (POST /api/pipeline/stale: nebula3d.pipeline.stage_record holds all of
// a stage's parameters and a digest of its input's record). An output on disk
// not listed was made with exactly those settings, with everything before it.
// Two sets are tried: the dataset's own form, then the form its last run in
// this window took. What matches neither is not known, and said so.

import { fetchStaleOutputs, isTuningView } from "../../api/client";
import type { Dataset } from "../../api/types";
import { lastRunForm } from "../../state/datasetSettings";
import { configOf, formToParams, settingsOf, type PipelineConfig } from "../../state/pipelineStore";
import { currentStageSettings, SAMPLE_PARAMS, TUNE_STAGES, type ParamValue, type TuneStage } from "../tune/catalog";

export const NOT_KNOWN = "Not known.";
export const MADE_WITH_OTHERS =
  "Not known. This result was not made with the settings now on Configure, nor with those of the last run in this window.";

export interface StageSettings {
  stage: string;
  values: Record<string, ParamValue>;
  note?: string; // in place of the values: they are not known
}

const OUTPUT: Record<TuneStage, string> = { rings: "ringremoved", punch: "braggpunched", backfill: "backfilled", flatten: "flattened", pdf: "delta_pdf" };
const CHAIN = ["symmetrized", ...TUNE_STAGES.map((s) => OUTPUT[s])];
const isOn = (stage: TuneStage, s: PipelineConfig): boolean =>
  ({ rings: s.ringsEnabled, punch: s.punchEnabled, backfill: s.backfillEnabled, flatten: s.flatten, pdf: true })[stage];

// The backend's reasons that say the settings differ. Any other (no record in
// the file, another version's calculation, a newer input) leaves it open.
const OTHER_SETTINGS = /^it was (made with|averaged over another) /;
const FOLLOWS = /^its input .* is made again first$/;

type Stale = Record<string, string>;

/** Whether `output` differs by its settings, or an output before it that it follows from does, and by nothing else. */
function differsBySettings(stale: Stale, output: string): boolean {
  const reasons = CHAIN.slice(0, CHAIN.indexOf(output) + 1).flatMap((o) => (stale[o] && !FOLLOWS.test(stale[o]) ? [stale[o]] : []));
  return reasons.length > 0 && reasons.every((r) => OTHER_SETTINGS.test(r));
}

async function staleWith(dataset: string, form: PipelineConfig): Promise<Stale | null> {
  try {
    return (await fetchStaleOutputs({ dataset_id: dataset, flatten_enabled: form.flatten, params: formToParams(form) })).stale;
  } catch {
    return null; // an older server, no answer: nothing is known
  }
}

/** The settings of each output on disk and the sample facts they were made with, or that they are not known. */
export async function settingsUsed(dataset: Dataset): Promise<{ settings: StageSettings[]; sampleFacts: Record<string, ParamValue> }> {
  const own = configOf(settingsOf(dataset.id)) as PipelineConfig;
  const ran = lastRunForm(dataset.id) as PipelineConfig | undefined;
  const forms = [own, ...(ran && JSON.stringify(ran) !== JSON.stringify(own) ? [ran] : [])];
  // The backend compares nothing for a tuning view: its answer, none stale, is no match.
  const tried: { form: PipelineConfig; stale: Stale | null }[] = [];
  if (!isTuningView(dataset.id)) {
    for (const form of forms) {
      const stale = await staleWith(dataset.id, form);
      tried.push({ form, stale });
      if (stale && !Object.keys(stale).length) break;
    }
  }
  const made = new Map<TuneStage, PipelineConfig>();
  const settings: StageSettings[] = [];
  for (const stage of TUNE_STAGES) {
    const output = OUTPUT[stage];
    if (!dataset.stages.some((s) => s.name === output && s.exists)) continue; // no result to speak of
    const match = tried.find(({ form, stale }) => stale && isOn(stage, form) && !stale[output]);
    if (match) {
      made.set(stage, match.form);
      settings.push({ stage, values: currentStageSettings(stage, match.form) });
      continue;
    }
    // Switched off, with every output as those settings make it: a file left from before, no part of the result.
    if (tried.some(({ form, stale }) => stale && !Object.keys(stale).length && !isOn(stage, form))) continue;
    const others = tried.length > 0 && tried.every(({ form, stale }) => stale && isOn(stage, form) && differsBySettings(stale, output));
    settings.push({ stage, values: {}, note: others ? MADE_WITH_OTHERS : NOT_KNOWN });
  }
  // Each fact is read by one stage: known with it, left out without it.
  const sampleFacts: Record<string, ParamValue> = {};
  const punch = made.get("punch");
  if (punch) for (const p of SAMPLE_PARAMS) sampleFacts[p.key] = p.read(punch);
  const pdf = made.get("pdf");
  if (pdf) sampleFacts["|Q| band"] = pdf.pdfQMax ? `${pdf.pdfQMin || "0"} … ${pdf.pdfQMax} Å⁻¹` : "full (none set)";
  const flatten = made.get("flatten");
  if (flatten) sampleFacts.flattenIon = flatten.flattenIon || "none";
  return { settings, sampleFacts };
}
