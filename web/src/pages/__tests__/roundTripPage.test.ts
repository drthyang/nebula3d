// Which datasets the Q–R page itself offers: the page rendered on the listings
// of api/__tests__/roundTripListings.json (see roundTrip.test.ts), so that a
// page that went back to a rule of its own is seen here.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import listings from "../../api/__tests__/roundTripListings.json";
import type { Dataset, StageStatus } from "../../api/types";
import { useDatasetStore } from "../../state/datasetStore";
import { ConsistencyViewer } from "../ConsistencyViewer";

// The Pilot's bar reads a store that has no state on a server.
vi.mock("../../llm/components/ExamineBar", () => ({ ExamineBar: () => null }));

const runs = listings as Record<string, StageStatus[]>;
const store = useDatasetStore.getInitialState();
const was = { ...store };
afterEach(() => void Object.assign(store, was));

/** Whether the page shows the round trip's views of a dataset of these stages. */
function offered(stages: StageStatus[]): boolean {
  const dataset: Dataset = { id: "ds1", temperature: "5K", raw_name: "s.nxs", stem: "s", stages };
  Object.assign(store, { datasetId: "ds1" });
  const client = new QueryClient();
  client.setQueryData(["datasets"], [dataset]);
  const out = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(ConsistencyViewer)));
  client.clear();
  return out.includes("qr-save-btn");
}

describe("the Q–R page", () => {
  it.each(Object.keys(runs))("opens a run whose ΔPDF was made from the %s volume", (source) => {
    expect(offered(runs[source])).toBe(true);
  });

  it.each(Object.keys(runs))("does not open it once its %s volume is gone", (source) => {
    expect(offered(runs[source].map((s) => (s.name === source ? { ...s, exists: false } : s)))).toBe(false);
  });
});
