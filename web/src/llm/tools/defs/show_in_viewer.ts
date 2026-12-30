// show_in_viewer: opens a cut in the console's viewer, for the user to see.

import { pdfHasNoCell } from "../../../components/lengthUnit";
import { openView } from "../openView";
import { num, oneOf } from "../shared/args";
import {
  checkedCut,
  cleanupView,
  DPDF_FIXED,
  DPDF_PLANES,
  dpdfMeta,
  dpdfView,
  noCellFact,
  RECIP_FIXED,
  RECIP_PLANES,
  recipMeta,
} from "../shared/cuts";
import type { ChatTool } from "../types";

export const show_in_viewer: ChatTool = {
  name: "show_in_viewer",
  facts: { label: "Opened the viewer", acts: "view", invalidates: ["view"] },
  description:
    "Open a cut in the console's viewer so the user can see what you are describing: view=cleanup opens the reciprocal-space cleanup page (all stages side by side) at a reciprocal plane; view=dpdf opens the 3D-ΔPDF page at a real-space section. Use it for the one cut that best shows your point.",
  parameters: {
    type: "object",
    properties: {
      view: { type: "string", enum: ["cleanup", "dpdf"] },
      plane: { type: "string", description: "hk0/h0l/0kl for cleanup; xy/xz/yz for dpdf" },
      value: { type: "number", description: "Cut position: r.l.u. for cleanup, Å for dpdf" },
    },
    required: ["view", "plane", "value"],
  },
  run: async (args, { dataset }) => {
    const view = oneOf(args, "view", ["cleanup", "dpdf"] as const);
    const asked = num(args, "value");
    const cleanup = view === "cleanup";
    const plane = oneOf(args, "plane", cleanup ? RECIP_PLANES : DPDF_PLANES);
    const meta = cleanup ? await recipMeta(dataset) : await dpdfMeta(dataset);
    const real = "x_range" in meta;
    const value = checkedCut(meta, (real ? DPDF_FIXED : RECIP_FIXED)[plane], asked);
    const target = real ? dpdfView(meta, plane, value) : cleanupView(plane, value);
    const noCell = real && pdfHasNoCell(meta);
    openView(target);
    return { result: { opened: target.label, ...noCellFact(noCell) }, summary: `Opened ${target.label}`, view: target };
  },
};
