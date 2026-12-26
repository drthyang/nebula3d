// What a reply's report is built from when it is opened (components/ReportView.tsx).

import { reportDecisions } from "../apply/actions";
import { autoReportSection, isAutoReportTurn } from "../auto/report";
import { useAutoStore } from "../auto/store";
import { collectReport, type ReportRequest } from "./collect";
import type { Report } from "./report";

/** The report of `turn`. An auto run's report reply, or the app's own (auto/report.ts, appReportTurn), carries the run's plan and use. */
export async function openReport({ dataset, datasets, turn, ...rest }: Omit<ReportRequest, "decisions" | "auto">): Promise<Report> {
  const run = useAutoStore.getState().run;
  const auto = isAutoReportTurn(run, turn) ? autoReportSection(run, Date.now()) : undefined;
  // An auto run's report is of the sample it ran on, whichever is in view.
  const id = auto ? run!.dataset : dataset.id;
  const of = id === dataset.id ? dataset : datasets.find((d) => d.id === id);
  if (!of) throw new Error("the report could not be built");
  return collectReport({ dataset: of, datasets, turn, ...rest, decisions: reportDecisions(id), ...(auto ? { auto } : {}) });
}
