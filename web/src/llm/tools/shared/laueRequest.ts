// What compare_laue_classes asks the backend for, and auto mode's early start
// of it: the one request, built in one place, so the comparison started early
// is the one the tool then asks for.

import { compareLaueClasses } from "../../../api/client";
import { PYODIDE_MODE } from "../../../api/pyodideEngine";
import type { Dataset, StageParamsIn } from "../../../api/types";
import { labelOf, laueCompareParams } from "../../../state/laueCompare";
import { formToParams, usePipelineStore } from "../../../state/pipelineStore";
import { hklVolumeId, stageVolumeId } from "../../context/loadContext";

/** The comparison's request: the raw volume, the run's settings the comparison reads (the page's), the form's custom class; null without a raw volume. */
export function laueRequest(dataset: Dataset): { rawId: string; params: StageParamsIn; extra: string[] } | null {
  const rawId = stageVolumeId(dataset, "raw") ?? hklVolumeId(dataset);
  if (!rawId) return null;
  const s = usePipelineStore.getState();
  // The form's custom class (generators no preset has) is compared too.
  const extra = labelOf(s.symmetryLaue) === "custom" ? [s.symmetryLaue.trim()] : [];
  return { rawId, params: laueCompareParams(formToParams(s)), extra };
}

/**
 * Start the comparison compare_laue_classes will ask for, without waiting for
 * it: auto mode's preflight calls this as its UB check starts, so the two
 * compute side by side and the tool's own call, in its turn, waits for this
 * comparison or finds it done. The server computes one comparison at a time
 * for a file and its settings and keeps the result, so the tool's result is
 * the one it would have computed itself, in its own step, in the same order.
 * A failure is the tool's to report: its call asks again. Natively only: the
 * in-browser engine has one thread, where starting early would only put the
 * comparison ahead of the check asked first.
 */
export function startLaueComparison(dataset: Dataset): void {
  if (PYODIDE_MODE) return;
  // The request is built inside the chain: whatever would throw here throws in
  // the tool's own step instead, as its error, and never stops the preflight.
  void Promise.resolve()
    .then(() => {
      const req = laueRequest(dataset);
      return req ? compareLaueClasses(req.rawId, req.params, req.extra) : undefined;
    })
    .catch(() => undefined);
}
