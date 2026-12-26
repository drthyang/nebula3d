// The Pilot reads a dataset's settings through settingsOf(dataset), never from
// the form in view, which is another sample's once the user opens one. Under
// llm/ the pipeline store itself is read for the run alone (its state, log,
// start and cancel): any other use of it fails here, and settingsOf with no
// dataset. Which dataset a reader names, this scan cannot tell: the tests of
// ownSettingsReaders, ownSettings and ownSettingsAuto do. The two files below act
// on the page in view, on the user's own click there.

import { expect, it } from "vitest";

const SOURCES = import.meta.glob<string>(["../**/*.ts", "../**/*.tsx", "!../**/__tests__/**", "!../evals/**"], { query: "?raw", import: "default", eager: true });
const PAGE_IN_VIEW = ["../apply/qrBand.ts", "../highlight.ts"];
const JOB = "events|times|terminal|running|reconnecting|jobId|lastRun|startedAt|endedAt|runStages|cancel";

/** The uses of the store in `text` that are not the run's, each as its line. */
function formReads(text: string): string[] {
  const allowed = [
    new RegExp(`usePipelineStore\\.getState\\(\\)\\.(${JOB})\\b`, "g"),
    new RegExp(`usePipelineStore\\(\\(s\\) => s\\.(${JOB})\\)`, "g"),
    new RegExp(`\\{ (?:(?:${JOB})(?:, )?)+ \\} = (?:usePipelineStore\\.getState|pipeline)\\(\\)`, "g"),
    /(pipelineBusy|runMs)\((usePipelineStore\.getState|pipeline)\(\)\)/g,
    /usePipelineStore\(\(\) => /g, // re-renders on a change; what it reads, it names
    /usePipelineStore\.(subscribe|getInitialState)\(/g,
    /const pipeline = \(\) => usePipelineStore\.getState\(\);/g, // tune/tuner.ts: its uses are checked below
    /\/\/.*|\/\*[\s\S]*?\*\//g,
  ];
  const left = allowed.reduce((t, re) => t.replace(re, ""), text);
  return left.split("\n").filter((l) => /usePipelineStore(\.getState)?\(/.test(l) || /\bpipeline\(\)(?!\.(events|running|runStages|cancel)\b)/.test(l) || /\bsettingsOf\((undefined|null)?\)/.test(l)).map((l) => l.trim());
}

it("no module under llm/ takes settings from the form in view", () => {
  expect(Object.keys(SOURCES).length).toBeGreaterThan(100);
  const found = Object.entries(SOURCES).filter(([path]) => !PAGE_IN_VIEW.includes(path)).flatMap(([path, text]) => formReads(text).map((l) => `${path}: ${l}`));
  expect(found).toEqual([]);
});

it("sees a reader of the form in view", () => {
  for (const line of ["const s = usePipelineStore.getState();", "formToParams(usePipelineStore.getState())", "usePipelineStore((s) => s.punchMinSig)", "pipeline().punchMinSig", "const s = pipeline();", "settingsOf(undefined)", "settingsOf()"]) expect(formReads(line)).toHaveLength(1);
});
