// Whether the backend has a volume to make a dataset's round trip from
// (nebula3d.server.consistency.run_settings): the one its ΔPDF was made from,
// which is the raw input when every cleanup stage was off, else a flattened or
// a backfilled one.

import type { StageStatus } from "./types";

export function hasRoundTripInput(stages: readonly StageStatus[]): boolean {
  const madeFrom = stages.find((s) => s.name === "delta_pdf" && s.exists)?.source;
  return stages.some(
    (s) =>
      s.kind === "hkl" &&
      s.exists &&
      (s.name === madeFrom || s.name === "flattened" || s.name === "backfilled"),
  );
}
