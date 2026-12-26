// The report's "Settings used": those each output was made with, by the
// record in its own file, never the form as it stands (an edit since, or
// another sample's form, is no setting of the result).
//
// The page does not read the records. It asks the backend's resume rule, as
// the Configure page does, which outputs a run with given settings would make
// again (POST /api/pipeline/stale: nebula3d.pipeline.stage_record holds all of
// a stage's parameters and a digest of its input's record). An output on disk
// not listed was made with exactly those settings, with everything before it.
// Tried in turn: the dataset's own form, then those its last run and its last
// finished run in this window took. What matches none is not known, and said
// so, without a reason: the backend words an edited setting and a file from
// before a setting existed the same.

import { fetchStaleOutputs, isTuningView } from "../../api/client";
import { STAGE_OUTPUT } from "../../api/stale";
import type { Dataset } from "../../api/types";
import { runForms } from "../../state/datasetSettings";
import { configOf, formToParams, settingsOf, type PipelineConfig } from "../../state/pipelineStore";
import { currentStageSettings, SAMPLE_PARAMS, stageParams, TUNE_STAGES, type ParamValue, type TuneStage } from "../tune/catalog";

export const NOT_KNOWN = "Not known.";

export interface StageSettings {
  stage: string;
  values: Record<string, ParamValue>;
  note?: string; // in place of the values: they are not known
}

const isOn = (stage: TuneStage, s: PipelineConfig): boolean =>
  ({ rings: s.ringsEnabled, punch: s.punchEnabled, backfill: s.backfillEnabled, flatten: s.flatten, pdf: true })[stage];

// The Fourier order the server takes when none is sent (nebula3d._ringplane.RingParams.n_fourier); the page fills in 8.
const SERVER_N_FOURIER = 6;

/** A stage's settings as the server took them: as the model's catalog names them, but for a value it has no name for. */
function valuesOf(stage: TuneStage, form: PipelineConfig): Record<string, ParamValue> {
  const values = currentStageSettings(stage, form);
  for (const { key, options } of stageParams(stage, form)) if (options && form[key] && !options.some((o) => o.value === form[key])) values[key] = String(form[key]);
  if ("ringNFourier" in values && !form.ringNFourier) values.ringNFourier = SERVER_N_FOURIER;
  return values;
}

type Stale = Record<string, string>;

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
  const same = (a: object, b: object) => JSON.stringify(a) === JSON.stringify(b);
  const forms = ([own, ...runForms(dataset.id)] as PipelineConfig[]).filter((f, i, all) => all.findIndex((g) => same(f, g)) === i);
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
    const output = STAGE_OUTPUT[stage];
    if (!dataset.stages.some((s) => s.name === output && s.exists)) continue; // no result to speak of
    const match = tried.find(({ form, stale }) => stale && isOn(stage, form) && !stale[output]);
    if (match) {
      made.set(stage, match.form);
      settings.push({ stage, values: valuesOf(stage, match.form) });
      continue;
    }
    // Switched off, with every output as those settings make it: a file left from before, no part of the result.
    if (tried.some(({ form, stale }) => stale && !Object.keys(stale).length && !isOn(stage, form))) continue;
    settings.push({ stage, values: {}, note: NOT_KNOWN });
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
